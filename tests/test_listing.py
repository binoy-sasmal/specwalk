"""Discovery by category listing: boundary probe, pass order and the search check (ADR 0034).

Synthetic IDs and times only.
"""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import assert_no_sentinel, listing_violations, served_at_or_after_cutoff
from graphql import FieldNode, OperationDefinitionNode, parse
from test_search import search_page

from specwalk import listing, search
from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.github import FakeGitHub, TransportError
from specwalk.listing import check_against_search, list_discussions
from specwalk.windows import WINDOWS

DEVELOPMENT = WINDOWS["development"]
CUTOFF = DEVELOPMENT[1]
PINNED = "DIC_pinned"
SENTINEL_TIME = "2026-07-17T13:13:13Z"  # a post-cutoff time that must never be shown


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def every(start: datetime, end: datetime, step: timedelta, prefix: str = "D_n") -> list[dict]:
    """Synthetic discussions from start (inclusive) to end (exclusive)."""
    items, moment = [], start
    while moment < end:
        items.append({"id": f"{prefix}{len(items)}", "createdAt": iso(moment)})
        moment += step
    return items


def at(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)  # type: ignore[misc]


# Four a day from 2025-11-28 to 2026-06-03: a page of 100 spans 25 days, inside the margin.
BUSY = every(at(2025, 11, 28), at(2026, 6, 3), timedelta(hours=6))


def ending(*tail: dict) -> list[dict]:
    """BUSY up to 2026-05-31, then `tail`: dense enough that the listing reaches probe mode."""
    return [n for n in BUSY if n["createdAt"] < "2026-05-31"] + list(tail)


def fetched_one(request, response, node_id: str) -> dict | None:
    """The node of a probe-mode fetch, if it is `node_id`."""
    if request.target != listing._LISTING_QUERY or request.variables["first"] != 1:
        return None
    nodes = response["data"]["repository"]["discussions"]["nodes"]
    return nodes[0] if nodes and nodes[0]["id"] == node_id else None


def page(nodes: list, end: int, more: bool) -> dict:
    info = {"hasNextPage": more, "endCursor": f"c{end}" if more or nodes else None}
    return {"data": {"repository": {"discussions": {"pageInfo": info, "nodes": nodes}}}}


def probe(nodes: list) -> dict:
    return {"data": {"repository": {"discussions": {"nodes": nodes}}}}


def served(items: list[dict], tamper=None) -> FakeGitHub:
    """A listing of `items` in order; cursor cN points after the Nth item."""

    def respond(request):
        start = int(request.variables["after"][1:]) if request.variables["after"] else 0
        if request.target == listing._PROBE_QUERY:
            response = probe(
                [{"createdAt": items[start]["createdAt"]}] if start < len(items) else []
            )
        else:
            assert request.target == listing._LISTING_QUERY
            chunk = items[start : start + request.variables["first"]]
            response = page(
                [dict(n) for n in chunk], start + len(chunk), start + len(chunk) < len(items)
            )
        return tamper(request, response) if tamper else response

    return FakeGitHub(respond)


def run(gh: FakeGitHub, span=DEVELOPMENT) -> tuple[dict, dict, dict]:
    counts: dict[str, int] = {}
    found, record = list_discussions(gh, PINNED, span, counts)
    return found, record, counts


def aborted(gh: FakeGitHub, span=DEVELOPMENT) -> tuple[Aborted, dict]:
    counts: dict[str, int] = {}
    with pytest.raises(Aborted) as info:
        list_discussions(gh, PINNED, span, counts)
    return info.value, counts


def expected(items: list[dict], span=DEVELOPMENT) -> dict[str, str]:
    return {
        n["id"]: n["createdAt"]
        for n in items
        if span[0] <= datetime.fromisoformat(n["createdAt"]) < span[1]
    }


# --- the listing ---


def test_every_discussion_in_the_window_is_listed_and_earlier_ones_are_counted():
    gh = served(BUSY)
    found, record, counts = run(gh)
    assert found == expected(BUSY)
    assert record["listed"] == len(found) == 182 * 4
    assert record["before_window"] == 12
    assert (record["page_size"], record["margin_days"]) == (10, 120)
    assert counts == {}
    assert served_at_or_after_cutoff(gh) == 1  # exactly the one probe that ends the listing


def test_pages_of_10_until_the_margin_then_a_probe_and_a_fetch_of_one():
    gh = served(BUSY)
    _, record, _ = run(gh)
    kinds = [
        ("probe" if r.target == listing._PROBE_QUERY else (r.variables or {})["first"])
        for r in gh.requests
    ]
    far = kinds.index("probe")
    assert set(kinds[:far]) == {10} and far == record["pages"]
    assert kinds[far:-1] == ["probe", 1] * ((len(kinds) - far - 1) // 2)
    assert kinds[-1] == "probe" and record["probes"] == kinds.count("probe")
    # The switch happens on the first page whose last discussion is within 120 days of the end.
    margin = CUTOFF - timedelta(days=120)
    assert datetime.fromisoformat(BUSY[10 * far - 1]["createdAt"]) >= margin
    assert datetime.fromisoformat(BUSY[10 * (far - 1) - 1]["createdAt"]) < margin


def test_a_discussion_exactly_at_the_cutoff_ends_the_listing_and_is_not_kept():
    items = ending(
        {"id": "D_last", "createdAt": "2026-05-31T23:59:59Z"},
        {"id": "D_edge", "createdAt": "2026-06-01T00:00:00Z"},
        {"id": "D_after", "createdAt": "2026-06-02T00:00:00Z"},
    )
    gh = served(items)
    found, _, _ = run(gh)
    assert "D_last" in found and "D_edge" not in found and "D_after" not in found
    assert served_at_or_after_cutoff(gh) == 1


def test_the_probe_value_is_never_shown_stored_or_written(tmp_path, capsys, caplog):
    items = ending({"id": "D_SENTINEL", "createdAt": SENTINEL_TIME})
    gh = served(items)
    found, record, counts = run(gh)
    text = repr((found, record, counts))
    assert SENTINEL_TIME not in text and "D_SENTINEL" not in text
    assert_no_sentinel(SENTINEL_TIME, caplog=caplog, capsys=capsys, folder=tmp_path)


def test_a_listing_that_ends_before_the_window_end_is_complete():
    items = every(at(2026, 5, 1), at(2026, 5, 3), timedelta(hours=12))
    found, _, _ = run(served(items))
    assert found == expected(items)


def test_an_empty_category_lists_nothing():
    found, record, _ = run(served([]))
    assert found == {} and record["listed"] == 0


def test_equal_creation_times_are_allowed():
    items = [{"id": f"D_t{i}", "createdAt": "2026-05-31T10:00:00Z"} for i in range(3)]
    found, _, _ = run(served(items))
    assert len(found) == 3


def test_a_window_ending_before_the_cutoff_stops_at_its_own_end():
    pre = WINDOWS["pre-window"]
    items = every(at(2025, 9, 1), at(2025, 12, 5), timedelta(hours=6))
    gh = served(items)
    found, _, _ = run(gh, pre)
    assert found == expected(items, pre)
    assert gh.requests[-1].target == listing._PROBE_QUERY  # stopped by a probe at its own end


@pytest.mark.parametrize(
    "span",
    [(at(2026, 5, 1), at(2026, 6, 2)), (CUTOFF, at(2026, 7, 1))],
)
def test_a_forbidden_span_makes_zero_calls(span):
    gh = served(BUSY)
    with pytest.raises(Refused) as info:
        list_discussions(gh, PINNED, span, {})
    assert info.value.reason == Reason.WINDOW_GUARD
    assert gh.requests == []


# --- crossing the boundary ---


SPARSE = every(at(2025, 12, 1), at(2026, 1, 6), timedelta(days=1)) + [
    {"id": "D_x1", "createdAt": "2026-06-05T00:00:00Z"},
    {"id": "D_x2", "createdAt": "2026-06-06T00:00:00Z"},
]  # 36 discussions, then two after the cutoff: the fourth page of 10 reaches past it


def crossing_page(response) -> list | None:
    """The node array of a response that holds a post-cutoff discussion."""
    nodes = response["data"]["repository"]["discussions"]["nodes"]
    return nodes if any(n["createdAt"] >= "2026-06" for n in nodes) else None


@pytest.mark.crosses_cutoff
def test_a_page_that_crosses_the_cutoff_aborts_and_records_only_the_count():
    gh = served(SPARSE)
    error, counts = aborted(gh)
    assert error.reason == Reason.LISTING_BOUNDARY_CROSSED
    assert counts == {"crossed": 2}


@pytest.mark.crosses_cutoff
def test_an_all_post_cutoff_page_after_a_gap_receives_at_most_10():
    """K01's counterexample: a page ends well before the margin, then a gap, then 100 discussions
    after the cutoff. The next request asks for 10, so at most 10 arrive."""
    late = every(at(2026, 6, 2), at(2026, 6, 27), timedelta(hours=6), prefix="D_late")  # 100
    gh = served(every(at(2025, 12, 1), at(2025, 12, 11), timedelta(days=1)) + late)
    error, counts = aborted(gh)
    assert error.reason == Reason.LISTING_BOUNDARY_CROSSED and counts == {"crossed": 10}
    assert served_at_or_after_cutoff(gh) == 10
    assert [(r.variables or {})["first"] for r in gh.requests] == [10, 10]


@pytest.mark.crosses_cutoff
def test_a_crossing_page_s_ids_times_and_cursor_are_never_shown(tmp_path, capsys, caplog):
    cursor = "CURSOR-SENTINEL"

    def tamper(request, response):
        if crossing_page(response) is not None:
            response["data"]["repository"]["discussions"]["pageInfo"]["endCursor"] = cursor
            response["data"]["repository"]["discussions"]["nodes"][-1]["id"] = "D_SENTINEL"
        return response

    error, counts = aborted(served(SPARSE, tamper))
    for sentinel in (cursor, "D_SENTINEL", "2026-06-06"):
        assert sentinel not in repr(counts)
        assert_no_sentinel(sentinel, exc=error, caplog=caplog, capsys=capsys, folder=tmp_path)


@pytest.mark.crosses_cutoff
@pytest.mark.parametrize(
    "extra",
    [
        {"id": "MDEwOkRpc2N1c3Npb24x", "createdAt": "2026-01-01T00:00:00Z"},  # legacy ID
        {"createdAt": "2026-01-01T00:00:00Z"},  # no ID
        {"id": "D_back", "createdAt": "2025-12-02T00:00:00Z"},  # order decreased
        {"id": "D_n0", "createdAt": "2026-01-05T00:00:00Z"},  # duplicate ID
        7,  # not an object
    ],
)
def test_the_boundary_pass_runs_before_any_other_check_on_the_page(extra):
    def tamper(request, response):
        nodes = crossing_page(response)
        if nodes is not None:
            nodes.insert(len(nodes) - 2, extra)
        return response

    error, counts = aborted(served(SPARSE, tamper))
    assert error.reason == Reason.LISTING_BOUNDARY_CROSSED and counts == {"crossed": 2}


@pytest.mark.crosses_cutoff
def test_an_oversized_crossing_page_counts_its_crossing_first():
    def tamper(request, response):
        nodes = crossing_page(response)
        if nodes is not None:
            nodes.extend(
                {"id": f"D_extra{i}", "createdAt": "2026-06-07T00:00:00Z"} for i in range(5)
            )
        return response

    error, counts = aborted(served(SPARSE, tamper))
    assert error.reason == Reason.LISTING_BOUNDARY_CROSSED and counts == {"crossed": 7}


def test_a_page_larger_than_asked_for_aborts():
    def tamper(request, response):
        if request.variables["after"] is None:
            response["data"]["repository"]["discussions"]["nodes"] = [dict(n) for n in BUSY[:11]]
        return response

    error, _ = aborted(served(BUSY, tamper))
    assert error.reason == Reason.LISTING_RESPONSE_INVALID


@pytest.mark.crosses_cutoff
def test_a_probe_mode_fetch_that_returns_a_post_cutoff_discussion_counts_as_a_crossing():
    items = ending({"id": "D_ok", "createdAt": "2026-05-31T01:00:00Z"})

    def tamper(request, response):  # the probe saw a pre-cutoff time; the fetch got another node
        if fetched_one(request, response, "D_ok"):
            response["data"]["repository"]["discussions"]["nodes"] = [
                {"id": "D_late", "createdAt": SENTINEL_TIME}
            ]
        return response

    error, counts = aborted(served(items, tamper))
    assert error.reason == Reason.LISTING_BOUNDARY_CROSSED and counts == {"crossed": 1}


@pytest.mark.crosses_cutoff
def test_an_oversized_probe_holding_a_post_cutoff_time_is_a_crossing():
    def tamper(request, response):
        if request.target == listing._PROBE_QUERY:
            response["data"]["repository"]["discussions"]["nodes"] = [
                {"createdAt": "2026-05-31T09:00:00Z"},
                {"createdAt": SENTINEL_TIME},
            ]
        return response

    error, counts = aborted(served(BUSY, tamper))
    assert error.reason == Reason.LISTING_BOUNDARY_CROSSED and counts == {"crossed": 1}


# --- a listing that ends early ---


def test_an_empty_probe_after_an_advertised_next_page_aborts():
    def tamper(request, response):
        if request.target == listing._PROBE_QUERY:
            response["data"]["repository"]["discussions"]["nodes"] = []
        return response

    error, _ = aborted(served(BUSY, tamper))
    assert (error.reason, error.detail) == (Reason.LISTING_UNSTABLE, Detail.PREMATURE_END)


def test_an_empty_page_after_an_advertised_next_page_aborts():
    def tamper(request, response):
        if request.variables["after"] == "c20":
            response["data"]["repository"]["discussions"]["nodes"] = []
            response["data"]["repository"]["discussions"]["pageInfo"]["hasNextPage"] = False
        return response

    error, _ = aborted(served(BUSY, tamper))
    assert (error.reason, error.detail) == (Reason.LISTING_UNSTABLE, Detail.PREMATURE_END)


def test_an_empty_first_page_that_advertises_more_aborts():
    error, _ = aborted(FakeGitHub(lambda request: page([], 0, True)))
    assert (error.reason, error.detail) == (Reason.LISTING_UNSTABLE, Detail.PREMATURE_END)


# --- the guard itself ---


def _planted_fake() -> FakeGitHub:
    return served(BUSY)


@pytest.mark.plants_guard_violation
def test_the_guard_trips_on_pages_larger_than_10(monkeypatch):
    monkeypatch.setattr(listing, "PAGE", 100)
    gh = _planted_fake()
    run(gh)
    assert "a listing page asked for more than allowed" in listing_violations(gh)


@pytest.mark.plants_guard_violation
def test_the_guard_trips_when_paging_ignores_the_margin(monkeypatch):
    monkeypatch.setattr(listing, "MARGIN", timedelta(0))
    gh = _planted_fake()
    aborted(gh)
    assert served_at_or_after_cutoff(gh) > 1
    assert "a listing fetch received a post-cutoff discussion" in listing_violations(gh)


@pytest.mark.plants_guard_violation
def test_the_guard_trips_on_a_retryable_boundary_request():
    gh = _planted_fake()
    gh.graphql(listing._LISTING_QUERY, {"categoryId": PINNED, "first": 10, "after": None})
    assert listing_violations(gh) == ["a boundary-sensitive request is not marked single_attempt"]


@pytest.mark.plants_guard_violation
def test_the_guard_trips_on_two_post_cutoff_probes():
    gh = _planted_fake()
    for after in ("c740", "c741"):  # BUSY's first two positions past the cutoff
        gh.graphql(
            listing._PROBE_QUERY, {"categoryId": PINNED, "after": after}, single_attempt=True
        )
    assert listing_violations(gh) == ["probes received more than one post-cutoff time"]


# --- the probe ---


def _fields(node) -> list[FieldNode]:
    """The fields selected directly under a node."""
    fields = [f for f in node.selection_set.selections if isinstance(f, FieldNode)]
    assert len(fields) == len(node.selection_set.selections)  # no fragments to hide a field in
    return fields


def _selections(query: str) -> dict[str, list[str]]:
    """Field names selected under `discussions` and under its `nodes`."""
    operation = parse(query).definitions[0]
    assert isinstance(operation, OperationDefinitionNode)
    (repository,) = _fields(operation)
    (discussions,) = _fields(repository)
    fields = _fields(discussions)
    nodes = [f for f in fields if f.name.value == "nodes"]
    return {
        "discussions": [f.name.value for f in fields],
        "nodes": [f.name.value for f in _fields(nodes[0])] if nodes else [],
    }


def test_the_probe_selects_the_creation_time_and_nothing_else():
    assert _selections(listing._PROBE_QUERY) == {"discussions": ["nodes"], "nodes": ["createdAt"]}


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("nodes { createdAt }", "pageInfo { endCursor } nodes { createdAt }"),
        ("nodes { createdAt }", "nodes { id createdAt }"),
        ("nodes { createdAt }", "edges { cursor } nodes { createdAt }"),
    ],
)
def test_a_probe_that_selects_more_fails_the_check(old, new):
    assert old in listing._PROBE_QUERY
    planted = listing._PROBE_QUERY.replace(old, new)
    assert _selections(planted) != {"discussions": ["nodes"], "nodes": ["createdAt"]}


def test_the_probe_asks_for_one_discussion():
    assert "first: 1," in listing._PROBE_QUERY


def test_a_fetch_that_differs_from_its_probe_aborts():
    items = ending({"id": "D_x", "createdAt": "2026-05-31T08:00:00Z"})

    def tamper(request, response):
        node = fetched_one(request, response, "D_x")
        if node:
            node["createdAt"] = "2026-05-31T09:00:00Z"
        return response

    error, counts = aborted(served(items, tamper))
    assert (error.reason, error.detail) == (Reason.LISTING_UNSTABLE, Detail.PROBE_MISMATCH)
    # #77: how far it got, and that it was in probe mode; D_x itself was not listed
    assert counts == {"listed_so_far": len(expected(items)) - 1, "probe_mode": 1}


def test_a_probe_mode_fetch_with_two_discussions_aborts():
    items = ending({"id": "D_x", "createdAt": "2026-05-31T08:00:00Z"})

    def tamper(request, response):
        if fetched_one(request, response, "D_x"):
            nodes = response["data"]["repository"]["discussions"]["nodes"]
            nodes.append({"id": "D_y", "createdAt": "2026-05-31T09:00:00Z"})
        return response

    error, _ = aborted(served(items, tamper))
    assert error.reason == Reason.LISTING_RESPONSE_INVALID


def test_a_fetch_at_the_probe_cursor_with_no_discussion_is_a_premature_end():
    """Re-audit L04: emptiness has one detail; probe_mismatch is a node at another instant."""
    items = ending({"id": "D_x", "createdAt": "2026-05-31T08:00:00Z"})

    def tamper(request, response):
        if fetched_one(request, response, "D_x"):
            response["data"]["repository"]["discussions"]["nodes"] = []
        return response

    error, _ = aborted(served(items, tamper))
    assert (error.reason, error.detail) == (Reason.LISTING_UNSTABLE, Detail.PREMATURE_END)


@pytest.mark.parametrize(
    "nodes",
    [
        None,
        "x",
        [{"createdAt": "2026-05-30T09:00:00Z"}, {"createdAt": "2026-05-30T10:00:00Z"}],
        [{"createdAt": "2026-05-30T09:00:00"}],  # naive
        [{"createdAt": "soon"}],
        [{}],
        [None],
    ],
)
def test_a_malformed_probe_aborts(nodes):
    def tamper(request, response):
        if request.target == listing._PROBE_QUERY:
            response["data"]["repository"]["discussions"]["nodes"] = nodes
        return response

    error, _ = aborted(served(BUSY, tamper))
    assert error.reason == Reason.LISTING_RESPONSE_INVALID


# --- page checks ---


def tampered_first_page(change) -> FakeGitHub:
    def tamper(request, response):
        if request.target == listing._LISTING_QUERY and request.variables["after"] is None:
            change(response["data"]["repository"]["discussions"])
        return response

    return served(BUSY, tamper)


def _set(key, value):
    return lambda discussions: discussions.__setitem__(key, value)


def _node(index, value):
    return lambda discussions: discussions["nodes"].__setitem__(index, value)


@pytest.mark.parametrize(
    "change",
    [
        _set("nodes", None),
        _set("nodes", {"id": "D_n0"}),
        _node(3, None),
        _node(3, []),
        _node(3, {"id": 5, "createdAt": "2025-11-28T18:00:00Z"}),
        _node(3, {"id": "D_n3"}),
        _node(3, {"id": "D_n3", "createdAt": "2025-11-28T18:00:00"}),  # naive
        _node(3, {"id": "D_", "createdAt": "2025-11-28T18:00:00Z"}),  # bare prefix
    ],
)
def test_a_malformed_page_aborts(change):
    error, _ = aborted(tampered_first_page(change))
    assert error.reason == Reason.LISTING_RESPONSE_INVALID


def test_a_response_without_the_connection_aborts():
    gh = FakeGitHub(lambda request: {"data": {"repository": None}})
    error, _ = aborted(gh)
    assert error.reason == Reason.LISTING_RESPONSE_INVALID


def test_a_legacy_id_is_refused():
    gh = tampered_first_page(
        _node(3, {"id": "MDEwOkRpc2N1c3Npb24x", "createdAt": "2025-11-28T18:00:00Z"})
    )
    counts: dict[str, int] = {}
    with pytest.raises(Refused) as info:
        list_discussions(gh, PINNED, DEVELOPMENT, counts)
    assert info.value.reason == Reason.LEGACY_NODE_ID
    assert counts == {}  # a refusal is not an abort: no progress counts (#77)


def third_page_fails(error: BaseException) -> FakeGitHub:
    def tamper(request, response):
        if request.variables["after"] == "c20":
            raise error
        return response

    return served(BUSY, tamper)


@pytest.mark.parametrize(
    "error",
    [TransportError(1, category="server_error"), Aborted(Reason.LISTING_RESPONSE_INVALID)],
    ids=["transport", "aborted"],
)
def test_a_listing_abort_in_page_mode_records_how_far_it_got(error):
    """#77: 20 read in two pages, 12 of them before the window."""
    counts: dict[str, int] = {}
    with pytest.raises(type(error)):
        list_discussions(third_page_fails(error), PINNED, DEVELOPMENT, counts)
    assert counts == {"listed_so_far": 8, "probe_mode": 0}


def test_a_decrease_in_creation_time_aborts():
    error, _ = aborted(
        tampered_first_page(_node(3, {"id": "D_n3", "createdAt": "2025-11-01T00:00:00Z"}))
    )
    assert (error.reason, error.detail) == (Reason.LISTING_UNSTABLE, Detail.ORDER_DECREASED)


def test_a_decrease_across_pages_aborts():
    def tamper(request, response):
        if request.variables["after"] == "c10":
            response["data"]["repository"]["discussions"]["nodes"][0]["createdAt"] = (
                "2025-11-28T00:00:00Z"
            )
        return response

    error, _ = aborted(served(BUSY, tamper))
    assert (error.reason, error.detail) == (Reason.LISTING_UNSTABLE, Detail.ORDER_DECREASED)


def test_an_id_read_twice_aborts():
    error, _ = aborted(
        tampered_first_page(_node(3, {"id": "D_n2", "createdAt": "2025-11-28T18:00:00Z"}))
    )
    assert (error.reason, error.detail) == (Reason.LISTING_UNSTABLE, Detail.DUPLICATE_ID)


def test_a_repeated_cursor_aborts_with_the_strict_pager():
    def tamper(request, response):
        discussions = response["data"]["repository"]["discussions"]
        if "pageInfo" in discussions and discussions["pageInfo"]["hasNextPage"]:
            discussions["pageInfo"]["endCursor"] = "c100"
        return response

    error, _ = aborted(served(BUSY, tamper))
    assert (error.reason, error.detail) == (Reason.PAGER_INVALID, Detail.BAD_CURSOR)


def test_a_pager_that_never_ends_stops_at_the_work_limit(monkeypatch):
    monkeypatch.setattr(listing, "MAX_REQUESTS", 5)
    pages = iter(range(1, 100))

    def endless(request):
        n = next(pages)
        return page([{"id": f"D_w{n}", "createdAt": f"2020-01-01T00:00:{n:02d}Z"}], n, True)

    gh = FakeGitHub(endless)
    error, _ = aborted(gh)
    assert error.reason == Reason.LISTING_WORK_LIMIT
    assert len(gh.requests) == 5


# --- the search check ---


def search_and_lookup(hits: list[dict], categories: dict[str, object], lookups: list) -> FakeGitHub:
    """Search returns `hits` in every slice; the category lookup answers from `categories`."""

    def respond(request):
        if request.target == search._SEARCH_QUERY:
            month = request.variables["query"].split("created:")[1][:7]
            mine = [h for h in hits if h["createdAt"].startswith(month)]
            offset, size = int(request.variables["after"] or 0), request.variables["first"]
            more = offset + size < len(mine)
            return search_page(len(mine), mine[offset : offset + size], str(offset + size), more)
        assert request.target == listing._CATEGORY_QUERY
        lookups.append(list(request.variables["ids"]))
        return {"data": {"nodes": [categories.get(i) for i in request.variables["ids"]]}}

    return FakeGitHub(respond)


HITS = [
    {"id": "D_a", "createdAt": "2026-01-05T00:00:00Z"},
    {"id": "D_b", "createdAt": "2026-02-05T00:00:00Z"},
]


LISTED = {h["id"]: h["createdAt"] for h in HITS}
A_ONLY = {"D_a": "2026-01-05T00:00:00Z"}


@pytest.mark.crosses_cutoff
def test_the_search_check_records_a_search_crossing_in_the_attempt_counts():
    late = [{"id": "D_late", "createdAt": "2026-06-02T00:00:00Z"}]
    gh = FakeGitHub(lambda request: search_page(1, late))
    counts: dict[str, int] = {}
    with pytest.raises(Aborted) as info:
        check_against_search(gh, PINNED, DEVELOPMENT, {}, counts)
    assert info.value.reason == Reason.SEARCH_BOUNDARY_VIOLATION
    assert counts == {"crossed": 1}


def test_a_hit_listed_at_another_instant_aborts():
    gh = search_and_lookup(HITS, {}, [])
    with pytest.raises(Aborted) as info:
        check_against_search(gh, PINNED, DEVELOPMENT, LISTED | {"D_a": "2026-01-05T00:00:01Z"}, {})
    assert (info.value.reason, info.value.detail) == (Reason.LISTING_UNSTABLE, Detail.TIME_MISMATCH)


@pytest.mark.parametrize("listed_at", ["2026-01-05T00:00:00+00:00", "2026-01-05T01:00:00+01:00"])
def test_a_hit_listed_at_the_same_instant_in_another_offset_passes(listed_at):
    gh = search_and_lookup(HITS, {}, [])
    check_against_search(gh, PINNED, DEVELOPMENT, LISTED | {"D_a": listed_at}, {})


def test_every_creation_time_comparison_is_on_the_parsed_instant():
    assert listing.same_instant("2026-01-05T00:00:00Z", "2026-01-05T00:00:00+00:00")
    assert listing.same_instant("2026-01-05T00:00:00.500Z", "2026-01-05T00:00:00.500000+00:00")
    assert not listing.same_instant("2026-01-05T00:00:00Z", "2026-01-05T00:00:00.001Z")
    assert not listing.same_instant("2026-01-05T00:00:00", "2026-01-05T00:00:00")  # naive


FRACTIONAL = "2026-01-05T00:00:00.500Z"


@pytest.mark.parametrize(
    ("searched", "passes"), [(FRACTIONAL, True), ("2026-01-05T00:00:00.000Z", False)]
)
def test_a_fractional_creation_time_is_compared_in_full_against_search(searched, passes):
    """Counterexample L02: the listing must keep .500Z, not the whole second."""
    found, _, _ = run(served([{"id": "D_a", "createdAt": FRACTIONAL}]))
    gh = search_and_lookup([{"id": "D_a", "createdAt": searched}], {}, [])
    if passes:
        check_against_search(gh, PINNED, DEVELOPMENT, found, {})
        return
    with pytest.raises(Aborted) as info:
        check_against_search(gh, PINNED, DEVELOPMENT, found, {})
    assert (info.value.reason, info.value.detail) == (Reason.LISTING_UNSTABLE, Detail.TIME_MISMATCH)


def found_in(category: str) -> dict:
    return {"id": "D_b", "category": {"id": category}}


def test_search_hits_all_in_the_listing_need_no_lookup():
    lookups: list = []
    gh = search_and_lookup(HITS, {}, lookups)
    slices, _ = check_against_search(
        gh, PINNED, DEVELOPMENT, LISTED | {"D_c": "2026-03-01T00:00:00Z"}, {}
    )
    assert lookups == [] and len(slices) == 6


# The in-category count: search hits the listing has, so each was checked (#81, ADR 0037).
@pytest.mark.parametrize(
    ("hits", "categories", "listed", "expected"),
    [
        (HITS, {}, LISTED, 2),  # all hits in the category
        (HITS, {"D_b": found_in("DIC_other")}, A_ONLY, 1),  # some
        (
            HITS,
            {"D_a": {"id": "D_a", "category": {"id": "DIC_other"}}, "D_b": found_in("DIC_other")},
            {},
            0,
        ),  # none: the check passes vacuously, and the count shows it
        ([], {}, {}, 0),  # no hits at all
        # Negative controls: the intersection, not len(listed) = 3 nor len(hits) = 2.
        (HITS, {}, LISTED | {"D_c": "2026-03-01T00:00:00Z"}, 2),
        (HITS, {"D_b": found_in("DIC_other")}, A_ONLY | {"D_c": "2026-03-01T00:00:00Z"}, 1),
    ],
    ids=["all", "some", "none", "no-hits", "not-len-listed", "not-len-hits"],
)
def test_the_search_check_counts_the_hits_it_checked_against_the_listing(
    hits, categories, listed, expected
):
    gh = search_and_lookup(hits, categories, [])
    _, search_in_category = check_against_search(gh, PINNED, DEVELOPMENT, listed, {})
    assert search_in_category == expected


def test_a_missing_hit_in_another_category_passes_after_one_lookup():
    lookups: list = []
    gh = search_and_lookup(HITS, {"D_b": found_in("DIC_other")}, lookups)
    check_against_search(gh, PINNED, DEVELOPMENT, A_ONLY, {})
    assert lookups == [["D_b"]]


def test_a_missing_hit_in_the_pinned_category_aborts():
    gh = search_and_lookup(HITS, {"D_b": found_in(PINNED)}, [])
    with pytest.raises(Aborted) as info:
        check_against_search(gh, PINNED, DEVELOPMENT, A_ONLY, {})
    assert info.value.reason == Reason.LISTING_INCOMPLETE


@pytest.mark.parametrize(
    "answer",
    [
        None,
        {},
        {"id": "D_other", "category": {"id": "DIC_x"}},
        {"id": "D_b"},
        {"id": "D_b", "category": None},
        {"id": "D_b", "category": {"id": 3}},
        {"id": "D_b", "category": {"id": ""}},
        {"id": "D_b", "category": {"id": "DIC_"}},
    ],
)
def test_a_malformed_lookup_aborts(answer):
    gh = search_and_lookup(HITS, {"D_b": answer}, [])
    with pytest.raises(Aborted) as info:
        check_against_search(gh, PINNED, DEVELOPMENT, A_ONLY, {})
    assert info.value.reason == Reason.LISTING_RESPONSE_INVALID


def test_a_lookup_with_the_wrong_number_of_items_aborts():
    def respond(request):
        if request.target == search._SEARCH_QUERY:
            return (
                search_page(len(HITS[:1]), HITS[:1])
                if "2026-01" in request.variables["query"]
                else search_page(0, [])
            )
        return {"data": {"nodes": []}}

    with pytest.raises(Aborted) as info:
        check_against_search(FakeGitHub(respond), PINNED, DEVELOPMENT, {}, {})
    assert info.value.reason == Reason.LISTING_RESPONSE_INVALID


def test_lookups_go_in_batches_of_at_most_100():
    hits = every(at(2026, 1, 1), at(2026, 1, 11), timedelta(hours=1), prefix="D_h")  # 240 hits
    lookups: list = []
    gh = search_and_lookup(
        hits, {h["id"]: {"id": h["id"], "category": {"id": "DIC_other"}} for h in hits}, lookups
    )
    check_against_search(gh, PINNED, DEVELOPMENT, {}, {})
    assert [len(batch) for batch in lookups] == [100, 100, 40]


def test_a_lookup_response_without_data_aborts():
    # pinned before the #150 rewrite: the handler's code had no test
    def respond(request):
        if request.target == search._SEARCH_QUERY:
            month = request.variables["query"].split("created:")[1][:7]
            mine = [h for h in HITS if h["createdAt"].startswith(month)]
            return search_page(len(mine), mine)
        return {"data": None}

    with pytest.raises(Aborted) as info:
        check_against_search(FakeGitHub(respond), PINNED, DEVELOPMENT, {}, {})
    assert info.value.reason == Reason.LISTING_RESPONSE_INVALID
