"""Discovery by category listing: boundary probe, pass order and the search check (ADR 0034).

Synthetic IDs and times only.
"""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import assert_no_sentinel, served_at_or_after_cutoff
from graphql import FieldNode, OperationDefinitionNode, parse
from test_search import search_page

from specwalk import listing, search
from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.github import FakeGitHub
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
    """BUSY up to 2026-05-31, then `tail`: dense enough that the listing reaches near mode."""
    return [n for n in BUSY if n["createdAt"] < "2026-05-31"] + list(tail)


def fetched_one(request, response, node_id: str) -> dict | None:
    """The node of a near-mode fetch, if it is `node_id`."""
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
    assert (record["page_size"], record["margin_days"]) == (100, 60)
    assert counts == {}
    assert served_at_or_after_cutoff(gh) == 1  # exactly the one probe that ends the listing


def test_far_pages_of_100_until_the_margin_then_a_probe_and_a_fetch_of_one():
    gh = served(BUSY)
    _, record, _ = run(gh)
    kinds = [
        ("probe" if r.target == listing._PROBE_QUERY else (r.variables or {})["first"])
        for r in gh.requests
    ]
    far = kinds.index("probe")
    assert set(kinds[:far]) == {100} and far == record["pages"]
    assert kinds[far:-1] == ["probe", 1] * ((len(kinds) - far - 1) // 2)
    assert kinds[-1] == "probe" and record["probes"] == kinds.count("probe")
    # The switch happens on the first page whose last discussion is within 60 days of the end.
    last_far = BUSY[100 * far - 1]["createdAt"]
    assert datetime.fromisoformat(last_far) >= CUTOFF - timedelta(days=60)
    assert datetime.fromisoformat(BUSY[100 * (far - 1) - 1]["createdAt"]) < CUTOFF - timedelta(
        days=60
    )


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


SPARSE = every(at(2026, 1, 1), at(2026, 3, 1), timedelta(days=1)) + [
    {"id": "D_x1", "createdAt": "2026-06-05T00:00:00Z"},
    {"id": "D_x2", "createdAt": "2026-06-06T00:00:00Z"},
]  # 59 discussions, then two after the cutoff: one far page reaches past it


@pytest.mark.crosses_cutoff
def test_a_far_page_that_crosses_the_cutoff_aborts_and_records_only_the_count():
    gh = served(SPARSE)
    error, counts = aborted(gh)
    assert error.reason == Reason.LISTING_BOUNDARY_CROSSED
    assert counts == {"crossed": 2}


@pytest.mark.crosses_cutoff
@pytest.mark.parametrize(
    "extra",
    [
        {"id": "MDEwOkRpc2N1c3Npb24x", "createdAt": "2026-01-01T00:00:00Z"},  # legacy ID
        {"createdAt": "2026-01-01T00:00:00Z"},  # no ID
        {"id": "D_back", "createdAt": "2025-12-02T00:00:00Z"},  # order decreased
        {"id": "D_n0", "createdAt": "2026-03-01T00:00:00Z"},  # duplicate ID
        7,  # not an object
    ],
)
def test_the_boundary_pass_runs_before_any_other_check_on_the_page(extra):
    def tamper(request, response):
        nodes = response["data"]["repository"]["discussions"]["nodes"]
        nodes.insert(len(nodes) - 2, extra)
        return response

    error, counts = aborted(served(SPARSE, tamper))
    assert error.reason == Reason.LISTING_BOUNDARY_CROSSED and counts == {"crossed": 2}


@pytest.mark.crosses_cutoff
def test_a_near_mode_fetch_that_returns_a_post_cutoff_discussion_counts_as_a_crossing():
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
def test_the_cutoff_fixture_bites_when_far_mode_ignores_the_margin(monkeypatch):
    """Negative control: without the margin, a far page serves several post-cutoff nodes."""
    monkeypatch.setattr(listing, "MARGIN", timedelta(0))
    gh = served(BUSY)
    aborted(gh)
    assert served_at_or_after_cutoff(gh) > 1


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

    error, _ = aborted(served(items, tamper))
    assert (error.reason, error.detail) == (Reason.LISTING_UNSTABLE, Detail.PROBE_MISMATCH)


def test_a_fetch_at_the_probe_cursor_with_no_discussion_aborts():
    items = ending({"id": "D_x", "createdAt": "2026-05-31T08:00:00Z"})

    def tamper(request, response):
        if fetched_one(request, response, "D_x"):
            response["data"]["repository"]["discussions"]["nodes"] = []
        return response

    error, _ = aborted(served(items, tamper))
    assert (error.reason, error.detail) == (Reason.LISTING_UNSTABLE, Detail.PROBE_MISMATCH)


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
    with pytest.raises(Refused) as info:
        run(gh)
    assert info.value.reason == Reason.LEGACY_NODE_ID


def test_a_decrease_in_creation_time_aborts():
    error, _ = aborted(
        tampered_first_page(_node(3, {"id": "D_n3", "createdAt": "2025-11-01T00:00:00Z"}))
    )
    assert (error.reason, error.detail) == (Reason.LISTING_UNSTABLE, Detail.ORDER_DECREASED)


def test_a_decrease_across_pages_aborts():
    def tamper(request, response):
        if request.variables["after"] == "c100":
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
    gh = FakeGitHub(lambda request: page([], next(pages), True))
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
            return search_page(len(mine), mine)
        assert request.target == listing._CATEGORY_QUERY
        lookups.append(list(request.variables["ids"]))
        return {"data": {"nodes": [categories.get(i) for i in request.variables["ids"]]}}

    return FakeGitHub(respond)


HITS = [
    {"id": "D_a", "createdAt": "2026-01-05T00:00:00Z"},
    {"id": "D_b", "createdAt": "2026-02-05T00:00:00Z"},
]


def found_in(category: str) -> dict:
    return {"id": "D_b", "category": {"id": category}}


def test_search_hits_all_in_the_listing_need_no_lookup():
    lookups: list = []
    gh = search_and_lookup(HITS, {}, lookups)
    slices = check_against_search(gh, PINNED, DEVELOPMENT, {"D_a": "", "D_b": "", "D_c": ""})
    assert lookups == [] and len(slices) == 6


def test_a_missing_hit_in_another_category_passes_after_one_lookup():
    lookups: list = []
    gh = search_and_lookup(HITS, {"D_b": found_in("DIC_other")}, lookups)
    check_against_search(gh, PINNED, DEVELOPMENT, {"D_a": ""})
    assert lookups == [["D_b"]]


def test_a_missing_hit_in_the_pinned_category_aborts():
    gh = search_and_lookup(HITS, {"D_b": found_in(PINNED)}, [])
    with pytest.raises(Aborted) as info:
        check_against_search(gh, PINNED, DEVELOPMENT, {"D_a": ""})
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
        check_against_search(gh, PINNED, DEVELOPMENT, {"D_a": ""})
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
        check_against_search(FakeGitHub(respond), PINNED, DEVELOPMENT, {})
    assert info.value.reason == Reason.LISTING_RESPONSE_INVALID


def test_lookups_go_in_batches_of_at_most_100():
    hits = every(at(2026, 1, 1), at(2026, 1, 11), timedelta(hours=1), prefix="D_h")  # 240 hits
    lookups: list = []
    gh = search_and_lookup(
        hits, {h["id"]: {"id": h["id"], "category": {"id": "DIC_other"}} for h in hits}, lookups
    )
    check_against_search(gh, PINNED, DEVELOPMENT, {})
    assert [len(batch) for batch in lookups] == [100, 100, 40]
