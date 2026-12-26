"""Agent errors and the append-only event log (C2.1a, #127; ADR 0050).

Synthetic payloads and invented IDs only. Every integrity check has a matched control."""

import hashlib
import re
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import assert_no_sentinel
from pydantic import BaseModel

from specwalk.agents import errors, log
from specwalk.agents.errors import STRICT, AgentAborted, AgentRefused, Reason
from specwalk.agents.log import Actor, Log, LogReader, Mode, new_engagement_id, open_log
from specwalk.rag import config, run, sources
from specwalk.rag.config import RagRefused
from specwalk.rag.config import Reason as RagReason

GENESIS = "0" * 64
FIXED = datetime(2026, 12, 12, 9, 30, 15, tzinfo=UTC)


class Note(BaseModel):
    model_config = STRICT

    text: str


@pytest.fixture(autouse=True)
def connections(monkeypatch):
    """Every sqlite3 connection of the test, so each is closed at the end (Windows holds files)."""
    real, made = sqlite3.connect, []

    def recording(*args, **kwargs):
        made.append(real(*args, **kwargs))
        return made[-1]

    monkeypatch.setattr(sqlite3, "connect", recording)
    yield made
    for connection in made:
        connection.close()


def db(engagement_id: str) -> Path:
    return run.RUNS_DIR / engagement_id / "events.sqlite"


def start() -> tuple[str, Log]:
    engagement_id = new_engagement_id()
    return engagement_id, open_log(engagement_id, "rwc", lambda: FIXED)


def fill(opened: Log, count: int = 3) -> list[int]:
    return [
        opened.append(f"e{n}", n - 1, Actor.ENGINE, "note", Note(text=f"text {n}"))
        for n in range(1, count + 1)
    ]


def started(count: int = 3) -> str:
    engagement_id, opened = start()
    fill(opened, count)
    opened.close()
    return engagement_id


@contextmanager
def raw(engagement_id: str):
    """A direct connection with the triggers lifted, put back exactly as stored afterwards."""
    connection = sqlite3.connect(db(engagement_id), isolation_level=None)
    triggers = connection.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger'")
    triggers = triggers.fetchall()
    for name, _ in triggers:
        connection.execute(f"DROP TRIGGER {name}")
    try:
        yield connection
    finally:
        for _, sql in triggers:
            connection.execute(sql)
        connection.close()


def expect(engagement_id: str, code: str, mode: Mode = "rw") -> AgentAborted:
    with pytest.raises(AgentAborted) as caught:
        open_log(engagement_id, mode)
    assert str(caught.value) == code
    assert caught.value.__context__ is None and caught.value.__cause__ is None
    return caught.value


# --- errors ---


def test_error_messages_are_the_fixed_code_with_an_optional_detail():
    assert str(AgentAborted(Reason.EVENT_ID_CONFLICT)) == "event_id_conflict"
    assert str(AgentRefused(Reason.PROPOSAL_STALE)) == "proposal_stale"
    corrupt = AgentAborted(Reason.EVENT_LOG_CORRUPT, "chain")
    assert str(corrupt) == "event_log_corrupt:chain"
    assert (corrupt.reason, corrupt.detail) == (Reason.EVENT_LOG_CORRUPT, "chain")
    assert not issubclass(AgentAborted, AgentRefused) and not issubclass(AgentRefused, AgentAborted)


@pytest.mark.parametrize(
    ("reason", "detail"),
    [
        (Reason.EVENT_LOG_CORRUPT, None),  # a code with details needs one
        (Reason.EVENT_LOG_CORRUPT, "SENTINEL-detail"),  # and it must be in the closed set
        (Reason.EVENT_ID_CONFLICT, "chain"),  # a code without details takes none
    ],
)
def test_a_detail_outside_the_closed_map_is_a_bug_and_echoes_nothing(reason, detail):
    with pytest.raises(ValueError) as caught:
        AgentAborted(reason, detail)
    assert_no_sentinel("SENTINEL", exc=caught.value)


def test_the_detail_map_is_closed_and_covers_every_corrupt_detail():
    assert errors.DETAILS[Reason.EVENT_LOG_CORRUPT] == frozenset(
        {"chain", "sequence", "schema", "schema_version", "engagement", "meta", "head"}
    )
    assert set(errors.DETAILS) <= set(Reason)
    assert len({r.value for r in Reason}) == len(Reason)


def test_errors_reexport_the_rag_helpers_unchanged():
    assert errors.STRICT is config.STRICT
    assert errors.validated is config.validated
    assert errors.canonical_json is config.canonical_json


# --- the happy path and the stored form ---


def test_append_then_reopen_gives_the_same_rows():
    engagement_id, opened = start()
    assert fill(opened) == [1, 2, 3]
    rows = opened.events()
    opened.close()
    for mode in ("rw", "ro"):  # ro is the control: a reader sees the same rows
        again = open_log(engagement_id, mode)
        assert again.events() == rows
        assert again.head() == 3
        again.close()
    assert [r.seq for r in rows] == [1, 2, 3]
    assert rows[0].payload == {"text": "text 1"} and rows[0].actor is Actor.ENGINE
    assert rows[0].recorded_at == "2026-12-12T09:30:15Z"
    assert rows[0].respondent_id is None


def test_the_hash_chain_follows_the_stated_formula():
    _, opened = start()
    fill(opened)
    prev = GENESIS
    for row in opened.events():
        text = config.canonical_json(row.payload).decode("ascii")
        assert row.payload_sha256 == hashlib.sha256(text.encode("ascii")).hexdigest()
        assert row.prev_hash == prev
        fields = {
            "seq": row.seq, "event_id": row.event_id, "base_seq": row.base_seq,
            "actor": row.actor.value, "kind": row.kind, "respondent_id": row.respondent_id,
            "payload": text, "payload_sha256": row.payload_sha256,
            "recorded_at": row.recorded_at, "prev_hash": prev,
        }  # fmt: skip
        expected = hashlib.sha256(prev.encode() + config.canonical_json(fields)).hexdigest()
        assert row.hash == expected
        prev = row.hash


def test_a_fresh_log_has_exactly_the_expected_schema():
    engagement_id = started(0)
    connection = sqlite3.connect(db(engagement_id))
    rows = connection.execute("SELECT type, name, tbl_name, sql FROM sqlite_master")
    assert set(rows.fetchall()) == log.EXPECTED_SCHEMA
    assert ("index", "sqlite_autoindex_events_1", "events", None) in log.EXPECTED_SCHEMA
    open_log(engagement_id, "rw").close()  # and a log with no events opens


def test_an_engagement_id_has_the_stated_shape_and_is_new_each_time():
    one, two = new_engagement_id(), new_engagement_id()
    assert re.fullmatch(r"run-eng-[0-9a-f]{26}", one) and one != two


# --- the triggers ---


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE events SET kind = 'x' WHERE seq = 1",
        "DELETE FROM events WHERE seq = 1",
        "UPDATE meta SET schema_version = 9",
        "DELETE FROM meta",
    ],
)
def test_update_and_delete_are_refused_by_the_triggers(statement):
    engagement_id = started()
    connection = sqlite3.connect(db(engagement_id), isolation_level=None)
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(statement)
    assert connection.execute("SELECT COUNT(*) FROM events").fetchone() == (3,)
    assert connection.execute("SELECT COUNT(*) FROM meta").fetchone() == (1,)
    connection.execute("INSERT INTO meta VALUES (1, 'x')")  # control: inserts are not trapped
    connection.close()


@pytest.mark.parametrize(
    "trigger", ["events_no_update", "events_no_delete", "meta_no_update", "meta_no_delete"]
)
def test_dropping_a_trigger_aborts_schema(trigger):
    engagement_id = started()
    open_log(engagement_id, "rw").close()  # control: untouched, it opens
    connection = sqlite3.connect(db(engagement_id), isolation_level=None)
    connection.execute(f"DROP TRIGGER {trigger}")
    connection.close()
    expect(engagement_id, "event_log_corrupt:schema")


def test_a_weakened_trigger_aborts_schema():
    engagement_id = started()
    connection = sqlite3.connect(db(engagement_id), isolation_level=None)
    connection.execute("DROP TRIGGER events_no_update")
    connection.execute(
        "CREATE TRIGGER events_no_update BEFORE UPDATE ON events BEGIN SELECT 1; END"
    )
    connection.close()
    expect(engagement_id, "event_log_corrupt:schema")


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE extra(x)",
        "CREATE INDEX extra ON events(kind)",
        "ANALYZE",
        "CREATE VIEW v AS SELECT 1",
    ],
)
def test_extra_schema_objects_and_analyze_abort_schema(statement):
    engagement_id = started()
    connection = sqlite3.connect(db(engagement_id), isolation_level=None)
    connection.execute(statement)
    if statement == "ANALYZE":  # the statement must have changed the schema, or this proves nothing
        names = {r[0] for r in connection.execute("SELECT name FROM sqlite_master")}
        assert "sqlite_stat1" in names
    connection.close()
    expect(engagement_id, "event_log_corrupt:schema")


# --- the meta row, the folder, the sequence and the chain ---


@pytest.mark.parametrize(
    "statement", ["INSERT INTO meta VALUES (1, 'run-eng-x')", "DELETE FROM meta"]
)
def test_not_exactly_one_meta_row_aborts_meta(statement):
    engagement_id = started()
    with raw(engagement_id) as connection:
        connection.execute(statement)
    expect(engagement_id, "event_log_corrupt:meta")


@pytest.mark.parametrize("version", [0, 2])
def test_an_unknown_schema_version_aborts(version):
    engagement_id = started()
    with raw(engagement_id) as connection:
        connection.execute("UPDATE meta SET schema_version = ?", (version,))
    expect(engagement_id, "event_log_corrupt:schema_version")


def test_a_log_copied_into_another_engagements_folder_aborts_engagement():
    original = started()
    other = new_engagement_id()
    folder = run.create_run_dir(other, index=False)
    (folder / "events.sqlite").write_bytes(db(original).read_bytes())
    expect(other, "event_log_corrupt:engagement")
    open_log(original, "rw").close()  # control: the original still opens


@pytest.mark.parametrize("gone", [1, 2])
def test_a_sequence_gap_aborts_sequence(gone):
    engagement_id = started()
    with raw(engagement_id) as connection:
        connection.execute("DELETE FROM events WHERE seq = ?", (gone,))
    expect(engagement_id, "event_log_corrupt:sequence")


@pytest.mark.parametrize(
    "statement",
    [
        'UPDATE events SET payload = \'{"text":"edited"}\' WHERE seq = 2',
        "UPDATE events SET kind = 'other' WHERE seq = 2",
        "UPDATE events SET hash = '" + "a" * 64 + "' WHERE seq = 3",
        "UPDATE events SET prev_hash = '" + "b" * 64 + "' WHERE seq = 2",
        "UPDATE events SET hash = 'not hex' WHERE seq = 1",
        "UPDATE events SET actor = 'nobody' WHERE seq = 1",
        "UPDATE events SET payload = x'7b7d' WHERE seq = 1",
    ],
)
def test_a_tampered_row_aborts_chain(statement):
    engagement_id = started()
    open_log(engagement_id, "rw").close()  # control: untouched
    with raw(engagement_id) as connection:
        connection.execute(statement)
    expect(engagement_id, "event_log_corrupt:chain")


def rewrite(
    engagement_id: str,
    payloads: dict[int, str],
    *,
    stale_sha: bool = False,
    genesis: str = GENESIS,
    columns: dict[int, dict[str, object]] | None = None,
) -> None:
    """Rebuild the whole chain, as a forger who knows the formula would, with some payloads set,
    optionally leaving each stored payload hash as it was, starting from another genesis or
    storing other values in the named columns (hashed as text where they are bytes)."""
    with raw(engagement_id) as connection:
        rows = connection.execute(
            "SELECT seq, event_id, base_seq, actor, kind, respondent_id, payload, recorded_at, "
            "payload_sha256 FROM events ORDER BY seq"
        ).fetchall()
        connection.execute("DELETE FROM events")
        prev = genesis
        for seq, event_id, base_seq, actor, kind, respondent, payload, recorded_at, old in rows:
            payload = payloads.get(seq, payload)
            sha = old if stale_sha else hashlib.sha256(str(payload).encode()).hexdigest()
            fields = {
                "seq": seq, "event_id": event_id, "base_seq": base_seq, "actor": actor,
                "kind": kind, "respondent_id": respondent, "payload": payload,
                "payload_sha256": sha, "recorded_at": recorded_at, "prev_hash": prev,
            }  # fmt: skip
            fields |= (columns or {}).get(seq, {})
            hashed = {k: v.decode() if isinstance(v, bytes) else v for k, v in fields.items()}
            row_hash = hashlib.sha256(prev.encode() + config.canonical_json(hashed)).hexdigest()
            connection.execute(
                "INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?)", (*fields.values(), row_hash)
            )
            prev = row_hash


def test_a_rebuilt_chain_over_canonical_payloads_still_opens():  # control for the next tests
    engagement_id = started()
    rewrite(engagement_id, {})
    assert open_log(engagement_id, "rw").head() == 3


@pytest.mark.parametrize(
    "column",
    [{"base_seq": "x"}, {"respondent_id": b"respondent"}],
)
def test_a_rebuilt_chain_with_a_wrongly_typed_column_aborts_chain(column):
    engagement_id = started()
    rewrite(engagement_id, {}, columns={2: column})
    expect(engagement_id, "event_log_corrupt:chain")
    rewrite(engagement_id, {}, columns={2: {"base_seq": 1, "respondent_id": None}})
    assert open_log(engagement_id, "rw").head() == 3  # control: right types open


def test_a_rebuilt_chain_with_a_stale_payload_hash_aborts_chain():
    engagement_id = started()
    rewrite(engagement_id, {2: '{"text":"edited"}'}, stale_sha=True)
    expect(engagement_id, "event_log_corrupt:chain")


def test_a_rebuilt_chain_that_starts_from_another_genesis_aborts_chain():
    engagement_id = started()
    rewrite(engagement_id, {}, genesis="c" * 64)
    expect(engagement_id, "event_log_corrupt:chain")


@pytest.mark.parametrize("payload", ['{ "text": "spaced" }', "not json", "[1,", "é", "[]", "1"])
def test_a_rebuilt_chain_over_a_payload_that_is_not_canonical_json_aborts_chain(payload):
    engagement_id = started()
    rewrite(engagement_id, {2: payload})
    expect(engagement_id, "event_log_corrupt:chain")


# --- one connect site, trusted_schema ---


def test_trusted_schema_is_off_on_every_connection(connections):
    default = sqlite3.connect(":memory:")  # control: a plain connection of this build trusts it
    if default.execute("PRAGMA trusted_schema").fetchone() != (1,):
        pytest.skip("this SQLite build already defaults trusted_schema to 0: the test can't bite")
    engagement_id = new_engagement_id()
    opened = [open_log(engagement_id, mode) for mode in ("rwc", "rw", "ro")]
    assert len(connections) == 4  # the plain one, then the three of open_log
    for connection in connections[1:]:
        assert connection.execute("PRAGMA trusted_schema").fetchone() == (0,)
    assert len(opened) == 3


# --- append: idempotent event IDs and stale proposals ---


def test_the_same_event_id_with_the_same_triple_is_a_no_op():
    engagement_id, opened = start()
    first = opened.append("e1", 0, Actor.SCOUT, "note", Note(text="same"))
    before = opened.events()
    assert opened.append("e1", 0, Actor.SCOUT, "note", Note(text="same")) == first
    # the match comes before the stale check: a later base_seq doesn't matter
    opened.append("e2", 1, Actor.ENGINE, "note", Note(text="next"))
    assert opened.append("e1", 0, Actor.SCOUT, "note", Note(text="same")) == first
    assert opened.events()[:1] == before and opened.head() == 2
    assert opened.append("e3", 2, Actor.ENGINE, "note", Note(text="same")) == 3  # control


@pytest.mark.parametrize(
    ("actor", "kind", "text"),
    [(Actor.ENGINE, "note", "same"), (Actor.SCOUT, "other", "same"), (Actor.SCOUT, "note", "diff")],
)
def test_the_same_event_id_with_a_different_triple_aborts(actor, kind, text):
    _, opened = start()
    opened.append("e1", 0, Actor.SCOUT, "note", Note(text="same"))
    with pytest.raises(AgentAborted) as caught:
        opened.append("e1", 1, actor, kind, Note(text=text))
    assert str(caught.value) == "event_id_conflict"
    assert opened.head() == 1


def test_a_stale_base_seq_is_refused_and_the_head_is_accepted():
    engagement_id, mine = start()
    theirs = open_log(engagement_id, "rw")
    assert isinstance(theirs, Log)
    assert theirs.append("a", 0, Actor.ENGINE, "note", Note(text="one")) == 1
    with pytest.raises(AgentRefused) as caught:
        mine.append("b", 0, Actor.ENGINE, "note", Note(text="two"))  # read the head before "a"
    assert str(caught.value) == "proposal_stale"
    with pytest.raises(AgentRefused):
        mine.append(
            "b", 5, Actor.ENGINE, "note", Note(text="two")
        )  # ahead of the head is stale too
    assert mine.head() == 1  # nothing was written
    assert mine.append("b", 1, Actor.ENGINE, "note", Note(text="two")) == 2  # control


class FailsOnce:
    """A connection stand-in whose first statement starting with `prefix` fails, as a disk would."""

    def __init__(self, connection, prefix: str):
        self.connection, self.prefix, self.armed = connection, prefix, True

    @property
    def in_transaction(self):
        return self.connection.in_transaction

    def execute(self, sql, *args):
        if sql.startswith(self.prefix) and self.armed:
            self.armed = False
            raise sqlite3.OperationalError("disk full")
        return self.connection.execute(sql, *args)


@pytest.mark.parametrize("prefix", ["INSERT INTO events", "COMMIT", "SELECT seq, hash"])
def test_a_failed_write_rolls_back_and_the_handle_still_works(prefix):
    _, opened = start()
    opened._conn = FailsOnce(opened._conn, prefix)  # type: ignore[assignment]
    with pytest.raises(AgentAborted) as caught:
        opened.append("e1", 0, Actor.ENGINE, "note", Note(text="x"))
    assert str(caught.value) == "event_log_unreadable"
    assert opened.head() == 0  # nothing was kept
    assert opened.append("e1", 0, Actor.ENGINE, "note", Note(text="x")) == 1  # control: a retry


@pytest.mark.parametrize("read", ["events", "head"])
def test_a_read_failure_after_open_is_unreadable_too(read):
    _, opened = start()
    fill(opened, 1)
    assert opened.events() and opened.head() == 1  # control: both read fine
    opened._conn = FailsOnce(opened._conn, "SELECT")  # type: ignore[assignment]
    with pytest.raises(AgentAborted) as caught:
        getattr(opened, read)()
    assert str(caught.value) == "event_log_unreadable"
    assert caught.value.__context__ is None


def test_a_respondent_id_that_is_not_text_is_a_caller_bug_before_any_write():
    _, opened = start()
    with pytest.raises(ValueError):
        opened.append("e1", 0, Actor.ENGINE, "note", Note(text="x"), b"r")  # type: ignore[arg-type]
    assert opened.head() == 0 and not opened._conn.in_transaction
    assert opened.append("e1", 0, Actor.ENGINE, "note", Note(text="x"), "r") == 1  # control


def test_a_crash_between_record_and_ack_leaves_one_row():  # ADR 0004
    engagement_id, opened = start()
    opened.append("answer-1", 0, Actor.STAKEHOLDER, "answer", Note(text="yes"), "respondent-1")
    opened.close()  # the process died before it acknowledged
    again = open_log(engagement_id, "rw")
    assert isinstance(again, Log)
    assert again.append("answer-1", 0, Actor.STAKEHOLDER, "answer", Note(text="yes")) == 1
    assert [r.event_id for r in again.events()] == ["answer-1"]
    assert again.events()[0].respondent_id == "respondent-1"


# --- handles, folders and the open modes ---


@pytest.mark.parametrize(
    "handle",
    [
        "run-abc", "", "run-eng-" + "0" * 25, "run-eng-" + "0" * 27, "run-eng-" + "G" * 26,
        "RUN-ENG-" + "0" * 26, "run-eng-" + "0" * 26 + "\n", "../run-eng-" + "0" * 26,
        "run-eng-SENTINEL/../x",
    ],
)  # fmt: skip
@pytest.mark.parametrize("mode", ["rwc", "rw", "ro"])
def test_a_malformed_handle_aborts_before_any_path_is_built(monkeypatch, mode: Mode, handle):
    def built(*args, **kwargs):
        raise AssertionError("a path was built for a malformed handle")

    monkeypatch.setattr(log, "create_run_dir", built)
    monkeypatch.setattr(log, "run_folder", built)
    with pytest.raises(AgentAborted) as caught:
        open_log(handle, mode)
    assert str(caught.value) == "engagement_id_malformed"
    assert_no_sentinel("SENTINEL", exc=caught.value)
    assert not run.RUNS_DIR.exists()


@pytest.mark.parametrize("mode", ["rw", "ro"])
def test_a_missing_events_file_aborts_unknown_and_creates_nothing(mode: Mode):
    engagement_id = new_engagement_id()
    with pytest.raises(AgentAborted) as caught:
        open_log(engagement_id, mode)
    assert str(caught.value) == "engagement_unknown"
    assert not run.RUNS_DIR.exists()  # no folder
    folder = run.create_run_dir(engagement_id, index=False)  # a folder with no log in it
    with pytest.raises(AgentAborted) as caught:
        open_log(engagement_id, mode)
    assert str(caught.value) == "engagement_unknown"
    assert list(folder.iterdir()) == []  # no events.sqlite was created
    (folder / "events.sqlite").mkdir()  # a directory is not a log
    with pytest.raises(AgentAborted):
        open_log(engagement_id, mode)


@pytest.mark.parametrize("mode", ["rwc", "rw", "ro"])
def test_a_runs_folder_under_data_is_refused_before_any_connection(
    tmp_path, monkeypatch, connections, mode: Mode
):
    data = tmp_path / "data"
    engagement_id = new_engagement_id()
    folder = data / "runs" / engagement_id
    folder.mkdir(parents=True)
    (folder / "events.sqlite").write_bytes(b"")  # even a log that is there is not opened
    monkeypatch.setattr(sources, "DATA_DIR", data)
    monkeypatch.setattr(run, "RUNS_DIR", data / "runs")
    with pytest.raises(RagRefused) as caught:
        open_log(engagement_id, mode)
    assert caught.value.reason is RagReason.RUN_DIR_FORBIDDEN
    assert connections == []
    assert [p.name for p in folder.iterdir()] == ["events.sqlite"]


def test_an_existing_engagement_folder_is_refused_on_start():
    engagement_id = started()
    with pytest.raises(RagRefused) as caught:
        open_log(engagement_id, "rwc")
    assert caught.value.reason is RagReason.RUN_EXISTS
    assert open_log(engagement_id, "rw").head() == 3  # and the log is untouched


def test_a_run_folder_that_cannot_be_made_aborts_without_a_path(tmp_path, monkeypatch):
    blocker = tmp_path / "SENTINEL-blocker"
    blocker.write_text("a file", encoding="utf-8")
    monkeypatch.setattr(run, "RUNS_DIR", blocker)
    with pytest.raises(run.RagAborted) as caught:
        open_log(new_engagement_id(), "rwc")
    assert caught.value.reason is RagReason.RUN_DIR_FAILED
    assert_no_sentinel("SENTINEL", exc=caught.value)


def test_start_creates_no_index_folder():
    engagement_id = started()
    assert sorted(p.name for p in (run.RUNS_DIR / engagement_id).iterdir()) == ["events.sqlite"]


def test_ro_open_returns_reader_without_append():
    engagement_id = started()
    reader = open_log(engagement_id, "ro")
    assert isinstance(reader, LogReader) and not isinstance(reader, Log)
    assert not hasattr(reader, "append")
    assert reader.meta == (1, engagement_id) and len(reader.events()) == 3
    with pytest.raises(sqlite3.OperationalError):  # and the connection itself is read-only
        reader._conn.execute("INSERT INTO meta VALUES (1, 'x')")
    writer = open_log(engagement_id, "rw")  # control: rw returns the writer
    assert isinstance(writer, Log) and hasattr(writer, "append")


def test_a_file_that_is_not_a_database_aborts_unreadable():
    engagement_id = new_engagement_id()
    folder = run.create_run_dir(engagement_id, index=False)
    (folder / "events.sqlite").write_bytes(b"SENTINEL-not-a-database " * 200)
    error = expect(engagement_id, "event_log_unreadable")
    assert_no_sentinel("SENTINEL", exc=error)


def test_an_empty_database_file_aborts_schema():
    engagement_id = new_engagement_id()
    folder = run.create_run_dir(engagement_id, index=False)
    (folder / "events.sqlite").write_bytes(b"")
    expect(engagement_id, "event_log_corrupt:schema")


# --- nothing from a payload reaches an error, the console or a log ---


def test_no_payload_text_reaches_any_error(capsys, caplog):
    sentinel = "SENTINEL-payload-text"
    engagement_id, opened = start()
    opened.append("e1", 0, Actor.STAKEHOLDER, "answer", Note(text=sentinel), sentinel)
    raised: list[BaseException] = []
    with pytest.raises(AgentAborted) as conflict:
        opened.append("e1", 1, Actor.STAKEHOLDER, "answer", Note(text=sentinel + "-other"))
    raised.append(conflict.value)
    with pytest.raises(AgentRefused) as stale:
        opened.append("e2", 0, Actor.STAKEHOLDER, "answer", Note(text=sentinel))
    raised.append(stale.value)
    opened.close()
    with raw(engagement_id) as connection:
        connection.execute(f"UPDATE events SET payload = '{sentinel}' WHERE seq = 1")
    raised.append(expect(engagement_id, "event_log_corrupt:chain"))
    for error in raised:
        assert_no_sentinel(sentinel, exc=error, caplog=caplog, capsys=capsys)
        assert error.__context__ is None and error.__cause__ is None
    # control: the sentinel really is in the file, so the checks above could have failed
    assert sentinel.encode() in db(engagement_id).read_bytes()


# --- audit A01 (startup gap): the schema and the first event are one transaction (ADR 0058) ---


def test_the_first_event_is_written_with_the_schema():
    engagement_id = new_engagement_id()
    opened = open_log(
        engagement_id,
        "rwc",
        lambda: FIXED,
        ("engagement:started", Actor.ENGINE, "n", Note(text="a")),
    )
    assert [(e.seq, e.base_seq, e.event_id, e.kind) for e in opened.events()] == [
        (1, 0, "engagement:started", "n")
    ]
    assert opened.head() == 1
    opened.append("e2", 1, Actor.ENGINE, "note", Note(text="b"))  # the chain continues from it
    opened.close()
    reader = open_log(engagement_id, "ro")
    assert [e.seq for e in reader.events()] == [1, 2]  # and it verifies on a fresh open
    reader.close()


def test_without_a_first_event_the_log_starts_empty():  # the sequence numbers of the rest hold
    engagement_id, opened = start()
    assert opened.head() == 0 and opened.events() == []
    opened.close()


def test_an_interrupted_first_event_leaves_no_schema(monkeypatch):
    engagement_id = new_engagement_id()
    real = log.iso_z

    def dying(moment):
        monkeypatch.setattr(log, "iso_z", real)  # once
        raise KeyboardInterrupt

    monkeypatch.setattr(log, "iso_z", dying)
    first = ("engagement:started", Actor.ENGINE, "n", Note(text="a"))
    with pytest.raises(KeyboardInterrupt):
        open_log(engagement_id, "rwc", lambda: FIXED, first)
    with pytest.raises(AgentAborted) as caught:  # the control's twin: no tables at all
        open_log(engagement_id, "rw")
    assert str(caught.value) == "event_log_corrupt:schema"


def test_a_first_event_with_any_mode_but_rwc_is_refused_before_anything_opens():
    engagement_id, opened = start()
    opened.close()
    first = ("engagement:started", Actor.ENGINE, "n", Note(text="a"))
    for mode in ("rw", "ro"):
        with pytest.raises(ValueError, match="rwc"):
            open_log(engagement_id, mode, lambda: FIXED, first)  # type: ignore[call-overload]
    reader = open_log(engagement_id, "rw")  # the control: the log is as it was, still empty
    assert reader.head() == 0
    reader.close()
