from datetime import UTC, datetime, timedelta, timezone

import pytest

from specwalk.attempts import Reason, Refused
from specwalk.windows import WINDOWS, contains, month_slices, split, window

CUTOFF = datetime(2026, 6, 1, tzinfo=UTC)
SECOND = timedelta(seconds=1)
PLUS_ONE = timezone(timedelta(hours=1))
MINUS_FIVE = timezone(timedelta(hours=-5))


def at(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)  # type: ignore[misc]


BOUNDS = {
    "development": (at(2025, 12, 1), CUTOFF),
    "pre-window": (at(2025, 6, 1), at(2025, 12, 1)),
}


def test_the_named_windows_are_the_pre_registered_ones():
    assert WINDOWS == BOUNDS


def _rows():
    for name, (start, end) in BOUNDS.items():
        for zone in (UTC, PLUS_ONE, MINUS_FIVE):
            yield name, start.astimezone(zone), True
            yield name, (start - SECOND).astimezone(zone), False
            yield name, (start + SECOND).astimezone(zone), True
            yield name, end.astimezone(zone), False
            yield name, (end - SECOND).astimezone(zone), True
            yield name, (end + SECOND).astimezone(zone), False


@pytest.mark.parametrize(("name", "moment", "inside"), list(_rows()))
def test_windows_include_their_start_and_exclude_their_end(name, moment, inside):
    assert contains(WINDOWS[name], moment) is inside


@pytest.mark.parametrize("name", sorted(BOUNDS))
def test_membership_rejects_a_naive_datetime(name):
    with pytest.raises(ValueError, match="naive datetime"):
        contains(WINDOWS[name], BOUNDS[name][0].replace(tzinfo=None))


def test_a_cutoff_written_with_an_offset_is_the_cutoff():
    assert contains(WINDOWS["development"], datetime(2026, 6, 1, 1, tzinfo=PLUS_ONE)) is False
    assert window(at(2026, 5, 1), datetime(2026, 6, 1, 1, tzinfo=PLUS_ONE))[1] == CUTOFF


def test_window_normalises_offsets_to_utc():
    start, end = window(datetime(2025, 12, 1, 1, tzinfo=PLUS_ONE), CUTOFF.astimezone(MINUS_FIVE))
    assert (start, end) == (at(2025, 12, 1), CUTOFF)
    assert start.tzinfo is UTC and end.tzinfo is UTC


def test_an_end_exactly_at_the_cutoff_is_allowed():
    assert window(CUTOFF - SECOND, CUTOFF) == (CUTOFF - SECOND, CUTOFF)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (CUTOFF, CUTOFF + SECOND),
        (CUTOFF + SECOND, CUTOFF + 2 * SECOND),
        (at(2026, 6, 1), at(2026, 12, 5)),
        (at(2025, 12, 1), CUTOFF + SECOND),
        (CUTOFF.astimezone(MINUS_FIVE), (CUTOFF + SECOND).astimezone(MINUS_FIVE)),
    ],
    ids=["start-at-cutoff", "start-after", "holdout", "end-after", "start-at-cutoff-offset"],
)
def test_window_refuses_any_window_reaching_past_the_cutoff(start, end):
    with pytest.raises(Refused) as info:
        window(start, end)
    assert info.value.reason == Reason.WINDOW_GUARD


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (datetime(2025, 12, 1), CUTOFF),
        (at(2025, 12, 1), datetime(2026, 6, 1)),
    ],
    ids=["naive-start", "naive-end"],
)
def test_window_rejects_naive_datetimes(start, end):
    with pytest.raises(ValueError, match="naive datetime"):
        window(start, end)


@pytest.mark.parametrize("end", [at(2025, 12, 1), at(2025, 11, 30)], ids=["empty", "reversed"])
def test_window_rejects_an_empty_or_reversed_window(end):
    with pytest.raises(ValueError, match="window start must be before its end"):
        window(at(2025, 12, 1), end)


def _covers(pieces, span) -> bool:
    """Contiguous, non-empty pieces from the span's start to its end: no gaps, no overlaps."""
    edges = [pieces[0][0], *(end for _, end in pieces)]
    joined = all(a[1] == b[0] for a, b in zip(pieces, pieces[1:], strict=False))
    return joined and edges[0] == span[0] and edges[-1] == span[1] and all(s < e for s, e in pieces)


def test_development_splits_into_six_calendar_months():
    pieces = month_slices(WINDOWS["development"])
    assert [s for s, _ in pieces] == [at(2025, 12, 1), *(at(2026, m, 1) for m in range(1, 6))]
    assert _covers(pieces, WINDOWS["development"])


@pytest.mark.parametrize("name", sorted(BOUNDS))
def test_month_slices_cover_each_window_exactly_once(name):
    assert len(month_slices(WINDOWS[name])) == 6
    assert _covers(month_slices(WINDOWS[name]), WINDOWS[name])


def test_month_slices_clip_a_window_that_starts_and_ends_mid_month():
    span = (at(2026, 1, 15, 12), at(2026, 3, 2))
    assert month_slices(span) == [
        (at(2026, 1, 15, 12), at(2026, 2, 1)),
        (at(2026, 2, 1), at(2026, 3, 1)),
        (at(2026, 3, 1), at(2026, 3, 2)),
    ]


def test_a_month_splits_into_seven_day_runs_with_a_shorter_last_one():
    assert split((at(2025, 12, 1), at(2026, 1, 1))) == [
        (at(2025, 12, 1), at(2025, 12, 8)),
        (at(2025, 12, 8), at(2025, 12, 15)),
        (at(2025, 12, 15), at(2025, 12, 22)),
        (at(2025, 12, 22), at(2025, 12, 29)),
        (at(2025, 12, 29), at(2026, 1, 1)),
    ]


@pytest.mark.parametrize(
    "span",
    [(at(2025, 12, 1), at(2025, 12, 8)), (at(2025, 12, 29), at(2026, 1, 1))],
    ids=["week", "three-day-tail"],
)
def test_a_week_or_shorter_splits_into_days(span):
    pieces = split(span)
    assert all(e - s == timedelta(days=1) for s, e in pieces)
    assert _covers(pieces, span)


def test_february_splits_into_four_weeks():
    span = (at(2026, 2, 1), at(2026, 3, 1))
    assert len(split(span)) == 4 and _covers(split(span), span)
