"""The append-only event log of one engagement (ADR 0050).

One SQLite file, `runs/<engagement_id>/events.sqlite`, opened at the one connect site below.
Every open verifies it, in this order: the stored schema, the `meta` row, the schema version, the
engagement, the sequence and the hash chain. A failure is `event_log_corrupt:<detail>`.

Errors carry fixed codes only, never a payload, and are raised outside any `except`."""

import hashlib
import json
import os
import re
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, NamedTuple, overload

from pydantic import BaseModel

from specwalk.agents.errors import AgentAborted, AgentRefused, Reason, canonical_json
from specwalk.clock import Clock, iso_z, utc_now
from specwalk.rag.run import create_run_dir, run_folder

ENGAGEMENT_ID = re.compile(r"run-eng-[0-9a-f]{26}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
GENESIS = "0" * 64
SCHEMA_VERSION = 1
KNOWN_VERSIONS = {SCHEMA_VERSION}
DB_NAME = "events.sqlite"
SPEC_NAME = "spec.md"
STOPPED_NAME = "stopped.md"
type Mode = Literal["rwc", "rw", "ro"]


class Actor(StrEnum):
    ENGINE = "engine"
    INTERVIEWER = "interviewer"
    SCOUT = "scout"
    EXPERIMENT = "experiment"
    GENERATOR = "generator"
    BASELINE = "baseline"
    STAKEHOLDER = "stakeholder"


class Meta(NamedTuple):
    schema_version: int
    engagement_id: str


class Event(NamedTuple):
    seq: int
    event_id: str
    base_seq: int
    actor: Actor
    kind: str
    respondent_id: str | None
    payload: dict[str, Any]
    payload_sha256: str
    recorded_at: str
    prev_hash: str
    hash: str


# The DDL, in SQLite's stored form: no leading whitespace, no IF NOT EXISTS or TEMP, no `;`.
_META = "CREATE TABLE meta(schema_version INTEGER NOT NULL, engagement_id TEXT NOT NULL)"
_EVENTS = (
    "CREATE TABLE events(seq INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE, "
    "base_seq INTEGER NOT NULL, actor TEXT NOT NULL, kind TEXT NOT NULL, respondent_id TEXT, "
    "payload TEXT NOT NULL, payload_sha256 TEXT NOT NULL, recorded_at TEXT NOT NULL, "
    "prev_hash TEXT NOT NULL, hash TEXT NOT NULL)"
)
_TRIGGERS = {
    f"{table}_no_{verb.lower()}": (
        table,
        f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
        "BEGIN SELECT RAISE(ABORT, 'append-only'); END",
    )
    for table in ("meta", "events")
    for verb in ("UPDATE", "DELETE")
}
# `(type, name, tbl_name, sql)` of every sqlite_master row; the UNIQUE index SQLite adds has no SQL.
EXPECTED_SCHEMA = frozenset(
    {
        ("table", "meta", "meta", _META),
        ("table", "events", "events", _EVENTS),
        ("index", "sqlite_autoindex_events_1", "events", None),
        *(("trigger", name, table, sql) for name, (table, sql) in _TRIGGERS.items()),
    }
)
_COLUMNS = (
    "seq, event_id, base_seq, actor, kind, respondent_id, payload, payload_sha256, recorded_at, "
    "prev_hash, hash"
)
_FIELDS = _COLUMNS.split(", ")[:-1]  # the row without its hash: what the hash covers
_ACTORS = {a.value for a in Actor}


type First = tuple[str, "Actor", str, BaseModel]  # (event_id, actor, kind, payload)


def new_engagement_id() -> str:
    return f"run-eng-{uuid.uuid4().hex[:26]}"


def _row_hash(row: tuple) -> str:
    """SHA-256 of `prev_hash` followed by the canonical JSON of the row's other fields."""
    fields = dict(zip(_FIELDS, row[: len(_FIELDS)], strict=True))
    return hashlib.sha256(row[9].encode("ascii") + canonical_json(fields)).hexdigest()


def _encode(payload: BaseModel) -> tuple[str, str]:
    """(the canonical JSON text of a payload, its SHA-256)."""
    text = canonical_json(payload.model_dump(mode="json")).decode("ascii")
    return text, hashlib.sha256(text.encode("ascii")).hexdigest()


def _insert(
    connection: sqlite3.Connection,
    clock: Clock,
    head: tuple[int, str],
    event: tuple[str, Actor, str, str, str, str | None],
) -> int:
    """Add the event after `head` (its seq and hash), inside the caller's transaction. `event` is
    (event_id, actor, kind, payload text, payload hash, respondent_id). Returns the new seq."""
    event_id, actor, kind, text, sha, respondent_id = event
    seq = head[0] + 1
    row = (
        seq, event_id, head[0], actor.value, kind, respondent_id, text, sha,
        iso_z(clock()), head[1],
    )  # fmt: skip
    connection.execute(
        f"INSERT INTO events ({_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (*row, _row_hash(row)),
    )
    return seq


def _is_canonical_object(text: str) -> bool:
    """A payload is the canonical JSON of an object, as `append` writes it."""
    ok = False
    try:
        value = json.loads(text)
        ok = isinstance(value, dict) and canonical_json(value).decode("ascii") == text
    except (ValueError, RecursionError):
        pass
    return ok


def _chain_ok(rows: list[tuple]) -> bool:
    prev = GENESIS
    for row in rows:
        seq, event_id, base_seq, actor, kind, respondent, payload, sha, recorded, before, own = row
        if not (
            isinstance(base_seq, int)
            and all(isinstance(v, str) for v in (event_id, kind, payload, sha, recorded))
            and (respondent is None or isinstance(respondent, str))
            and actor in _ACTORS
            and isinstance(before, str)
            and isinstance(own, str)
            and _HEX64.fullmatch(before)
            and _HEX64.fullmatch(own)
            and _HEX64.fullmatch(sha)
        ):
            return False
        if before != prev or not _is_canonical_object(payload):
            return False
        if sha != hashlib.sha256(payload.encode("ascii")).hexdigest() or own != _row_hash(row):
            return False
        prev = own
    return True


def _verify(connection: sqlite3.Connection, engagement_id: str) -> str | None:
    """The first failing check's detail, or None."""
    schema = connection.execute("SELECT type, name, tbl_name, sql FROM sqlite_master").fetchall()
    if len(schema) != len(EXPECTED_SCHEMA) or set(schema) != EXPECTED_SCHEMA:
        return "schema"
    meta = connection.execute("SELECT schema_version, engagement_id FROM meta").fetchall()
    if len(meta) != 1:
        return "meta"
    if type(meta[0][0]) is not int or meta[0][0] not in KNOWN_VERSIONS:
        return "schema_version"
    if meta[0][1] != engagement_id:
        return "engagement"
    rows = connection.execute(f"SELECT {_COLUMNS} FROM events ORDER BY seq").fetchall()
    if [row[0] for row in rows] != list(range(1, len(rows) + 1)):
        return "sequence"
    return None if _chain_ok(rows) else "chain"


class LogReader:
    """A verified, read-only view. It has no `append`: for `verify` and a partner."""

    def __init__(self, connection: sqlite3.Connection, engagement_id: str, clock: Clock):
        self._conn = connection
        self._clock = clock
        self.engagement_id = engagement_id
        self.meta = Meta(
            *connection.execute("SELECT schema_version, engagement_id FROM meta").fetchone()
        )

    def _fetch(self, sql: str) -> list[tuple]:
        rows, failed = [], False
        try:
            rows = self._conn.execute(sql).fetchall()
        except sqlite3.Error:
            failed = True
        if failed:
            raise AgentAborted(Reason.EVENT_LOG_UNREADABLE)
        return rows

    def events(self) -> list[Event]:
        rows = self._fetch(f"SELECT {_COLUMNS} FROM events ORDER BY seq")
        return [
            Event(
                row[0],
                row[1],
                row[2],
                Actor(row[3]),
                row[4],
                row[5],
                json.loads(row[6]),
                row[7],
                row[8],
                row[9],
                row[10],
            )  # fmt: skip
            for row in rows
        ]

    def head(self) -> int:
        return self._fetch("SELECT COALESCE(MAX(seq), 0) FROM events")[0][0]

    def spec_sha256(self, name: str = SPEC_NAME) -> str | None:
        """The SHA-256 of the engagement's `spec.md`, or of the `name` given, or None if the file
        is absent or unreadable. The file is read only to be hashed (ADR 0073)."""
        path = run_folder(self.engagement_id) / name
        try:
            data = path.read_bytes()
        except OSError:
            return None
        return hashlib.sha256(data).hexdigest()

    def close(self) -> None:
        self._conn.close()


class Log(LogReader):
    def write_spec(self, text: str, name: str = SPEC_NAME) -> tuple[str, int]:
        """The one place a file is written (ADR 0056): `spec.md`, or a stopped engagement's
        `stopped.md` (ADR 0080), in the engagement's folder, as UTF-8 bytes (no newline
        translation, so the hash is of what is on disk). It goes through a temporary file and
        `os.replace`, so a reader never sees half a file. Returns the SHA-256 and the size of the
        bytes. A write that fails is `spec_write_failed`, or `stopped_write_failed`, with no path.
        shortcut: a failed write can leave `<name>.tmp` behind (the next write replaces it), and
        two resumes at once would share it; one owner uses one terminal, so a unique name is due
        with MCP."""
        data, failed = b"", False
        try:
            data = text.encode("utf-8")
        except UnicodeEncodeError:
            failed = True  # a lone surrogate: `spec_md` replaces them, so this is a bug or a plant
        if failed:
            raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
        folder = run_folder(self.engagement_id)
        temporary = folder / f"{name}.tmp"
        try:
            temporary.write_bytes(data)
            os.replace(temporary, folder / name)
        except OSError:
            failed = True
        if failed:
            code = Reason.SPEC_WRITE_FAILED if name == SPEC_NAME else Reason.STOPPED_WRITE_FAILED
            raise AgentAborted(code)
        return hashlib.sha256(data).hexdigest(), len(data)

    def append(
        self,
        event_id: str,
        base_seq: int,
        actor: Actor,
        kind: str,
        payload: BaseModel,
        respondent_id: str | None = None,
    ) -> int:
        """Record one event and return its seq, in one `BEGIN IMMEDIATE` transaction.

        The same `event_id` with the same (actor, kind, payload) is a no-op that returns the
        existing seq, checked before the base. A different triple aborts `event_id_conflict`; a
        `base_seq` that isn't the head is refused `proposal_stale`."""
        actor = Actor(actor)
        if respondent_id is not None and not isinstance(respondent_id, str):
            raise ValueError("a respondent ID is text")  # a caller bug, not a log fault
        text, sha = _encode(payload)
        seq, failure, failed = 0, None, False
        try:
            with self._transaction():
                known = self._conn.execute(
                    "SELECT seq, actor, kind, payload_sha256 FROM events WHERE event_id = ?",
                    (event_id,),
                ).fetchone()
                head = self._conn.execute(
                    "SELECT seq, hash FROM events ORDER BY seq DESC LIMIT 1"
                ).fetchone() or (0, GENESIS)
                if known is not None:
                    seq = known[0]
                    if known[1:] != (actor.value, kind, sha):
                        failure = Reason.EVENT_ID_CONFLICT
                elif base_seq != head[0]:
                    failure = Reason.PROPOSAL_STALE
                else:
                    event = (event_id, actor, kind, text, sha, respondent_id)
                    seq = _insert(self._conn, self._clock, head, event)
        except sqlite3.Error:
            failed = True
        if failed:
            raise AgentAborted(Reason.EVENT_LOG_UNREADABLE)
        if failure is Reason.PROPOSAL_STALE:
            raise AgentRefused(failure)
        if failure is not None:
            raise AgentAborted(failure)
        return seq

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._conn.execute("COMMIT")
        except BaseException:
            if self._conn.in_transaction:  # a failed COMMIT leaves it open
                self._conn.execute("ROLLBACK")
            raise


def _create(
    connection: sqlite3.Connection, engagement_id: str, clock: Clock, first: First | None
) -> None:
    """The schema, `meta` and, if given, the first event, in one transaction: an interrupt leaves
    no engagement without its first event (ADR 0058). The caller closes the connection, which
    rolls an open transaction back."""
    connection.execute("BEGIN IMMEDIATE")
    for statement in (_META, _EVENTS, *(sql for _, sql in _TRIGGERS.values())):
        connection.execute(statement)
    connection.execute("INSERT INTO meta VALUES (?, ?)", (SCHEMA_VERSION, engagement_id))
    if first is not None:
        event_id, actor, kind, payload = first
        text, sha = _encode(payload)
        _insert(connection, clock, (0, GENESIS), (event_id, Actor(actor), kind, text, sha, None))
    connection.execute("COMMIT")


@overload
def open_log(
    engagement_id: str, mode: Literal["ro"], clock: Clock = ..., first: None = ...
) -> LogReader: ...
@overload
def open_log(
    engagement_id: str, mode: Literal["rwc", "rw"], clock: Clock = ..., first: First | None = ...
) -> Log: ...
def open_log(
    engagement_id: str, mode: Mode, clock: Clock = utc_now, first: First | None = None
) -> LogReader | Log:
    """Open and verify an engagement's log; the one place a SQLite connection is made.

    `rwc` starts it (a fresh folder, no `index/`), `rw` resumes, `ro` reads (`verify`, a partner).
    With `first`, `rwc` writes that event in the same transaction as the schema.
    The handle is checked before any path is built; a handle with no log is
    `engagement_unknown`; any other failure to open or read is `event_log_unreadable`. The run
    folder's own codes (`run_exists`, `run_dir_forbidden`, `run_dir_failed`) pass through as
    `RagRefused` and `RagAborted`. A failed start leaves its folder, so that handle is spent."""
    if not ENGAGEMENT_ID.fullmatch(engagement_id):
        raise AgentAborted(Reason.ENGAGEMENT_ID_MALFORMED)
    if first is not None and mode != "rwc":
        raise ValueError("a first event goes with `rwc` only")  # a caller bug, never data
    if mode == "rwc":
        folder = create_run_dir(engagement_id, index=False)
    else:
        folder = run_folder(engagement_id)
        if not (folder / DB_NAME).is_file():
            raise AgentAborted(Reason.ENGAGEMENT_UNKNOWN)
    uri = Path(os.path.abspath(folder / DB_NAME)).as_uri() + f"?mode={mode}"
    connection, detail, failed = None, None, False
    try:
        connection = sqlite3.connect(uri, uri=True, isolation_level=None)
        connection.execute("PRAGMA trusted_schema=OFF")
        if mode == "rwc":
            _create(connection, engagement_id, clock, first)
        detail = _verify(connection, engagement_id)
    except (sqlite3.Error, UnicodeDecodeError):  # damage can leave SQLite's error text not UTF-8
        failed = True
    except BaseException:
        if connection is not None:
            connection.close()  # Windows keeps the file locked otherwise
        raise
    if failed or detail is not None:
        if connection is not None:
            connection.close()
        if failed:
            raise AgentAborted(Reason.EVENT_LOG_UNREADABLE)
        raise AgentAborted(Reason.EVENT_LOG_CORRUPT, detail)
    assert connection is not None
    return (
        LogReader(connection, engagement_id, clock)
        if mode == "ro"
        else Log(connection, engagement_id, clock)
    )
