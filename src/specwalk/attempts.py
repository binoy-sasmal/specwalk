"""Append-only attempt log: one start and one outcome entry per command run.

Entries hold only fixed codes, IDs and counts, never response or exception text.
"""

import json
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from specwalk.clock import Clock, iso_z
from specwalk.github import TransportError, TransportTimeout

_CODE = re.compile(r"[a-z0-9][a-z0-9_.-]*")


class Reason(StrEnum):
    WINDOW_GUARD = "window_guard"
    CORPUS_READINGS_DISAGREE = "corpus_readings_disagree"
    CORPUS_NOT_PINNED = "corpus_not_pinned"
    CORPUS_COMMIT_NOT_FOUND = "corpus_commit_not_found"
    CORPUS_DATE_TIE = "corpus_date_tie"
    CORPUS_HISTORY_INCOMPLETE = "corpus_history_incomplete"
    PAGER_INVALID = "pager_invalid"
    WORKTREE_DIRTY = "worktree_dirty"
    CATEGORY_NOT_UNIQUE = "category_not_unique"
    LEGACY_NODE_ID = "legacy_node_id"
    ROSTER_NOT_FOUND = "roster_not_found"
    ROSTER_UNPARSEABLE = "roster_unparseable"
    ROSTER_UNRESOLVED = "roster_unresolved"
    TIMESTAMP_MISSING = "timestamp_missing"
    TIMESTAMP_NOT_FIRST = "timestamp_not_first"
    TIMESTAMP_HISTORY_MISMATCH = "timestamp_history_mismatch"
    LOCAL_HISTORY_INCOMPLETE = "local_history_incomplete"
    TRANSPORT_ERROR = "transport_error"
    TRANSPORT_TIMEOUT = "transport_timeout"
    UNEXPECTED_ERROR = "unexpected_error"
    INTERRUPTED = "interrupted"


class Detail(StrEnum):
    """Which check failed, when the reason alone doesn't say (ADR-0016, ADR-0017, ADR-0018)."""

    # shortcut: which reason a detail belongs to is only grouped here, not checked, until #27.

    # corpus_history_incomplete
    HEAD_MISSING = "head_missing"
    PARENT_MISSING = "parent_missing"
    PARENTS_TRUNCATED = "parents_truncated"
    DUPLICATE_CONFLICT = "duplicate_conflict"
    UNREACHABLE_COMMIT = "unreachable_commit"
    BAD_PAGER = "bad_pager"
    # pager_invalid
    BAD_HAS_NEXT_PAGE = "bad_has_next_page"
    BAD_CURSOR = "bad_cursor"
    CONNECTION_CHANGED = "connection_changed"
    # timestamp_history_mismatch (a refusal)
    MISSING_ROW = "missing_row"
    EXTRA_ROW = "extra_row"
    DIGEST_MISMATCH = "digest_mismatch"
    COMMIT_OUTSIDE_RUN = "commit_outside_run"
    OUT_OF_ORDER = "out_of_order"
    # local_history_incomplete
    SHALLOW_REPOSITORY = "shallow_repository"
    STAGE_A_NOT_ON_FIRST_PARENT = "stage_a_not_on_first_parent"
    PREREG_MISSING = "prereg_missing"
    PARTIAL_CLONE = "partial_clone"


class Refused(Exception):
    """A deliberate refusal; the reason is a fixed code."""

    def __init__(self, reason: Reason, detail: Detail | None = None):
        self.reason = Reason(reason)
        self.detail = None if detail is None else Detail(detail)
        super().__init__(self.reason.value)


class Aborted(Exception):
    """A failure a check detected (not a rule firing); the reason is a fixed code."""

    def __init__(self, reason: Reason, detail: Detail | None = None):
        self.reason = Reason(reason)
        self.detail = None if detail is None else Detail(detail)
        super().__init__(self.reason.value)


@dataclass
class Run:
    id: str
    counts: dict[str, int] = field(default_factory=dict)


def _check_code(value: str | None) -> None:
    if value is not None and not _CODE.fullmatch(value):
        raise ValueError("attempt log values must be fixed codes")


def reason_for(error: BaseException) -> Reason:
    """The fixed code an aborted run records for an error."""
    if isinstance(error, Aborted):
        return error.reason
    if isinstance(error, TransportTimeout):
        return Reason.TRANSPORT_TIMEOUT
    if isinstance(error, TransportError):
        return Reason.TRANSPORT_ERROR
    if isinstance(error, KeyboardInterrupt):
        return Reason.INTERRUPTED
    return Reason.UNEXPECTED_ERROR


def _append(log: Path, entry: dict) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n"
    with log.open("ab") as f:  # binary append: never rewrites, no CRLF translation
        f.write(line.encode("utf-8"))


@contextmanager
def attempt(
    log: Path,
    clock: Clock,
    command: str,
    *,
    phase: str | None = None,
    window: str | None = None,
) -> Iterator[Run]:
    for value in (command, phase, window):
        _check_code(value)
    run = Run(id=uuid.uuid4().hex)
    _append(
        log,
        {
            "event": "start",
            "attempt": run.id,
            "at": iso_z(clock()),
            "command": command,
            "phase": phase,
            "window": window,
        },
    )
    outcome, reason, detail = "aborted", Reason.UNEXPECTED_ERROR, None
    try:
        yield run
        for key, count in run.counts.items():
            _check_code(key)
            if type(count) is not int:
                raise ValueError("attempt log counts must be integers")
        outcome, reason = "completed", None
    except Refused as refusal:
        outcome, reason, detail = "refused", refusal.reason, refusal.detail
        raise
    except BaseException as error:
        reason = reason_for(error)
        detail = error.detail if isinstance(error, Aborted) else None
        raise
    finally:
        _append(
            log,
            {
                "event": "outcome",
                "attempt": run.id,
                "at": iso_z(clock()),
                "outcome": outcome,
                "reason": reason,
                "detail": detail,
                "counts": run.counts if outcome == "completed" else {},
            },
        )
