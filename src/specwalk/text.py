"""Collector phase 2: discussion text for the development window (ADR 0045, #13 and #14).

Phase 2 binds to phase 1's raw metadata, applies the section 5 eligibility and the time rule,
checks the P1a reserve against the frozen reserve manifest before any text is requested, then
fetches each kept node by ID through one sanctioned reader. Text goes only to gitignored raw files,
reserved and pool text to separate ones; the committed manifest holds counts, hashes and
identifiers. Nothing read here is printed.

`collect_reserve` (#104, ADR 0047) fixes the reserve from phase 1's metadata alone, before any text
exists, and writes `manifests/reserve-development.json`: counts and list hashes, never IDs.
"""

import contextlib
import hashlib
import json
import re
from collections.abc import Callable
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, NamedTuple

from specwalk import paths, reserve
from specwalk.attempts import (
    Aborted,
    Command,
    Detail,
    Reason,
    attempt,
    require_counts,
)
from specwalk.clock import Clock, iso_z, utc_now
from specwalk.collect import (
    PHASE_MANIFEST,
    WINDOW,
    _comment,
    _discussion,
    _dump,
    _moment,
    _pinned,
    _pinned_identities,
    _reply,
    _utc,
    _write_json,
    bot_list,
)
from specwalk.corpus import PINNED_SHA
from specwalk.eligibility import (
    Exclusion,
    check_answer_tree,
    exclusion,
    passes_time_rule,
    roster_ids,
    text_plan,
)
from specwalk.frozen_setup import _REQUIRED, Phase, _override_name, require_frozen
from specwalk.github import GitHub, TransportError, _unique_pairs
from specwalk.listing import same_instant
from specwalk.manifests import shared_fields
from specwalk.protocol_timestamps import fetch_comments
from specwalk.windows import WINDOWS, Span, contains
from specwalk.worktree import clean_head

# One node by ID, scalar fields only: no connection and no nested node, so a node's text can't
# bring another's. `body`, not `bodyText`: code blocks are kept (pre-registration section 7.4).
# Only `_read_text` sends it (ADR 0045).
_TEXT_QUERY = """
query($id: ID!) {
  node(id: $id) {
    ... on Discussion { id createdAt lastEditedAt title body }
    ... on DiscussionComment { id createdAt lastEditedAt isAnswer body }
  }
}
"""

_KEYS = {
    "question": frozenset({"id", "createdAt", "lastEditedAt", "title", "body"}),
    "answer": frozenset({"id", "createdAt", "lastEditedAt", "isAnswer", "body"}),
    "reply": frozenset({"id", "createdAt", "lastEditedAt", "isAnswer", "body"}),
}
_ATTEMPT = re.compile(r"[0-9a-f]{32}")
_COUNT_KEYS = ("discussions", "eligible", "texts", "reserved", "replies_dropped")


class Read(Enum):
    """What `_read_text` returns instead of text."""

    DELETED = "deleted"  # NOT_FOUND since phase 1
    CHANGED = "changed"  # edited at or after the end since phase 1
    ANSWER_CHANGED = "answer_changed"  # the answer is no longer chosen, or a reply now is


def _invalid() -> Aborted:
    return Aborted(Reason.TEXT_NODE_INVALID)


def _same_edit(a: object, b: object) -> bool:
    return (a is None and b is None) or same_instant(a, b)


def _read_text(gh: GitHub, meta: dict, end: datetime, role: str) -> dict | Read:
    """The text of one node, or why it can't be used. The only function that sends the text query.

    Aborts before sending for a node that fails the time rule against phase 1's metadata. `role`
    is question, answer or reply. The reserve gate is not here: `collect_text` requires the frozen
    reserve manifest and `select_and_fetch` checks membership before the first call (ADR 0047).
    """
    if not passes_time_rule(meta, end):
        raise Aborted(Reason.TEXT_OUTSIDE_TIME_RULE)
    try:
        response = gh.graphql(_TEXT_QUERY, {"id": meta["id"]}, single_attempt=True)
    except TransportError as error:
        # Exactly NOT_FOUND, categorised so, beside a null node: a mixed set, another category or
        # a node that came back is another failure.
        errors = error.graphql_errors
        if errors == ("NOT_FOUND",) and error.category == "not_found" and error.null_node:
            return Read.DELETED
        raise
    data = response.get("data") if isinstance(response, dict) else None
    node = data.get("node") if isinstance(data, dict) else None
    if not isinstance(node, dict) or set(node) != _KEYS[role] or node["id"] != meta["id"]:
        raise _invalid()
    edited = node["lastEditedAt"]
    if not (
        _utc(node["createdAt"])
        and same_instant(node["createdAt"], meta["createdAt"])
        and (edited is None or _utc(edited))
        and (role != "question" or all(isinstance(node[k], str) for k in ("title", "body")))
        and (
            role == "question" or (type(node["isAnswer"]) is bool and isinstance(node["body"], str))
        )
    ):
        raise _invalid()
    if not _same_edit(edited, meta["lastEditedAt"]):
        if edited is None:  # an edit can't be undone
            raise _invalid()
        moment = _moment(edited)
        assert moment is not None  # _utc passed
        if moment < end:  # changed since phase 1, yet before the end: not what the metadata saw
            raise _invalid()
        return Read.CHANGED
    if (role == "answer" and not node["isAnswer"]) or (role == "reply" and node["isAnswer"]):
        return Read.ANSWER_CHANGED
    return {k: v for k, v in node.items() if k != "isAnswer"}


_OUTCOME = {
    Read.DELETED: Exclusion.DELETED_SINCE_METADATA,
    Read.CHANGED: Exclusion.QUESTION_OR_ANSWER_AFTER_END,
    Read.ANSWER_CHANGED: Exclusion.ANSWER_CHANGED_SINCE_METADATA,
}


def _fetch_case(gh: GitHub, plan, end: datetime) -> tuple[Exclusion | None, dict, int]:
    """(why the case ends, its texts, replies dropped): question, answer, then replies, and no
    request once the case is excluded."""
    question = _read_text(gh, plan.question, end, "question")
    if isinstance(question, Read):
        return _OUTCOME[question], {}, 0
    answer = _read_text(gh, plan.answer, end, "answer")
    if isinstance(answer, Read):
        return _OUTCOME[answer], {}, 0
    replies, dropped = [], plan.dropped
    for node, parent in plan.replies:
        got = _read_text(gh, node, end, "reply")
        if got in (Read.CHANGED, Read.DELETED):  # a late edit or a deletion drops only this reply
            dropped += 1
        elif isinstance(got, Read):
            return _OUTCOME[got], {}, 0
        else:
            replies.append(got | {"parent_id": parent})
    return None, {"question": question, "answer": answer, "replies": replies}, dropped


def _exclude(counts: dict[str, int], why: Exclusion) -> None:
    counts[why] += 1


def _screen(
    discussions: list[dict],
    end: datetime,
    roster: frozenset[int],
    bots: frozenset[int],
    counts: dict[str, int],
) -> list[tuple[dict, object]]:
    """Eligibility from metadata alone: the kept (discussion, plan) pairs. Zeroes the exclusion
    counts, sets `discussions` and counts each exclusion. Phase 2 and the reserve step share it."""
    counts.update(dict.fromkeys((e.value for e in Exclusion), 0))
    counts["discussions"] = len(discussions)
    kept = []
    for discussion in discussions:
        check_answer_tree(discussion)
        why = exclusion(discussion, end, roster, bots)
        if why is None:
            kept.append((discussion, text_plan(discussion, end)))
        else:
            _exclude(counts, why)
    return kept


def _reserve_record(seed: str, discussions: int, ids: list[str]) -> tuple[dict, set[str]]:
    """The reserve manifest's counts and list hashes for the metadata-eligible `ids`, and the
    reserved set. Asks `reserve.is_reserved` once per ID."""
    reserved = {i for i in ids if reserve.is_reserved(seed, i)}
    other = [i for i in ids if i not in reserved]
    record = {
        "counts": {
            "discussions": discussions,
            "metadata_eligible": len(ids),
            "reserved": len(reserved),
            "not_reserved": len(other),
        },
        "ids_sha256": {
            "reserved": reserve.list_sha256(sorted(reserved)),
            "not_reserved": reserve.list_sha256(other),
        },
    }
    return record, reserved


def select_and_fetch(
    gh: GitHub,
    discussions: list[dict],
    span: Span,
    roster: frozenset[int],
    bots: frozenset[int],
    frozen_reserve: dict | None,
    counts: dict[str, int],
) -> tuple[list[dict], list[dict]]:
    """The window-parameterised core: eligibility, the reserve, then the text of each eligible
    case. Returns (pool cases, reserved cases), each sorted by ID, and fills `counts` in place so
    an abort records how far it got. `frozen_reserve` holds the manifest's `seed`, `counts` and
    `ids_sha256`; None means no reserve (the pre-window pool, O11). The core has no window guard
    of its own: for the development window only `collect_text` passes the verified manifest."""
    end = span[1]
    counts.update(dict.fromkeys(_COUNT_KEYS, 0))
    kept = _screen(discussions, end, roster, bots, counts)
    # Membership is fixed from the IDs alone, before the first text request, and must be the
    # frozen manifest's.
    reserved_ids: set[str] = set()
    if frozen_reserve is not None:
        record, reserved_ids = _reserve_record(
            frozen_reserve["seed"], len(discussions), [d["id"] for d, _ in kept]
        )
        unbound = Reason.RESERVE_UNBOUND
        if record["counts"] != frozen_reserve["counts"]:
            raise Aborted(unbound, Detail.RESERVE_COUNTS_DIFFER)
        if record["ids_sha256"] != frozen_reserve["ids_sha256"]:
            raise Aborted(unbound, Detail.RESERVE_IDS_DIFFER)
    pool, reserved = [], []
    for discussion, plan in kept:
        why, texts, dropped = _fetch_case(gh, plan, end)
        if why is not None:
            _exclude(counts, why)  # texts already received for the case are dropped
            continue
        record = {"id": discussion["id"]} | texts
        counts["eligible"] += 1
        counts["texts"] += 2 + len(texts["replies"])
        counts["replies_dropped"] += dropped
        if discussion["id"] in reserved_ids:
            counts["reserved"] += 1
            reserved.append(record)
        else:
            pool.append(record)
    cases = pool + reserved
    if (
        counts["discussions"] != counts["eligible"] + sum(counts[e.value] for e in Exclusion)
        or counts["eligible"] != len(cases)
        or counts["reserved"] != len(reserved)
        or counts["texts"]
        != sum(2 + len(c["replies"]) for c in cases)  # both from `texts`: a guard
    ):
        raise Aborted(Reason.COLLECTION_COUNT_MISMATCH)
    return sorted(pool, key=lambda c: c["id"]), sorted(reserved, key=lambda c: c["id"])


def _bots(raw: bytes) -> tuple[list[dict], str, str]:
    """(bots, phase 1's attempt, its extraction time) from the gate-verified bots.json."""
    doc: Any = None
    with contextlib.suppress(ValueError, RecursionError):  # raised below, outside it (ADR 0057)
        doc = json.loads(raw, object_pairs_hook=_unique_pairs)
    bots = doc.get("bots") if isinstance(doc, dict) else None
    additions = doc.get("user_additions") if isinstance(doc, dict) else None
    if not (
        isinstance(bots, list)
        and all(
            isinstance(b, dict)
            and set(b) == {"login", "database_id"}
            and isinstance(b["login"], str)
            and type(b["database_id"]) is int
            for b in bots
        )
        and isinstance(additions, dict)
        and isinstance(additions.get("accounts"), list)
        and _moment(doc.get("extracted_at")) is not None
    ):
        raise Aborted(Reason.BOTS_INVALID, Detail.BOTS_MALFORMED)
    # shortcut: no format is defined for user-added automation accounts; any entry aborts
    if additions["accounts"]:
        raise Aborted(Reason.BOTS_INVALID, Detail.USER_ADDITIONS_NOT_EMPTY)
    attempt_id = doc.get("attempt")
    if not (isinstance(attempt_id, str) and _ATTEMPT.fullmatch(attempt_id)):
        raise Aborted(Reason.BOTS_INVALID, Detail.ATTEMPT_MALFORMED)
    if doc.get("corpus_sha") != PINNED_SHA:
        raise Aborted(Reason.BOTS_INVALID, Detail.CORPUS_MISMATCH)
    return bots, attempt_id, doc["extracted_at"]


def _listed_by_phase_1(manifests_dir: Path, attempt_id: str) -> int:
    """`counts.listed` from the committed phase 1 manifest, which must name this attempt and its
    raw file. A consistency check, not an attestation: the file isn't gate-verified."""
    differs = Aborted(Reason.METADATA_RAW_UNBOUND, Detail.PHASE1_MANIFEST_DIFFERS)
    doc = None
    with contextlib.suppress(OSError, ValueError, RecursionError):  # raised below (ADR 0057)
        doc = json.loads(
            (manifests_dir / PHASE_MANIFEST).read_bytes(), object_pairs_hook=_unique_pairs
        )
    if not isinstance(doc, dict) or (doc.get("attempt"), doc.get("raw_file")) != (
        attempt_id,
        f"{WINDOW}-{attempt_id}.json",
    ):
        raise differs
    counts = doc.get("counts")
    listed = counts.get("listed") if isinstance(counts, dict) else None
    if type(listed) is not int:
        raise differs
    return listed


def _rebuilt(record: object) -> dict:
    """A raw metadata record, rebuilt through phase 1's own projection."""
    rebuilt = None
    with contextlib.suppress(KeyError, TypeError, AttributeError):  # raised below (ADR 0057)
        comments = [
            _comment(c) | {"replies": [_reply(r) for r in c["replies"]]}
            for c in record["comments"]  # type: ignore[index]
        ]
        rebuilt = _discussion(record) | {"comments": comments}  # type: ignore[arg-type]
    if rebuilt is None:
        raise Aborted(Reason.METADATA_NODE_INVALID)
    return rebuilt


def _raw_metadata(
    raw: bytes, span: Span, category_id: str, listed: int, bots: list[dict]
) -> list[dict]:
    """Phase 1's raw records: each rebuilt and in the window, bound to the manifests."""
    records = None
    with contextlib.suppress(ValueError, RecursionError):  # raised below, outside it (ADR 0057)
        records = json.loads(raw, object_pairs_hook=_unique_pairs)
    if not isinstance(records, list):
        raise Aborted(Reason.METADATA_NODE_INVALID)
    for record in records:
        if _rebuilt(record) != record:
            raise Aborted(Reason.METADATA_NODE_INVALID)
        created = _moment(record["createdAt"])
        if created is None or not contains(span, created):
            raise Aborted(Reason.METADATA_OUT_OF_WINDOW)
    unbound = Reason.METADATA_RAW_UNBOUND
    if len(records) != listed:
        raise Aborted(unbound, Detail.RAW_COUNT_DIFFERS)
    if any(r["category"]["id"] != category_id for r in records):
        raise Aborted(unbound, Detail.RAW_CATEGORY_DIFFERS)
    if len({r["id"] for r in records}) != len(records):
        raise Aborted(unbound, Detail.RAW_DUPLICATE_ID)
    if bot_list(records) != bots:
        raise Aborted(unbound, Detail.RAW_BOTS_DIFFER)
    return records


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _completion_line(counts: dict[str, int]) -> str:
    """Counts only, each noun singular for 1 (ADR 0039)."""

    def n(count: int, noun: str, plural: str | None = None) -> str:
        return f"{count} {noun if count == 1 else plural or noun + 's'}"

    return (
        f"phase 2 complete: {n(counts['discussions'], 'discussion')}, "
        f"{counts['eligible']} eligible ({counts['reserved']} reserved), "
        f"{n(counts['texts'], 'text')}, {n(counts['replies_dropped'], 'reply', 'replies')} dropped"
    )


class _Phase1(NamedTuple):
    gate: dict
    verified: dict[str, bytes]
    identities: dict
    roster: frozenset[int]
    bots: list[dict]
    attempt: str
    extracted_at: str
    raw_name: str
    raw: bytes
    records: list[dict]


def _phase_1_input(gh: GitHub, phase: Phase, manifests_dir: Path) -> _Phase1:
    """The gate, then phase 1's bots, manifest and raw file, bound to each other (ADR 0045)."""
    gate, verified = require_frozen(phase, fetch_comments(gh), manifests_dir)
    identities = _pinned_identities(verified)
    roster = roster_ids(identities)
    bots, metadata_attempt, metadata_extracted_at = _bots(verified["bots.json"])
    listed = _listed_by_phase_1(manifests_dir, metadata_attempt)
    raw_name = f"{WINDOW}-{metadata_attempt}.json"
    raw = None  # not b"": a missing file must not read as a differing one
    with contextlib.suppress(OSError):
        raw = (paths.RAW_DIR / "metadata" / raw_name).read_bytes()
    if raw is None:
        raise Aborted(Reason.METADATA_RAW_UNBOUND, Detail.RAW_FILE_MISSING)
    records = _raw_metadata(raw, WINDOWS[WINDOW], identities["category_node_id"], listed, bots)
    return _Phase1(
        gate,
        verified,
        identities,
        roster,
        bots,
        metadata_attempt,
        metadata_extracted_at,
        raw_name,
        raw,
        records,
    )


def _window_record() -> dict:
    span = WINDOWS[WINDOW]
    return {"name": WINDOW, "start": iso_z(span[0]), "end": iso_z(span[1])}


RESERVE_MANIFEST = "reserve-development.json"
_RESERVE_KEYS = frozenset(
    {
        "extracted_at",
        "gh_version",
        "specwalk_commit",
        "corpus_sha",
        "attempt",
        "metadata_attempt",
        "metadata_extracted_at",
        "window",
        "gate",
        "metadata_raw",
        "seed",
        "counts",
        "ids_sha256",
    }
)
_COUNT_NAMES = frozenset({"discussions", "metadata_eligible", "reserved", "not_reserved"})
_SEED = re.compile(r"[0-9a-f]{16}")
_SHA40 = re.compile(r"[0-9a-f]{40}")
_SHA64 = re.compile(r"[0-9a-f]{64}")
_GH_VERSION = re.compile(r"\S+")  # as `github._parse_version` returns it


def _is(pattern: re.Pattern, value: object) -> bool:
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def _gate_shape(gate: object) -> bool:
    """The reserve step's gate record: per required file, the admitting and attesting comment."""
    return (
        isinstance(gate, dict)
        and set(gate) == set(_REQUIRED[Phase.RESERVE])
        and all(
            isinstance(entry, dict)
            and set(entry) == {"admitting", "attesting"}
            and all(
                isinstance(c, dict)
                and set(c) == {"comment_id", "created_at"}
                and _pinned(c["comment_id"], "IC_")
                and _moment(c["created_at"]) is not None
                for c in entry.values()
            )
            for entry in gate.values()
        )
    )


def _frozen_reserve(
    data: bytes, identities: dict, metadata_attempt: str, raw_name: str, raw: bytes
) -> dict:
    """The gate-verified reserve manifest, checked in order: its shape, its seed and corpus, then
    that it was made from this run's inputs. Returns it; membership is checked by the core."""
    malformed = Aborted(Reason.RESERVE_UNBOUND, Detail.RESERVE_MALFORMED)
    doc = None
    with contextlib.suppress(ValueError, RecursionError):  # raised below, outside it (ADR 0057)
        doc = json.loads(data, object_pairs_hook=_unique_pairs)
    if not (isinstance(doc, dict) and set(doc) == _RESERVE_KEYS):
        raise malformed
    counts, hashes, source = doc["counts"], doc["ids_sha256"], doc["metadata_raw"]
    if not (
        _is(_SEED, doc["seed"])
        and _is(_SHA40, doc["corpus_sha"])
        and isinstance(counts, dict)
        and set(counts) == _COUNT_NAMES
        and all(type(n) is int and n >= 0 for n in counts.values())
        and isinstance(hashes, dict)
        and set(hashes) == {"reserved", "not_reserved"}
        and all(_is(_SHA64, h) for h in hashes.values())
        and isinstance(source, dict)
        and set(source) == {"file", "sha256"}
        and all(isinstance(v, str) for v in source.values())
        # provenance phase 2 never reads (#117): no stricter than what the reserve step writes
        and _moment(doc["extracted_at"]) is not None
        and _moment(doc["metadata_extracted_at"]) is not None
        and _is(_GH_VERSION, doc["gh_version"])
        and _is(_SHA40, doc["specwalk_commit"])
        and _is(_ATTEMPT, doc["attempt"])
        and _gate_shape(doc["gate"])
    ):
        raise malformed
    if doc["corpus_sha"] != identities["corpus_sha"] or doc["seed"] != reserve.seed(
        identities["corpus_sha"]
    ):
        raise Aborted(Reason.RESERVE_UNBOUND, Detail.SEED_DIFFERS)
    if (doc["metadata_attempt"], doc["metadata_raw"], doc["window"]) != (
        metadata_attempt,
        {"file": raw_name, "sha256": _sha256(raw)},
        _window_record(),
    ):
        raise Aborted(Reason.RESERVE_UNBOUND, Detail.RESERVE_INPUT_DIFFERS)
    return doc


def collect_reserve(
    gh: GitHub,
    clock: Clock = utc_now,
    manifests_dir: Path | None = None,
    code_state: Callable[[], str] = clean_head,
) -> int:
    """`specwalk collect reserve`: fixes the P1a reserve from phase 1's metadata, before any text
    exists, and writes `manifests/reserve-development.json` (counts and list hashes, no IDs)."""
    manifests_dir = paths.MANIFESTS_DIR if manifests_dir is None else manifests_dir
    log = manifests_dir / "attempts.jsonl"
    with attempt(log, clock, Command.COLLECT_RESERVE, phase=Phase.RESERVE, window=WINDOW) as run:
        specwalk_commit = code_state()
        p1 = _phase_1_input(gh, Phase.RESERVE, manifests_dir)
        scratch: dict[str, int] = {}
        end = WINDOWS[WINDOW][1]
        bot_ids = frozenset(b["database_id"] for b in p1.bots)
        kept = _screen(p1.records, end, p1.roster, bot_ids, scratch)
        record, _ = _reserve_record(
            reserve.seed(p1.identities["corpus_sha"]),
            len(p1.records),
            [d["id"] for d, _ in kept],
        )
        counts = record["counts"]
        if len(p1.records) != len(kept) + sum(scratch[e.value] for e in Exclusion) or (
            counts["reserved"] + counts["not_reserved"] != len(kept)
        ):
            raise Aborted(Reason.COLLECTION_COUNT_MISMATCH)
        run.counts = counts
        require_counts(Command.COLLECT_RESERVE, run.counts)  # before any file is written
        shared = shared_fields(clock, gh, specwalk_commit, p1.identities["corpus_sha"])
        shared["attempt"] = run.id
        manifest = shared | {
            "metadata_attempt": p1.attempt,
            "metadata_extracted_at": p1.extracted_at,
            "window": _window_record(),
            "gate": p1.gate,
            "metadata_raw": {"file": p1.raw_name, "sha256": _sha256(p1.raw)},
            "seed": reserve.seed(p1.identities["corpus_sha"]),
            "counts": counts,
            "ids_sha256": record["ids_sha256"],
        }
        _write_json(manifests_dir / RESERVE_MANIFEST, manifest)
    print(
        f"reserve fixed: {counts['discussions']} discussions, "
        f"{counts['metadata_eligible']} eligible at metadata time, "
        f"{counts['reserved']} reserved, {counts['not_reserved']} not reserved"
    )
    print(
        f"next: commit manifests/{RESERVE_MANIFEST} and merge it to main; "
        "phase 2 refuses until it is frozen"
    )
    return 0


def collect_text(
    gh: GitHub,
    clock: Clock = utc_now,
    manifests_dir: Path | None = None,
    code_state: Callable[[], str] = clean_head,
) -> int:
    """`specwalk collect text`: phase 2 for the development window, after phase 1's bot list and the
    reserve manifest are merged and frozen. Membership is checked against the manifest before the
    first text request."""
    manifests_dir = paths.MANIFESTS_DIR if manifests_dir is None else manifests_dir
    log = manifests_dir / "attempts.jsonl"
    with attempt(log, clock, Command.COLLECT_TEXT, phase=Phase.TEXT, window=WINDOW) as run:
        specwalk_commit = code_state()
        p1 = _phase_1_input(gh, Phase.TEXT, manifests_dir)
        gate, verified, identities = p1.gate, p1.verified, p1.identities
        frozen = _frozen_reserve(
            verified[RESERVE_MANIFEST], identities, p1.attempt, p1.raw_name, p1.raw
        )
        span = WINDOWS[WINDOW]
        run.counts = {}  # select_and_fetch fills it, so an abort records how far it got
        pool, reserved = select_and_fetch(
            gh,
            p1.records,
            span,
            p1.roster,
            frozenset(b["database_id"] for b in p1.bots),
            frozen,
            run.counts,
        )
        require_counts(Command.COLLECT_TEXT, run.counts)  # before any file is written
        shared = shared_fields(clock, gh, specwalk_commit, identities["corpus_sha"])
        shared["attempt"] = run.id
        override = _override_name(verified["platforms.json"])
        folder = paths.RAW_DIR / "text"
        files = {
            "pool": (folder / f"{WINDOW}-{run.id}.json", pool),
            "reserved": (folder / f"{WINDOW}-{run.id}-reserved.json", reserved),
        }
        manifest = shared | {
            "metadata_attempt": p1.attempt,
            "metadata_extracted_at": p1.extracted_at,
            "window": _window_record(),
            "gate": gate,
            "counts": run.counts,
            "metadata_raw": {"file": p1.raw_name, "sha256": _sha256(p1.raw)},
            "override": {
                "file": override,
                "sha256": None if override is None else _sha256(verified[override]),
            },
            "text": {
                kind: {"file": path.name, "sha256": _sha256(_dump(value).encode("utf-8"))}
                for kind, (path, value) in files.items()
            },
        }
        written: list[Path] = []
        try:  # the manifest goes last: a failed run leaves no text file and no text manifest
            for path, value in (
                *files.values(),
                (manifests_dir / "text-development.json", manifest),
            ):
                _write_json(path, value)
                written.append(path)
        except BaseException:
            for path in written:
                path.unlink(missing_ok=True)
            raise
    print(_completion_line(run.counts))
    print(
        "next: commit manifests/text-development.json and merge it to main; the raw text stays "
        "under data/raw/text"
    )
    return 0
