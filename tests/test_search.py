from datetime import UTC, datetime, timedelta, timezone

import pytest
from conftest import (
    assert_no_sentinel,
    assert_search_before_cutoff,
    listing_violations,
    search_bounds,
    served_at_or_after_cutoff,
)

import specwalk.search
from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.github import FakeGitHub
from specwalk.search import find_discussions, search_query
from specwalk.windows import WINDOWS, month_slices, split

SECOND = timedelta(seconds=1)
CUTOFF = datetime(2026, 6, 1, tzinfo=UTC)


def at(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)  # type: ignore[misc]


def test_the_half_open_end_becomes_the_last_included_second():
    assert search_query((at(2026, 5, 1), CUTOFF)) == (
        "repo:renovatebot/renovate created:2026-05-01T00:00:00+00:00..2026-05-31T23:59:59+00:00"
    )


def test_bounds_with_an_offset_are_written_in_utc():
    plus_two = datetime(2025, 12, 1, 2, tzinfo=timezone(timedelta(hours=2)))
    assert search_query((plus_two, at(2025, 12, 2))).endswith(
        "created:2025-12-01T00:00:00+00:00..2025-12-01T23:59:59+00:00"
    )


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (at(2026, 5, 1), CUTOFF + SECOND),  # last included second is the cutoff itself
        (at(2026, 5, 1), at(2026, 7, 1)),
        (CUTOFF, CUTOFF + SECOND),
        (at(2026, 6, 1), at(2026, 12, 5)),
    ],
    ids=["bound-at-cutoff", "bound-after", "start-at-cutoff", "holdout"],
)
def test_the_builder_refuses_a_span_that_bypassed_the_window_function(start, end):
    with pytest.raises(Refused) as info:
        search_query((start, end))
    assert info.value.reason == Reason.WINDOW_GUARD


@pytest.mark.parametrize(
    ("start", "end", "message"),
    [
        (datetime(2026, 5, 1), CUTOFF, "naive datetime"),
        (at(2026, 5, 1), datetime(2026, 6, 1), "naive datetime"),
        (at(2026, 5, 1), CUTOFF.replace(microsecond=1) - SECOND, "whole seconds"),
        (at(2026, 5, 1).replace(microsecond=500), at(2026, 5, 2), "whole seconds"),
        (at(2026, 5, 2), at(2026, 5, 2), "start must be before"),
    ],
    ids=["naive-start", "naive-end", "fractional-end", "fractional-start", "empty"],
)
def test_the_builder_rejects_bounds_it_cannot_write_exactly(start, end, message):
    with pytest.raises(ValueError, match=message):
        search_query((start, end))


def test_the_bound_checker_catches_a_bound_at_the_cutoff():
    assert_search_before_cutoff(search_query((at(2026, 5, 1), CUTOFF)))
    with pytest.raises(AssertionError, match="reaches the cutoff"):
        assert_search_before_cutoff("created:2026-05-01T00:00:00+00:00..2026-06-01T00:00:00+00:00")
    with pytest.raises(AssertionError, match="exactly one"):
        assert_search_before_cutoff("repo:renovatebot/renovate")


# --- find_discussions, against synthetic discussions served by the query's created: range


def node(number: int, created: str) -> dict:
    return {"id": f"D_kwDO{number:06d}", "createdAt": created}


def world(nodes: list[dict], *, page: int | None = None, extra: dict | None = None) -> FakeGitHub:
    """Serves `nodes` whose createdAt falls in the query's range, `page` per page (default: as
    many as the request asks for).

    `extra` maps a slice's start to nodes the server wrongly adds to that slice (and counts).
    """

    def respond(request):
        start, last = search_bounds(request.variables["query"])
        hits = [n for n in nodes if start <= datetime.fromisoformat(n["createdAt"]) <= last]
        hits += (extra or {}).get(start, [])
        offset = int(request.variables["after"] or 0)
        size = page or request.variables["first"]
        more = offset + size < len(hits)
        return search_page(len(hits), hits[offset : offset + size], str(offset + size), more)

    return FakeGitHub(respond)


def search_page(count: int, nodes: list, cursor: str | None = None, more: bool = False) -> dict:
    page_info = {"hasNextPage": more, "endCursor": cursor if more else None}
    return {"data": {"search": {"discussionCount": count, "pageInfo": page_info, "nodes": nodes}}}


def scripted(*pages: dict) -> FakeGitHub:
    """Serves the given pages in order, whatever the query."""
    queue = list(pages)
    return FakeGitHub(lambda request: queue.pop(0))


DEVELOPMENT = WINDOWS["development"]
DECEMBER = (at(2025, 12, 1), at(2026, 1, 1))


def test_finds_every_discussion_in_the_window_across_pages():
    nodes = [
        node(1, "2025-12-01T00:00:00Z"),
        node(2, "2025-12-15T08:30:00Z"),
        node(3, "2025-12-31T23:59:59Z"),
        node(4, "2026-03-03T03:03:03Z"),
        node(5, "2026-05-31T23:59:59Z"),
    ]
    gh = world(nodes, page=2)

    ids, records = find_discussions(gh, DEVELOPMENT, {})

    assert ids == {n["id"]: n["createdAt"] for n in nodes}
    assert [r["start"] for r in records] == [
        "2025-12-01T00:00:00Z",
        "2026-01-01T00:00:00Z",
        "2026-02-01T00:00:00Z",
        "2026-03-01T00:00:00Z",
        "2026-04-01T00:00:00Z",
        "2026-05-01T00:00:00Z",
    ]
    assert records[0] == {
        "query": (
            "repo:renovatebot/renovate created:2025-12-01T00:00:00+00:00..2025-12-31T23:59:59+00:00"
        ),
        "start": "2025-12-01T00:00:00Z",
        "end": "2026-01-01T00:00:00Z",
        "reported": 3,
        "split": False,
        "unique": 3,
        "duplicates": 0,
        "out_of_window": 0,
        "kept": 3,
    }
    assert [r["kept"] for r in records] == [3, 0, 0, 1, 0, 1]
    assert len(gh.requests) == 7  # December takes two pages


def test_the_pre_window_is_searched_by_the_same_path():
    gh = world([node(1, "2025-06-01T00:00:00Z"), node(2, "2025-11-30T23:59:59Z")])

    ids, records = find_discussions(gh, WINDOWS["pre-window"], {})

    assert sorted(ids) == ["D_kwDO000001", "D_kwDO000002"]
    assert records[-1]["query"].endswith(
        "created:2025-11-01T00:00:00+00:00..2025-11-30T23:59:59+00:00"
    )


@pytest.mark.parametrize(
    "span",
    [
        (at(2026, 5, 1), at(2026, 7, 1)),
        (at(2026, 5, 31), CUTOFF + SECOND),
        (CUTOFF, at(2026, 12, 5)),
    ],
    ids=["month-past-cutoff", "second-past-cutoff", "holdout"],
)
def test_a_forbidden_span_makes_zero_transport_calls(span):
    gh = world([node(1, "2026-05-02T00:00:00Z")])

    with pytest.raises(Refused) as info:
        find_discussions(gh, span, {})

    assert (info.value.reason, gh.requests) == (Reason.WINDOW_GUARD, [])


@pytest.mark.parametrize(
    "span",
    [(at(2026, 1, 1), at(2025, 12, 1)), (at(2026, 1, 1), at(2026, 1, 1))],
    ids=["reversed", "empty"],
)
def test_a_reversed_or_empty_span_is_rejected_not_returned_as_complete(span):
    gh = world([])

    with pytest.raises(ValueError, match="window start must be before its end"):
        find_discussions(gh, span, {})

    assert gh.requests == []


def test_a_span_given_with_an_offset_is_still_sliced_by_utc_calendar_month():
    plus_one = timezone(timedelta(hours=1))
    span = (at(2025, 12, 1).astimezone(plus_one), at(2026, 2, 1).astimezone(plus_one))

    _, records = find_discussions(world([]), span, {})

    assert [(r["start"], r["end"]) for r in records] == [
        ("2025-12-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        ("2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z"),
    ]


def spread(count: int, first_day: int, days: int) -> list[dict]:
    """`count` December discussions spread evenly over `days` days from `first_day`."""
    step = timedelta(days=days) / count
    return [
        node(i, (at(2025, 12, first_day) + i * step).strftime("%Y-%m-%dT%H:%M:%SZ"))
        for i in range(count)
    ]


def test_a_month_just_under_the_cap_is_paged_not_split():
    gh = world(spread(999, 1, 31))

    ids, records = find_discussions(gh, DECEMBER, {})

    assert len(ids) == 999
    assert [(r["reported"], r["split"], r["unique"]) for r in records] == [(999, False, 999)]
    assert len(gh.requests) == 100  # pages of 10


def completed(records: list[dict]) -> list[tuple[datetime, datetime]]:
    return [
        (datetime.fromisoformat(r["start"]), datetime.fromisoformat(r["end"]))
        for r in records
        if not r["split"]
    ]


def test_a_month_at_the_cap_splits_into_weeks():
    gh = world(spread(1000, 1, 31))

    ids, records = find_discussions(gh, DECEMBER, {})

    assert len(ids) == 1000
    assert (records[0]["reported"], records[0]["split"]) == (1000, True)
    assert "unique" not in records[0]
    assert completed(records) == split(DECEMBER)
    assert sum(r["kept"] for r in records if not r["split"]) == 1000


def test_a_week_at_the_cap_splits_into_days_and_the_slices_cover_the_window_once():
    nodes = spread(1000, 8, 7) + spread(10, 1, 7)  # week 2 at the cap, week 1 light
    nodes = [node(i, n["createdAt"]) for i, n in enumerate(nodes)]  # distinct IDs
    gh = world(nodes)

    ids, records = find_discussions(gh, DECEMBER, {})

    assert len(ids) == 1010
    assert [r["split"] for r in records][:3] == [True, False, True]
    slices = sorted(completed(records))
    assert slices[0][0] == DECEMBER[0] and slices[-1][1] == DECEMBER[1]
    assert all(a[1] == b[0] for a, b in zip(slices, slices[1:], strict=False))
    assert sum(1 for s, e in slices if e - s == timedelta(days=1)) == 7


def test_a_single_day_at_the_cap_stops_the_run():
    gh = world(spread(1000, 3, 1))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_CAP_REACHED


def test_a_missing_id_fails_the_completeness_check():
    gh = scripted(
        search_page(3, [node(1, "2025-12-02T00:00:00Z"), node(2, "2025-12-03T00:00:00Z")])
    )

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_INCOMPLETE


def test_a_duplicate_that_takes_a_missing_ids_place_fails_the_completeness_check():
    a, b = node(1, "2025-12-02T00:00:00Z"), node(2, "2025-12-03T00:00:00Z")
    gh = scripted(search_page(3, [a, b], "p1", True), search_page(3, [b]))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_INCOMPLETE


def test_duplicates_across_pages_are_deduplicated_and_counted():
    a, b, c = (node(i, f"2025-12-0{i + 1}T00:00:00Z") for i in (1, 2, 3))
    gh = scripted(search_page(3, [a, b], "p1", True), search_page(3, [b, c]))

    ids, records = find_discussions(gh, DECEMBER, {})

    assert sorted(ids) == [a["id"], b["id"], c["id"]]
    assert (records[0]["unique"], records[0]["duplicates"], records[0]["kept"]) == (3, 1, 3)


def test_a_null_node_leaves_the_slice_short():
    gh = scripted(search_page(2, [node(1, "2025-12-02T00:00:00Z"), None]))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_INCOMPLETE


def test_a_count_that_changes_between_pages_aborts():
    a, b = node(1, "2025-12-02T00:00:00Z"), node(2, "2025-12-03T00:00:00Z")
    gh = scripted(search_page(2, [a], "p1", True), search_page(1, [b]))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert (info.value.reason, info.value.detail) == (Reason.PAGER_INVALID, Detail.COUNT_CHANGED)


def endless_pager() -> FakeGitHub:
    """Every page repeats one node and offers a new cursor: the strict pager can't stop it."""
    pages = iter(range(10**9))
    return FakeGitHub(
        lambda request: search_page(1, [node(1, "2025-12-02T00:00:00Z")], f"c{next(pages)}", True)
    )


def test_a_pager_that_never_ends_hits_the_request_ceiling():
    gh = endless_pager()

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_WORK_LIMIT
    # 31 days x 3 split levels x 100 pages of 10 per slice under the cap, doubled.
    assert len(gh.requests) == 18600


def test_a_split_that_never_shrinks_hits_the_slice_ceiling(monkeypatch):
    monkeypatch.setattr(specwalk.search, "split", lambda piece: [piece])  # injected fault
    gh = world(spread(1000, 1, 31))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_WORK_LIMIT
    assert len(gh.requests) == 186  # 31 days x 3 split levels, doubled


BOUNDARY_ID = "D_kwDOSENTINEL41"
BOUNDARY_TIME = "2026-06-01T00:00:07Z"


@pytest.mark.crosses_cutoff  # the server returns a post-cutoff result on purpose
def test_a_result_at_or_after_the_cutoff_aborts_and_leaves_no_trace(capsys, caplog, tmp_path):
    may = at(2026, 5, 1)
    leak = {may: [node(1, "2026-05-31T23:59:59Z"), {"id": BOUNDARY_ID, "createdAt": BOUNDARY_TIME}]}
    gh = world([node(2, "2025-12-02T00:00:00Z")], extra=leak)

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DEVELOPMENT, {})

    assert info.value.reason == Reason.SEARCH_BOUNDARY_VIOLATION
    for sentinel in (BOUNDARY_ID, BOUNDARY_TIME, BOUNDARY_TIME[:19]):
        assert_no_sentinel(sentinel, exc=info.value, caplog=caplog, capsys=capsys, folder=tmp_path)


@pytest.mark.parametrize("created", ["2026-06-01T00:00:00Z", "2026-06-01T01:00:00+01:00"])
@pytest.mark.crosses_cutoff  # the server returns a post-cutoff result on purpose
def test_a_result_exactly_at_the_cutoff_is_a_boundary_violation(created):
    gh = world([], extra={at(2026, 5, 1): [node(1, created)]})

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DEVELOPMENT, {})

    assert info.value.reason == Reason.SEARCH_BOUNDARY_VIOLATION


DROPPED_ID = "D_kwDOSENTINEL42"


def test_results_outside_their_slice_are_dropped_and_only_counted(capsys, caplog, tmp_path):
    december = at(2025, 12, 1)
    wrong = [
        {"id": DROPPED_ID, "createdAt": "2025-11-30T23:59:59Z"},  # before the window
        {"id": DROPPED_ID + "B", "createdAt": "2026-01-01T00:00:00Z"},  # in a later slice
    ]
    gh = world([node(1, "2025-12-01T00:00:00Z")], extra={december: wrong})

    ids, records = find_discussions(gh, DEVELOPMENT, {})

    assert list(ids) == ["D_kwDO000001"]
    assert (records[0]["reported"], records[0]["unique"]) == (3, 3)
    assert (records[0]["out_of_window"], records[0]["kept"]) == (2, 1)
    assert DROPPED_ID not in repr((ids, records))
    assert_no_sentinel(DROPPED_ID, caplog=caplog, capsys=capsys, folder=tmp_path)


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "D_kwDO000001"},
        {"createdAt": "2025-12-02T00:00:00Z"},
        {"id": None, "createdAt": "2025-12-02T00:00:00Z"},
        {"id": "D_kwDO000001", "createdAt": "2025-12-02T00:00:00"},
        {"id": "D_kwDO000001", "createdAt": "SENTINEL_43"},
        {"id": "D_kwDO000001", "createdAt": None},
        "SENTINEL_43",
        0,
        "",
        [],
    ],
    ids=[
        "no-created",
        "no-id",
        "null-id",
        "naive-created",
        "unparseable",
        "null-created",
        "not-a-dict",
        "zero",
        "empty-string",
        "empty-list",
    ],
)
def test_a_malformed_node_aborts_as_an_invalid_response(bad):
    gh = scripted(search_page(1, [bad]))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_RESPONSE_INVALID
    assert_no_sentinel("SENTINEL_43", exc=info.value)


def test_a_legacy_discussion_id_is_refused():
    gh = scripted(
        search_page(1, [{"id": "MDEwOkRpc2N1c3Npb24x", "createdAt": "2025-12-02T00:00:00Z"}])
    )

    with pytest.raises(Refused) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.LEGACY_NODE_ID


@pytest.mark.parametrize(
    "node_id",
    ["", "xyz", "DC_kwDO1", "MDEy", "D_"],
    ids=["empty", "arbitrary", "other-type", "undecodable", "prefix-only"],
)
def test_a_malformed_discussion_id_aborts_rather_than_counting_as_legacy(node_id):
    gh = scripted(search_page(1, [{"id": node_id, "createdAt": "2025-12-02T00:00:00Z"}]))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_RESPONSE_INVALID


def test_an_empty_node_from_another_result_type_is_skipped_and_leaves_the_slice_short():
    gh = scripted(search_page(2, [node(1, "2025-12-02T00:00:00Z"), {}]))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_INCOMPLETE


CAPPED_BOUNDARY_ID = "D_kwDOSENTINEL44"
CAPPED_BOUNDARY_TIME = "2026-06-02T00:00:00Z"


@pytest.mark.crosses_cutoff  # the server returns a post-cutoff result on purpose
def test_a_capped_page_with_a_boundary_node_aborts_before_any_split(capsys, caplog, tmp_path):
    nodes = [
        node(1, "2025-12-02T00:00:00Z"),
        {"id": CAPPED_BOUNDARY_ID, "createdAt": CAPPED_BOUNDARY_TIME},
    ]
    gh = scripted(search_page(1000, nodes, "p1", True))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert (info.value.reason, len(gh.requests)) == (Reason.SEARCH_BOUNDARY_VIOLATION, 1)
    for sentinel in (CAPPED_BOUNDARY_ID, CAPPED_BOUNDARY_TIME, CAPPED_BOUNDARY_TIME[:19]):
        assert_no_sentinel(sentinel, exc=info.value, caplog=caplog, capsys=capsys, folder=tmp_path)


@pytest.mark.crosses_cutoff  # the server returns a post-cutoff result on purpose
def test_a_capped_day_with_a_boundary_node_is_a_boundary_violation_not_the_cap():
    gh = scripted(search_page(1000, [node(1, "2026-06-01T00:00:00Z")]))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, (at(2025, 12, 3), at(2025, 12, 4)), {})

    assert info.value.reason == Reason.SEARCH_BOUNDARY_VIOLATION


@pytest.mark.crosses_cutoff  # the server returns a post-cutoff result on purpose
def test_a_legacy_id_earlier_on_the_page_does_not_hide_a_boundary_node():
    legacy = {"id": "MDEwOkRpc2N1c3Npb24x", "createdAt": "2025-12-02T00:00:00Z"}
    gh = scripted(search_page(1000, [legacy, node(1, "2026-06-01T00:00:00Z")]))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_BOUNDARY_VIOLATION


@pytest.mark.crosses_cutoff  # the server returns a post-cutoff result on purpose
def test_a_changed_count_does_not_hide_a_boundary_node_on_a_later_page():
    a, late = node(1, "2025-12-02T00:00:00Z"), node(2, "2026-06-01T00:00:00Z")
    gh = scripted(search_page(2, [a], "p1", True), search_page(3, [late]))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_BOUNDARY_VIOLATION


@pytest.mark.parametrize(
    "count", [True, -1, 1.0, "1", None], ids=["bool", "negative", "float", "string", "missing"]
)
def test_a_count_that_is_not_an_exact_non_negative_integer_aborts(count):
    page = search_page(1, [node(1, "2025-12-02T00:00:00Z")])
    if count is None:
        del page["data"]["search"]["discussionCount"]
    else:
        page["data"]["search"]["discussionCount"] = count
    gh = scripted(page)

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_RESPONSE_INVALID


def test_a_later_page_reporting_true_for_one_aborts():
    a = node(1, "2025-12-02T00:00:00Z")
    gh = scripted(search_page(1, [a], "p1", True), search_page(True, [a]))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_RESPONSE_INVALID


def test_a_split_parent_whose_children_report_nothing_aborts():
    month = search_query(DECEMBER)

    def respond(request):
        return search_page(1000 if request.variables["query"] == month else 0, [])

    gh = FakeGitHub(respond)

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert (info.value.reason, info.value.detail) == (
        Reason.SEARCH_SPLIT_MISMATCH,
        Detail.CHILDREN_SHORT,
    )
    assert len(gh.requests) == 1 + 5  # the month, then its five weeks


@pytest.mark.parametrize("substituted", [True, False], ids=["substituted", "present"])
def test_an_id_seen_on_a_capped_parent_must_reach_a_leaf(monkeypatch, substituted):
    monkeypatch.setattr(specwalk.search, "CAP", 3)
    weeks = split(DECEMBER)
    a, b, c = (
        node(1, "2025-12-02T00:00:00Z"),
        node(2, "2025-12-03T00:00:00Z"),
        node(3, "2025-12-04T00:00:00Z"),
    )
    d = node(4, weeks[1][0].strftime("%Y-%m-%dT%H:%M:%SZ"))
    # The month reports 3 and shows A; its weeks report 2 + 1 = 3, so every count reconciles.
    served = {
        search_query(DECEMBER): [a],
        search_query(weeks[0]): [b, c] if substituted else [a, b],
        search_query(weeks[1]): [d],
    }

    def respond(request):
        query = request.variables["query"]
        return search_page(
            3 if query == search_query(DECEMBER) else len(served.get(query, [])),
            served.get(query, []),
        )

    gh = FakeGitHub(respond)
    if not substituted:
        ids, _ = find_discussions(gh, DECEMBER, {})
        assert set(ids) == {a["id"], b["id"], d["id"]}
        return
    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})
    assert (info.value.reason, info.value.detail) == (
        Reason.SEARCH_SPLIT_MISMATCH,
        Detail.ID_MISSING,
    )


@pytest.mark.parametrize("pages", ["one", "two"])
def test_one_id_with_two_times_in_one_slice_aborts(pages):
    a, a_later = node(1, "2025-12-02T00:00:00Z"), node(1, "2025-12-03T00:00:00Z")
    if pages == "one":
        gh = scripted(search_page(1, [a, a_later]))
    else:
        gh = scripted(search_page(1, [a], "p1", True), search_page(1, [a_later]))

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert (info.value.reason, info.value.detail) == (
        Reason.SEARCH_ID_CONFLICT,
        Detail.TIME_CONFLICT,
    )


def test_the_same_time_written_two_ways_is_not_a_conflict():
    gh = scripted(
        search_page(1, [node(1, "2025-12-02T00:00:00Z"), node(1, "2025-12-02T01:00:00+01:00")])
    )

    ids, _ = find_discussions(gh, DECEMBER, {})

    assert list(ids) == ["D_kwDO000001"]


CONFLICT_ID = "D_kwDOSENTINEL45"


def test_one_id_with_two_times_across_slices_aborts_and_leaves_no_trace(capsys, caplog, tmp_path):
    december = {"id": CONFLICT_ID, "createdAt": "2025-12-02T00:00:00Z"}
    january = {"id": CONFLICT_ID, "createdAt": "2026-01-05T00:00:00Z"}
    gh = world([december], extra={at(2026, 1, 1): [january]})

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DEVELOPMENT, {})

    assert (info.value.reason, info.value.detail) == (
        Reason.SEARCH_ID_CONFLICT,
        Detail.TIME_CONFLICT,
    )
    assert_no_sentinel(CONFLICT_ID, exc=info.value, caplog=caplog, capsys=capsys, folder=tmp_path)


def test_a_kept_id_in_two_leaves_aborts(monkeypatch):
    week = (at(2025, 12, 1), at(2025, 12, 8))
    monkeypatch.setattr(
        specwalk.search, "month_slices", lambda span: [week, week]
    )  # injected fault
    gh = world([node(1, "2025-12-02T00:00:00Z")])

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert (info.value.reason, info.value.detail) == (
        Reason.SEARCH_ID_CONFLICT,
        Detail.LEAF_OVERLAP,
    )


@pytest.mark.parametrize(
    "first",
    [
        search_page(
            1000,
            [{"id": None, "createdAt": "2025-12-02T00:00:00Z"}, node(1, "2026-06-01T00:00:00Z")],
        ),
        search_page(True, [node(1, "2026-06-01T00:00:00Z")]),
    ],
    ids=["malformed-node-first", "invalid-count"],
)
@pytest.mark.crosses_cutoff  # the server returns a post-cutoff result on purpose
def test_a_bad_node_or_count_does_not_hide_a_boundary_node(first):
    with pytest.raises(Aborted) as info:
        find_discussions(scripted(first), DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_BOUNDARY_VIOLATION


def counts(by_query: dict[str, int]) -> FakeGitHub:
    """Serves an empty page whose count is looked up by the query's slice, 0 otherwise."""

    def respond(request):
        return search_page(by_query.get(request.variables["query"], 0), [])

    return FakeGitHub(respond)


def test_a_mismatch_one_level_down_aborts():
    first_week = (at(2025, 12, 1), at(2025, 12, 8))
    gh = counts({search_query(DECEMBER): 1000, search_query(first_week): 1000})

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_SPLIT_MISMATCH
    assert len(gh.requests) == 1 + 1 + 7  # month, its first week, that week's days


def test_a_capped_last_day_reports_the_mismatch_before_the_cap():
    week = (at(2025, 12, 1), at(2025, 12, 8))
    gh = counts({search_query(week): 1500, search_query((at(2025, 12, 7), week[1])): 1000})

    with pytest.raises(Aborted) as info:
        find_discussions(gh, week, {})

    assert info.value.reason == Reason.SEARCH_SPLIT_MISMATCH


def test_a_capped_page_and_its_child_disagreeing_on_a_time_aborts():
    first_week = (at(2025, 12, 1), at(2025, 12, 8))
    pages = {
        search_query(DECEMBER): search_page(1000, [node(1, "2025-12-02T00:00:00Z")]),
        search_query(first_week): search_page(1, [node(1, "2025-12-03T00:00:00Z")]),
    }

    def respond(request):
        return pages.get(request.variables["query"]) or search_page(0, [])

    gh = FakeGitHub(respond)

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert (info.value.reason, info.value.detail) == (
        Reason.SEARCH_ID_CONFLICT,
        Detail.TIME_CONFLICT,
    )


def test_children_reporting_more_than_their_parent_abort():
    last_week = (at(2025, 12, 29), at(2026, 1, 1))  # checked before its own cap branch
    gh = counts({search_query(DECEMBER): 1000, search_query(last_week): 1001})

    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})

    assert (info.value.reason, info.value.detail) == (
        Reason.SEARCH_SPLIT_MISMATCH,
        Detail.CHILDREN_EXCEED,
    )


@pytest.mark.parametrize(
    "nodes", [None, {}, "SENTINEL_46", 0], ids=["null", "dict", "string", "int"]
)
def test_a_page_whose_nodes_are_not_a_list_aborts(nodes):
    page = search_page(0, [])
    page["data"]["search"]["nodes"] = nodes

    with pytest.raises(Aborted) as info:
        find_discussions(scripted(page), DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_RESPONSE_INVALID
    assert_no_sentinel("SENTINEL_46", exc=info.value)


def test_a_later_page_whose_nodes_are_missing_aborts():
    first = search_page(2, [node(1, "2025-12-02T00:00:00Z")], "p1", True)
    later = search_page(2, [])
    del later["data"]["search"]["nodes"]

    with pytest.raises(Aborted) as info:
        find_discussions(scripted(first, later), DECEMBER, {})

    assert info.value.reason == Reason.SEARCH_RESPONSE_INVALID


# --- ADR 0034: search pages hold at most 10, like every boundary-sensitive call


def test_every_search_page_asks_for_10():
    gh = world(spread(25, 2, 20))
    find_discussions(gh, DECEMBER, {})
    assert gh.requests and {(r.variables or {})["first"] for r in gh.requests} == {10}
    assert all(r.single_attempt for r in gh.requests)


@pytest.mark.crosses_cutoff
def test_a_search_that_ignores_its_date_bound_receives_exactly_10():
    """Counterexample: the server returns 50 post-cutoff results for a pre-cutoff slice; the
    request asked for 10, so 10 arrive, and the run aborts before keeping any."""
    late = [node(900 + i, f"2026-06-{2 + i // 10:02d}T00:00:{i % 10:02d}Z") for i in range(50)]

    def respond(request):
        first = request.variables["first"]
        return search_page(len(late), late[:first], "c1", True)

    gh = FakeGitHub(respond)
    counts: dict[str, int] = {}
    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, counts)
    assert info.value.reason == Reason.SEARCH_BOUNDARY_VIOLATION
    assert len(gh.requests) == 1
    assert served_at_or_after_cutoff(gh) == 10
    assert counts == {"crossed": 10}  # the same count, by the same mechanism, as the listing


def test_a_search_page_larger_than_asked_for_aborts():
    nodes = [node(i, "2025-12-02T00:00:00Z") for i in range(11)]
    gh = FakeGitHub(lambda request: search_page(11, nodes))
    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, {})
    assert info.value.reason == Reason.SEARCH_RESPONSE_INVALID


@pytest.mark.crosses_cutoff
@pytest.mark.parametrize(
    ("times", "crossed"),
    [
        (["2025-12-02T00:00:00Z", "2026-06-01T00:00:00Z"], 1),  # exactly at the cutoff
        (["2026-06-02T00:00:00Z", "2025-12-02T00:00:00Z", "2026-07-01T01:00:00+01:00"], 2),
        (["2026-06-02T00:00:00Z", "soon", "2026-06-02T00:00:00"], 1),  # unparseable, naive
    ],
)
def test_a_search_crossing_records_the_post_cutoff_nodes_of_the_parsed_page(times, crossed):
    nodes = [node(i, created) for i, created in enumerate(times)]
    counts: dict[str, int] = {"fetched": 0}
    with pytest.raises(Aborted) as info:
        find_discussions(scripted(search_page(len(nodes), nodes)), DECEMBER, counts)
    assert info.value.reason == Reason.SEARCH_BOUNDARY_VIOLATION
    assert counts == {"fetched": 0, "crossed": crossed}


def test_a_search_page_without_a_crossing_records_no_count():
    counts: dict[str, int] = {}
    find_discussions(world([node(1, "2025-12-02T00:00:00Z")]), DECEMBER, counts)
    assert counts == {}


@pytest.mark.crosses_cutoff
def test_an_oversized_search_page_counts_as_a_boundary_violation_first():
    nodes = [node(i, "2025-12-02T00:00:00Z") for i in range(10)] + [
        node(99, "2026-06-02T00:00:00Z")
    ]
    gh = FakeGitHub(lambda request: search_page(11, nodes))
    counts: dict[str, int] = {}
    with pytest.raises(Aborted) as info:
        find_discussions(gh, DECEMBER, counts)
    assert info.value.reason == Reason.SEARCH_BOUNDARY_VIOLATION
    assert counts == {"crossed": 1}


@pytest.mark.plants_guard_violation
def test_the_guard_trips_on_a_search_page_larger_than_10():
    gh = world([])
    variables = {"query": search_query(DECEMBER), "after": None, "first": 100}
    gh.graphql(specwalk.search._SEARCH_QUERY, variables, single_attempt=True)
    assert listing_violations(gh) == ["a search page asked for more than allowed"]


# --- the outer window's end, not only the cutoff, bounds search (re-audit L01)

PRE_WINDOW = WINDOWS["pre-window"]
PRE_END = "2025-12-01T00:00:00Z"


def test_a_result_after_the_pre_window_end_returned_to_every_slice_aborts_on_the_first():
    """Counterexample L01: a March 2026 result in every monthly slice of the pre-window pool."""
    march = node(900, "2026-03-15T00:00:00Z")
    gh = world([], extra={start: [march] for start, _ in month_slices(PRE_WINDOW)})
    counts: dict[str, int] = {}
    with pytest.raises(Aborted) as info:
        find_discussions(gh, PRE_WINDOW, counts)
    assert info.value.reason == Reason.SEARCH_BOUNDARY_VIOLATION
    assert counts == {"crossed": 1}
    assert len(gh.requests) == 1


@pytest.mark.parametrize("created", [PRE_END, "2025-12-01T01:00:00+01:00"])
def test_a_result_exactly_at_the_pre_window_end_aborts_on_a_first_page(created):
    gh = world([], extra={at(2025, 11, 1): [node(1, created)]})
    counts: dict[str, int] = {}
    with pytest.raises(Aborted) as info:
        find_discussions(gh, PRE_WINDOW, counts)
    assert info.value.reason == Reason.SEARCH_BOUNDARY_VIOLATION
    assert counts == {"crossed": 1}


def test_a_result_exactly_at_the_pre_window_end_aborts_on_a_later_page():
    first = search_page(2, [node(1, "2025-06-02T00:00:00Z")], "p1", True)
    gh = scripted(first, search_page(2, [node(2, PRE_END)]))
    counts: dict[str, int] = {}
    with pytest.raises(Aborted) as info:
        find_discussions(gh, PRE_WINDOW, counts)
    assert info.value.reason == Reason.SEARCH_BOUNDARY_VIOLATION
    assert counts == {"crossed": 1}


def test_the_last_second_of_the_pre_window_is_kept():
    ids, _ = find_discussions(world([node(1, "2025-11-30T23:59:59Z")]), PRE_WINDOW, counts := {})
    assert list(ids) == ["D_kwDO000001"] and counts == {}


def test_results_outside_their_slice_but_inside_the_outer_window_are_still_dropped():
    inside = [node(7, "2025-11-15T00:00:00Z"), node(8, "2025-09-15T00:00:00Z")]
    gh = world([], extra={at(2025, 6, 1): inside})
    counts: dict[str, int] = {}
    ids, records = find_discussions(gh, PRE_WINDOW, counts)
    assert ids == {} and counts == {}
    assert (records[0]["out_of_window"], records[0]["kept"]) == (2, 0)


# --- the search envelope (re-audit L05)

ENVELOPES = [{"data": {"search": None}}, {"data": {}}, {"data": None}, {}, {"data": {"search": []}}]
ENVELOPE_IDS = ["null-search", "missing-search", "null-data", "missing-data", "list"]


@pytest.mark.parametrize("response", ENVELOPES, ids=ENVELOPE_IDS)
def test_a_first_page_without_a_search_connection_aborts_as_an_invalid_response(response):
    with pytest.raises(Aborted) as info:
        find_discussions(scripted(response), DECEMBER, {})
    assert info.value.reason == Reason.SEARCH_RESPONSE_INVALID


@pytest.mark.parametrize("response", ENVELOPES, ids=ENVELOPE_IDS)
def test_a_later_page_without_a_search_connection_aborts_as_an_invalid_response(response):
    first = search_page(2, [node(1, "2025-12-02T00:00:00Z")], "p1", True)
    with pytest.raises(Aborted) as info:
        find_discussions(scripted(first, response), DECEMBER, {})
    assert info.value.reason == Reason.SEARCH_RESPONSE_INVALID
