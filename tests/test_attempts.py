import json
from datetime import UTC, datetime

import pytest

from specwalk.attempts import Aborted, Detail, Reason, Refused, attempt
from specwalk.github import TransportError, TransportTimeout

T0 = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
SENTINEL = "SENTINEL-attempt-7f3a"


def clock():
    return T0


def read_entries(path):
    return [json.loads(line) for line in path.read_bytes().decode("utf-8").splitlines()]


def test_completed_run_adds_start_and_outcome(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with attempt(log, clock, "collect", phase="1", window="development") as run:
        run.counts["slices"] = 6

    start, outcome = read_entries(log)
    assert start == {
        "event": "start",
        "attempt": start["attempt"],
        "at": "2026-01-02T03:04:05Z",
        "command": "collect",
        "phase": "1",
        "window": "development",
    }
    assert outcome == {
        "event": "outcome",
        "attempt": start["attempt"],
        "at": "2026-01-02T03:04:05Z",
        "outcome": "completed",
        "reason": None,
        "detail": None,
        "counts": {"slices": 6},
    }


def test_start_entry_is_written_before_the_body_runs(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with attempt(log, clock, "setup"):
        assert [e["event"] for e in read_entries(log)] == ["start"]


def test_refused_run_records_fixed_reason_and_reraises(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(Refused):
        with attempt(log, clock, "collect", phase="2", window="development"):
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
        with attempt(log, clock, "setup"):
            raise error

    entries = read_entries(log)
    assert [e["event"] for e in entries] == ["start", "outcome"]
    assert (entries[1]["outcome"], entries[1]["reason"]) == ("aborted", reason)
    assert entries[1]["detail"] is None
    assert SENTINEL not in log.read_text(encoding="utf-8")


def test_aborted_run_records_which_check_failed(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(Aborted):
        with attempt(log, clock, "setup"):
            raise Aborted(Reason.CORPUS_HISTORY_INCOMPLETE, Detail.BAD_PAGER)

    outcome = read_entries(log)[-1]
    assert (outcome["reason"], outcome["detail"]) == ("corpus_history_incomplete", "bad_pager")


def test_refused_run_records_which_check_failed(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(Refused):
        with attempt(log, clock, "setup"):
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
        "missing_row",
        "extra_row",
        "digest_mismatch",
        "commit_outside_run",
        "out_of_order",
        "shallow_repository",
        "stage_a_not_on_first_parent",
        "prereg_missing",
        "partial_clone",
    }
    with pytest.raises(ValueError):
        Aborted(Reason.CORPUS_HISTORY_INCOMPLETE, SENTINEL)  # pyright: ignore[reportArgumentType]
    with pytest.raises(ValueError):
        Refused(Reason.TIMESTAMP_HISTORY_MISMATCH, SENTINEL)  # pyright: ignore[reportArgumentType]


def test_earlier_entries_stay_byte_identical(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with attempt(log, clock, "setup"):
        pass
    with pytest.raises(Refused):
        with attempt(log, clock, "setup"):
            raise Refused(Reason.WINDOW_GUARD)
    before = log.read_bytes()

    with pytest.raises(ValueError):
        with attempt(log, clock, "collect", phase="1", window="pre-window"):
            raise ValueError(SENTINEL)

    after = log.read_bytes()
    assert after.startswith(before)
    assert len(read_entries(log)) == 6
    assert b"\r\n" not in after


def test_entries_accept_only_codes_and_counts(tmp_path):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(ValueError):
        with attempt(log, clock, f"setup {SENTINEL} free text"):
            pass
    assert not log.exists()

    with pytest.raises(ValueError):
        with attempt(log, clock, "setup") as run:
            run.counts["n"] = "many"  # pyright: ignore[reportArgumentType]
    assert read_entries(log)[-1]["reason"] == "unexpected_error"
