"""The platform list and alias table (pre-registration section 6, ADR 0025)."""

import contextlib
import hashlib
import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import yaml

from specwalk import paths
from specwalk.attempts import Aborted, Command, Reason, Refused, attempt
from specwalk.clock import Clock, utc_now
from specwalk.corpus import PINNED_SHA, check_corpus_commit, read_at_pinned
from specwalk.github import GitHub
from specwalk.manifests import shared_fields, write_atomic
from specwalk.worktree import clean_head

PLATFORM_DIR = "lib/modules/platform"
FORM = ".github/DISCUSSION_TEMPLATE/request-help.yml"
FORM_FIELD = "self-hosted-platform"
OVERRIDE_FILE = "platform-overrides.json"  # in manifests/, written and reviewed by the author
# Listed (the literal reading of ADR 0025) but holding helper code: never a mapping target.
HELPER_MODULES = frozenset({"utils"})


def normalise(text: str) -> str:
    """The alias key for a platform value: case folded, whitespace runs collapsed to one space."""
    return " ".join(text.split()).casefold()


def platform_list(entries: dict[str, str]) -> list[str]:
    """The platform module names: every subfolder of the directory listing, lowercased, sorted."""
    return sorted({name.lower() for name, kind in entries.items() if kind == "tree"})


def form_options(text: str) -> list[str]:
    """The options of the form's one platform dropdown; refuses any other shape."""
    unreadable = Refused(Reason.PLATFORM_FORM_UNPARSEABLE)
    form = None
    with contextlib.suppress(yaml.YAMLError):  # raised below, outside it (ADR 0057)
        form = yaml.safe_load(text)
    body = form.get("body") if isinstance(form, dict) else None
    items = [i for i in body or [] if isinstance(i, dict) and i.get("id") == FORM_FIELD]
    if not isinstance(body, list) or len(items) != 1 or items[0].get("type") != "dropdown":
        raise unreadable
    attributes = items[0].get("attributes")
    options = attributes.get("options") if isinstance(attributes, dict) else None
    # Each option must be text with its own alias key; YAML 1.1 reads a bare `yes` as a boolean.
    if not (
        isinstance(options, list)
        and options
        and all(isinstance(o, str) and normalise(o) for o in options)
        and len({normalise(o) for o in options}) == len(options)
    ):
        raise unreadable
    return options


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", normalise(text))


def _derive(option: str, platforms: list[str]) -> str | None:
    """The one module whose name appears in the option as whole words, in order; else None."""
    words = _words(option)

    def named(module: str) -> bool:
        name = _words(module)
        return any(words[i : i + len(name)] == name for i in range(len(words) - len(name) + 1))

    matches = [module for module in platforms if named(module)]
    return matches[0] if len(matches) == 1 else None


def _target(module: str | None) -> str | None:
    return None if module in HELPER_MODULES else module


def alias_table(
    options: list[str], platforms: list[str], overrides: Mapping[str, object]
) -> dict[str, str | None]:
    """Each option's alias key and module (None: platform-unknown).

    A derived mapping needs exactly one module named in the option. An override may only fill
    an option with no derived mapping, with a listed module or null (ADR 0025). Neither may be
    a helper-only module (ADR 0039).
    """
    targets = [module for module in platforms if module not in HELPER_MODULES]
    # Derive over every listed module, so an option naming a helper and a platform stays
    # ambiguous; a lone helper match is then a gap, like no match.
    derived = {normalise(o): _target(_derive(o, platforms)) for o in options}
    filled: dict[str, str | None] = {}
    for raw_key, value in overrides.items():
        key = normalise(raw_key)
        gap = key in derived and derived[key] is None and key not in filled
        if not (gap and (value is None or (isinstance(value, str) and value in targets))):
            raise Refused(Reason.PLATFORM_OVERRIDE_INVALID)
        filled[key] = value
    unmapped = [o for o in options if derived[normalise(o)] is None and normalise(o) not in filled]
    for option in unmapped:  # quoted, so corpus text prints as one escaped line (ADR-0020)
        print(f"unmapped platform option: {option!r}")
    if unmapped:
        raise Refused(Reason.PLATFORM_UNMAPPED)
    return {key: filled.get(key, module) for key, module in derived.items()}


def platform_for(value: str, aliases: dict[str, str | None]) -> str | None:
    """The platform module a form value names, or None for platform-unknown."""
    return aliases.get(normalise(value))


def _no_repeats(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """A JSON object, refusing a repeated key that json.loads would silently collapse."""
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("repeated key")
    return dict(pairs)


def _overrides(path: Path) -> tuple[dict[str, object], str | None]:
    """The override entries and the SHA-256 of the bytes they were parsed from; none if absent."""
    if not path.exists():  # a folder in its place fails to read and aborts
        return {}, None
    data = path.read_bytes()
    overrides = None
    with contextlib.suppress(ValueError):  # raised below, outside it (ADR 0057)
        overrides = json.loads(data, object_pairs_hook=_no_repeats)
    if not isinstance(overrides, dict):
        raise Refused(Reason.PLATFORM_OVERRIDE_INVALID)
    return overrides, hashlib.sha256(data).hexdigest()


def _read(gh: GitHub, path: str, kind: type) -> Any:
    value = read_at_pinned(gh, path)
    if not isinstance(value, kind):
        raise ValueError("unexpected object type at the pinned commit")
    return value


def setup_platforms(
    gh: GitHub,
    clock: Clock = utc_now,
    manifests_dir: Path | None = None,
    code_state: Callable[[], str] = clean_head,
) -> int:
    """`specwalk stage-a platforms`: writes platforms.json only once every check has passed."""
    manifests_dir = paths.MANIFESTS_DIR if manifests_dir is None else manifests_dir
    with attempt(manifests_dir / "attempts.jsonl", clock, Command.STAGE_A_PLATFORMS):
        specwalk_commit = code_state()
        corpus_sha = check_corpus_commit(gh)
        platforms = platform_list(_read(gh, PLATFORM_DIR, dict))
        options = form_options(_read(gh, FORM, str))
        overrides, override_sha256 = _overrides(manifests_dir / OVERRIDE_FILE)
        aliases = alias_table(options, platforms, overrides)
        manifest = shared_fields(clock, gh, specwalk_commit, corpus_sha) | {
            "form": FORM,
            "form_field": FORM_FIELD,
            "platforms": platforms,
            "aliases": aliases,
            "override_file": OVERRIDE_FILE if override_sha256 else None,
            "override_sha256": override_sha256,  # the freeze gate never reads it (ADR 0024)
        }
        write_atomic(
            manifests_dir / "platforms.json",
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        )
    return 0


def read_aliases(data: bytes) -> dict[str, str | None]:
    """The alias table from the bytes of platforms.json; every other shape aborts."""
    unusable = Aborted(Reason.PLATFORM_TABLE_INVALID)
    doc = None
    try:
        doc = json.loads(data, object_pairs_hook=_no_repeats)
    except (ValueError, RecursionError):  # raised below, outside the handler (ADR 0057)
        pass
    if not (isinstance(doc, dict) and doc.get("corpus_sha") == PINNED_SHA):
        raise unusable
    modules, aliases = doc.get("platforms"), doc.get("aliases")
    if not (isinstance(modules, list) and all(isinstance(m, str) for m in modules)):
        raise unusable
    if not (isinstance(aliases, dict) and aliases):
        raise unusable
    for key, target in aliases.items():
        # An empty key would give a blank field a platform.
        if not (key and key == normalise(key)):
            raise unusable
        if target is not None and not (
            isinstance(target, str) and target in modules and target not in HELPER_MODULES
        ):
            raise unusable
    return aliases
