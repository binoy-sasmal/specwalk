"""Collection windows: half-open UTC ranges that never pass the cutoff (pre-registration §5).

ADR 0027 records the month slices and the 7-day and 1-day split.
"""

from datetime import UTC, datetime, timedelta

from specwalk.attempts import Reason, Refused
from specwalk.corpus import CUTOFF

Span = tuple[datetime, datetime]  # [start, end), both UTC


def utc(moment: datetime) -> datetime:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("naive datetime")
    return moment.astimezone(UTC)


def window(start: datetime, end: datetime) -> Span:
    """A validated window; refuses one that starts at the cutoff or ends after it."""
    start, end = utc(start), utc(end)
    if not start < end:
        raise ValueError("window start must be before its end")
    if not (start < CUTOFF and end <= CUTOFF):
        raise Refused(Reason.WINDOW_GUARD)
    return start, end


WINDOWS: dict[str, Span] = {
    "development": window(datetime(2025, 12, 1, tzinfo=UTC), CUTOFF),
    "pre-window": window(datetime(2025, 6, 1, tzinfo=UTC), datetime(2025, 12, 1, tzinfo=UTC)),
}


def contains(span: Span, moment: datetime) -> bool:
    return span[0] <= utc(moment) < span[1]


def month_slices(span: Span) -> list[Span]:
    """Calendar-month UTC pieces of the span, the first and last clipped to it."""
    start, end = span
    pieces = []
    while start < end:
        first = start.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        following = first.replace(year=first.year + first.month // 12, month=first.month % 12 + 1)
        pieces.append((start, min(following, end)))
        start = pieces[-1][1]
    return pieces


def split(span: Span) -> list[Span]:
    """7-day runs from the span's start if it is longer than 7 days, otherwise 1-day runs."""
    start, end = span
    step = timedelta(days=7) if end - start > timedelta(days=7) else timedelta(days=1)
    pieces = []
    while start < end:
        pieces.append((start, min(start + step, end)))
        start = pieces[-1][1]
    return pieces
