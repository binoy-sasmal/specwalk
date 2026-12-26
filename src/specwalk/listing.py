"""Discussion discovery by category listing, oldest first, with a boundary probe (ADR 0034).

Metadata only: IDs and creation times. The listing has no date bound. Pages hold at most 10, so a
page that crosses the window's end receives at most 10 IDs and times and one cursor; in the last
120 days a probe reads one creation time alone, and the first at or after the end stops the
listing. Nothing received past the end is stored, logged or shown.
"""

import contextlib
from collections.abc import Mapping
from datetime import datetime, timedelta

from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.corpus import NAME, OWNER
from specwalk.github import GitHub, is_legacy_id
from specwalk.paging import next_cursor
from specwalk.search import find_discussions
from specwalk.windows import Span, window

PAGE = 10  # bounds what a crossing page can deliver, whatever the category's volume
MARGIN = timedelta(days=120)  # probe mode once the last discussion read is this close to the end
# ~900 pages of 10 and ~840 probe-mode requests at development volume; stops a pager that never
# ends.
MAX_REQUESTS = 3000
_LOOKUP_BATCH = 100

_LISTING_QUERY = f"""
query($categoryId: ID!, $first: Int!, $after: String) {{
  repository(owner: "{OWNER}", name: "{NAME}") {{
    discussions(categoryId: $categoryId, orderBy: {{field: CREATED_AT, direction: ASC}},
                first: $first, after: $after) {{
      pageInfo {{ hasNextPage endCursor }}
      nodes {{ id createdAt }}
    }}
  }}
}}
"""

# The creation time only: no ID, and no pageInfo, since a cursor may encode the sort key.
_PROBE_QUERY = f"""
query($categoryId: ID!, $after: String) {{
  repository(owner: "{OWNER}", name: "{NAME}") {{
    discussions(categoryId: $categoryId, orderBy: {{field: CREATED_AT, direction: ASC}},
                first: 1, after: $after) {{
      nodes {{ createdAt }}
    }}
  }}
}}
"""

_CATEGORY_QUERY = """
query($ids: [ID!]!) {
  nodes(ids: $ids) { ... on Discussion { id category { id } } }
}
"""


def _moment(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        moment = None
    return moment if moment is not None and moment.utcoffset() is not None else None


def same_instant(a: object, b: object) -> bool:
    """Two creation times that parse to the same instant; Z and +00:00 agree."""
    first, second = _moment(a), _moment(b)
    return first is not None and first == second


def _category_id(value: object) -> bool:
    """A next-format category ID; an empty or other value must not pass as another category."""
    return isinstance(value, str) and value.startswith("DIC_") and len(value) > 4


def _connection(response: object) -> dict:
    discussions = None
    with contextlib.suppress(KeyError, TypeError):  # raised below, outside it (ADR 0057)
        discussions = response["data"]["repository"]["discussions"]  # type: ignore[index]
    if not isinstance(discussions, dict) or not isinstance(discussions.get("nodes"), list):
        raise Aborted(Reason.LISTING_RESPONSE_INVALID)
    return discussions


def _boundary(nodes: list, end: datetime, counts: dict[str, int]) -> None:
    """The crossing pass, first on any node array received, so no other fault can hide it."""
    crossed = sum(
        1
        for node in nodes
        if isinstance(node, dict) and (m := _moment(node.get("createdAt"))) is not None and m >= end
    )
    if crossed:
        counts["crossed"] = crossed  # the only trace of the page
        raise Aborted(Reason.LISTING_BOUNDARY_CROSSED)


def _checked(
    nodes: list, end: datetime, counts: dict[str, int], first: int
) -> list[tuple[str, datetime, str]]:
    """Boundary pass, then the page size asked for, then each node's shape. Each node's time is
    kept as received, once it parses, so no fraction of a second is lost."""
    _boundary(nodes, end, counts)
    if len(nodes) > first:  # the server ignored `first`
        raise Aborted(Reason.LISTING_RESPONSE_INVALID)
    checked = []
    for node in nodes:
        moment = _moment(node.get("createdAt")) if isinstance(node, dict) else None
        node_id = node.get("id") if isinstance(node, dict) else None
        if moment is None or not isinstance(node_id, str):
            raise Aborted(Reason.LISTING_RESPONSE_INVALID)
        if not (node_id.startswith("D_") and len(node_id) > 2):  # ADR 0015, ADR 0032
            if is_legacy_id(node_id):
                raise Refused(Reason.LEGACY_NODE_ID)
            raise Aborted(Reason.LISTING_RESPONSE_INVALID)
        checked.append((node_id, moment, node["createdAt"]))
    return checked


def list_discussions(
    gh: GitHub, category_id: str, span: Span, counts: dict[str, int]
) -> tuple[dict[str, str], dict]:
    """The category's discussions created in the span (ID -> createdAt), and a record.

    `counts` is the attempt's counts: a crossing sets `crossed` there before aborting, and any
    other abort sets `listed_so_far` and `probe_mode` (#77). Boundary-sensitive requests are
    retried only after a failure that carried no data (ADR 0035).
    """
    start, end = window(*span)
    requests = 0

    def spend() -> None:
        nonlocal requests
        if requests >= MAX_REQUESTS:
            raise Aborted(Reason.LISTING_WORK_LIMIT)
        requests += 1

    found: dict[str, str] = {}
    seen: set[str] = set()
    cursors: set[str] = set()
    cursor: str | None = None
    last: datetime | None = None
    pages = probes = before = 0
    probing = False
    try:
        while True:
            probed = None
            probing = last is not None and last >= end - MARGIN
            if probing:  # probe mode: probe, then fetch one
                spend()
                variables = {"categoryId": category_id, "after": cursor}
                nodes = _connection(gh.graphql(_PROBE_QUERY, variables, single_attempt=True))[
                    "nodes"
                ]
                probes += 1
                if len(nodes) > 1:  # oversized: any post-end time in it is a crossing
                    _boundary(nodes, end, counts)
                    raise Aborted(Reason.LISTING_RESPONSE_INVALID)
                if not nodes:  # the last page advertised one more discussion
                    raise Aborted(Reason.LISTING_UNSTABLE, Detail.PREMATURE_END)
                probed = _moment(nodes[0].get("createdAt")) if isinstance(nodes[0], dict) else None
                if probed is None:
                    raise Aborted(Reason.LISTING_RESPONSE_INVALID)
                if probed >= end:  # the one post-end time a run reads; dropped here
                    break
            else:
                pages += 1
            spend()
            first = PAGE if probed is None else 1
            variables = {"categoryId": category_id, "first": first, "after": cursor}
            discussions = _connection(gh.graphql(_LISTING_QUERY, variables, single_attempt=True))
            page = _checked(discussions["nodes"], end, counts, first)
            # Only a shift to another instant shows; a discussion tied at the same instant can't.
            if (
                probed is not None and page and page[0][1] != probed
            ):  # empty: a premature end, below
                raise Aborted(Reason.LISTING_UNSTABLE, Detail.PROBE_MISMATCH)
            info = discussions.get("pageInfo")
            more = info.get("hasNextPage") if isinstance(info, dict) else None
            if not page and (cursor is not None or more is True):  # a next page was advertised
                raise Aborted(Reason.LISTING_UNSTABLE, Detail.PREMATURE_END)
            for node_id, moment, created in page:
                if last is not None and moment < last:
                    raise Aborted(Reason.LISTING_UNSTABLE, Detail.ORDER_DECREASED)
                if node_id in seen:
                    raise Aborted(Reason.LISTING_UNSTABLE, Detail.DUPLICATE_ID)
                seen.add(node_id)
                last = moment
                if moment < start:
                    before += 1
                else:
                    found[node_id] = created
            cursor = next_cursor(discussions.get("pageInfo"), cursors)
            if cursor is None:
                break
    except Refused:
        raise
    except BaseException as error:  # any abort: how far it got (#77), never past the end
        if not (isinstance(error, Aborted) and error.reason == Reason.LISTING_BOUNDARY_CROSSED):
            counts["listed_so_far"] = len(found)  # a crossing records only `crossed` (ADR 0034)
            counts["probe_mode"] = int(probing)
        raise
    record = {
        "page_size": PAGE,
        "margin_days": MARGIN.days,
        "pages": pages,
        "probes": probes,
        "before_window": before,
        "listed": len(found),
    }
    return found, record


def check_against_search(
    gh: GitHub, category_id: str, span: Span, listed: Mapping[str, str], counts: dict[str, int]
) -> tuple[list[dict], int]:
    """Search as an independent, one-way check: a pinned-category hit missing from the listing
    aborts, and a hit the listing has must carry the same instant. Returns the search's slice
    records and the number of hits the listing has, each checked against it (ADR 0037); other
    categories are neither counted nor kept."""
    hits, slices = find_discussions(gh, span, counts)  # a search crossing records `crossed`
    for node_id, created in hits.items():
        if node_id in listed and not same_instant(created, listed[node_id]):
            raise Aborted(Reason.LISTING_UNSTABLE, Detail.TIME_MISMATCH)
    missing = [node_id for node_id in hits if node_id not in listed]
    for i in range(0, len(missing), _LOOKUP_BATCH):
        batch = missing[i : i + _LOOKUP_BATCH]
        items = None  # per batch: a bad response must not reuse the previous one's
        with contextlib.suppress(KeyError, TypeError):
            items = gh.graphql(_CATEGORY_QUERY, {"ids": batch})["data"]["nodes"]
        if not isinstance(items, list) or len(items) != len(batch):
            raise Aborted(Reason.LISTING_RESPONSE_INVALID)
        for node_id, item in zip(batch, items, strict=True):
            category = item.get("category") if isinstance(item, dict) else None
            if (
                not isinstance(item, dict)
                or item.get("id") != node_id
                or not isinstance(category, dict)
                or not _category_id(category.get("id"))
            ):
                raise Aborted(Reason.LISTING_RESPONSE_INVALID)
            if category["id"] == category_id:
                raise Aborted(Reason.LISTING_INCOMPLETE)
    return slices, len(hits.keys() & listed.keys())
