"""Reason codes and errors of the agents package (ADR 0050).

Every message is a fixed `code` or `code:detail` from a closed map, never a path, an answer, a
model output or corpus text. Raise outside any `except`, so nothing hangs off `__context__`.
It also holds the payload types a proposer and `state.py` share, which neither may import from
the other (the architecture test): one definition, so the two can't drift (ADR 0059)."""

from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from specwalk.rag.config import STRICT, canonical_json, validated

__all__ = [
    "DETAILS",
    "STRICT",
    "TOPICS",
    "Question",
    "Topic",
    "AgentAborted",
    "AgentRefused",
    "Reason",
    "canonical_json",
    "validated",
]


def _nonblank(text: str) -> str:
    if not text.strip():
        raise ValueError("blank")
    return text


# the interviewer's question, as proposed and as logged: 1 to 500 characters, not blank
Question = Annotated[str, Field(min_length=1, max_length=500), AfterValidator(_nonblank)]

# the topics a question can be filed under, and what each means: the prompt and the report use both
Topic = Literal["workflow", "baseline", "costly_error", "decision", "evidence", "other"]
TOPICS: Mapping[Topic, str] = {
    "workflow": "how the work is done today",
    "baseline": "how long, how often or how well it is done today",
    "costly_error": "the mistake that would do the most harm",
    "decision": "the build decision being considered",
    "evidence": "what would change the build decision",
    "other": "anything else",
}


class Reason(StrEnum):
    # aborted: the log or a reference was incomplete or malformed (decision rule 1)
    EVENT_LOG_UNREADABLE = "event_log_unreadable"  # the file can't be opened or read as SQLite
    # it opens, but verification on open fails, or a receipt's event is not in it (ADR 0074)
    EVENT_LOG_CORRUPT = "event_log_corrupt"
    EVENT_ID_CONFLICT = "event_id_conflict"  # one event_id, a different (actor, kind, payload)
    ENGAGEMENT_UNKNOWN = "engagement_unknown"  # a well-formed handle with no log
    ENGAGEMENT_ID_MALFORMED = "engagement_id_malformed"
    HEAD_MALFORMED = "head_malformed"  # a `--head` value that isn't `<seq>:<64 lowercase hex>`
    PROPOSAL_MALFORMED = "proposal_malformed"  # model output isn't JSON or fails its schema
    # a stored payload, kind or sequence fails the fold, or a logged decision (a charge, a size
    # stop, a repeated search, a draft's citations) contradicts the prompt the engine rebuilds on
    # resume (ADR 0059, ADR 0075), or a recorded measurement differs from the bench's measure of it
    # (ADR 0061), or the logged hash or size of `spec.md` is not what the re-render gives (ADR
    # 0073), or the recorded fingerprint holds a field this code doesn't know (ADR 0082)
    EVENT_MALFORMED = "event_malformed"
    # a resume or a verify under changes
    ENGAGEMENT_FINGERPRINT_MISMATCH = "engagement_fingerprint_mismatch"
    ANSWER_MALFORMED = "answer_malformed"  # the stakeholder's answer isn't 1..500 characters
    MODEL_CALL_UNEXPECTED = "model_call_unexpected"  # a non-LLM exception in the call window
    ANSWER_INPUT_CLOSED = "answer_input_closed"  # stdin hit EOF at the answer prompt
    SCOUT_INDEX_INVALID = "scout_index_invalid"  # the scout's index can't carry locators safely
    SPEC_WRITE_FAILED = "spec_write_failed"  # the engagement's folder is there, spec.md can't be
    SPEC_FILE_UNBOUND = "spec_file_unbound"  # spec.md on disk is not the file the log recorded
    STOPPED_WRITE_FAILED = "stopped_write_failed"  # stopped.md can't be written
    # stopped.md on disk is not what the log renders to
    STOPPED_FILE_UNBOUND = "stopped_file_unbound"
    # refused: a rule judged complete data and said no
    PROPOSAL_STALE = "proposal_stale"  # the proposal was made against an older head
    ENGAGEMENT_CLOSED = "engagement_closed"  # resume of a done or stopped engagement
    REQUEST_EMPTY = "request_empty"
    REQUEST_TOO_LARGE = "request_too_large"  # over 2000 characters
    STAKEHOLDER_NOT_INTERACTIVE = "stakeholder_not_interactive"  # stdin or stdout isn't a TTY
    # refused, recorded as `proposal_rejected` in the log and never raised (ADR 0054)
    PROVENANCE_UNSEEN = "provenance_unseen"  # a locator or search ID no earlier tool call made
    TOOL_BUDGET_EXHAUSTED = "tool_budget_exhausted"  # a tool proposal after tool_calls is spent
    # a search with the words of one whose results the prompt still showed (ADR 0075)
    SEARCH_REPEATED = "search_repeated"
    # refused, recorded as `proposal_rejected` and never raised (ADR 0055)
    INTERVENTION_UNSUPPORTED = "intervention_unsupported"  # a catalogue row that can't run in v0.1
    EXPERIMENT_INVALID = "experiment_invalid"  # a runnable row, a value that breaks its rule
    # refused, recorded as `proposal_rejected` and never raised (ADR 0056)
    # a spec draft cites a finding ID its prompt did not show (ADR 0059; ADR 0056: one the
    # report lacks, which is a subset)
    FINDING_UNKNOWN = "finding_unknown"
    # a spec draft cites an answer the interview doesn't hold (ADR 0078)
    ANSWER_UNKNOWN = "answer_unknown"


_SHAPE = frozenset({"unknown_field", "missing_field", "invalid_value"})
DETAILS: Mapping[Reason, frozenset[str]] = {
    Reason.EVENT_LOG_CORRUPT: frozenset(
        {"chain", "sequence", "schema", "schema_version", "engagement", "meta", "head"}
    ),
    # `unfinished`: the completion did not end with `stop`, or with a tool call where tools were
    # offered (ADR 0058, audit A04). `refused_output`: the provider refused it (ADR 0070)
    Reason.PROPOSAL_MALFORMED: _SHAPE | {"not_json", "unfinished", "refused_output"},
    Reason.EVENT_MALFORMED: _SHAPE,
    Reason.EXPERIMENT_INVALID: frozenset({"not_a_rise", "out_of_range", "not_one_difference"}),
    Reason.ENGAGEMENT_FINGERPRINT_MISMATCH: frozenset(
        {
            "corpus",
            "chunker",
            "scout_config",
            "render",
            "tools",
            "roles",
            "templates",
            "base_config",
            "embedder",
            "dev_questions",
        }
    ),
    Reason.SCOUT_INDEX_INVALID: frozenset({"locator_too_long", "locator_not_unique"}),
    Reason.ANSWER_MALFORMED: frozenset({"invalid_value"}),
    Reason.SPEC_FILE_UNBOUND: frozenset({"missing", "differs"}),
    Reason.STOPPED_FILE_UNBOUND: frozenset({"missing", "differs"}),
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
