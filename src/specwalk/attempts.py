"""Append-only attempt log: one start and one outcome entry per command run.

Entries hold only fixed codes, IDs and counts, never response or exception text.
"""

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from specwalk.clock import Clock, iso_z
from specwalk.github import TransportError, TransportTimeout


class Command(StrEnum):
    STAGE_A_SETUP = "stage-a-setup"
    STAGE_A_PLATFORMS = "stage-a-platforms"
    STAGE_A_EMBEDDING = "stage-a-embedding"
    COLLECT_METADATA = "collect-metadata"
    COLLECT_TEXT = "collect-text"
    COLLECT_RESERVE = "collect-reserve"
    TUNE_DRAW = "tune-draw"
    TUNE_LABEL = "tune-label"


@dataclass(frozen=True)
class Allowed:
    """What a command may record: its phases, windows and count keys (ADR-0019)."""

    phases: frozenset[str]
    windows: frozenset[str]
    counts: frozenset[str]


COMMANDS: dict[Command, Allowed] = {
    Command.STAGE_A_SETUP: Allowed(frozenset(), frozenset(), frozenset()),
    Command.STAGE_A_PLATFORMS: Allowed(frozenset(), frozenset(), frozenset()),
    Command.STAGE_A_EMBEDDING: Allowed(frozenset(), frozenset(), frozenset()),
    Command.COLLECT_METADATA: Allowed(
        frozenset({"metadata"}),
        frozenset({"development"}),
        # ADR 0034; listed_so_far and probe_mode record how far an aborted listing got (#77);
        # search_in_category, the search hits checked against the listing (ADR 0037)
        frozenset(
            {
                "listed",
                "bots",
                "fetched",
                "crossed",
                "listed_so_far",
                "probe_mode",
                "search_in_category",
            }
        ),
    ),
    Command.COLLECT_TEXT: Allowed(
        frozenset({"text"}),
        frozenset({"development"}),
        # Phase 2: one count per case outcome (the exclusion keys are eligibility.Exclusion's
        # values, pinned by a test), then the texts and replies kept or dropped.
        frozenset(
            {
                "discussions",
                "eligible",
                "texts",
                "reserved",
                "replies_dropped",
                "no_current_answer",
                "null_actor_or_missing_timestamp",
                "answer_at_or_after_end",
                "answerer_or_chooser_not_on_roster",
                "question_author_on_roster_bot_or_deleted",
                "question_or_answer_after_end",
                "locked_spam_or_off_topic",
                "deleted_since_metadata",
                "answer_changed_since_metadata",
            }
        ),
    ),
    # The P1a reserve step (#104): membership counts only, never IDs.
    Command.COLLECT_RESERVE: Allowed(
        frozenset({"reserve"}),
        frozenset({"development"}),
        frozenset({"discussions", "metadata_eligible", "reserved", "not_reserved"}),
    ),
    # Duplicate tuning (#120, ADR 0049): counts only, never IDs or scores.
    Command.TUNE_DRAW: Allowed(
        frozenset({"tuning"}), frozenset({"development"}), frozenset({"pool", "pairs", "drawn"})
    ),
    Command.TUNE_LABEL: Allowed(
        frozenset({"pair-label"}), frozenset({"development"}), frozenset({"labelled", "remaining"})
    ),
}


class Reason(StrEnum):
    WINDOW_GUARD = "window_guard"
    CORPUS_READINGS_DISAGREE = "corpus_readings_disagree"
    CORPUS_NOT_PINNED = "corpus_not_pinned"
    CORPUS_COMMIT_NOT_FOUND = "corpus_commit_not_found"
    CORPUS_DATE_TIE = "corpus_date_tie"
    CORPUS_HISTORY_INCOMPLETE = "corpus_history_incomplete"
    COMMIT_ID_MALFORMED = "commit_id_malformed"
    PAGER_INVALID = "pager_invalid"
    SEARCH_CAP_REACHED = "search_cap_reached"
    SEARCH_INCOMPLETE = "search_incomplete"
    SEARCH_BOUNDARY_VIOLATION = "search_boundary_violation"
    SEARCH_WORK_LIMIT = "search_work_limit"
    SEARCH_RESPONSE_INVALID = "search_response_invalid"
    SEARCH_SPLIT_MISMATCH = "search_split_mismatch"
    SEARCH_ID_CONFLICT = "search_id_conflict"
    LISTING_RESPONSE_INVALID = "listing_response_invalid"
    LISTING_BOUNDARY_CROSSED = "listing_boundary_crossed"
    LISTING_UNSTABLE = "listing_unstable"
    LISTING_WORK_LIMIT = "listing_work_limit"
    LISTING_INCOMPLETE = "listing_incomplete"
    LISTING_RECONCILIATION = "listing_reconciliation"
    METADATA_NODE_INVALID = "metadata_node_invalid"
    METADATA_OUT_OF_WINDOW = "metadata_out_of_window"
    METADATA_INCOMPLETE = "metadata_incomplete"
    METADATA_WORK_LIMIT = "metadata_work_limit"
    METADATA_RESPONSE_INVALID = "metadata_response_invalid"
    METADATA_ACTOR_INVALID = "metadata_actor_invalid"
    METADATA_ID_CONFLICT = "metadata_id_conflict"
    IDENTITIES_CORPUS_MISMATCH = "identities_corpus_mismatch"
    IDENTITIES_IDS_INVALID = "identities_ids_invalid"
    IDENTITIES_ROSTER_INVALID = "identities_roster_invalid"
    IDENTITIES_MALFORMED = "identities_malformed"
    BOTS_INVALID = "bots_invalid"
    METADATA_RAW_UNBOUND = "metadata_raw_unbound"
    RESERVE_UNBOUND = "reserve_unbound"
    TEXT_OUTSIDE_TIME_RULE = "text_outside_time_rule"
    TEXT_NODE_INVALID = "text_node_invalid"
    COLLECTION_COUNT_MISMATCH = "collection_count_mismatch"
    WORKTREE_DIRTY = "worktree_dirty"
    CATEGORY_NOT_UNIQUE = "category_not_unique"
    LEGACY_NODE_ID = "legacy_node_id"
    ROSTER_NOT_FOUND = "roster_not_found"
    ROSTER_UNPARSEABLE = "roster_unparseable"
    ROSTER_UNRESOLVED = "roster_unresolved"
    ROSTER_LOGIN_MALFORMED = "roster_login_malformed"
    TIMESTAMP_MISSING = "timestamp_missing"
    TIMESTAMP_NOT_FIRST = "timestamp_not_first"
    TIMESTAMP_HISTORY_MISMATCH = "timestamp_history_mismatch"
    TIMESTAMPS_INCOMPLETE = "timestamps_incomplete"
    TIMESTAMPS_WORK_LIMIT = "timestamps_work_limit"
    LOCAL_HISTORY_INCOMPLETE = "local_history_incomplete"
    SETUP_NOT_FROZEN = "setup_not_frozen"
    PLATFORM_FORM_UNPARSEABLE = "platform_form_unparseable"
    PLATFORM_OVERRIDE_INVALID = "platform_override_invalid"
    PLATFORM_UNMAPPED = "platform_unmapped"
    # the version and platform parser (#172, ADR 0063): all aborts
    VERSION_INPUTS_INVALID = "version_inputs_invalid"
    PLATFORM_TABLE_INVALID = "platform_table_invalid"
    FORM_HEADING_UNMATCHED = "form_heading_unmatched"
    # the sample-size gates (#174, ADR 0068): three refusals and the abort
    DEVELOPMENT_MINIMUM_NOT_MET = "development_minimum_not_met"
    JUDGEABILITY_GATE_NOT_MET = "judgeability_gate_not_met"
    HOLDOUT_MINIMUM_NOT_MET = "holdout_minimum_not_met"
    GATE_INPUT_INVALID = "gate_input_invalid"
    MODEL_DIR_NOT_EMPTY = "model_dir_not_empty"
    EMBEDDING_NO_WEIGHTS = "embedding_no_weights"
    EMBEDDING_DIGEST_MISMATCH = "embedding_digest_mismatch"
    TRANSPORT_ERROR = "transport_error"
    TRANSPORT_TIMEOUT = "transport_timeout"
    UNEXPECTED_ERROR = "unexpected_error"
    INTERRUPTED = "interrupted"
    TUNING_PAIRS_INSUFFICIENT = "tuning_pairs_insufficient"
    LABEL_NOT_INTERACTIVE = "label_not_interactive"
    TUNING_INPUT_UNBOUND = "tuning_input_unbound"
    TUNING_RECORD_INVALID = "tuning_record_invalid"
    TUNING_EMBEDDING_INVALID = "tuning_embedding_invalid"
    TUNING_COUNT_MISMATCH = "tuning_count_mismatch"
    TUNING_DRAW_UNBOUND = "tuning_draw_unbound"
    TUNING_LABELS_INVALID = "tuning_labels_invalid"
    # the real embedder (#122, ADR 0051): all aborts, none a rule judging complete data
    EMBEDDING_FILES_UNBOUND = "embedding_files_unbound"
    EMBEDDING_CONFIG_UNEXPECTED = "embedding_config_unexpected"
    EMBEDDING_OUTPUT_INVALID = "embedding_output_invalid"
    EMBEDDING_RUNTIME_FAILED = "embedding_runtime_failed"  # the ONNX runtime raised (#150)


class Detail(StrEnum):
    """Which check failed, when the reason alone doesn't say (ADR-0016 to ADR-0019)."""

    HEAD_MISSING = "head_missing"
    PARENT_MISSING = "parent_missing"
    PARENTS_TRUNCATED = "parents_truncated"
    DUPLICATE_CONFLICT = "duplicate_conflict"
    UNREACHABLE_COMMIT = "unreachable_commit"
    BAD_PAGER = "bad_pager"
    BAD_HAS_NEXT_PAGE = "bad_has_next_page"
    BAD_CURSOR = "bad_cursor"
    CONNECTION_CHANGED = "connection_changed"
    COUNT_CHANGED = "count_changed"
    MISSING_ROW = "missing_row"
    EXTRA_ROW = "extra_row"
    DIGEST_MISMATCH = "digest_mismatch"
    COMMIT_OUTSIDE_RUN = "commit_outside_run"
    OUT_OF_ORDER = "out_of_order"
    SHALLOW_REPOSITORY = "shallow_repository"
    STAGE_A_NOT_ON_FIRST_PARENT = "stage_a_not_on_first_parent"
    PREREG_MISSING = "prereg_missing"
    PARTIAL_CLONE = "partial_clone"
    TIME_CONFLICT = "time_conflict"
    LEAF_OVERLAP = "leaf_overlap"
    CHILDREN_EXCEED = "children_exceed"
    CHILDREN_SHORT = "children_short"
    ID_MISSING = "id_missing"
    ORDER_DECREASED = "order_decreased"
    PROBE_MISMATCH = "probe_mismatch"
    DUPLICATE_ID = "duplicate_id"
    CATEGORY_CHANGED = "category_changed"
    PREMATURE_END = "premature_end"
    TIME_MISMATCH = "time_mismatch"
    ROSTER_MISSING = "roster_missing"
    ROSTER_MALFORMED = "roster_malformed"
    ROSTER_DUPLICATE_ID = "roster_duplicate_id"
    ROSTER_SIZE = "roster_size"
    BOTS_MALFORMED = "bots_malformed"
    USER_ADDITIONS_NOT_EMPTY = "user_additions_not_empty"
    ATTEMPT_MALFORMED = "attempt_malformed"
    CORPUS_MISMATCH = "corpus_mismatch"
    RAW_FILE_MISSING = "raw_file_missing"
    PHASE1_MANIFEST_DIFFERS = "phase1_manifest_differs"
    RAW_COUNT_DIFFERS = "raw_count_differs"
    RAW_BOTS_DIFFER = "raw_bots_differ"
    RAW_CATEGORY_DIFFERS = "raw_category_differs"
    RAW_DUPLICATE_ID = "raw_duplicate_id"
    VERSION_INPUTS_MALFORMED = "version_inputs_malformed"
    VERSION_INPUTS_CORPUS_DIFFERS = "version_inputs_corpus_differs"
    FORM_HEADINGS_INVALID = "form_headings_invalid"
    RELEASE_TAGS_INVALID = "release_tags_invalid"
    RELEASE_TAGS_ONE_SIDED = "release_tags_one_sided"
    VERSION_HEADING_UNMATCHED = "version_heading_unmatched"
    PLATFORM_HEADING_UNMATCHED = "platform_heading_unmatched"
    GATE_CASES_DIFFER = "gate_cases_differ"
    JUDGEMENTS_INVALID = "judgements_invalid"
    RESERVE_MALFORMED = "reserve_malformed"
    SEED_DIFFERS = "seed_differs"
    RESERVE_INPUT_DIFFERS = "reserve_input_differs"
    RESERVE_COUNTS_DIFFER = "reserve_counts_differ"
    RESERVE_IDS_DIFFER = "reserve_ids_differ"
    TEXT_MANIFEST_MALFORMED = "text_manifest_malformed"
    POOL_FILE_MISSING = "pool_file_missing"
    POOL_FILE_DIFFERS = "pool_file_differs"
    POOL_COUNT_DIFFERS = "pool_count_differs"
    RESERVED_IN_POOL = "reserved_in_pool"
    EMBEDDING_MALFORMED = "embedding_malformed"
    DRAW_MANIFEST_MALFORMED = "draw_manifest_malformed"
    DRAW_FILE_MISSING = "draw_file_missing"
    DRAW_FILE_DIFFERS = "draw_file_differs"
    DRAW_PAIRS_INVALID = "draw_pairs_invalid"
    RESERVED_IN_DRAW = "reserved_in_draw"
    EMBEDDING_RECORD_MALFORMED = "embedding_record_malformed"
    MODEL_NAME_DIFFERS = "model_name_differs"
    MODEL_FILE_MISSING = "model_file_missing"
    MODEL_FILE_DIFFERS = "model_file_differs"
    CONFIG_MALFORMED = "config_malformed"
    POOLING_NOT_CLS = "pooling_not_cls"
    MAX_LENGTH_DIFFERS = "max_length_differs"
    PROMPT_PRESENT = "prompt_present"
    INPUTS_UNEXPECTED = "inputs_unexpected"
    OUTPUT_UNEXPECTED = "output_unexpected"
    CLS_TOKEN_MISSING = "cls_token_missing"
    TOKEN_IDS_UNEXPECTED = "token_ids_unexpected"
    HIDDEN_STATE_INVALID = "hidden_state_invalid"
    CLS_VECTOR_INVALID = "cls_vector_invalid"
    SESSION_LOAD_FAILED = "session_load_failed"
    INFERENCE_FAILED = "inference_failed"


# The details each reason may carry; every other reason carries none (ADR-0019).
DETAILS: dict[Reason, frozenset[Detail]] = {
    Reason.CORPUS_HISTORY_INCOMPLETE: frozenset(
        {
            Detail.HEAD_MISSING,
            Detail.PARENT_MISSING,
            Detail.PARENTS_TRUNCATED,
            Detail.DUPLICATE_CONFLICT,
            Detail.UNREACHABLE_COMMIT,
            Detail.BAD_PAGER,
        }
    ),
    Reason.PAGER_INVALID: frozenset(
        {
            Detail.BAD_HAS_NEXT_PAGE,
            Detail.BAD_CURSOR,
            Detail.CONNECTION_CHANGED,
            Detail.COUNT_CHANGED,
        }
    ),
    Reason.TIMESTAMP_HISTORY_MISMATCH: frozenset(
        {
            Detail.MISSING_ROW,
            Detail.EXTRA_ROW,
            Detail.DIGEST_MISMATCH,
            Detail.COMMIT_OUTSIDE_RUN,
            Detail.OUT_OF_ORDER,
        }
    ),
    Reason.LOCAL_HISTORY_INCOMPLETE: frozenset(
        {
            Detail.SHALLOW_REPOSITORY,
            Detail.STAGE_A_NOT_ON_FIRST_PARENT,
            Detail.PREREG_MISSING,
            Detail.PARTIAL_CLONE,
        }
    ),
    Reason.VERSION_INPUTS_INVALID: frozenset(
        {
            Detail.VERSION_INPUTS_MALFORMED,
            Detail.VERSION_INPUTS_CORPUS_DIFFERS,
            Detail.FORM_HEADINGS_INVALID,
            Detail.RELEASE_TAGS_INVALID,
            Detail.RELEASE_TAGS_ONE_SIDED,
        }
    ),
    Reason.FORM_HEADING_UNMATCHED: frozenset(
        {Detail.VERSION_HEADING_UNMATCHED, Detail.PLATFORM_HEADING_UNMATCHED}
    ),
    Reason.GATE_INPUT_INVALID: frozenset({Detail.GATE_CASES_DIFFER, Detail.JUDGEMENTS_INVALID}),
    Reason.SEARCH_ID_CONFLICT: frozenset({Detail.TIME_CONFLICT, Detail.LEAF_OVERLAP}),
    Reason.SEARCH_SPLIT_MISMATCH: frozenset(
        {Detail.CHILDREN_EXCEED, Detail.CHILDREN_SHORT, Detail.ID_MISSING}
    ),
    Reason.LISTING_UNSTABLE: frozenset(
        {
            Detail.ORDER_DECREASED,
            Detail.PROBE_MISMATCH,
            Detail.DUPLICATE_ID,
            Detail.CATEGORY_CHANGED,
            Detail.PREMATURE_END,
            Detail.TIME_MISMATCH,
        }
    ),
    Reason.IDENTITIES_ROSTER_INVALID: frozenset(
        {
            Detail.ROSTER_MISSING,
            Detail.ROSTER_MALFORMED,
            Detail.ROSTER_DUPLICATE_ID,
            Detail.ROSTER_SIZE,
        }
    ),
    Reason.BOTS_INVALID: frozenset(
        {
            Detail.BOTS_MALFORMED,
            Detail.USER_ADDITIONS_NOT_EMPTY,
            Detail.ATTEMPT_MALFORMED,
            Detail.CORPUS_MISMATCH,
        }
    ),
    Reason.METADATA_RAW_UNBOUND: frozenset(
        {
            Detail.RAW_FILE_MISSING,
            Detail.PHASE1_MANIFEST_DIFFERS,
            Detail.RAW_COUNT_DIFFERS,
            Detail.RAW_BOTS_DIFFER,
            Detail.RAW_CATEGORY_DIFFERS,
            Detail.RAW_DUPLICATE_ID,
        }
    ),
    Reason.RESERVE_UNBOUND: frozenset(
        {
            Detail.RESERVE_MALFORMED,
            Detail.SEED_DIFFERS,
            Detail.RESERVE_INPUT_DIFFERS,
            Detail.RESERVE_COUNTS_DIFFER,
            Detail.RESERVE_IDS_DIFFER,
        }
    ),
    Reason.TUNING_INPUT_UNBOUND: frozenset(
        {
            Detail.TEXT_MANIFEST_MALFORMED,
            Detail.POOL_FILE_MISSING,
            Detail.POOL_FILE_DIFFERS,
            Detail.POOL_COUNT_DIFFERS,
            Detail.RESERVED_IN_POOL,
            Detail.EMBEDDING_MALFORMED,
        }
    ),
    Reason.TUNING_DRAW_UNBOUND: frozenset(
        {
            Detail.DRAW_MANIFEST_MALFORMED,
            Detail.DRAW_FILE_MISSING,
            Detail.DRAW_FILE_DIFFERS,
            Detail.DRAW_PAIRS_INVALID,
            Detail.RESERVED_IN_DRAW,
        }
    ),
    Reason.EMBEDDING_FILES_UNBOUND: frozenset(
        {
            Detail.EMBEDDING_RECORD_MALFORMED,
            Detail.MODEL_NAME_DIFFERS,
            Detail.MODEL_FILE_MISSING,
            Detail.MODEL_FILE_DIFFERS,
        }
    ),
    Reason.EMBEDDING_CONFIG_UNEXPECTED: frozenset(
        {
            Detail.CONFIG_MALFORMED,
            Detail.POOLING_NOT_CLS,
            Detail.MAX_LENGTH_DIFFERS,
            Detail.PROMPT_PRESENT,
            Detail.INPUTS_UNEXPECTED,
            Detail.OUTPUT_UNEXPECTED,
            Detail.CLS_TOKEN_MISSING,
            Detail.TOKEN_IDS_UNEXPECTED,
        }
    ),
    Reason.EMBEDDING_OUTPUT_INVALID: frozenset(
        {Detail.HIDDEN_STATE_INVALID, Detail.CLS_VECTOR_INVALID}
    ),
    Reason.EMBEDDING_RUNTIME_FAILED: frozenset(
        {Detail.SESSION_LOAD_FAILED, Detail.INFERENCE_FAILED}
    ),
}


# The reasons a refusal may carry: the classification as raised today (ADR 0039); every
# other reason is an abort's. Reclassifying one is an owner decision.
REFUSALS = frozenset(
    {
        Reason.WINDOW_GUARD,
        Reason.WORKTREE_DIRTY,
        Reason.CORPUS_READINGS_DISAGREE,
        Reason.CORPUS_NOT_PINNED,
        Reason.CORPUS_COMMIT_NOT_FOUND,
        Reason.CORPUS_DATE_TIE,
        Reason.CATEGORY_NOT_UNIQUE,
        Reason.LEGACY_NODE_ID,
        Reason.ROSTER_NOT_FOUND,
        Reason.ROSTER_UNPARSEABLE,
        Reason.ROSTER_UNRESOLVED,
        Reason.TIMESTAMP_MISSING,
        Reason.TIMESTAMP_NOT_FIRST,
        Reason.TIMESTAMP_HISTORY_MISMATCH,
        Reason.SETUP_NOT_FROZEN,
        Reason.PLATFORM_FORM_UNPARSEABLE,
        Reason.PLATFORM_OVERRIDE_INVALID,
        Reason.PLATFORM_UNMAPPED,
        Reason.DEVELOPMENT_MINIMUM_NOT_MET,
        Reason.JUDGEABILITY_GATE_NOT_MET,
        Reason.HOLDOUT_MINIMUM_NOT_MET,
        Reason.MODEL_DIR_NOT_EMPTY,
        Reason.EMBEDDING_NO_WEIGHTS,
        Reason.LISTING_RECONCILIATION,
        Reason.TUNING_PAIRS_INSUFFICIENT,
        Reason.LABEL_NOT_INTERACTIVE,
    }
)


def _checked(
    reason: Reason, detail: Detail | None, *, refusal: bool
) -> tuple[Reason, Detail | None]:
    # Membership checks with fixed messages: an Enum lookup error would echo the value.
    if reason not in list(Reason):
        raise ValueError("unknown reason")
    reason = Reason(reason)
    if (reason in REFUSALS) != refusal:
        raise ValueError("reason not allowed for this outcome")
    if detail is None:
        return reason, None
    if detail not in DETAILS.get(reason, frozenset()):
        raise ValueError("detail not allowed for this reason")
    return reason, Detail(detail)


class Refused(Exception):
    """A deliberate refusal; the reason is a fixed code."""

    def __init__(self, reason: Reason, detail: Detail | None = None):
        self.reason, self.detail = _checked(reason, detail, refusal=True)
        super().__init__(self.reason.value)


class Aborted(Exception):
    """A failure a check detected (not a rule firing); the reason is a fixed code."""

    def __init__(self, reason: Reason, detail: Detail | None = None):
        self.reason, self.detail = _checked(reason, detail, refusal=False)
        super().__init__(self.reason.value)


@dataclass
class Run:
    id: str
    counts: dict[str, int] = field(default_factory=dict)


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
    command: Command,
    *,
    phase: str | None = None,
    window: str | None = None,
) -> Iterator[Run]:
    # Membership checks with fixed messages: an Enum lookup error would echo the value.
    allowed = COMMANDS.get(command)
    if allowed is None:
        raise ValueError("unknown attempt command")
    if phase is not None and phase not in allowed.phases:
        raise ValueError("phase not allowed for this command")
    if window is not None and window not in allowed.windows:
        raise ValueError("window not allowed for this command")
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
        _require_counts(run.counts, allowed)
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
                # An aborted run keeps its counts so far (#66), only if every one is allowed; so
                # does a refusal that judged a count (ADR 0034).
                "counts": run.counts
                if (outcome != "refused" or reason in _REFUSALS_WITH_COUNTS)
                and _counts_allowed(run.counts, allowed)
                else {},
            },
        )


# Never the holdout minimum: before labels are locked, section 9 allows only its pass or fail.
_REFUSALS_WITH_COUNTS = frozenset(
    {
        Reason.LISTING_RECONCILIATION,
        Reason.TUNING_PAIRS_INSUFFICIENT,
        Reason.DEVELOPMENT_MINIMUM_NOT_MET,
        Reason.JUDGEABILITY_GATE_NOT_MET,
    }
)


def require_counts(command: Command, counts: object) -> None:
    """Fails unless `counts` are the command's permitted keys with integer values. A command
    calls it before writing any file, so a bad count leaves nothing behind (#85, ADR 0039)."""
    _require_counts(counts, COMMANDS[command])


def _require_counts(counts: object, allowed: Allowed) -> None:
    if not _counts_allowed(counts, allowed):
        raise ValueError("attempt log counts must be the command's keys, with integer values")


def _counts_allowed(counts: object, allowed: Allowed) -> bool:
    # Runs in the finally block too, so it must not raise: the outcome line is always written.
    return isinstance(counts, dict) and all(
        key in allowed.counts and type(n) is int for key, n in counts.items()
    )
