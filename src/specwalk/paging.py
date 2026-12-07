"""The strict pager rule every GraphQL connection follows (ADR-0016, ADR-0017)."""

from specwalk.attempts import Aborted, Detail, Reason


def next_cursor(page_info: object, used: set[str]) -> str | None:
    """The cursor for the next page, or None at the end; aborts on a pager that could stop early or loop."""
    if not isinstance(page_info, dict):
        raise Aborted(Reason.PAGER_INVALID, Detail.BAD_HAS_NEXT_PAGE)
    has_next, cursor = page_info.get("hasNextPage"), page_info.get("endCursor")
    if has_next is False:
        return None
    if has_next is not True:  # a null flag must not end the fetch early
        raise Aborted(Reason.PAGER_INVALID, Detail.BAD_HAS_NEXT_PAGE)
    if not isinstance(cursor, str) or not cursor or cursor in used:  # could never end
        raise Aborted(Reason.PAGER_INVALID, Detail.BAD_CURSOR)
    used.add(cursor)
    return cursor
