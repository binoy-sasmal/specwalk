"""Complete discussion-ID search over a window by server-side creation date (ADR 0027).

Metadata only: IDs and creation times. A result outside its slice is kept only as a count; one at
or after the window's end aborts the run before its ID or time is stored anywhere.
"""

import contextlib
from collections.abc import Callable
from datetime import datetime, timedelta

from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.clock import iso_z
from specwalk.corpus import CUTOFF, NAME, OWNER
from specwalk.github import GitHub, is_legacy_id
from specwalk.paging import next_cursor
from specwalk.windows import Span, contains, month_slices, split, utc, window

CAP = 1000  # GitHub search returns at most 1,000 results per query
PAGE = 10  # every boundary-sensitive call receives at most 10 nodes (ADR 0034)
_PAGES_PER_SLICE = CAP // PAGE  # a slice under the cap fits in 100 pages
_SECOND = timedelta(seconds=1)

# No category qualifier: the category is checked client-side by node ID (#12).
_SEARCH_QUERY = """
query($query: String!, $first: Int!, $after: String) {
  search(type: DISCUSSION, query: $query, first: $first, after: $after) {
    discussionCount
    pageInfo { hasNextPage endCursor }
    nodes { ... on Discussion { id createdAt } }
  }
}
"""


def _bound(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S+00:00")


def search_query(span: Span) -> str:
    """The search string for a slice; refuses, on its own, any bound reaching the cutoff."""
    start, end = utc(span[0]), utc(span[1])
    if start.microsecond or end.microsecond:  # "last included second" must be exact
        raise ValueError("slice bounds must be whole seconds")
    if not start < end:
        raise ValueError("slice start must be before its end")
    last = end - _SECOND  # search ranges are inclusive
    if not (start < CUTOFF and last < CUTOFF):
        raise Refused(Reason.WINDOW_GUARD)
    return f"repo:{OWNER}/{NAME} created:{_bound(start)}..{_bound(last)}"


def _created(node: dict) -> datetime | None:
    value = node.get("createdAt")
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        moment = None
    return moment if moment is not None and moment.utcoffset() is not None else None


def _count(page: dict) -> int:
    count = page.get("discussionCount")
    if type(count) is not int or count < 0:  # bool, float, string, missing or negative
        raise Aborted(Reason.SEARCH_RESPONSE_INVALID)
    return count


def _boundary(page: dict, end: datetime, counts: dict[str, int]) -> None:
    """Boundary pass: any parseable time at or after the window's end aborts before anything is
    read. The end is the outer window's, never a slice's: hits outside a slice are only dropped.

    Like a listing crossing, it records `crossed`, the number of such nodes in the parsed page,
    in the attempt's counts and nothing else (ADR 0034).
    """
    if not isinstance(page.get("nodes"), list):  # null, missing or any other shape
        raise Aborted(Reason.SEARCH_RESPONSE_INVALID)
    crossed = sum(
        1
        for node in page["nodes"]
        if isinstance(node, dict) and (m := _created(node)) is not None and m >= end
    )
    if crossed:  # keep nothing of these nodes
        counts["crossed"] = crossed
        raise Aborted(Reason.SEARCH_BOUNDARY_VIOLATION)
    if len(page["nodes"]) > PAGE:  # the server ignored `first`; checked after the boundary
        raise Aborted(Reason.SEARCH_RESPONSE_INVALID)


def _ceilings(span: Span) -> tuple[int, int]:
    """(slices, requests) one call may use: every month split down to days, then doubled."""
    days = -(-(span[1] - span[0]) // timedelta(days=1))
    slices = 2 * 3 * days  # month, week and day levels each partition the span
    return slices, slices * _PAGES_PER_SLICE


def _checked(page: dict, times: dict[str, datetime]) -> list[tuple[str, str]]:
    """Node pass: each Discussion's (ID, createdAt), after the boundary pass found nothing.

    `times` holds every ID checked in the run, so one ID with two instants is caught anywhere.
    Raised errors carry fixed values only, and never chain a node's value.
    """
    checked = []
    for node in page["nodes"]:
        if node is None or node == {}:  # another result type: completeness catches it
            continue
        if not isinstance(node, dict):
            raise Aborted(Reason.SEARCH_RESPONSE_INVALID)
        moment, node_id = _created(node), node.get("id")
        if moment is None or not isinstance(node_id, str):
            raise Aborted(Reason.SEARCH_RESPONSE_INVALID)
        # Next-format IDs carry their type prefix; only a decodable legacy ID is refused as one,
        # anything else is malformed (ADR 0015, ADR 0032).
        if not (node_id.startswith("D_") and len(node_id) > 2):
            if is_legacy_id(node_id):
                raise Refused(Reason.LEGACY_NODE_ID)
            raise Aborted(Reason.SEARCH_RESPONSE_INVALID)
        if times.setdefault(node_id, moment) != moment:  # instants, so Z and +00:00 agree
            raise Aborted(Reason.SEARCH_ID_CONFLICT, Detail.TIME_CONFLICT)
        checked.append((node_id, node["createdAt"]))
    return checked


def _page_through(
    fetch: Callable[[str, str | None], dict],
    query: str,
    first: dict,
    count: int,
    nodes: list[tuple[str, str]],
    times: dict[str, datetime],
    end: datetime,
    counts: dict[str, int],
) -> tuple[dict[str, str], int]:
    """Every unique Discussion on every page (ID -> createdAt) and the duplicates seen.

    The first page arrives already checked; each later page gets the boundary, count and node
    passes, in that order.
    """
    seen: dict[str, str] = {}
    duplicates, cursors, page = 0, set(), first
    while True:
        for node_id, created in nodes:
            if node_id in seen:
                duplicates += 1
            seen[node_id] = created
        cursor = next_cursor(page.get("pageInfo"), cursors)
        if cursor is None:
            return seen, duplicates
        page = fetch(query, cursor)
        _boundary(page, end, counts)
        if _count(page) != count:
            raise Aborted(Reason.PAGER_INVALID, Detail.COUNT_CHANGED)
        nodes = _checked(page, times)


def find_discussions(
    gh: GitHub, span: Span, counts: dict[str, int]
) -> tuple[dict[str, str], list[dict]]:
    """The discussions search returns for the span (ID -> createdAt), and one record per slice.

    Each slice is reconciled to its own reported count only: search misses most of a category
    (ADR 0034), so the result is never a complete list.
    """
    span = window(*span)
    # Each piece carries its split parent's tally, [count left, children left]; months have none.
    pending: list[tuple[Span, list[int] | None]] = [(m, None) for m in month_slices(span)]
    for piece, _ in pending:  # the builder's own guard also runs before the first call
        search_query(piece)
    max_slices, max_requests = _ceilings(span)
    requests = 0

    def fetch(query: str, after: str | None) -> dict:
        nonlocal requests
        if requests >= max_requests:  # a pager or split that never ends
            raise Aborted(Reason.SEARCH_WORK_LIMIT)
        requests += 1
        variables = {"query": query, "first": PAGE, "after": after}
        # Boundary-sensitive: retried only after a failure that carried no data (ADR 0035).
        response = gh.graphql(_SEARCH_QUERY, variables, single_attempt=True)
        connection = None
        with contextlib.suppress(KeyError, TypeError):  # raised below, outside it (ADR 0057)
            connection = response["data"]["search"]
        if not isinstance(connection, dict):
            raise Aborted(Reason.SEARCH_RESPONSE_INVALID)
        return connection

    found: dict[str, str] = {}
    times: dict[str, datetime] = {}  # every ID checked, kept or not; in memory only
    records: list[dict] = []
    observed: set[str] = set()  # in-range IDs seen on capped pages: each must reach a leaf
    searched = 0
    while pending:
        if searched >= max_slices:
            raise Aborted(Reason.SEARCH_WORK_LIMIT)
        searched += 1
        piece, tally = pending.pop(0)
        query = search_query(piece)
        first = fetch(query, None)
        # All three passes before the cap branch: a capped page is evidence too (ADR 0029).
        _boundary(first, span[1], counts)
        record = {
            "query": query,
            "start": iso_z(piece[0]),
            "end": iso_z(piece[1]),
            "reported": _count(first),
        }
        nodes = _checked(first, times)
        if tally is not None:  # a split parent's count must equal the sum of its children's
            tally[0] -= record["reported"]
            tally[1] -= 1
            if tally[1] == 0 and tally[0] != 0:  # tally[0] is the parent's count left over
                detail = Detail.CHILDREN_EXCEED if tally[0] < 0 else Detail.CHILDREN_SHORT
                raise Aborted(Reason.SEARCH_SPLIT_MISMATCH, detail)
        if record["reported"] >= CAP:  # never page into a capped slice
            if piece[1] - piece[0] <= timedelta(days=1):
                raise Aborted(Reason.SEARCH_CAP_REACHED)
            observed |= {node_id for node_id, _ in nodes if contains(piece, times[node_id])}
            records.append(record | {"split": True})
            children = split(piece)
            shared = [record["reported"], len(children)]
            pending[:0] = [(child, shared) for child in children]
            continue
        seen, duplicates = _page_through(
            fetch, query, first, record["reported"], nodes, times, span[1], counts
        )
        if len(seen) != record["reported"]:  # completeness before the client-side drop
            raise Aborted(Reason.SEARCH_INCOMPLETE)
        kept = {i: c for i, c in seen.items() if contains(piece, datetime.fromisoformat(c))}
        if found.keys() & kept.keys():  # slices are disjoint, so only overlapping leaves do this
            raise Aborted(Reason.SEARCH_ID_CONFLICT, Detail.LEAF_OVERLAP)
        found |= kept
        records.append(
            record
            | {
                "split": False,
                "unique": len(seen),
                "duplicates": duplicates,
                "out_of_window": len(seen) - len(kept),
                "kept": len(kept),
            }
        )
    # Leaves are disjoint and each ID has one instant, so only a leaf inside the capped parent
    # can keep an ID seen on it: checking `found` is checking that parent's descendants.
    if not observed <= found.keys():
        raise Aborted(Reason.SEARCH_SPLIT_MISMATCH, Detail.ID_MISSING)
    return found, records
