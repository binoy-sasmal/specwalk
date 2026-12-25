"""Duplicate tuning (pre-registration section 7.9; ADR 0049, #120): the draw of 100 development
pairs, and the CLI loop in which the author labels them.

Both commands read phase 2's pool file, never the reserved one. Discussion text goes only to the
embedder (normalised) and, in `label_pairs`, to the labelling view on stdout. `D_` IDs, scores and
labels stay under data/raw/tuning/; the committed manifest holds counts, hashes and the seed.
"""

import contextlib
import json
import math
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path

from specwalk import duplicates, paths, reserve
from specwalk.attempts import Aborted, Command, Detail, Reason, Refused, attempt, require_counts
from specwalk.clock import Clock, iso_z, utc_now
from specwalk.collect import WINDOW, _dump, _pinned, _pinned_identities, _write_json
from specwalk.frozen_setup import Phase, require_frozen
from specwalk.github import GitHub, _unique_pairs
from specwalk.manifests import shared_fields
from specwalk.protocol_timestamps import fetch_comments
from specwalk.rag.retrieve import Embedder
from specwalk.text import _KEYS, _sha256
from specwalk.worktree import clean_head

TEXT_MANIFEST = "text-development.json"
DRAW_MANIFEST = "tuning-draw-development.json"
_ATTEMPT = re.compile(r"[0-9a-f]{32}")
_SHA64 = re.compile(r"[0-9a-f]{64}")
_SHA40 = re.compile(r"[0-9a-f]{40}")
_POOL_NAME = re.compile(r"development-[0-9a-f]{32}\.json")
_PAIR_KEYS = frozenset({"a", "b", "minhash", "cosine", "score", "quintile"})
_LABEL_KEYS = frozenset({"a", "b", "same", "at"})
_RECORD_KEYS = frozenset({"id", "question", "answer", "replies"})
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_PROMPT = "same information need under compatible conditions? [y/n/q] "


def _tuning_dir() -> Path:
    return paths.RAW_DIR / "tuning"


def _unbound(detail: Detail) -> Aborted:
    return Aborted(Reason.TUNING_INPUT_UNBOUND, detail)


def _loads(data: bytes) -> object:
    return json.loads(data, object_pairs_hook=_unique_pairs)


def _file_ref(value: object) -> dict | None:
    """A {file, sha256} record, or None if it is anything else."""
    if (
        isinstance(value, dict)
        and set(value) == {"file", "sha256"}
        and isinstance(value["file"], str)
        and isinstance(value["sha256"], str)
        and _SHA64.fullmatch(value["sha256"])
    ):
        return value
    return None


def _read_pool(ref: dict, name_ok: bool) -> list[dict]:
    """The pool file named by `ref`, bound by name and SHA-256, parsed and validated."""
    if not name_ok:
        raise _unbound(Detail.POOL_FILE_DIFFERS)
    data = None  # not b"": a missing file must not read as a differing one
    with contextlib.suppress(OSError):
        data = (paths.RAW_DIR / "text" / ref["file"]).read_bytes()
    if data is None:
        raise _unbound(Detail.POOL_FILE_MISSING)
    if _sha256(data) != ref["sha256"]:
        raise _unbound(Detail.POOL_FILE_DIFFERS)
    records = None
    with contextlib.suppress(ValueError, RecursionError):  # JSONDecodeError holds the text
        records = _loads(data)
    return _validated(records)


def _validated(records: object) -> list[dict]:
    invalid = Aborted(Reason.TUNING_RECORD_INVALID)
    if not isinstance(records, list):
        raise invalid
    seen: set[str] = set()
    for r in records:
        if not (isinstance(r, dict) and set(r) == _RECORD_KEYS and _pinned(r["id"], "D_")):
            raise invalid
        q = r["question"]
        if not (
            isinstance(q, dict)
            and set(q) == _KEYS["question"]
            and isinstance(q["title"], str)
            and isinstance(q["body"], str)
            and isinstance(r["answer"], dict)
            and isinstance(r["replies"], list)
            and r["id"] not in seen
        ):
            raise invalid
        seen.add(r["id"])
    return records


def _vectors(raw: object, n: int) -> list[list[float]]:
    """The embedder's output, checked: n vectors of one dimension, finite, none zero."""
    invalid = Aborted(Reason.TUNING_EMBEDDING_INVALID)
    if not (isinstance(raw, list) and len(raw) == n):
        raise invalid
    dim = len(raw[0]) if n and isinstance(raw[0], list) else 0
    for v in raw:
        if not (
            isinstance(v, list)
            and len(v) == dim
            and dim > 0
            and all(type(x) in (int, float) and math.isfinite(x) for x in v)
        ):
            raise invalid
    vectors = [[float(x) for x in v] for v in raw]
    if any(duplicates.norm(v) == 0.0 for v in vectors):
        raise invalid
    return vectors


def _text_manifest(data: bytes) -> tuple[dict, dict, str]:
    """(counts, the pool reference, the text attempt) from the gate-verified text manifest."""
    malformed = _unbound(Detail.TEXT_MANIFEST_MALFORMED)
    doc = None
    with contextlib.suppress(ValueError, RecursionError):  # raised below, outside it (ADR 0057)
        doc = _loads(data)
    text = doc.get("text") if isinstance(doc, dict) else None
    counts = doc.get("counts") if isinstance(doc, dict) else None
    pool = _file_ref(text.get("pool")) if isinstance(text, dict) else None
    attempt_id = doc.get("attempt") if isinstance(doc, dict) else None
    if not (
        pool is not None
        and isinstance(counts, dict)
        and type(counts.get("eligible")) is int
        and type(counts.get("reserved")) is int
        and isinstance(attempt_id, str)
        and _ATTEMPT.fullmatch(attempt_id)
    ):
        raise malformed
    return counts, pool, attempt_id


def _embedding_revision(data: bytes) -> str:
    doc = None
    with contextlib.suppress(ValueError, RecursionError):  # raised below, outside it (ADR 0057)
        doc = _loads(data)
    revision = doc.get("revision") if isinstance(doc, dict) else None
    if not (isinstance(revision, str) and _SHA40.fullmatch(revision)):
        raise _unbound(Detail.EMBEDDING_MALFORMED)
    return revision


def draw_pairs(
    gh: GitHub,
    load_embedder: Callable[[bytes], Embedder],
    clock: Clock = utc_now,
    manifests_dir: Path | None = None,
    code_state: Callable[[], str] = clean_head,
) -> int:
    """`specwalk tune draw`: scores every pair of the pool with both measures and draws 100 by
    the section 16 rule of 2026-12-10. Writes the draw file under data/raw/tuning/, then the
    manifest."""
    manifests_dir = paths.MANIFESTS_DIR if manifests_dir is None else manifests_dir
    with attempt(
        manifests_dir / "attempts.jsonl",
        clock,
        Command.TUNE_DRAW,
        phase=Phase.TUNING,
        window=WINDOW,
    ) as run:
        specwalk_commit = code_state()
        gate, verified = require_frozen(Phase.TUNING, fetch_comments(gh), manifests_dir)
        identities = _pinned_identities(verified)
        seed = reserve.seed(identities["corpus_sha"])
        text_counts, pool_ref, text_attempt = _text_manifest(verified[TEXT_MANIFEST])
        revision = _embedding_revision(verified["embedding.json"])
        # from the gate-verified record, before any text is opened: a model fault aborts here
        embedder = load_embedder(verified["embedding.json"])
        # the pool file, never the `-reserved` one: the manifest's name must be the pool's
        records = _read_pool(pool_ref, pool_ref["file"] == f"{WINDOW}-{text_attempt}.json")
        if len(records) != text_counts["eligible"] - text_counts["reserved"]:
            raise _unbound(Detail.POOL_COUNT_DIFFERS)
        if any(reserve.is_reserved(seed, r["id"]) for r in records):
            raise _unbound(Detail.RESERVED_IN_POOL)
        n = len(records)
        run.counts = {"pool": n}
        normalised = [duplicates.normalise(duplicates.question_text(r)) for r in records]
        signatures = [duplicates.signature(seed, t) for t in normalised]
        vectors = _vectors(embedder.embed(normalised), n)
        norms = [duplicates.norm(v) for v in vectors]
        index = {r["id"]: i for i, r in enumerate(records)}
        # shortcut: pure-Python O(n^2) scoring, fine for a pool of hundreds; vectorise if it grows
        scored = []
        for a, b in duplicates.pairs(list(index)):
            i, j = index[a], index[b]
            scored.append(
                {
                    "a": a,
                    "b": b,
                    "minhash": duplicates.minhash_similarity(signatures[i], signatures[j]),
                    "cosine": duplicates.cosine(vectors[i], vectors[j], norms[i], norms[j]),
                }
            )
        run.counts["pairs"] = len(scored)
        if len(scored) != n * (n - 1) // 2:
            raise Aborted(Reason.TUNING_COUNT_MISMATCH)
        drawn = duplicates.draw(scored, seed)  # refuses, keeping the counts, below 20 a quintile
        per_quintile = duplicates.quintile_counts(drawn)
        if (
            len(drawn) != duplicates.DRAWN
            or len({(p["a"], p["b"]) for p in drawn}) != len(drawn)
            or per_quintile != dict.fromkeys(range(5), duplicates.PER_QUINTILE)
        ):
            raise Aborted(Reason.TUNING_COUNT_MISMATCH)
        run.counts["drawn"] = len(drawn)
        require_counts(Command.TUNE_DRAW, run.counts)  # before any file is written
        draw_doc = {"seed": seed, "pool": pool_ref, "pairs": drawn}
        draw_bytes = _dump(draw_doc).encode("utf-8")
        shared = shared_fields(clock, gh, specwalk_commit, identities["corpus_sha"])
        folder = _tuning_dir()
        draw_path = folder / f"draw-{WINDOW}-{run.id}.json"
        manifest = shared | {
            "attempt": run.id,
            "gate": gate,
            "text_manifest": {"sha256": _sha256(verified[TEXT_MANIFEST])},
            "pool": pool_ref,
            "seed": seed,
            "parameters": {
                "normalisation": duplicates.NORMALISATION,
                "minhash": duplicates.MINHASH_PARAMS,
            },
            "embedder": {"identity": embedder.identity},
            "embedding": {"revision": revision},
            "counts": run.counts,
            "draw": {"file": draw_path.name, "sha256": _sha256(draw_bytes)},
        }
        written: list[Path] = []
        try:  # the manifest goes last: a failed run leaves neither file
            for path, value in ((draw_path, draw_doc), (manifests_dir / DRAW_MANIFEST, manifest)):
                _write_json(path, value)
                written.append(path)
        except BaseException:
            for path in written:
                path.unlink(missing_ok=True)
            raise
    print(
        f"tuning draw complete: {run.counts['pool']} cases, {run.counts['pairs']} pairs, "
        f"{run.counts['drawn']} drawn"
    )
    print(f"next: commit manifests/{DRAW_MANIFEST} and merge it to main; pairs stay under data/raw")
    return 0


# --- labelling


def _draw_manifest(data: bytes, seed: str) -> dict:
    malformed = Aborted(Reason.TUNING_DRAW_UNBOUND, Detail.DRAW_MANIFEST_MALFORMED)
    doc = None
    with contextlib.suppress(ValueError, RecursionError):  # raised below, outside it (ADR 0057)
        doc = _loads(data)
    if not (
        isinstance(doc, dict)
        and isinstance(doc.get("attempt"), str)
        and _ATTEMPT.fullmatch(doc["attempt"])
        and doc.get("seed") == seed
        and _file_ref(doc.get("draw")) is not None
        and _file_ref(doc.get("pool")) is not None
        and _POOL_NAME.fullmatch(doc["pool"]["file"])
    ):
        raise malformed
    return doc


def _draw_pairs_valid(doc: object, seed: str, pool: dict[str, dict], pool_ref: dict) -> list[dict]:
    invalid = Aborted(Reason.TUNING_DRAW_UNBOUND, Detail.DRAW_PAIRS_INVALID)
    pairs = doc.get("pairs") if isinstance(doc, dict) else None
    if not (
        isinstance(doc, dict)
        and set(doc) == {"seed", "pool", "pairs"}
        and doc["seed"] == seed
        and doc["pool"] == pool_ref
        and isinstance(pairs, list)
    ):
        raise invalid
    for p in pairs:
        if not (
            isinstance(p, dict)
            and set(p) == _PAIR_KEYS
            and isinstance(p["a"], str)
            and isinstance(p["b"], str)
            and _pinned(p["a"], "D_")
            and _pinned(p["b"], "D_")
        ):
            raise invalid
    if any(reserve.is_reserved(seed, i) for p in pairs for i in (p["a"], p["b"])):
        raise Aborted(Reason.TUNING_DRAW_UNBOUND, Detail.RESERVED_IN_DRAW)
    for p in pairs:
        if not (
            p["a"] < p["b"]
            and p["a"] in pool
            and p["b"] in pool
            and all(
                type(p[k]) is float or type(p[k]) is int for k in ("minhash", "cosine", "score")
            )
            and p["score"] == duplicates.score(p["minhash"], p["cosine"])
            and type(p["quintile"]) is int
        ):
            raise invalid
    if (
        len(pairs) != duplicates.DRAWN
        or len({(p["a"], p["b"]) for p in pairs}) != len(pairs)
        or duplicates.quintile_counts(pairs) != dict.fromkeys(range(5), duplicates.PER_QUINTILE)
    ):
        raise invalid
    return pairs


def _labels(path: Path, known: set[tuple[str, str]]) -> dict[tuple[str, str], bool]:
    """The labels so far. A torn final line (no LF, or not JSON) aborts: the owner removes it."""
    invalid = Aborted(Reason.TUNING_LABELS_INVALID)
    data = None  # an empty file is valid, so the check below is for `None`
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError:
        pass
    if data is None:
        raise invalid
    if data and not data.endswith(b"\n"):
        raise invalid
    labels: dict[tuple[str, str], bool] = {}
    for line in data.splitlines():
        row = None  # per line: a bad one must not reuse the previous row
        with contextlib.suppress(ValueError, RecursionError):
            row = _loads(line)
        if not (
            isinstance(row, dict)
            and set(row) == _LABEL_KEYS
            and isinstance(row["a"], str)
            and isinstance(row["b"], str)
            and type(row["same"]) is bool
            and isinstance(row["at"], str)
            and _TIME.fullmatch(row["at"])
        ):
            raise invalid
        key = (row["a"], row["b"])
        if key not in known or key in labels:
            raise invalid
        labels[key] = row["same"]
    return labels


def _append_label(path: Path, line: str) -> None:
    with path.open("ab") as f:  # append-only; the line is on disk before the next prompt
        f.write((line + "\n").encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())


def label_pairs(
    gh: GitHub,
    clock: Clock = utc_now,
    manifests_dir: Path | None = None,
    *,
    interactive: bool,
    read: Callable[[str], str] = input,
    write: Callable[[str], object] = print,
) -> int:
    """`specwalk tune label`: shows each unlabelled pair (titles and bodies only) and appends the
    author's yes or no. Refuses unless run in a terminal: the view prints discussion text, which no
    agent session may see (ADR 0049; a tripwire, not a boundary)."""
    manifests_dir = paths.MANIFESTS_DIR if manifests_dir is None else manifests_dir
    with attempt(
        manifests_dir / "attempts.jsonl",
        clock,
        Command.TUNE_LABEL,
        phase=Phase.PAIR_LABEL,
        window=WINDOW,
    ) as run:
        if not interactive:
            raise Refused(Reason.LABEL_NOT_INTERACTIVE)
        # a cp1252 console must not abort mid-session on a character in the text
        if write is print and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")  # pyright: ignore[reportAttributeAccessIssue]
        _, verified = require_frozen(Phase.PAIR_LABEL, fetch_comments(gh), manifests_dir)
        identities = _pinned_identities(verified)
        seed = reserve.seed(identities["corpus_sha"])
        manifest = _draw_manifest(verified[DRAW_MANIFEST], seed)
        draw_ref, pool_ref = manifest["draw"], manifest["pool"]
        folder = _tuning_dir()
        unbound = Reason.TUNING_DRAW_UNBOUND
        if draw_ref["file"] != f"draw-{WINDOW}-{manifest['attempt']}.json":
            raise Aborted(unbound, Detail.DRAW_FILE_DIFFERS)
        draw_bytes = None
        with contextlib.suppress(OSError):
            draw_bytes = (folder / draw_ref["file"]).read_bytes()
        if draw_bytes is None:
            raise Aborted(unbound, Detail.DRAW_FILE_MISSING)
        if _sha256(draw_bytes) != draw_ref["sha256"]:
            raise Aborted(unbound, Detail.DRAW_FILE_DIFFERS)
        records = _read_pool(pool_ref, True)
        pool = {r["id"]: r for r in records}
        draw_doc = None
        with contextlib.suppress(ValueError, RecursionError):  # not a dict: the check aborts
            draw_doc = _loads(draw_bytes)
        drawn = _draw_pairs_valid(draw_doc, seed, pool, pool_ref)
        labels_path = folder / f"labels-{WINDOW}-{manifest['attempt']}.jsonl"
        labels = _labels(labels_path, {(p["a"], p["b"]) for p in drawn})
        order = duplicates.label_order(drawn, seed)

        def counts() -> dict[str, int]:
            return {"labelled": len(labels), "remaining": len(order) - len(labels)}

        run.counts = counts()
        for position, p in enumerate(order, 1):
            key = (p["a"], p["b"])
            if key in labels:
                continue
            write(f"\npair {position} of {len(order)}")
            for tag, case in (("A", pool[p["a"]]), ("B", pool[p["b"]])):
                q = case["question"]
                write(f"\n--- {tag} ---\ntitle: {duplicates.shown(q['title'])}")
                write(f"body:\n{duplicates.shown(q['body'])}")
            while True:
                try:
                    answer = read(_PROMPT).strip().lower()
                except EOFError:
                    answer = "q"
                if answer in ("y", "n", "q"):
                    break
            if answer == "q":
                break
            row = {"a": p["a"], "b": p["b"], "same": answer == "y", "at": iso_z(clock())}
            _append_label(labels_path, json.dumps(row, sort_keys=True))
            labels[key] = answer == "y"
            run.counts = counts()
    write(f"labelled {run.counts['labelled']} of {len(order)}, {run.counts['remaining']} remaining")
    return 0
