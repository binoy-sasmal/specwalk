"""Platform list and alias table (pre-registration section 6, ADR 0025). Synthetic labels only."""

import hashlib
import json

import pytest
from test_stage_a import GOOD_HISTORY, HEAD, SHARED, clean, clock, entries

from specwalk import cli, paths, platforms
from specwalk.attempts import Aborted, Reason, Refused
from specwalk.corpus import PINNED_SHA
from specwalk.frozen_setup import _override_name
from specwalk.github import FakeGitHub
from specwalk.platforms import (
    alias_table,
    form_options,
    normalise,
    platform_for,
    platform_list,
    read_aliases,
    setup_platforms,
)

# A synthetic alias table: keys are normalised option labels.
ALIASES = {
    "hubhost.com": "hubhost",
    "hubhost enterprise server": "hubhost",
    "labhost (.com or self-hosted)": "labhost",
    "none of these (say which)": None,
}


@pytest.mark.parametrize(
    ("value", "platform"),
    [
        ("HubHost.com", "hubhost"),  # hosted
        ("HubHost Enterprise Server", "hubhost"),  # self-hosted, same platform
        ("LabHost (.com or self-hosted)", "labhost"),
        ("  hubhost.COM \n", "hubhost"),  # case and surrounding whitespace
        ("HubHost \t Enterprise\nServer", "hubhost"),  # inner whitespace runs
        ("None of these (say which)", None),  # an option mapped to platform-unknown
        ("HubHostEnterprise Server", None),  # whitespace collapses, never vanishes
        ("Something else", None),  # not an option: platform-unknown
        ("", None),
    ],
)
def test_platform_for_is_case_and_whitespace_insensitive(value, platform):
    assert platform_for(value, ALIASES) == platform


def test_normalise_collapses_whitespace_and_case():
    assert normalise("  LabHost \t(.com  or\nSelf-Hosted) ") == "labhost (.com or self-hosted)"


def test_platform_list_is_the_lowercased_subfolders_only():
    entries = {  # a synthetic directory listing, as read_at_pinned returns it
        "api.ts": "blob",
        "HubHost": "tree",
        "labhost": "tree",
        "bucket-server": "tree",
        "index.ts": "blob",
        "utils": "tree",  # literal reading: every subfolder counts (ADR 0025)
    }

    assert platform_list(entries) == ["bucket-server", "hubhost", "labhost", "utils"]


def form(platform_item: str) -> str:
    """A synthetic Request Help form with the platform item between two others."""
    return f"""body:
  - type: dropdown
    id: how-are-you-running
    attributes:
      label: How?
      options:
        - 'Hosted app'
        - 'Self-hosted'
{platform_item}
  - type: input
    id: self-hosted-version
    attributes:
      label: Which version?
"""


def dropdown(*options: str, kind: str = "dropdown", field: str = "self-hosted-platform") -> str:
    lines = "".join(f"\n        - {option}" for option in options)
    return f"""  - type: {kind}
    id: {field}
    attributes:
      label: Which platform?
      options:{lines}"""


GOOD_FORM = form(
    dropdown("'HubHost.com'", "'HubHost Enterprise Server'", "'None of these (say which)'")
)


def test_form_options_reads_the_platform_dropdown():
    assert form_options(GOOD_FORM) == [
        "HubHost.com",
        "HubHost Enterprise Server",
        "None of these (say which)",
    ]


@pytest.mark.parametrize(
    "text",
    [
        form(dropdown("'HubHost.com'", field="platform")),  # no item with the field id
        form(dropdown("'A'") + "\n" + dropdown("'B'")),  # the field id twice
        form(dropdown("'HubHost.com'", kind="input")),  # not a dropdown
        form(dropdown("'HubHost.com'", "yes")),  # YAML 1.1 reads it as a boolean
        form(dropdown("'HubHost.com'", "''")),  # an empty option
        form(dropdown("'HubHost.com'", "' hubhost.COM'")),  # two options, one alias key
        form(dropdown()),  # no options
        "body: [unclosed",  # not YAML
        "title: no body",
    ],
    ids=[
        "field-missing",
        "field-twice",
        "not-dropdown",
        "boolean-option",
        "empty-option",
        "same-key",
        "no-options",
        "not-yaml",
        "no-body",
    ],
)
def test_form_options_refuses_a_form_it_cannot_read_exactly(text):
    with pytest.raises(Refused) as info:
        form_options(text)

    assert info.value.reason == Reason.PLATFORM_FORM_UNPARSEABLE


PLATFORMS = ["bucket", "bucket-server", "gerrit", "hubhost", "labhost", "utils"]


def test_alias_table_maps_each_option_naming_exactly_one_module():
    options = [
        "HubHost.com",
        "HubHost Enterprise Server",
        "LabHost (.com or self-hosted)",
        "Gerrit",
        "Bucket Server",  # matches bucket and bucket-server, so only an override maps it
    ]
    overrides = {"Bucket Server": "bucket-server"}

    assert alias_table(options, PLATFORMS, overrides) == {
        "hubhost.com": "hubhost",
        "hubhost enterprise server": "hubhost",
        "labhost (.com or self-hosted)": "labhost",
        "gerrit": "gerrit",
        "bucket server": "bucket-server",
    }


def test_alias_table_stops_naming_every_option_without_a_mapping(capsys):
    options = [
        "HubHost.com",
        "Bucket Server",
        "HubHosting",
        "None of these (say which)",
        "Two\nlines\x1b[2J",
    ]

    with pytest.raises(Refused) as info:
        alias_table(options, PLATFORMS, {})

    assert info.value.reason == Reason.PLATFORM_UNMAPPED
    assert capsys.readouterr().out.splitlines() == [  # quoted: one escaped line per option
        "unmapped platform option: 'Bucket Server'",  # two modules match
        "unmapped platform option: 'HubHosting'",  # a module name must be whole words
        "unmapped platform option: 'None of these (say which)'",  # no module matches
        "unmapped platform option: 'Two\\nlines\\x1b[2J'",  # no raw newline or escape code
    ]


def test_an_override_fills_a_gap_including_with_platform_unknown():
    options = ["HubHost.com", "Bucket Server", "None of these (say which)"]
    overrides = {"bucket  SERVER": "bucket-server", "None of these (say which)": None}

    assert alias_table(options, PLATFORMS, overrides) == {
        "hubhost.com": "hubhost",
        "bucket server": "bucket-server",
        "none of these (say which)": None,
    }


@pytest.mark.parametrize(
    "overrides",
    [
        {"Other": None, "HubHost.com": "labhost"},  # an option that already has a mapping
        {"Other": None, "Not an option": None},  # stale or misspelled key
        {"Other": "nowhere"},  # not a listed module
        {"Other": 3},  # neither a module name nor null
        {"Other": None, "OTHER": None},  # two keys, one option
    ],
    ids=["derived-option", "unknown-key", "unknown-module", "not-a-name", "same-key-twice"],
)
def test_alias_table_refuses_an_override_that_does_more_than_fill_a_gap(overrides):
    with pytest.raises(Refused) as info:
        alias_table(["HubHost.com", "Other"], PLATFORMS, overrides)

    assert info.value.reason == Reason.PLATFORM_OVERRIDE_INVALID


LISTING = {"api.ts": "blob", "HubHost": "tree", "labhost": "tree", "utils": "tree"}
FORM_PATH = ".github/DISCUSSION_TEMPLATE/request-help.yml"


def platforms_fake(form_text: str = GOOD_FORM) -> FakeGitHub:
    """Serves the corpus check, the module listing and the form at the pinned commit."""
    objects = {
        f"{PINNED_SHA}:lib/modules/platform": {
            "__typename": "Tree",
            "entries": [{"name": n, "type": t} for n, t in LISTING.items()],
        },
        f"{PINNED_SHA}:{FORM_PATH}": {
            "__typename": "Blob",
            "text": form_text,
            "isTruncated": False,
        },
    }
    nodes = [
        {
            "oid": sha,
            "committedDate": date,
            "parents": {"totalCount": len(parents), "nodes": [{"oid": p} for p in parents]},
        }
        for sha, (date, parents) in GOOD_HISTORY.items()
    ]

    def respond(request):
        if "defaultBranchRef" in request.target:
            return {"data": {"repository": {"defaultBranchRef": {"target": {"oid": HEAD}}}}}
        if "history(" in request.target:
            page = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}
            return {"data": {"repository": {"object": {"history": page}}}}
        if "expression" in request.target:
            return {"data": {"repository": {"object": objects[request.variables["expression"]]}}}
        raise AssertionError("unexpected query")

    return FakeGitHub(respond, version="2.99.0")


def run(gh, manifests):
    return setup_platforms(gh, clock, manifests, code_state=clean)


OVERRIDE = b'{\n  "None of these (say which)": null\n}\n'


def test_setup_records_the_platform_list_alias_table_and_override_file(tmp_path):
    (tmp_path / "platform-overrides.json").write_bytes(OVERRIDE)

    assert run(platforms_fake(), tmp_path) == 0

    manifest = json.loads((tmp_path / "platforms.json").read_text(encoding="utf-8"))
    assert manifest == SHARED | {
        "form": FORM_PATH,
        "form_field": "self-hosted-platform",
        "platforms": ["hubhost", "labhost", "utils"],
        "aliases": {
            "hubhost.com": "hubhost",
            "hubhost enterprise server": "hubhost",
            "none of these (say which)": None,
        },
        "override_file": "platform-overrides.json",
        "override_sha256": hashlib.sha256(OVERRIDE).hexdigest(),
    }
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "attempts.jsonl",
        "platform-overrides.json",
        "platforms.json",
    ]
    assert entries(tmp_path)[-1]["outcome"] == "completed"


def test_setup_records_no_override_file_when_none_exists(tmp_path):
    form_text = form(dropdown("'HubHost.com'", "'LabHost (.com or self-hosted)'"))

    assert run(platforms_fake(form_text), tmp_path) == 0

    manifest = json.loads((tmp_path / "platforms.json").read_text(encoding="utf-8"))
    assert (manifest["override_file"], manifest["override_sha256"]) == (None, None)
    assert manifest["aliases"] == {
        "hubhost.com": "hubhost",
        "labhost (.com or self-hosted)": "labhost",
    }


@pytest.mark.parametrize(
    ("override", "code"),
    [
        (None, "platform_unmapped"),  # "None of these (say which)" has no mapping
        (b"{not json", "platform_override_invalid"),
        (b'["None of these (say which)"]', "platform_override_invalid"),
        (  # json.loads alone would keep the last value
            b'{"None of these (say which)": null, "None of these (say which)": "hubhost"}',
            "platform_override_invalid",
        ),
    ],
    ids=["unmapped", "not-json", "not-an-object", "repeated-key"],
)
def test_setup_stops_with_nothing_written(tmp_path, override, code):
    if override is not None:
        (tmp_path / "platform-overrides.json").write_bytes(override)

    with pytest.raises(Refused):
        run(platforms_fake(), tmp_path)

    assert "platforms.json" not in [p.name for p in tmp_path.iterdir()]
    assert (entries(tmp_path)[-1]["outcome"], entries(tmp_path)[-1]["reason"]) == ("refused", code)


def test_setup_aborts_when_the_override_path_is_not_a_file(tmp_path):
    (tmp_path / "platform-overrides.json").mkdir()

    with pytest.raises(OSError):
        run(platforms_fake(), tmp_path)

    assert "platforms.json" not in [p.name for p in tmp_path.iterdir()]
    assert entries(tmp_path)[-1]["outcome"] == "aborted"


@pytest.mark.parametrize("with_override", [True, False])
def test_the_freeze_gate_reads_the_override_file_setup_records(tmp_path, with_override):
    """The ADR 0024 contract with #37: the gate reads `override_file` from these bytes."""
    if with_override:
        (tmp_path / "platform-overrides.json").write_bytes(OVERRIDE)
    form_text = GOOD_FORM if with_override else form(dropdown("'HubHost.com'"))

    assert run(platforms_fake(form_text), tmp_path) == 0

    expected = "platform-overrides.json" if with_override else None
    assert _override_name((tmp_path / "platforms.json").read_bytes()) == expected


def test_cli_runs_the_platforms_command_and_reports_a_refusal_by_its_code(monkeypatch, capsys):
    called = []

    def refuse(gh):
        called.append("platforms")
        raise Refused(Reason.PLATFORM_UNMAPPED)

    monkeypatch.setattr(cli, "GhTransport", lambda **options: None)
    monkeypatch.setattr(cli, "setup", lambda gh: called.append("setup"))
    monkeypatch.setattr(cli, "setup_platforms", refuse)

    assert cli.main(["stage-a", "platforms"]) == 1
    assert called == ["platforms"]
    assert capsys.readouterr().err.strip() == "refused: platform_unmapped"


# Helper-only modules (utils) are listed but never a mapping target (ADR 0025, ADR 0039).
def test_an_override_to_a_helper_only_module_is_refused():
    with pytest.raises(Refused) as info:
        alias_table(["Other"], PLATFORMS, {"Other": "utils"})
    assert info.value.reason == Reason.PLATFORM_OVERRIDE_INVALID


def test_an_option_naming_only_a_helper_module_is_not_derived_to_it(capsys):
    with pytest.raises(Refused) as info:
        alias_table(["Utils Host"], PLATFORMS, {})
    assert info.value.reason == Reason.PLATFORM_UNMAPPED
    assert capsys.readouterr().out == "unmapped platform option: 'Utils Host'\n"


def test_an_option_naming_only_a_helper_module_can_be_set_to_platform_unknown():
    assert alias_table(["Utils Host"], PLATFORMS, {"Utils Host": None}) == {"utils host": None}


def test_an_override_to_a_real_module_still_passes():  # control
    assert alias_table(["Other"], PLATFORMS, {"Other": "hubhost"}) == {"other": "hubhost"}


def test_an_option_naming_a_platform_and_a_helper_stays_ambiguous(capsys):
    with pytest.raises(Refused) as caught:
        alias_table(["HubHost Utils"], PLATFORMS, {})
    assert caught.value.reason is Reason.PLATFORM_UNMAPPED
    assert capsys.readouterr().out == "unmapped platform option: 'HubHost Utils'\n"
    overridden = alias_table(["HubHost Utils"], PLATFORMS, {"HubHost Utils": "hubhost"})
    assert overridden == {"hubhost utils": "hubhost"}


def test_the_helper_only_modules_are_utils():
    assert platforms.HELPER_MODULES == frozenset({"utils"})


def alias_document(**changes) -> dict:
    return {
        "corpus_sha": PINNED_SHA,
        "platforms": ["hubhost", "utils"],
        "aliases": {"hubhost.com": "hubhost", "none of these": None},
    } | changes


def test_read_aliases_accepts_the_committed_platform_manifest():
    # the repository file: the suite redirects MANIFESTS_DIR
    data = (paths.REPO_ROOT / "manifests" / "platforms.json").read_bytes()

    assert read_aliases(data) == json.loads(data)["aliases"]


def test_read_aliases_accepts_a_synthetic_table():
    assert read_aliases(json.dumps(alias_document()).encode()) == alias_document()["aliases"]


def _without(key: str) -> bytes:
    return json.dumps({k: v for k, v in alias_document().items() if k != key}).encode()


# A valid table with one alias planted twice: only the repeat can abort it.
REPEATED_ALIAS = (
    json.dumps(alias_document())
    .replace('"aliases": {', '"aliases": {"hubhost.com": null, ')
    .encode()
)


def test_the_planted_alias_is_only_a_repeat():
    assert REPEATED_ALIAS.count(b'"hubhost.com"') == 2
    assert json.loads(REPEATED_ALIAS) == alias_document()


@pytest.mark.parametrize(
    "data",
    [
        b"{",
        REPEATED_ALIAS,
        b"[" * 100_000,
        b"[]",
        _without("corpus_sha"),
        _without("platforms"),
        _without("aliases"),
        *(
            json.dumps(alias_document(**changes)).encode()
            for changes in [
                {"corpus_sha": "0" * 40},
                {"platforms": "hubhost"},
                {"platforms": ["hubhost", 1]},
                {"aliases": [["hubhost.com", "hubhost"]]},
                {"aliases": {}},
                {"aliases": {"HubHost.com": "hubhost"}},  # not an alias key
                {"aliases": {"": "hubhost"}},  # a blank field would resolve
                {"aliases": {"hubhost.com": "labhost"}},  # unlisted
                {"aliases": {"hubhost.com": "utils"}},  # a helper module
                {"aliases": {"hubhost.com": 1}},
                {"aliases": {"hubhost.com": ["hubhost"]}},
            ]
        ),
    ],
    ids=[
        "not-json",
        "duplicate-key",
        "too-deep",
        "not-an-object",
        "no-corpus-sha",
        "no-platforms",
        "no-aliases",
        "other-corpus",
        "platforms-not-a-list",
        "platform-not-text",
        "aliases-not-an-object",
        "no-entries",
        "key-not-normalised",
        "empty-key",
        "unlisted-target",
        "helper-target",
        "number-target",
        "list-target",
    ],
)
def test_read_aliases_aborts_on_a_table_it_cannot_use(data):
    with pytest.raises(Aborted) as info:
        read_aliases(data)

    assert info.value.reason == Reason.PLATFORM_TABLE_INVALID
    assert info.value.__context__ is None
