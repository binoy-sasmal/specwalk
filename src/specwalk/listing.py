"""Discussion discovery by category listing, oldest first, with a boundary probe (ADR 0034).

Metadata only: IDs and creation times. The listing has no date bound, so it ends by reading the
creation time of the first discussion at or after the window's end, through a probe that selects
nothing else; that value is never stored, logged or shown.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta

from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.clock import iso_z
from specwalk.corpus import NAME, OWNER
from specwalk.github import GitHub, is_legacy_id
from specwalk.paging import next_cursor
from specwalk.search import find_discussions
from specwalk.windows import Span, window

PAGE = 100
MARGIN = timedelta(days=60)  # near mode once the last discussion read is this close to the end
# ~100 far pages and ~420 near-mode requests at development-window volume; stops a pager that never ends.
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


def _category_id(value: object) -> bool:
    """A next-format category ID; an empty or other value must not pass as another category."""
    return isinstance(value, str) and value.startswith("DIC_") and len(value) > 4


def _connection(response: object) -> dict:
    try:
        discussions = response["data"]["repository"]["discussions"]  # type: ignore[index]
    except (KeyError, TypeError):
        raise Aborted(Reason.LISTING_RESPONSE_INVALID) from None
    if not isinstance(discussions, dict) or not isinstance(discussions.get("nodes"), list):
        raise Aborted(Reason.LISTING_RESPONSE_INVALID)
    return discussions


def _checked(nodes: list, end: datetime, counts: dict[str, int]) -> list[tuple[str, datetime]]:
    """Boundary pass first, so no other fault can hide a crossing; then each node's shape."""
    crossed = sum(
        1
        for node in nodes
        if isinstance(node, dict) and (m := _moment(node.get("createdAt"))) is not None and m >= end
    )
    if crossed:
        counts["crossed"] = crossed  # the only trace of the page
        raise Aborted(Reason.LISTING_BOUNDARY_CROSSED)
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
        checked.append((node_id, moment))
    return checked


def list_discussions(
    gh: GitHub, category_id: str, span: Span, counts: dict[str, int]
) -> tuple[dict[str, str], dict]:
    """Every discussion of the category created in the span (ID -> createdAt), and a record.

    `counts` is the attempt's counts: a crossing sets `crossed` there before aborting.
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
    while True:
        probed = None
        if last is not None and last >= end - MARGIN:  # near mode: probe, then fetch one
            spend()
            probe = gh.graphql(_PROBE_QUERY, {"categoryId": category_id, "after": cursor})
            nodes = _connection(probe)["nodes"]
            probes += 1
            if not nodes:
                break
            probed = _moment(nodes[0].get("createdAt")) if isinstance(nodes[0], dict) else None
            if len(nodes) != 1 or probed is None:
                raise Aborted(Reason.LISTING_RESPONSE_INVALID)
            if probed >= end:  # the one post-end time a run reads; dropped here
                break
        else:
            pages += 1
        spend()
        variables = {
            "categoryId": category_id,
            "first": PAGE if probed is None else 1,
            "after": cursor,
        }
        discussions = _connection(gh.graphql(_LISTING_QUERY, variables))
        page = _checked(discussions["nodes"], end, counts)
        if probed is not None and (len(page) != 1 or page[0][1] != probed):
            raise Aborted(Reason.LISTING_UNSTABLE, Detail.PROBE_MISMATCH)
        for node_id, moment in page:
            if last is not None and moment < last:
                raise Aborted(Reason.LISTING_UNSTABLE, Detail.ORDER_DECREASED)
            if node_id in seen:
                raise Aborted(Reason.LISTING_UNSTABLE, Detail.DUPLICATE_ID)
            seen.add(node_id)
            last = moment
            if moment < start:
                before += 1
            else:
                found[node_id] = iso_z(moment)
        cursor = next_cursor(discussions.get("pageInfo"), cursors)
        if cursor is None:
            break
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
    gh: GitHub, category_id: str, span: Span, listed: Mapping[str, str]
) -> list[dict]:
    """Search as an independent, one-way check: a pinned-category hit missing from the listing
    aborts. Returns the search's slice records; other categories are neither counted nor kept."""
    hits, slices = find_discussions(gh, span)
    missing = [node_id for node_id in hits if node_id not in listed]
    for i in range(0, len(missing), _LOOKUP_BATCH):
        batch = missing[i : i + _LOOKUP_BATCH]
        try:
            items = gh.graphql(_CATEGORY_QUERY, {"ids": batch})["data"]["nodes"]
        except (KeyError, TypeError):
            raise Aborted(Reason.LISTING_RESPONSE_INVALID) from None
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
    return slices
