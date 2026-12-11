"""The collection gate: a phase starts only once its setup outputs are frozen (ADR-0021, ADR-0024).

A setup output is frozen when the newest protocol-timestamp comment on issue #1 lists its
current SHA-256. The caller fetches the comments; this module makes no external call.
"""

import hashlib
import json
import re
from enum import StrEnum
from pathlib import Path
from typing import Any

from specwalk import paths
from specwalk.attempts import Aborted, Reason, Refused
from specwalk.github import is_legacy_id
from specwalk.protocol_timestamps import Timestamp, counted_timestamps


class Phase(StrEnum):
    METADATA = "metadata"  # development metadata collection (phase 1, #12)
    RESERVE = "reserve"  # the P1a reserve step (#104): it can't need its own output
    # any text fetch: development phase 2 (#13), the persona pool; needs the reserve manifest too
    TEXT = "text"
    # duplicate tuning (#120): the draw needs the frozen text manifest and the embedding record;
    # `pair-label` (not `label`, which §12 case labelling will want) needs the frozen draw manifest
    TUNING = "tuning"
    PAIR_LABEL = "pair-label"


# `attempts.jsonl` and `stage-a.md` are never required.
_REQUIRED = {
    Phase.METADATA: ("identities.json",),
    Phase.RESERVE: ("identities.json", "bots.json"),
    Phase.TEXT: (
        "identities.json",
        "bots.json",
        "platforms.json",
        "embedding.json",
        "reserve-development.json",
    ),
    Phase.TUNING: (
        "identities.json",
        "embedding.json",
        "reserve-development.json",
        "text-development.json",
    ),
    Phase.PAIR_LABEL: ("identities.json", "tuning-draw-development.json"),
}
_OVERRIDE_NAME = re.compile(r"[a-z0-9][a-z0-9._-]*\.json")


def _override_name(platforms: bytes) -> str | None:
    """The `override_file` that platforms.json names: a bare file name in manifests/, or None.

    Any other shape is an error, so the name is safe to open and print (ADR-0024).
    """
    value = json.loads(platforms)
    if not isinstance(value, dict) or "override_file" not in value:
        raise ValueError("platforms.json has no override_file key")
    name = value["override_file"]
    if name is None:
        return None
    if not (isinstance(name, str) and _OVERRIDE_NAME.fullmatch(name)):
        raise ValueError("platforms.json names an unsafe override file")
    if any(name in required for required in _REQUIRED.values()):  # also stops self-naming
        raise ValueError("platforms.json names a required file as its override")
    return name


def require_frozen(
    phase: Phase, comments: list[dict[str, Any]], manifests_dir: Path | None = None
) -> tuple[dict[str, dict[str, dict[str, str]]], dict[str, bytes]]:
    """Refuses with `setup_not_frozen`, printing each file that isn't frozen. Otherwise returns,
    per required file, the ID and creation time of its admitting comment (the newest counted
    comment) and its attesting comment (the earliest listing that path and hash), and the exact
    bytes it hashed: callers read those, never the file again (ADR 0030, ADR 0031).
    """
    manifests_dir = paths.MANIFESTS_DIR if manifests_dir is None else manifests_dir
    counted = counted_timestamps(comments)
    newest = counted[-1].hashes if counted else {}
    digests: dict[str, str] = {}
    verified: dict[str, bytes] = {}
    unfrozen: list[str] = []
    names = list(_REQUIRED[phase])
    for name in names:  # grows by the override file that platforms.json names
        path = manifests_dir / name
        if not path.is_file():
            unfrozen.append(name)
            continue
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if newest.get(f"manifests/{name}") != digest:
            unfrozen.append(name)
            continue
        digests[name] = digest
        verified[name] = data
        if name == "platforms.json":  # only the frozen version names the override
            override = _override_name(data)
            if override is not None:
                names.append(override)
    for name in unfrozen:
        print(f"setup output not frozen: manifests/{name}")
    if unfrozen:
        raise Refused(Reason.SETUP_NOT_FROZEN)
    record = {}
    for name, digest in digests.items():
        # The newest comment lists this hash, so an earliest one always exists.
        first = next(t for t in counted if t.hashes.get(f"manifests/{name}") == digest)
        record[name] = {"admitting": _cited(counted[-1]), "attesting": _cited(first)}
    return record, verified


def _cited(timestamp: Timestamp) -> dict[str, str]:
    # Next-format IDs carry their type prefix; only a decodable legacy ID is refused as one,
    # anything else is malformed (ADR 0015, ADR 0032).
    if not (timestamp.comment_id.startswith("IC_") and len(timestamp.comment_id) > 3):
        if is_legacy_id(timestamp.comment_id):
            raise Refused(Reason.LEGACY_NODE_ID)
        raise Aborted(Reason.TIMESTAMPS_INCOMPLETE)
    return {"comment_id": timestamp.comment_id, "created_at": timestamp.created_at}
