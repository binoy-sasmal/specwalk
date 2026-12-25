"""Duplicate-tuning draw and pair labelling (#120, ADR 0049).

Synthetic IDs, text and gate only. Sentinels mark text that must stay where it belongs.
"""

import builtins
import itertools
import json
import os
import pathlib
import re
import sys
from datetime import UTC, datetime

import onnxruntime
import pytest
from conftest import assert_no_sentinel
from test_collect import PINNED_IDS
from test_collect_text import Run
from test_embedder import ModelFolder, Sessions
from test_frozen_setup import stamp
from test_stage_a import clean, entries

import specwalk.github
from specwalk import attempts, cli, duplicates, embedding, paths, reserve, tuning
from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.collect import _dump
from specwalk.corpus import PINNED_SHA
from specwalk.rag.retrieve import FakeEmbedder
from specwalk.text import _sha256

SEED = reserve.seed(PINNED_SHA)
NOW = datetime(2026, 12, 11, tzinfo=UTC)
TEXT_ATTEMPT = "b" * 32
POOL_NAME = f"development-{TEXT_ATTEMPT}.json"
RESERVED_NAME = f"development-{TEXT_ATTEMPT}-reserved.json"
TITLE, BODY = "SENT-title", "SENT-body"
ANSWER, REPLY, RESERVED_TEXT = "SENT-answer", "SENT-reply", "SENT-reserved"
SECRETS = (TITLE, BODY, ANSWER, REPLY, RESERVED_TEXT)
LINK = "https://example.invalid/asker-link"
FROZEN_AT = "2026-12-11T10:00:00Z"


def clock():
    return NOW


def ids(n: int, reserved: bool = False) -> list[str]:
    found = (
        f"D_t{k}" for k in itertools.count() if reserve.is_reserved(SEED, f"D_t{k}") is reserved
    )
    return list(itertools.islice(found, n))


def record(i: int, node_id: str, title=None, body=None) -> dict:
    q = {
        "id": node_id,
        "createdAt": "2026-01-01T00:00:00Z",
        "lastEditedAt": None,
        "title": title or f"{TITLE} {i} alpha{i} beta{i}",
        "body": body or f"{BODY} {i} gamma{i} delta{i} {LINK}",
    }
    return {
        "id": node_id,
        "question": q,
        "answer": {"id": f"DC_a{i}", "body": f"{ANSWER} {i}"},
        "replies": [{"id": f"DC_r{i}", "body": f"{REPLY} {i}"}],
    }


class Spy(FakeEmbedder):
    def __init__(self):
        super().__init__()
        self.inputs: list[str] = []

    def embed(self, texts):
        self.inputs += list(texts)
        return super().embed(texts)


class World:
    """Frozen setup outputs, the pool and reserved text files, and a fake gate."""

    def __init__(self, tmp_path, n=15, **text):
        self.manifests = tmp_path / "manifests"
        self.manifests.mkdir(parents=True, exist_ok=True)
        self.pool_ids = ids(n)
        self.records = [record(i, d, **text) for i, d in enumerate(self.pool_ids)]
        self.reserved_ids = ids(2, reserved=True)
        self.eligible_extra = None
        self.write_pool()
        self.files = {
            "identities.json": json.dumps(PINNED_IDS | {"corpus_sha": PINNED_SHA}).encode(),
            "embedding.json": json.dumps({"model": "x", "revision": "e" * 40}).encode(),
            "reserve-development.json": b'{"seed": "x"}\n',
        }

    def write_pool(self, records=None, *, tamper=None):
        folder = paths.RAW_DIR / "text"
        folder.mkdir(parents=True, exist_ok=True)
        data = _dump(self.records if records is None else records).encode()
        (folder / POOL_NAME).write_bytes(data + (b" " if tamper else b""))
        (folder / RESERVED_NAME).write_text(RESERVED_TEXT, encoding="utf-8")
        self.text_manifest = {
            "attempt": TEXT_ATTEMPT,
            "counts": {"eligible": len(self.records) + 2, "reserved": 2},
            "text": {
                "pool": {"file": POOL_NAME, "sha256": _sha256(data)},
                "reserved": {"file": RESERVED_NAME, "sha256": "0" * 64},
            },
        }

    def freeze(self, *, leave_out=(), extra=None) -> specwalk.github.FakeGitHub:
        files = self.files | {"text-development.json": json.dumps(self.text_manifest).encode()}
        files |= extra or {}
        for name, data in files.items():
            (self.manifests / name).write_bytes(data)
        frozen = {n: d for n, d in files.items() if n not in leave_out}
        return Run._fake([stamp(FROZEN_AT, frozen, "IC_frozen")])

    def draw(self, embedder=None, load=None, **freeze):
        embedder = embedder or Spy()
        gh = self.freeze(**freeze)
        loader = load or (lambda _record: embedder)
        return tuning.draw_pairs(gh, loader, clock, self.manifests, code_state=clean)

    # --- labelling

    def draw_manifest(self) -> dict:
        return json.loads((self.manifests / tuning.DRAW_MANIFEST).read_bytes())

    def draw_path(self):
        return paths.RAW_DIR / "tuning" / self.draw_manifest()["draw"]["file"]

    def pairs(self) -> list[dict]:
        return json.loads(self.draw_path().read_bytes())["pairs"]

    def rewrite_draw(self, edit):
        """Edit the draw file's pairs, re-hash it into the manifest: binding passes, so the pair
        check is the one that bites."""
        doc = json.loads(self.draw_path().read_bytes())
        edit(doc["pairs"])
        data = _dump(doc).encode()
        self.draw_path().write_bytes(data)
        manifest = self.draw_manifest()
        manifest["draw"]["sha256"] = _sha256(data)
        (self.manifests / tuning.DRAW_MANIFEST).write_bytes(json.dumps(manifest).encode())

    def label_gate(self, **freeze):
        names = ("identities.json", tuning.DRAW_MANIFEST)
        files = {n: (self.manifests / n).read_bytes() for n in names}
        return Run._fake([stamp(FROZEN_AT, files, "IC_frozen")])

    def label(self, answers, gh=None, interactive=True):
        out: list[str] = []
        it = iter(answers)

        def read(prompt):
            try:
                return next(it)
            except StopIteration:
                raise EOFError from None

        code = tuning.label_pairs(
            gh or self.label_gate(),
            clock,
            self.manifests,
            interactive=interactive,
            read=read,
            write=out.append,
        )
        assert code == 0
        return "\n".join(out)

    def labels_path(self):
        return (
            paths.RAW_DIR / "tuning" / f"labels-development-{self.draw_manifest()['attempt']}.jsonl"
        )


def reason_of(manifests) -> tuple[str, str | None, str | None]:
    last = entries(manifests)[-1]
    return last["outcome"], last["reason"], last["detail"]


def tuning_files() -> list:
    folder = paths.RAW_DIR / "tuning"
    return sorted(folder.iterdir()) if folder.exists() else []


def drawn(tmp_path, n=15, **text) -> World:
    w = World(tmp_path, n, **text)
    assert w.draw() == 0
    return w


# --- the draw: success, determinism, outputs


def test_draw_with_15_cases_writes_draw_and_manifest(tmp_path):
    w = drawn(tmp_path)
    manifest = w.draw_manifest()
    assert manifest["counts"] == {"pool": 15, "pairs": 105, "drawn": 100}
    assert manifest["draw"]["sha256"] == _sha256(w.draw_path().read_bytes())
    assert manifest["seed"] == SEED and manifest["embedding"] == {"revision": "e" * 40}
    assert manifest["embedder"] == {"identity": FakeEmbedder().identity}
    assert len(w.pairs()) == 100
    log = (w.manifests / "attempts.jsonl").read_text()
    assert "D_" not in json.dumps(manifest) + log  # no discussion ID outside data/raw
    assert reason_of(w.manifests)[0] == "completed"
    assert entries(w.manifests)[-1]["counts"] == {"pool": 15, "pairs": 105, "drawn": 100}


def test_draw_is_deterministic(tmp_path):
    w = drawn(tmp_path)
    first = w.draw_path().read_bytes()
    w.draw_path().unlink()
    assert w.draw() == 0
    assert w.draw_path().read_bytes() == first


def test_draw_reads_only_the_pool_file(tmp_path, monkeypatch):
    w = World(tmp_path)
    opened: list[str] = []
    real_read, real_open, real_path_open = (
        pathlib.Path.read_bytes,
        builtins.open,
        pathlib.Path.open,
    )
    monkeypatch.setattr(
        pathlib.Path, "read_bytes", lambda self: opened.append(str(self)) or real_read(self)
    )
    monkeypatch.setattr(
        pathlib.Path,
        "open",
        lambda self, *a, **k: opened.append(str(self)) or real_path_open(self, *a, **k),
    )
    monkeypatch.setattr(
        builtins, "open", lambda f, *a, **k: opened.append(str(f)) or real_open(f, *a, **k)
    )
    embedder = Spy()
    assert w.draw(embedder) == 0
    assert any(POOL_NAME in p for p in opened)
    assert not any("reserved.json" in p for p in opened)
    joined = "\n".join(embedder.inputs)
    assert len(embedder.inputs) == 15 and TITLE.lower() in joined and BODY.lower() in joined
    assert not any(s.lower() in joined for s in (ANSWER, REPLY, RESERVED_TEXT))


# --- the draw: input binding and refusals


def test_draw_aborts_when_a_pool_id_is_reserved(tmp_path):
    w = World(tmp_path)
    w.records[0] = record(0, w.reserved_ids[0])
    w.write_pool()
    with pytest.raises(Aborted) as info:
        w.draw()
    assert (info.value.reason, info.value.detail) == (
        Reason.TUNING_INPUT_UNBOUND,
        Detail.RESERVED_IN_POOL,
    )
    assert tuning_files() == [] and not (w.manifests / tuning.DRAW_MANIFEST).exists()
    assert World(tmp_path / "c").draw() == 0  # the unplanted control passes


def test_draw_aborts_when_manifest_names_reserved_file_as_pool(tmp_path):
    w = World(tmp_path)
    w.text_manifest["text"]["pool"] = w.text_manifest["text"]["reserved"] | {
        "sha256": _sha256((paths.RAW_DIR / "text" / RESERVED_NAME).read_bytes())
    }
    with pytest.raises(Aborted) as info:
        w.draw()
    assert info.value.detail == Detail.POOL_FILE_DIFFERS


def test_draw_aborts_on_pool_sha_mismatch(tmp_path):
    w = World(tmp_path)
    w.write_pool(tamper=True)  # one byte appended after the hash was taken
    with pytest.raises(Aborted) as info:
        w.draw()
    assert info.value.detail == Detail.POOL_FILE_DIFFERS


def test_draw_aborts_on_missing_pool_file(tmp_path):
    w = World(tmp_path)
    (paths.RAW_DIR / "text" / POOL_NAME).unlink()
    with pytest.raises(Aborted) as info:
        w.draw()
    assert info.value.detail == Detail.POOL_FILE_MISSING


def test_draw_aborts_when_pool_count_differs(tmp_path):
    w = World(tmp_path)
    w.text_manifest["counts"]["eligible"] += 1
    with pytest.raises(Aborted) as info:
        w.draw()
    assert info.value.detail == Detail.POOL_COUNT_DIFFERS


@pytest.mark.parametrize("bad", [b"[]", b"not json", b'{"attempt": "x"}'])
def test_draw_aborts_on_malformed_text_manifest(tmp_path, bad):
    w = World(tmp_path)
    with pytest.raises(Aborted) as info:
        w.draw(extra={"text-development.json": bad})
    assert (info.value.reason, info.value.detail) == (
        Reason.TUNING_INPUT_UNBOUND,
        Detail.TEXT_MANIFEST_MALFORMED,
    )


def test_draw_aborts_on_malformed_embedding_record(tmp_path):
    w = World(tmp_path)
    w.files["embedding.json"] = b'{"revision": "main"}'
    with pytest.raises(Aborted) as info:
        w.draw()
    assert info.value.detail == Detail.EMBEDDING_MALFORMED


def test_draw_refuses_until_text_manifest_frozen(tmp_path, capsys):
    w = World(tmp_path)
    with pytest.raises(Refused) as info:
        w.draw(leave_out=("text-development.json",))
    assert info.value.reason == Reason.SETUP_NOT_FROZEN
    assert capsys.readouterr().out == "setup output not frozen: manifests/text-development.json\n"
    assert tuning_files() == []
    assert World(tmp_path / "ok").draw() == 0  # the frozen control passes


def planted(change):
    def apply(records):
        change(records)
        return records

    return apply


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r[0].update(extra=1),
        lambda r: r[0]["question"].update(title=5),
        lambda r: r[1].update(id=r[0]["id"]),
        lambda r: r[0].update(id="X_nodeid"),
        lambda r: r[0].update(replies="nope"),
    ],
    ids=["extra-key", "title-not-string", "duplicate-id", "not-D-id", "replies-not-list"],
)
def test_draw_aborts_on_malformed_record(tmp_path, change):
    w = World(tmp_path)
    change(w.records)
    w.write_pool()
    with pytest.raises(Aborted) as info:
        w.draw()
    assert info.value.reason == Reason.TUNING_RECORD_INVALID


def test_draw_aborts_on_a_duplicate_json_key_in_the_pool(tmp_path):
    w = World(tmp_path)
    data = b'[{"id": "D_x", "id": "D_y"}]'
    (paths.RAW_DIR / "text" / POOL_NAME).write_bytes(data)
    w.text_manifest["text"]["pool"]["sha256"] = _sha256(data)
    w.text_manifest["counts"]["eligible"] = 3
    with pytest.raises(Aborted) as info:
        w.draw()
    assert info.value.reason == Reason.TUNING_RECORD_INVALID


def test_draw_aborts_on_an_empty_normalised_text(tmp_path):
    w = World(tmp_path)
    w.records[0]["question"].update(title=" ", body=" ")
    w.write_pool()
    with pytest.raises(Aborted) as info:
        w.draw()
    assert info.value.reason == Reason.TUNING_RECORD_INVALID


class Bad:
    identity = "bad-v1"

    def __init__(self, kind):
        self.kind = kind

    def embed(self, texts):
        n, ok = len(texts), [[1.0, 2.0] for _ in texts]
        return {
            "count": ok[:-1],
            "dims": ok[:-1] + [[1.0]],
            "nan": ok[:-1] + [[float("nan"), 1.0]],
            "inf": ok[:-1] + [[float("inf"), 1.0]],
            "zero": ok[:-1] + [[0.0, 0.0]],
            "good": ok,
        }[self.kind][: n if self.kind != "count" else n - 1]


@pytest.mark.parametrize("kind", ["count", "dims", "nan", "inf", "zero"])
def test_draw_aborts_on_bad_embedder_output(tmp_path, kind):
    w = World(tmp_path)
    with pytest.raises(Aborted) as info:
        w.draw(Bad(kind))
    assert info.value.reason == Reason.TUNING_EMBEDDING_INVALID
    assert tuning_files() == []
    assert World(tmp_path / "ok").draw(Bad("good")) == 0  # the control passes


# --- the draw: pool-size edge, invariants, writes


def test_draw_with_14_cases_refuses_and_keeps_counts(tmp_path):
    w = World(tmp_path, 14)
    with pytest.raises(Refused) as info:
        w.draw()
    assert info.value.reason == Reason.TUNING_PAIRS_INSUFFICIENT
    last = entries(w.manifests)[-1]
    assert (last["outcome"], last["counts"]) == ("refused", {"pool": 14, "pairs": 91})
    assert tuning_files() == [] and not (w.manifests / tuning.DRAW_MANIFEST).exists()


def _drop_last_pair(real):
    return lambda ids_: real(ids_)[:-1]


def _first_99(real):
    return lambda scored, seed: real(scored, seed)[:99]


def _move_to_quintile_0(real):
    def draw(scored, seed):
        rows = real(scored, seed)
        first_of_1 = next(p for p in rows if p["quintile"] == 1)
        first_of_1["quintile"] = 0
        return rows

    return draw


@pytest.mark.parametrize(
    ("name", "defect"),
    [("pairs", _drop_last_pair), ("draw", _first_99), ("draw", _move_to_quintile_0)],
    ids=["pairs-drops-one", "draw-returns-99", "quintile-count-21"],
)
def test_a_planted_draw_defect_aborts_tuning_count_mismatch(tmp_path, monkeypatch, name, defect):
    w = World(tmp_path)
    monkeypatch.setattr(duplicates, name, defect(getattr(duplicates, name)))
    with pytest.raises(Aborted) as info:
        w.draw()
    assert info.value.reason == Reason.TUNING_COUNT_MISMATCH
    assert tuning_files() == [] and not (w.manifests / tuning.DRAW_MANIFEST).exists()


@pytest.mark.parametrize("fail_at", [1, 2])
def test_draw_leaves_nothing_when_a_write_fails(tmp_path, monkeypatch, fail_at):
    w = World(tmp_path)
    real, calls = tuning._write_json, []

    def flaky(path, value):
        calls.append(path)
        if len(calls) == fail_at:
            raise OSError("disk full")
        real(path, value)

    monkeypatch.setattr(tuning, "_write_json", flaky)
    with pytest.raises(OSError):
        w.draw()
    assert tuning_files() == [] and not (w.manifests / tuning.DRAW_MANIFEST).exists()
    assert reason_of(w.manifests)[0] == "aborted"


# --- the draw: hygiene


def test_no_sentinel_outside_the_pool_on_success(tmp_path, capsys, caplog):
    w = drawn(tmp_path)
    captured = capsys.readouterr()
    for secret in SECRETS:
        assert secret not in captured.out + captured.err + caplog.text
        assert_no_sentinel(secret, folder=w.manifests)
        assert_no_sentinel(secret, folder=paths.RAW_DIR / "tuning")
    raw = (paths.RAW_DIR / "text" / POOL_NAME).read_text(encoding="utf-8")
    assert TITLE in raw  # the positive control: the text is where it belongs
    assert captured.out.splitlines()[0] == "tuning draw complete: 15 cases, 105 pairs, 100 drawn"
    assert "D_" not in captured.out


def test_no_sentinel_when_the_embedder_raises(tmp_path, capsys, caplog):
    class Boom:
        identity = "boom"

        def embed(self, texts):
            raise RuntimeError(f"{TITLE} {BODY} {texts[0]}")

    w = World(tmp_path)
    with pytest.raises(RuntimeError) as info:
        w.draw(Boom())
    record = "\n".join(cli._error_lines(info.value))
    for secret in SECRETS:
        assert secret not in record
        assert_no_sentinel(secret, capsys=capsys, caplog=caplog, folder=w.manifests)
    assert reason_of(w.manifests)[:2] == ("aborted", "unexpected_error")


# --- the draw: the embedder is loaded from the gate-verified record (ADR 0051)


def test_loader_gets_the_gate_verified_embedding_bytes(tmp_path):
    w = World(tmp_path)
    got: list[bytes] = []

    def load(record):
        got.append(record)
        return Spy()

    assert w.draw(load=load) == 0
    assert got == [w.files["embedding.json"]]


def test_loader_not_called_before_the_gate(tmp_path):
    w = World(tmp_path)
    called: list[bytes] = []

    def load(record):
        called.append(record)
        return Spy()

    with pytest.raises(Refused) as info:
        w.draw(load=load, leave_out=("embedding.json",))
    assert info.value.reason == Reason.SETUP_NOT_FROZEN and called == []
    assert World(tmp_path / "ok").draw(load=load) == 0 and len(called) == 1  # the control


def test_loader_abort_is_logged_and_no_text_is_read(tmp_path, monkeypatch):
    w = World(tmp_path)
    opened: list[str] = []
    real = pathlib.Path.read_bytes
    monkeypatch.setattr(pathlib.Path, "read_bytes", lambda s: opened.append(str(s)) or real(s))

    def load(record):
        raise Aborted(Reason.EMBEDDING_FILES_UNBOUND, Detail.MODEL_FILE_DIFFERS)

    with pytest.raises(Aborted):
        w.draw(load=load)
    assert reason_of(w.manifests) == ("aborted", "embedding_files_unbound", "model_file_differs")
    assert not any(POOL_NAME in p or "reserved.json" in p for p in opened)
    assert tuning_files() == [] and not (w.manifests / tuning.DRAW_MANIFEST).exists()


def test_draw_with_the_real_embedder_class(tmp_path, capsys, caplog):
    folder = ModelFolder()
    w = World(tmp_path)
    w.files["embedding.json"] = folder.bytes()
    sessions = Sessions()
    made: list = []

    def load(record):
        made.append(embedding.load_embedder(record, sessions))
        return made[-1]

    assert w.draw(load=load) == 0
    manifest = w.draw_manifest()
    assert manifest["embedder"] == {"identity": made[0].identity}
    assert manifest["embedding"] == {"revision": "a" * 40}
    assert len(sessions.made[0].calls) == 15  # one run per case: the texts did reach the session
    captured = capsys.readouterr()
    for secret in SECRETS:
        assert secret not in captured.out + captured.err + caplog.text
        assert_no_sentinel(secret, folder=w.manifests)
        assert_no_sentinel(secret, folder=paths.RAW_DIR / "tuning")


# --- the label view


def test_label_view_shows_titles_and_bodies_only(tmp_path):
    w = drawn(tmp_path)
    view = w.label(["q"])
    for shown in (TITLE, BODY, LINK):  # positive controls, the asker's URL included
        assert shown in view
    for secret in (ANSWER, REPLY, RESERVED_TEXT, "D_", "quintile"):
        assert secret not in view
    assert "github.com/renovatebot/renovate/discussions" not in view
    assert all(str(p["score"]) not in view for p in w.pairs())
    assert view.splitlines()[1].startswith("pair ")


def test_label_view_escapes_control_characters(tmp_path):
    w = drawn(tmp_path, title="\x1b[2J t", body="a\u2028b\u2029c\u202e d")
    view = w.label(["q"])
    for escaped in ("\\u001b[2J", "\\u2028", "\\u2029", "\\u202e"):
        assert escaped in view
    assert not any(ch in view for ch in ("\x1b", "\u2028", "\u2029", "\u202e"))


def test_labels_file_holds_no_text(tmp_path):
    w = drawn(tmp_path)
    w.label(["y", "n", "q"])
    rows = [json.loads(x) for x in w.labels_path().read_text().splitlines()]
    assert [set(r) for r in rows] == [{"a", "b", "same", "at"}] * 2
    assert [r["same"] for r in rows] == [True, False]
    log = (w.manifests / "attempts.jsonl").read_text()
    for secret in SECRETS:
        assert_no_sentinel(secret, folder=paths.RAW_DIR / "tuning")
        assert secret not in log


def test_label_resumes_after_quit(tmp_path):
    w = drawn(tmp_path)
    order = duplicates.label_order(w.pairs(), SEED)
    first = w.label(["y", "q"])
    assert "pair 1 of 100" in first and "pair 2 of 100" in first
    assert len(w.labels_path().read_text().splitlines()) == 1
    assert entries(w.manifests)[-1]["counts"] == {"labelled": 1, "remaining": 99}
    again = w.label(["q"])
    assert "pair 1 of 100" not in again and "pair 2 of 100" in again
    row = json.loads(w.labels_path().read_text().splitlines()[0])
    assert (row["a"], row["b"]) == (order[0]["a"], order[0]["b"])


def test_label_reprompts_on_other_input(tmp_path):
    w = drawn(tmp_path)
    w.label(["maybe", "", "q"])
    assert not w.labels_path().exists()


def test_eof_saves_and_quits(tmp_path):
    w = drawn(tmp_path)
    w.label(["n"])  # the scripted input ends: EOF
    assert len(w.labels_path().read_text().splitlines()) == 1


def test_label_complete_prints_counts_only(tmp_path):
    w = drawn(tmp_path)
    view = w.label(["y"] * 100)
    assert view.splitlines()[-1] == "labelled 100 of 100, 0 remaining"
    assert w.label([]).splitlines() == ["labelled 100 of 100, 0 remaining"]
    assert entries(w.manifests)[-1]["counts"] == {"labelled": 100, "remaining": 0}


def test_label_lines_are_fsynced(tmp_path, monkeypatch):
    w = drawn(tmp_path)
    synced = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: synced.append(fd) or real(fd))
    w.label(["y", "n", "y", "q"])
    assert len(synced) == 3


def test_torn_final_line_aborts_tuning_labels_invalid(tmp_path):
    w = drawn(tmp_path)
    w.label(["y", "q"])
    good = w.labels_path().read_bytes()
    w.label(["q"])  # the control: the file without the torn line resumes
    w.labels_path().write_bytes(good + b'{"a": "D_')
    with pytest.raises(Aborted) as info:
        w.label(["q"])
    assert info.value.reason == Reason.TUNING_LABELS_INVALID


# --- labelling: binding and gate


def test_label_refuses_until_draw_manifest_frozen(tmp_path, capsys):
    w = drawn(tmp_path)
    capsys.readouterr()
    gh = Run._fake([stamp(FROZEN_AT, {"identities.json": w.files["identities.json"]}, "IC_1")])
    with pytest.raises(Refused) as info:
        w.label(["q"], gh)
    assert info.value.reason == Reason.SETUP_NOT_FROZEN
    assert capsys.readouterr().out == f"setup output not frozen: manifests/{tuning.DRAW_MANIFEST}\n"


def _swap(pairs):
    p = pairs[0]
    p["a"], p["b"] = p["b"], p["a"]


def _copy_pair(pairs):
    pairs[1] = dict(pairs[0])


def _unknown_id(pairs):
    pairs[0]["a"] = next(
        f"D_zz{k}" for k in itertools.count() if not reserve.is_reserved(SEED, f"D_zz{k}")
    )


def _reserved_id(pairs):
    pairs[0]["a"] = ids(1, reserved=True)[0]


def _requintile(pairs):
    pairs[0]["quintile"] = 4 if pairs[0]["quintile"] != 4 else 3


BAD_DRAWS = {
    "99-pairs": (lambda p: p.pop(), Detail.DRAW_PAIRS_INVALID),
    "unknown-id": (_unknown_id, Detail.DRAW_PAIRS_INVALID),
    "wrong-quintile": (_requintile, Detail.DRAW_PAIRS_INVALID),
    "a-not-before-b": (_swap, Detail.DRAW_PAIRS_INVALID),
    "duplicate-pair": (_copy_pair, Detail.DRAW_PAIRS_INVALID),
    "reserved-id": (_reserved_id, Detail.RESERVED_IN_DRAW),  # the negative control
}


@pytest.mark.parametrize("case", list(BAD_DRAWS))
def test_label_aborts_on_bad_draw_pairs(tmp_path, case):
    w = drawn(tmp_path)
    edit, detail = BAD_DRAWS[case]
    w.rewrite_draw(edit)
    with pytest.raises(Aborted) as info:
        w.label(["q"])
    assert (info.value.reason, info.value.detail) == (Reason.TUNING_DRAW_UNBOUND, detail)
    assert not w.labels_path().exists()


def test_label_aborts_when_the_draw_file_is_missing_or_differs(tmp_path):
    w = drawn(tmp_path)
    w.label(["q"])  # control
    w.draw_path().write_bytes(w.draw_path().read_bytes() + b" ")
    with pytest.raises(Aborted) as info:
        w.label(["q"])
    assert info.value.detail == Detail.DRAW_FILE_DIFFERS
    w.draw_path().unlink()
    with pytest.raises(Aborted) as info:
        w.label(["q"])
    assert info.value.detail == Detail.DRAW_FILE_MISSING


def test_label_aborts_on_a_malformed_draw_manifest(tmp_path):
    w = drawn(tmp_path)
    (w.manifests / tuning.DRAW_MANIFEST).write_bytes(b'{"attempt": 1}')
    with pytest.raises(Aborted) as info:
        w.label(["q"])
    assert (info.value.reason, info.value.detail) == (
        Reason.TUNING_DRAW_UNBOUND,
        Detail.DRAW_MANIFEST_MALFORMED,
    )


def test_label_aborts_when_the_pool_file_differs_or_is_the_reserved_one(tmp_path):
    w = drawn(tmp_path)
    (paths.RAW_DIR / "text" / POOL_NAME).write_bytes(b"[]")
    with pytest.raises(Aborted) as info:
        w.label(["q"])
    assert (info.value.reason, info.value.detail) == (
        Reason.TUNING_INPUT_UNBOUND,
        Detail.POOL_FILE_DIFFERS,
    )
    manifest = w.draw_manifest()
    manifest["pool"]["file"] = RESERVED_NAME
    (w.manifests / tuning.DRAW_MANIFEST).write_bytes(json.dumps(manifest).encode())
    with pytest.raises(Aborted) as info:
        w.label(["q"])
    assert info.value.detail == Detail.DRAW_MANIFEST_MALFORMED


@pytest.mark.parametrize(
    "edit",
    [
        lambda rows: rows[0].update(a="D_unknown"),
        lambda rows: rows.append(dict(rows[0])),
        lambda rows: rows[0].update(same="yes"),
        lambda rows: rows[0].update(extra=1),
        lambda rows: rows[0].update(at="yesterday"),
    ],
    ids=["unknown-pair", "duplicate-pair", "non-boolean", "extra-key", "bad-time"],
)
def test_label_aborts_on_invalid_labels_file(tmp_path, edit):
    w = drawn(tmp_path)
    w.label(["y", "q"])
    rows = [json.loads(x) for x in w.labels_path().read_text().splitlines()]
    edit(rows)
    w.labels_path().write_text("".join(json.dumps(r) + "\n" for r in rows))
    with pytest.raises(Aborted) as info:
        w.label(["q"])
    assert info.value.reason == Reason.TUNING_LABELS_INVALID


def test_label_never_opens_the_reserved_file(tmp_path, monkeypatch):
    w = drawn(tmp_path)
    opened: list[str] = []
    real = pathlib.Path.read_bytes
    monkeypatch.setattr(pathlib.Path, "read_bytes", lambda s: opened.append(str(s)) or real(s))
    w.label(["q"])
    assert any(POOL_NAME in p for p in opened)
    assert not any("reserved.json" in p for p in opened)


# --- the terminal check and the CLI


class Stream:
    def __init__(self, tty: bool):
        self.tty, self.written = tty, []

    def isatty(self):
        return self.tty

    def write(self, text):
        self.written.append(text)
        return len(text)

    def flush(self):
        pass


@pytest.mark.parametrize("stdin_tty,stdout_tty", [(False, True), (True, False), (False, False)])
def test_label_refuses_when_not_interactive(tmp_path, monkeypatch, capsys, stdin_tty, stdout_tty):
    w = drawn(tmp_path)
    capsys.readouterr()
    out = Stream(stdout_tty)
    monkeypatch.setattr(sys, "stdin", Stream(stdin_tty))
    monkeypatch.setattr(sys, "stdout", out)
    touched: list[str] = []
    real_read, real_open = pathlib.Path.read_bytes, pathlib.Path.open
    monkeypatch.setattr(
        pathlib.Path, "read_bytes", lambda s: touched.append(s.name) or real_read(s)
    )
    monkeypatch.setattr(
        pathlib.Path, "open", lambda s, *a, **k: touched.append(s.name) or real_open(s, *a, **k)
    )
    calls: list = []

    def no_gh(*args, **kwargs):
        calls.append(args)
        raise AssertionError("gh must not be called")

    monkeypatch.setattr(specwalk.github, "_run_gh", no_gh)
    assert cli.main(["tune", "label"]) == 1
    assert capsys.readouterr().err == "refused: label_not_interactive\n"
    assert out.written == [] and calls == []
    assert set(touched) == {"attempts.jsonl"}  # no pool, draw, labels or manifest file was opened
    assert reason_of(paths.MANIFESTS_DIR) == ("refused", "label_not_interactive", None)
    for secret in SECRETS:
        assert_no_sentinel(secret, folder=w.manifests)


def test_label_runs_when_interactive_with_injected_io(tmp_path):
    w = drawn(tmp_path)
    assert TITLE in w.label(["y", "q"])  # the positive control of the refusal above
    assert len(w.labels_path().read_text().splitlines()) == 1


def test_cli_label_passes_tty_state(tmp_path, monkeypatch, capsys):
    w = drawn(tmp_path)
    gh = Run._fake([stamp(FROZEN_AT, {"identities.json": w.files["identities.json"]}, "IC_1")])
    seen = []

    def route(_transport, **kwargs):
        seen.append(kwargs["interactive"])
        return tuning.label_pairs(gh, clock, w.manifests, **kwargs)

    monkeypatch.setattr(cli, "label_pairs", route)
    monkeypatch.setattr(sys, "stdin", Stream(True))
    monkeypatch.setattr(sys, "stdout", Stream(True))
    capsys.readouterr()
    assert cli.main(["tune", "label"]) == 1
    assert seen == [True]
    assert capsys.readouterr().err == "refused: setup_not_frozen\n"
    assert reason_of(w.manifests)[1] == "setup_not_frozen"


def test_cli_tune_draw_routes_to_draw_pairs(monkeypatch):
    seen: list = []

    def spy(transport, loader):
        seen.append((transport, loader))
        return 0

    def no_label(*args, **kwargs):
        raise AssertionError("label must not run")

    monkeypatch.setattr(cli, "draw_pairs", spy)
    monkeypatch.setattr(cli, "label_pairs", no_label)
    assert cli.main(["tune", "draw"]) == 0
    [(transport, loader)] = seen
    assert isinstance(transport, specwalk.github.GhTransport)
    assert loader is embedding.load_embedder


def test_cli_tune_draw_abort_prints_reason_only(monkeypatch, capsys):
    def abort(transport, loader):
        raise Aborted(Reason.EMBEDDING_CONFIG_UNEXPECTED, Detail.POOLING_NOT_CLS)

    monkeypatch.setattr(cli, "draw_pairs", abort)
    assert cli.main(["tune", "draw"]) == 1
    assert re.fullmatch(
        r"aborted: embedding_config_unexpected \(error record: [0-9a-f]{32}\.txt\)\n",
        capsys.readouterr().err,
    )


def test_the_new_commands_log_only_their_allowed_counts():
    assert attempts.COMMANDS[attempts.Command.TUNE_DRAW].counts == {"pool", "pairs", "drawn"}
    assert attempts.REFUSALS >= {Reason.TUNING_PAIRS_INSUFFICIENT, Reason.LABEL_NOT_INTERACTIVE}
    assert Reason.TUNING_PAIRS_INSUFFICIENT in attempts._REFUSALS_WITH_COUNTS
    assert Reason.LABEL_NOT_INTERACTIVE not in attempts._REFUSALS_WITH_COUNTS


# --- pins from before the #150 rewrite: each handler's code, which no test had held


def test_draw_aborts_on_an_embedding_record_that_is_not_json(tmp_path):
    w = World(tmp_path)
    w.files["embedding.json"] = b"not json"
    with pytest.raises(Aborted) as info:
        w.draw()
    assert info.value.detail == Detail.EMBEDDING_MALFORMED


def test_label_aborts_on_a_draw_manifest_that_is_not_json(tmp_path):
    w = drawn(tmp_path)
    (w.manifests / tuning.DRAW_MANIFEST).write_bytes(b"not json")
    with pytest.raises(Aborted) as info:
        w.label(["q"])
    assert info.value.detail == Detail.DRAW_MANIFEST_MALFORMED


def test_label_aborts_on_a_draw_file_that_is_not_json(tmp_path):
    w = drawn(tmp_path)
    data = b"not json"
    w.draw_path().write_bytes(data)
    manifest = w.draw_manifest()
    manifest["draw"]["sha256"] = _sha256(data)  # the binding passes: the parse is what fails
    (w.manifests / tuning.DRAW_MANIFEST).write_bytes(json.dumps(manifest).encode())
    with pytest.raises(Aborted) as info:
        w.label(["q"])
    assert info.value.detail == Detail.DRAW_PAIRS_INVALID


def test_label_aborts_when_the_labels_path_cannot_be_read(tmp_path):
    w = drawn(tmp_path)
    w.labels_path().mkdir()
    with pytest.raises(Aborted) as info:
        w.label(["q"])
    assert info.value.reason == Reason.TUNING_LABELS_INVALID


def test_label_aborts_on_a_labels_line_that_is_not_json(tmp_path):
    w = drawn(tmp_path)
    w.label(["y", "q"])
    w.labels_path().write_bytes(w.labels_path().read_bytes() + b"not json\n")
    with pytest.raises(Aborted) as info:
        w.label(["q"])
    assert info.value.reason == Reason.TUNING_LABELS_INVALID


def test_an_empty_labels_file_is_valid(tmp_path):
    w = drawn(tmp_path)
    w.labels_path().write_bytes(b"")
    assert "labelled 0 of 100" in w.label(["q"])


# --- the ONNX runtime's own failures (audit A13, #150)


@pytest.mark.parametrize(
    ("stage", "detail"),
    [("load", Detail.SESSION_LOAD_FAILED), ("run", Detail.INFERENCE_FAILED)],
)
def test_draw_logs_the_runtime_stage(tmp_path, monkeypatch, stage, detail):
    planted = "SENTINEL-runtime"
    folder = ModelFolder()
    w = World(tmp_path)
    w.files["embedding.json"] = folder.bytes()
    sessions = Sessions(fail=RuntimeError(planted) if stage == "run" else None)

    def create(data, **kwargs):
        if stage == "load":
            raise RuntimeError(planted)
        return sessions(data)

    monkeypatch.setattr(onnxruntime, "InferenceSession", create)  # below the real factory
    with pytest.raises(Aborted) as info:
        w.draw(load=embedding.load_embedder)
    assert info.value.__context__ is None and info.value.__cause__ is None
    assert reason_of(w.manifests) == ("aborted", "embedding_runtime_failed", detail)
    for secret in (*SECRETS, planted):
        assert_no_sentinel(secret, exc=info.value, folder=w.manifests)
    assert tuning_files() == [] and not (w.manifests / tuning.DRAW_MANIFEST).exists()
