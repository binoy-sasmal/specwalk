"""Reason codes and errors of the agents package (ADR 0050).

Every message is a fixed `code` or `code:detail` from a closed map, never a path, an answer, a
model output or corpus text. Raise outside any `except`, so nothing hangs off `__context__`."""

from collections.abc import Mapping
from enum import StrEnum

from specwalk.rag.config import STRICT, canonical_json, validated

__all__ = [
    "DETAILS",
    "STRICT",
    "AgentAborted",
    "AgentRefused",
    "Reason",
    "canonical_json",
    "validated",
]


class Reason(StrEnum):
    # aborted: the log or a reference was incomplete or malformed (decision rule 1)
    EVENT_LOG_UNREADABLE = "event_log_unreadable"  # the file can't be opened or read as SQLite
    EVENT_LOG_CORRUPT = "event_log_corrupt"  # it opens, but verification on open fails
    EVENT_ID_CONFLICT = "event_id_conflict"  # one event_id, a different (actor, kind, payload)
    ENGAGEMENT_UNKNOWN = "engagement_unknown"  # a well-formed handle with no log
    ENGAGEMENT_ID_MALFORMED = "engagement_id_malformed"
    # refused: a rule judged complete data and said no
    PROPOSAL_STALE = "proposal_stale"  # the proposal was made against an older head


DETAILS: Mapping[Reason, frozenset[str]] = {
    Reason.EVENT_LOG_CORRUPT: frozenset(
        {"chain", "sequence", "schema", "schema_version", "engagement", "meta"}
    ),
}


class _AgentError(Exception):
    """The message is the fixed code, plus `:detail` where the map has one."""

    def __init__(self, reason: Reason, detail: str | None = None):
        allowed = DETAILS.get(reason)
        if (allowed is None) != (detail is None) or (allowed is not None and detail not in allowed):
            raise ValueError("a reason code and its detail disagree")  # a bug, never data
        super().__init__(reason.value if detail is None else f"{reason.value}:{detail}")
        self.reason = reason
        self.detail = detail


class AgentRefused(_AgentError):
    """A rule judged complete data and said no."""


class AgentAborted(_AgentError):
    """The data or environment was incomplete or malformed (decision rule 1)."""
