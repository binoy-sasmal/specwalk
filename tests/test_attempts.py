import ast
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import assert_no_sentinel, exception_texts

import specwalk
from specwalk import attempts
from specwalk.attempts import Aborted, Allowed, Command, Detail, Reason, Refused, attempt
from specwalk.github import TransportError, TransportTimeout

T0 = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
SENTINEL = "SENTINEL-attempt-7f3a"


def clock():
    return T0


def read_entries(path):
    return [json.loads(line) for line in path.read_bytes().decode("utf-8").splitlines()]


SETUP = Command.STAGE_A_SETUP


@pytest.fixture
def synthetic_rules(monkeypatch):
    """Gives stage-a-setup a synthetic phase, window and count key; production allows none."""
    allowed = Allowed(phases=frozenset({"p1"}), windows=frozenset({"w1"}), counts=frozenset({"n"}))
    monkeypatch.setitem(attempts.COMMANDS, SETUP, allowed)


def test_completed_run_adds_start_and_outcome(tmp_path, synthetic_rules):
    log = tmp_path / "attempts.jsonl"
    with attempt(log, clock, SETUP, phase="p1", window="w1") as run:
        run.counts["n"] = 6

    start, outcome = read_entries(log)
    assert start == {
        "event": "start",
        "attempt": start["attempt"],
        "at": "2026-01-02T03:04:05Z",
        "command": "stage-a-setup",
        "phase": "p1",
        "window": "w1",
    }
    assert outcome == {
        "event": "outcome",
        "attempt": start["attempt"],
        "at": "2026-01-02T03:04:05Z",
        "outcome": "completed",
        "reason": None,
        "detail": None,
        "counts": {"n": 6},
    }


def test_start_entry_is_written_before_the_body_runs(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with attempt(log, clock, SETUP):
        assert [e["event"] for e in read_entries(log)] == ["start"]


def test_refused_run_records_fixed_reason_and_reraises(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(Refused):
        with attempt(log, clock, SETUP):
            raise Refused(Reason.WINDOW_GUARD)

    outcome = read_entries(log)[-1]
    assert (outcome["outcome"], outcome["reason"]) == ("refused", "window_guard")


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TransportError(1), "transport_error"),
        (TransportTimeout(), "transport_timeout"),
        (ValueError(SENTINEL), "unexpected_error"),
        (KeyboardInterrupt(), "interrupted"),
        (Aborted(Reason.CORPUS_HISTORY_INCOMPLETE), "corpus_history_incomplete"),
    ],
)
def test_aborted_run_records_fixed_reason_without_error_text(tmp_path, error, reason):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(type(error)):
        with attempt(log, clock, SETUP):
            raise error

    entries = read_entries(log)
    assert [e["event"] for e in entries] == ["start", "outcome"]
    assert (entries[1]["outcome"], entries[1]["reason"]) == ("aborted", reason)
    assert entries[1]["detail"] is None
    assert SENTINEL not in log.read_text(encoding="utf-8")


def test_aborted_run_records_which_check_failed(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(Aborted):
        with attempt(log, clock, SETUP):
            raise Aborted(Reason.CORPUS_HISTORY_INCOMPLETE, Detail.BAD_PAGER)

    outcome = read_entries(log)[-1]
    assert (outcome["reason"], outcome["detail"]) == ("corpus_history_incomplete", "bad_pager")


def test_refused_run_records_which_check_failed(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(Refused):
        with attempt(log, clock, SETUP):
            raise Refused(Reason.TIMESTAMP_HISTORY_MISMATCH, Detail.MISSING_ROW)

    outcome = read_entries(log)[-1]
    assert (outcome["outcome"], outcome["reason"], outcome["detail"]) == (
        "refused",
        "timestamp_history_mismatch",
        "missing_row",
    )


def test_detail_comes_from_a_closed_set():
    assert {d.value for d in Detail} == {
        "head_missing",
        "parent_missing",
        "parents_truncated",
        "duplicate_conflict",
        "unreachable_commit",
        "bad_pager",
        "bad_has_next_page",
        "bad_cursor",
        "connection_changed",
        "count_changed",
        "missing_row",
        "extra_row",
        "digest_mismatch",
        "commit_outside_run",
        "out_of_order",
        "shallow_repository",
        "stage_a_not_on_first_parent",
        "prereg_missing",
        "partial_clone",
        "time_conflict",
        "leaf_overlap",
        "children_exceed",
        "children_short",
        "id_missing",
        "order_decreased",
        "probe_mismatch",
        "duplicate_id",
        "category_changed",
        "premature_end",
        "time_mismatch",
        # phase 2 (ADR 0045)
        "roster_missing",
        "roster_malformed",
        "roster_duplicate_id",
        "roster_size",
        "bots_malformed",
        "user_additions_not_empty",
        "attempt_malformed",
        "corpus_mismatch",
        "raw_file_missing",
        "phase1_manifest_differs",
        "raw_count_differs",
        "raw_bots_differ",
        "raw_category_differs",
        "raw_duplicate_id",
        "reserve_malformed",
        "seed_differs",
        "reserve_input_differs",
        "reserve_counts_differ",
        "reserve_ids_differ",
        # duplicate tuning (ADR 0049)
        "text_manifest_malformed",
        "pool_file_missing",
        "pool_file_differs",
        "pool_count_differs",
        "reserved_in_pool",
        "embedding_malformed",
        "draw_manifest_malformed",
        "draw_file_missing",
        "draw_file_differs",
        "draw_pairs_invalid",
        "reserved_in_draw",
        # the real embedder (ADR 0051)
        "embedding_record_malformed",
        "model_name_differs",
        "model_file_missing",
        "model_file_differs",
        "config_malformed",
        "pooling_not_cls",
        "max_length_differs",
        "prompt_present",
        "inputs_unexpected",
        "output_unexpected",
        "cls_token_missing",
        "token_ids_unexpected",
        "hidden_state_invalid",
        "cls_vector_invalid",
        "version_inputs_malformed",
        "version_inputs_corpus_differs",
        "form_headings_invalid",
        "release_tags_invalid",
        "release_tags_one_sided",
        "version_heading_unmatched",
        "platform_heading_unmatched",
        "gate_cases_differ",
        "judgements_invalid",
        # the ONNX runtime's own failures (#150)
        "session_load_failed",
        "inference_failed",
    }
    with pytest.raises(ValueError):
        Aborted(Reason.CORPUS_HISTORY_INCOMPLETE, SENTINEL)  # pyright: ignore[reportArgumentType]
    with pytest.raises(ValueError) as info:
        Refused(Reason.TIMESTAMP_HISTORY_MISMATCH, SENTINEL)  # pyright: ignore[reportArgumentType]
    assert_no_sentinel(SENTINEL, exc=info.value)


def test_each_detail_belongs_to_exactly_one_reason():
    assert attempts.DETAILS == {
        Reason.CORPUS_HISTORY_INCOMPLETE: {
            Detail.HEAD_MISSING,
            Detail.PARENT_MISSING,
            Detail.PARENTS_TRUNCATED,
            Detail.DUPLICATE_CONFLICT,
            Detail.UNREACHABLE_COMMIT,
            Detail.BAD_PAGER,
        },
        Reason.PAGER_INVALID: {
            Detail.BAD_HAS_NEXT_PAGE,
            Detail.BAD_CURSOR,
            Detail.CONNECTION_CHANGED,
            Detail.COUNT_CHANGED,
        },
        Reason.TIMESTAMP_HISTORY_MISMATCH: {
            Detail.MISSING_ROW,
            Detail.EXTRA_ROW,
            Detail.DIGEST_MISMATCH,
            Detail.COMMIT_OUTSIDE_RUN,
            Detail.OUT_OF_ORDER,
        },
        Reason.LOCAL_HISTORY_INCOMPLETE: {
            Detail.SHALLOW_REPOSITORY,
            Detail.STAGE_A_NOT_ON_FIRST_PARENT,
            Detail.PREREG_MISSING,
            Detail.PARTIAL_CLONE,
        },
        Reason.VERSION_INPUTS_INVALID: {
            Detail.VERSION_INPUTS_MALFORMED,
            Detail.VERSION_INPUTS_CORPUS_DIFFERS,
            Detail.FORM_HEADINGS_INVALID,
            Detail.RELEASE_TAGS_INVALID,
            Detail.RELEASE_TAGS_ONE_SIDED,
        },
        Reason.FORM_HEADING_UNMATCHED: {
            Detail.VERSION_HEADING_UNMATCHED,
            Detail.PLATFORM_HEADING_UNMATCHED,
        },
        Reason.GATE_INPUT_INVALID: {Detail.GATE_CASES_DIFFER, Detail.JUDGEMENTS_INVALID},
        Reason.SEARCH_ID_CONFLICT: {Detail.TIME_CONFLICT, Detail.LEAF_OVERLAP},
        Reason.SEARCH_SPLIT_MISMATCH: {
            Detail.CHILDREN_EXCEED,
            Detail.CHILDREN_SHORT,
            Detail.ID_MISSING,
        },
        Reason.LISTING_UNSTABLE: {
            Detail.ORDER_DECREASED,
            Detail.PROBE_MISMATCH,
            Detail.DUPLICATE_ID,
            Detail.CATEGORY_CHANGED,
            Detail.PREMATURE_END,
            Detail.TIME_MISMATCH,
        },
        Reason.IDENTITIES_ROSTER_INVALID: {
            Detail.ROSTER_MISSING,
            Detail.ROSTER_MALFORMED,
            Detail.ROSTER_DUPLICATE_ID,
            Detail.ROSTER_SIZE,
        },
        Reason.BOTS_INVALID: {
            Detail.BOTS_MALFORMED,
            Detail.USER_ADDITIONS_NOT_EMPTY,
            Detail.ATTEMPT_MALFORMED,
            Detail.CORPUS_MISMATCH,
        },
        Reason.METADATA_RAW_UNBOUND: {
            Detail.RAW_FILE_MISSING,
            Detail.PHASE1_MANIFEST_DIFFERS,
            Detail.RAW_COUNT_DIFFERS,
            Detail.RAW_BOTS_DIFFER,
            Detail.RAW_CATEGORY_DIFFERS,
            Detail.RAW_DUPLICATE_ID,
        },
        Reason.RESERVE_UNBOUND: {
            Detail.RESERVE_MALFORMED,
            Detail.SEED_DIFFERS,
            Detail.RESERVE_INPUT_DIFFERS,
            Detail.RESERVE_COUNTS_DIFFER,
            Detail.RESERVE_IDS_DIFFER,
        },
        Reason.TUNING_INPUT_UNBOUND: {
            Detail.TEXT_MANIFEST_MALFORMED,
            Detail.POOL_FILE_MISSING,
            Detail.POOL_FILE_DIFFERS,
            Detail.POOL_COUNT_DIFFERS,
            Detail.RESERVED_IN_POOL,
            Detail.EMBEDDING_MALFORMED,
        },
        Reason.TUNING_DRAW_UNBOUND: {
            Detail.DRAW_MANIFEST_MALFORMED,
            Detail.DRAW_FILE_MISSING,
            Detail.DRAW_FILE_DIFFERS,
            Detail.DRAW_PAIRS_INVALID,
            Detail.RESERVED_IN_DRAW,
        },
        Reason.EMBEDDING_FILES_UNBOUND: {
            Detail.EMBEDDING_RECORD_MALFORMED,
            Detail.MODEL_NAME_DIFFERS,
            Detail.MODEL_FILE_MISSING,
            Detail.MODEL_FILE_DIFFERS,
        },
        Reason.EMBEDDING_CONFIG_UNEXPECTED: {
            Detail.CONFIG_MALFORMED,
            Detail.POOLING_NOT_CLS,
            Detail.MAX_LENGTH_DIFFERS,
            Detail.PROMPT_PRESENT,
            Detail.INPUTS_UNEXPECTED,
            Detail.OUTPUT_UNEXPECTED,
            Detail.CLS_TOKEN_MISSING,
            Detail.TOKEN_IDS_UNEXPECTED,
        },
        Reason.EMBEDDING_OUTPUT_INVALID: {
            Detail.HIDDEN_STATE_INVALID,
            Detail.CLS_VECTOR_INVALID,
        },
        Reason.EMBEDDING_RUNTIME_FAILED: {
            Detail.SESSION_LOAD_FAILED,
            Detail.INFERENCE_FAILED,
        },
    }


@pytest.mark.parametrize(
    ("error", "reason", "detail"),
    [
        (Aborted, Reason.PAGER_INVALID, Detail.HEAD_MISSING),
        (Aborted, Reason.CORPUS_HISTORY_INCOMPLETE, Detail.BAD_CURSOR),
        (Refused, Reason.WINDOW_GUARD, Detail.MISSING_ROW),
        (Refused, Reason.TIMESTAMP_HISTORY_MISMATCH, Detail.PARTIAL_CLONE),
    ],
)
def test_a_detail_outside_its_reason_is_rejected(error, reason, detail):
    with pytest.raises(ValueError):
        error(reason, detail)


@pytest.mark.parametrize("reason", list(Reason))
def test_every_reason_may_come_without_a_detail(reason):
    outcome = Refused if reason in REFUSALS_TODAY else Aborted  # its bound outcome (ADR 0039)
    assert outcome(reason).detail is None


def test_earlier_entries_stay_byte_identical(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with attempt(log, clock, SETUP):
        pass
    with pytest.raises(Refused):
        with attempt(log, clock, SETUP):
            raise Refused(Reason.WINDOW_GUARD)
    before = log.read_bytes()

    with pytest.raises(ValueError):
        with attempt(log, clock, SETUP):
            raise ValueError(SENTINEL)

    after = log.read_bytes()
    assert after.startswith(before)
    assert len(read_entries(log)) == 6
    assert b"\r\n" not in after


def test_stage_a_commands_allow_no_phase_window_or_counts_and_phase_1_allows_its_own():
    nothing = Allowed(frozenset(), frozenset(), frozenset())
    assert attempts.COMMANDS == {
        SETUP: nothing,
        Command.STAGE_A_PLATFORMS: nothing,
        Command.STAGE_A_EMBEDDING: nothing,
        Command.COLLECT_METADATA: Allowed(
            frozenset({"metadata"}),
            frozenset({"development"}),
            frozenset(
                {"listed", "bots", "fetched", "crossed", "listed_so_far", "probe_mode"}
                | {"search_in_category"}  # ADR 0037
            ),
        ),
        # Its count keys are pinned in test_collect_text.py (the Exclusion order and
        # test_every_exclusion_key_is_a_permitted_count), not repeated here.
        Command.COLLECT_TEXT: attempts.COMMANDS[Command.COLLECT_TEXT],
        Command.COLLECT_RESERVE: Allowed(
            frozenset({"reserve"}),
            frozenset({"development"}),
            frozenset({"discussions", "metadata_eligible", "reserved", "not_reserved"}),
        ),
        Command.TUNE_DRAW: Allowed(
            frozenset({"tuning"}), frozenset({"development"}), frozenset({"pool", "pairs", "drawn"})
        ),
        Command.TUNE_LABEL: Allowed(
            frozenset({"pair-label"}),
            frozenset({"development"}),
            frozenset({"labelled", "remaining"}),
        ),
    }
    assert Command.COLLECT_RESERVE.value == "collect-reserve"
    assert not hasattr(Reason, "RESERVE_MISSING")
    assert Command.COLLECT_TEXT.value == "collect-text"
    assert attempts.COMMANDS[Command.COLLECT_TEXT].phases == frozenset({"text"})
    assert attempts.COMMANDS[Command.COLLECT_TEXT].windows == frozenset({"development"})


def test_an_aborted_run_records_its_counts_so_far(tmp_path, synthetic_rules):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(TransportError):
        with attempt(log, clock, SETUP) as run:
            run.counts["n"] = 2
            raise TransportError(1, category="server_error")
    outcome = read_entries(log)[-1]
    assert (outcome["outcome"], outcome["reason"], outcome["counts"]) == (
        "aborted",
        "transport_error",
        {"n": 2},
    )


@pytest.mark.parametrize(
    ("key", "value"), [(SENTINEL, 1), ("n", SENTINEL)], ids=["sentinel-key", "sentinel-value"]
)
def test_an_aborted_run_records_no_counts_unless_every_count_is_allowed(
    tmp_path, synthetic_rules, key, value
):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(TransportError):
        with attempt(log, clock, SETUP) as run:
            run.counts |= {"n": 2, key: value}
            raise TransportError(1)
    assert read_entries(log)[-1]["counts"] == {}
    assert_no_sentinel(SENTINEL, folder=tmp_path)


def test_an_aborted_run_with_counts_that_are_not_a_dict_still_records_its_outcome(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(TransportError):
        with attempt(log, clock, SETUP) as run:
            run.counts = None  # type: ignore[assignment]
            raise TransportError(1)
    outcome = read_entries(log)[-1]
    assert (outcome["reason"], outcome["counts"]) == ("transport_error", {})


def test_a_reconciliation_refusal_records_the_count_it_judged(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(Refused):
        with attempt(log, clock, Command.COLLECT_METADATA) as run:
            run.counts = {"listed": 700}
            raise Refused(Reason.LISTING_RECONCILIATION)
    outcome = read_entries(log)[-1]
    assert (outcome["reason"], outcome["counts"]) == ("listing_reconciliation", {"listed": 700})


def test_a_refused_run_records_no_counts(tmp_path, synthetic_rules):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(Refused):
        with attempt(log, clock, SETUP) as run:
            run.counts["n"] = 2
            raise Refused(Reason.WINDOW_GUARD)
    assert read_entries(log)[-1]["counts"] == {}


@pytest.mark.parametrize(
    ("command", "phase", "window"),
    [
        ("collect", None, None),
        (f"setup-{SENTINEL.lower()}", None, None),
        (SETUP, "p2", None),
        (SETUP, None, "development"),
        (SETUP, None, SENTINEL),
    ],
    ids=["unknown-command", "sentinel-command", "unknown-phase", "unknown-window", "sentinel"],
)
def test_unknown_words_are_rejected_before_the_start_entry(
    tmp_path, synthetic_rules, command, phase, window
):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(ValueError) as info:
        with attempt(log, clock, command, phase=phase, window=window):
            pass
    assert not log.exists()
    for text in exception_texts(info.value):
        assert SENTINEL.lower() not in text.lower()


@pytest.mark.parametrize(
    ("key", "value"),
    [("slices", 6), (SENTINEL, 1), ("n", "many"), ("n", True)],
    ids=["unknown-key", "sentinel-key", "string-value", "bool-value"],
)
def test_counts_accept_only_the_commands_keys_and_integers(tmp_path, synthetic_rules, key, value):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(ValueError) as info:
        with attempt(log, clock, SETUP) as run:
            run.counts[key] = value

    outcome = read_entries(log)[-1]
    assert (outcome["outcome"], outcome["reason"], outcome["counts"]) == (
        "aborted",
        "unexpected_error",
        {},
    )
    assert_no_sentinel(SENTINEL, exc=info.value, folder=tmp_path)


# Each reason is bound to one outcome: the classification as raised today (#56, ADR 0039).
# Reclassifying any reason is a separate owner decision.
REFUSALS_TODAY = frozenset(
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
        Reason.DEVELOPMENT_MINIMUM_NOT_MET,  # ADR 0068, the three gates
        Reason.JUDGEABILITY_GATE_NOT_MET,
        Reason.HOLDOUT_MINIMUM_NOT_MET,
        Reason.MODEL_DIR_NOT_EMPTY,
        Reason.EMBEDDING_NO_WEIGHTS,
        Reason.LISTING_RECONCILIATION,
        Reason.TUNING_PAIRS_INSUFFICIENT,  # ADR 0049
        Reason.LABEL_NOT_INTERACTIVE,
    }
)


def test_the_refusal_reasons_are_the_ones_raised_today():
    assert attempts.REFUSALS == REFUSALS_TODAY


@pytest.mark.parametrize("reason", list(Reason), ids=str)
def test_each_reason_constructs_only_with_its_own_outcome(reason):
    allowed, other = (Refused, Aborted) if reason in REFUSALS_TODAY else (Aborted, Refused)
    assert allowed(reason).reason == reason
    with pytest.raises(ValueError, match="^reason not allowed for this outcome$"):
        other(reason)


@pytest.mark.parametrize(
    ("kind", "reason"),
    [(Refused, Reason.TRANSPORT_ERROR), (Aborted, Reason.WORKTREE_DIRTY)],
    ids=["refused-transport-error", "aborted-worktree-dirty"],
)
def test_a_reason_paired_with_the_wrong_outcome_fails(kind, reason):
    with pytest.raises(ValueError, match="^reason not allowed for this outcome$"):
        kind(reason)


def _mismatched_raises(source: str) -> list[int]:
    """Lines constructing Refused or Aborted with a literal Reason.X of the other outcome."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.args):
            continue
        first = node.args[0]
        if node.func.id not in ("Refused", "Aborted") or not (
            isinstance(first, ast.Attribute)
            and isinstance(first.value, ast.Name)
            and first.value.id == "Reason"
        ):
            continue
        if (Reason[first.attr] in REFUSALS_TODAY) != (node.func.id == "Refused"):
            lines.append(node.lineno)
    return lines


def test_every_literal_refusal_and_abort_in_the_source_matches_the_binding():
    """Covers paths no test runs; the constructor check covers the rest at run time."""
    for path in sorted(Path(specwalk.__file__).parent.rglob("*.py")):
        assert _mismatched_raises(path.read_text(encoding="utf-8")) == [], path.name


def test_a_mismatched_literal_raise_is_caught():
    source = "raise Refused(Reason.TRANSPORT_ERROR)\nraise Aborted(Reason.WINDOW_GUARD)\n"
    assert _mismatched_raises(source) == [1, 2]
