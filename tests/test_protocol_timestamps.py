import pytest

from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.github import FakeGitHub
from specwalk.protocol_timestamps import (
    STAGE_A_COMMIT,
    Timestamp,
    check_history,
    counted_timestamps,
    fetch_comments,
    protocol_timestamps,
)

C1, C2, C3 = "1" * 40, "2" * 40, "3" * 40
HASH_A, HASH_B = "a" * 64, "b" * 64
RUN = "https://github.com/binoy-sasmal/specwalk/actions/runs/"
PLAN = "c" * 64


def comment(commit, prereg, created, run_id=1, author="github-actions"):
    body = (
        "**Protocol timestamp**\n\n"
        f"- Commit: `{commit}`\n"
        f"- Workflow run: {RUN}{run_id}\n"
        f"- Run started (UTC): {created}\n\n"
        "```\n"
        f"{prereg}  docs/pre-registration.md\n"
        f"{PLAN}  docs/plan.md\n"
        "```"
    )
    return {"id": f"IC_{run_id}", "author": {"login": author}, "createdAt": created, "body": body}


def ts(commit, prereg, created, run_id=1):
    hashes = {"docs/pre-registration.md": prereg, "docs/plan.md": PLAN}
    return Timestamp(commit, f"{RUN}{run_id}", created, prereg, created, f"IC_{run_id}", hashes)


def test_keeps_the_runner_time_and_the_comment_creation_time_apart():
    stage_a = comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z")
    stage_a["createdAt"] = "2026-12-05T10:00:09Z"
    (timestamp,) = protocol_timestamps([stage_a])
    assert (timestamp.started, timestamp.created_at) == (
        "2026-12-05T10:00:00Z",
        "2026-12-05T10:00:09Z",
    )


def test_keeps_the_stage_a_comment_and_each_change_of_the_prereg_hash():
    comments = [
        comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z", 1),
        comment(C1, HASH_B, "2026-12-05T11:00:00Z", 2),
        comment(C2, HASH_B, "2026-12-05T12:00:00Z", 3),  # plan.md only: same hash
    ]
    assert protocol_timestamps(comments) == [
        ts(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z", 1),
        ts(C1, HASH_B, "2026-12-05T11:00:00Z", 2),
    ]


def test_orders_by_creation_time_so_the_earliest_of_a_repeated_hash_wins():
    comments = [
        comment(C2, HASH_B, "2026-12-05T12:00:00Z", 3),
        comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z", 1),
        comment(C1, HASH_B, "2026-12-05T11:00:00Z", 2),
    ]
    assert [t.commit for t in protocol_timestamps(comments)] == [STAGE_A_COMMIT, C1]


def test_a_revert_shows_as_its_own_change():
    comments = [
        comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z"),
        comment(C1, HASH_B, "2026-12-05T11:00:00Z"),
        comment(C2, HASH_A, "2026-12-05T12:00:00Z"),
        comment(C3, HASH_A, "2026-12-05T13:00:00Z"),
    ]
    assert [(t.commit, t.prereg_sha256) for t in protocol_timestamps(comments)] == [
        (STAGE_A_COMMIT, HASH_A),
        (C1, HASH_B),
        (C2, HASH_A),
    ]


def test_ignores_comments_not_written_by_the_actions_bot():
    comments = [
        comment(C1, HASH_B, "2026-12-05T09:00:00Z", author="someone"),
        comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z"),
        {"author": None, "createdAt": "2026-12-05T09:30:00Z", "body": "deleted account"},
        {"author": {"login": "github-actions"}, "createdAt": "2026-12-05T09:40:00Z", "body": "hi"},
    ]
    assert [t.commit for t in protocol_timestamps(comments)] == [STAGE_A_COMMIT]


@pytest.mark.parametrize(
    ("comments", "reason"),
    [
        ([comment(C1, HASH_A, "2026-12-05T10:00:00Z")], Reason.TIMESTAMP_MISSING),
        ([], Reason.TIMESTAMP_MISSING),
        (
            [
                comment(C1, HASH_B, "2026-12-05T09:00:00Z"),
                comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z"),
            ],
            Reason.TIMESTAMP_NOT_FIRST,
        ),
        (
            [
                comment(C1, HASH_A, "2026-12-05T09:00:00Z"),
                comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z"),
            ],
            Reason.TIMESTAMP_NOT_FIRST,
        ),
    ],
    ids=[
        "stage-a-absent",
        "no-comments",
        "earlier-hash-before-stage-a",
        "same-hash-before-stage-a",
    ],
)
def test_refuses_unless_the_stage_a_commit_comes_first(comments, reason):
    with pytest.raises(Refused) as info:
        protocol_timestamps(comments)
    assert info.value.reason == reason


def test_a_malformed_timestamp_comment_is_an_error():
    broken = comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z")
    broken["body"] = broken["body"].replace("docs/pre-registration.md", "docs/other.md")
    with pytest.raises(ValueError):
        protocol_timestamps([broken])


def test_reads_the_comment_id_and_every_hash_in_the_block():
    stamp = comment(STAGE_A_COMMIT, HASH_A, T, run_id=7)
    stamp["body"] = stamp["body"].replace(
        "docs/plan.md\n", f"docs/plan.md\n{HASH_B}  manifests/identities.json\n"
    )
    (timestamp,) = counted_timestamps([stamp])
    assert timestamp.comment_id == "IC_7"
    assert timestamp.hashes == {
        "docs/pre-registration.md": HASH_A,
        "docs/plan.md": PLAN,
        "manifests/identities.json": HASH_B,
    }


@pytest.mark.parametrize(
    "line",
    [
        f"{'A' * 64}  manifests/bots.json",  # uppercase hex
        f"{'a' * 63}  manifests/bots.json",  # short hash
        f"{'a' * 64} manifests/bots.json",  # one space
        f"\\{'a' * 64}  manifests/b\\\\ots.json",  # sha256sum's escaped form
        f"{'a' * 64}  manifests/bo ts.json",  # a space in the path
        f"{'a' * 64}  docs/plan.md",  # a repeated path
        "",  # a blank line
    ],
    ids=["uppercase", "short", "one-space", "escaped", "space-in-path", "repeated", "blank"],
)
def test_a_malformed_hash_line_in_a_counted_comment_is_an_error(line):
    broken = comment(STAGE_A_COMMIT, HASH_A, T)
    broken["body"] = broken["body"].replace("docs/plan.md\n", f"docs/plan.md\n{line}\n")
    with pytest.raises(ValueError):
        counted_timestamps([broken])


@pytest.mark.parametrize(
    "change",
    [
        lambda c: c.update(body=c["body"].replace("```\n", "", 1)),  # no opening fence
        lambda c: c.update(body=c["body"] + "\n```\nmore\n```"),  # a second block
        lambda c: c.pop("id"),
        lambda c: c.update(id=None),
    ],
    ids=["no-fence", "two-blocks", "no-id", "null-id"],
)
def test_a_counted_comment_without_one_block_or_an_id_is_an_error(change):
    broken = comment(STAGE_A_COMMIT, HASH_A, T)
    change(broken)
    with pytest.raises(ValueError):
        counted_timestamps([broken])


@pytest.mark.parametrize(
    "extra",
    [
        f"- Commit: `{C1}`",  # a second well-formed value
        "- Commit: not-a-commit",  # a second, malformed value
        f"- Workflow run: {RUN}2",
        "- Run started (UTC): 2026-12-05T11:00:00Z",
    ],
    ids=["commit", "malformed-commit", "run-url", "started"],
)
def test_a_repeated_header_field_is_an_error(extra):
    broken = comment(STAGE_A_COMMIT, HASH_A, T)
    broken["body"] = broken["body"].replace("\n\n```", f"\n{extra}\n\n```", 1)
    with pytest.raises(ValueError):
        counted_timestamps([broken])


def note(comment_id: object) -> dict:
    """A well-formed issue #1 comment that isn't a timestamp."""
    return {"id": comment_id, "author": {"login": "binoy"}, "createdAt": T, "body": "note"}


def test_fetch_comments_pages_through_issue_1():
    pages = [[note("IC_0"), note("IC_1")], [note("IC_2")]]

    def respond(request):
        assert request.variables.keys() == {"after"}  # the issue is fixed in the document
        index = int(request.variables["after"] or 0)
        info = {"hasNextPage": index + 1 < len(pages), "endCursor": str(index + 1)}
        comments = {"totalCount": 3, "pageInfo": info, "nodes": pages[index]}
        return {"data": {"repository": {"issue": {"id": "I_1", "comments": comments}}}}

    assert fetch_comments(FakeGitHub(respond)) == [note("IC_0"), note("IC_1"), note("IC_2")]


def raw_comments_fake(
    *pages: tuple[object, object, object], afters: list | None = None
) -> FakeGitHub:
    """Serves (issue ID, hasNextPage, endCursor) pages in call order, whatever the cursor."""

    def respond(request):
        if len(gh.requests) > len(pages):
            raise AssertionError("paged past the last page")
        if afters is not None:  # recorded now: the variables dict is reused across calls
            afters.append(request.variables["after"])
        issue_id, has_next, cursor = pages[len(gh.requests) - 1]
        page_info = {"hasNextPage": has_next, "endCursor": cursor}
        comments = {"totalCount": 0, "pageInfo": page_info, "nodes": []}
        return {"data": {"repository": {"issue": {"id": issue_id, "comments": comments}}}}

    gh = FakeGitHub(respond)
    return gh


def assert_comments_abort(gh: FakeGitHub, detail: Detail) -> None:
    with pytest.raises(Aborted) as info:
        fetch_comments(gh)
    assert (info.value.reason, info.value.detail) == (Reason.PAGER_INVALID, detail)


@pytest.mark.parametrize("has_next", [None, "true", 1], ids=["null", "string", "int"])
def test_comments_pager_aborts_unless_has_next_page_is_a_boolean(has_next):
    gh = raw_comments_fake(("I_1", has_next, "c1"), ("I_1", False, None))
    assert_comments_abort(gh, Detail.BAD_HAS_NEXT_PAGE)


@pytest.mark.parametrize("cursor", [None, "", 7], ids=["null", "empty", "not-a-string"])
def test_comments_pager_aborts_on_a_missing_or_empty_next_cursor(cursor):
    gh = raw_comments_fake(("I_1", True, cursor), ("I_1", False, None))
    assert_comments_abort(gh, Detail.BAD_CURSOR)


def test_comments_pager_aborts_on_a_repeated_cursor():
    gh = raw_comments_fake(("I_1", True, "c1"), ("I_1", True, "c1"))
    assert_comments_abort(gh, Detail.BAD_CURSOR)


def test_comments_pager_aborts_on_a_cursor_cycle():
    gh = raw_comments_fake(("I_1", True, "c1"), ("I_1", True, "c2"), ("I_1", True, "c1"))
    assert_comments_abort(gh, Detail.BAD_CURSOR)


def test_comments_pager_aborts_on_missing_page_info():
    def respond(request):
        comments = {"totalCount": 0, "nodes": []}
        return {"data": {"repository": {"issue": {"id": "I_1", "comments": comments}}}}

    assert_comments_abort(FakeGitHub(respond), Detail.BAD_HAS_NEXT_PAGE)


def test_comments_pager_aborts_if_the_issue_id_changes_between_pages():
    gh = raw_comments_fake(("I_1", True, "c1"), ("I_other", False, None))
    assert_comments_abort(gh, Detail.CONNECTION_CHANGED)


def test_comments_pager_sends_each_fresh_cursor_in_order():
    afters: list = []
    pages = [("I_1", True, "c1"), ("I_1", True, "c2"), ("I_1", False, None)]
    assert fetch_comments(raw_comments_fake(*pages, afters=afters)) == []
    assert afters == [None, "c1", "c2"]


def comment_pages(*pages: tuple[object, list]) -> FakeGitHub:
    """Serves (totalCount, node IDs) pages in call order; every page but the last has a next."""

    def respond(request):
        index = len(gh.requests) - 1
        total, ids = pages[index]
        more = index + 1 < len(pages)
        page_info = {"hasNextPage": more, "endCursor": f"c{index + 1}" if more else None}
        nodes = [i if isinstance(i, dict) else note(i) if i is not None else {} for i in ids]
        comments = {"totalCount": total, "pageInfo": page_info, "nodes": nodes}
        return {"data": {"repository": {"issue": {"id": "I_1", "comments": comments}}}}

    gh = FakeGitHub(respond)
    return gh


def test_comments_pager_aborts_if_the_total_count_changes_between_pages():
    gh = comment_pages((2, ["IC_1"]), (3, ["IC_2"]))
    assert_comments_abort(gh, Detail.COUNT_CHANGED)


@pytest.mark.parametrize(
    "pages",
    [
        [(3, ["IC_1"]), (3, ["IC_2"])],  # one never arrives
        [(2, ["IC_1"]), (2, ["IC_1"])],  # a repeat stands in for the missing one
        [(2, ["IC_1"]), (2, [None])],  # a node without an ID
        [(None, ["IC_1"]), (None, [])],
        [("1", ["IC_1"])],
    ],
    ids=["short", "repeated-id", "no-id", "null-count", "string-count"],
)
def test_comments_pager_aborts_unless_it_gets_exactly_total_count_distinct_comments(pages):
    with pytest.raises(Aborted) as info:
        fetch_comments(comment_pages(*pages))
    assert (info.value.reason, info.value.detail) == (Reason.TIMESTAMPS_INCOMPLETE, None)


@pytest.mark.parametrize(
    "pages",
    [
        [(2, ["IC_1"]), (2.0, ["IC_2"])],
        [(1, ["IC_1"]), (True, [])],
        [(True, ["IC_1"])],
        [(-1, [])],
    ],
    ids=["later-float", "later-bool", "first-bool", "negative"],
)
def test_every_page_count_must_be_an_exact_non_negative_integer(pages):
    with pytest.raises(Aborted) as info:
        fetch_comments(comment_pages(*pages))
    assert (info.value.reason, info.value.detail) == (Reason.TIMESTAMPS_INCOMPLETE, None)


def _malformed(field: str, value: object) -> dict:
    node = note("IC_2")
    if value is MISSING:
        del node[field]
    else:
        node[field] = value
    return node


MISSING = object()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("author", MISSING),
        ("author", {}),
        ("author", {"login": None}),
        ("author", "github-actions"),
        ("body", None),
        ("body", MISSING),
        ("createdAt", "not a time"),
        ("createdAt", "2026-12-05T10:00:00"),
        ("createdAt", None),
        ("id", ""),
        ("id", "xyz"),
        ("id", "IC"),
        ("id", "IC_"),
    ],
    ids=[
        "author-missing",
        "author-no-login",
        "author-null-login",
        "author-string",
        "body-null",
        "body-missing",
        "time-unparseable",
        "time-naive",
        "time-null",
        "id-empty",
        "id-arbitrary",
        "id-no-underscore",
        "id-prefix-only",
    ],
)
def test_a_malformed_comment_aborts_before_any_filtering(field, value):
    gh = comment_pages((2, ["IC_1"]), (2, [_malformed(field, value)]))
    with pytest.raises(Aborted) as info:
        fetch_comments(gh)
    assert (info.value.reason, info.value.detail) == (Reason.TIMESTAMPS_INCOMPLETE, None)


LEGACY_COMMENT_ID = "MDEyOklzc3VlQ29tbWVudDE="  # base64 of "012:IssueComment1"


@pytest.mark.parametrize("comment_id", [LEGACY_COMMENT_ID, "IC_1"], ids=["legacy", "next"])
def test_a_null_author_and_a_legacy_id_are_well_formed(comment_id):
    deleted = note(comment_id) | {"author": None}
    assert fetch_comments(comment_pages((1, [deleted]))) == [deleted]


def test_comments_pager_reads_up_to_its_page_ceiling():
    pages = [(10, [f"IC_{n}"]) for n in range(10)]
    assert len(fetch_comments(comment_pages(*pages))) == 10


def test_comments_pager_aborts_rather_than_read_past_its_page_ceiling():
    gh = comment_pages(*[(11, [f"IC_{n}"]) for n in range(11)])
    with pytest.raises(Aborted) as info:
        fetch_comments(gh)
    assert info.value.reason == Reason.TIMESTAMPS_WORK_LIMIT
    assert len(gh.requests) == 10


C4 = "4" * 40
T = "2026-12-05T10:00:00Z"
# First-parent history from stage A. Protocol states: A (stage A, C1), B (C2, C3), A again (C4).
HISTORY = [(STAGE_A_COMMIT, HASH_A), (C1, HASH_A), (C2, HASH_B), (C3, HASH_B), (C4, HASH_A)]


@pytest.mark.parametrize(
    "counted",
    [
        [(STAGE_A_COMMIT, HASH_A), (C2, HASH_B), (C4, HASH_A)],
        [(STAGE_A_COMMIT, HASH_A), (C3, HASH_B), (C4, HASH_A)],
        [(STAGE_A_COMMIT, HASH_A), (C2, HASH_B), (C3, HASH_B), (C4, HASH_A)],
        [(STAGE_A_COMMIT, HASH_A), (C1, HASH_A), (C1, HASH_A), (C2, HASH_B), (C4, HASH_A)],
        [(STAGE_A_COMMIT, HASH_A), (C3, HASH_B), (C2, HASH_B), (C4, HASH_A)],
    ],
    ids=[
        "rows-at-change-points",
        "row-at-a-later-pushed-tip",
        "honest-plan-only-comment",
        "same-commit-twice",
        "reversed-within-a-state",
    ],
)
def test_history_check_accepts_one_row_per_protocol_state_including_a_revert(counted):
    check_history([ts(c, h, T) for c, h in counted], HISTORY)


def test_history_check_accepts_a_delayed_push_run_after_a_manual_run_in_one_state():
    # The 2026-12-07 incident (ADR-0022): C2 changes the pre-registration, C3 leaves it alone.
    # A manual run stamped C3 first, then C2's delayed push run stamped C2.
    counted = [ts(STAGE_A_COMMIT, HASH_A, T), ts(C3, HASH_B, T), ts(C2, HASH_B, T)]
    check_history(counted, HISTORY[:4])


@pytest.mark.parametrize(
    ("counted", "detail"),
    [
        (
            [(STAGE_A_COMMIT, HASH_A), ("9" * 40, HASH_B), (C4, HASH_A)],
            Detail.COMMIT_OUTSIDE_RUN,
        ),
        (  # outside wins over an earlier comment's digest mismatch: details apply in ADR order
            [(STAGE_A_COMMIT, HASH_A), (C2, HASH_A), ("9" * 40, HASH_A)],
            Detail.COMMIT_OUTSIDE_RUN,
        ),
        ([(STAGE_A_COMMIT, HASH_A), (C2, HASH_A), (C4, HASH_A)], Detail.DIGEST_MISMATCH),
        ([(STAGE_A_COMMIT, HASH_A), (C4, HASH_A), (C2, HASH_B)], Detail.OUT_OF_ORDER),
        # Lying plan-only comments: each repeats the hash before it, so the change-point
        # reduction would drop it. Every counted comment is checked first (ADR-0018).
        (
            [(STAGE_A_COMMIT, HASH_A), (C2, HASH_B), ("9" * 40, HASH_B), (C4, HASH_A)],
            Detail.COMMIT_OUTSIDE_RUN,
        ),
        (
            [(STAGE_A_COMMIT, HASH_A), (C2, HASH_B), (C4, HASH_B), (C4, HASH_A)],
            Detail.DIGEST_MISMATCH,
        ),
        (  # back to an earlier protocol state with the same hash: only the order check sees it
            [(STAGE_A_COMMIT, HASH_A), (C2, HASH_B), (C4, HASH_A), (C1, HASH_A)],
            Detail.OUT_OF_ORDER,
        ),
        ([(STAGE_A_COMMIT, HASH_A), (C4, HASH_A)], Detail.MISSING_ROW),  # a lost comment
        ([(STAGE_A_COMMIT, HASH_A), (C2, HASH_B)], Detail.MISSING_ROW),  # head past the last row
    ],
    ids=[
        "outside",
        "outside-first",
        "digest",
        "order",
        "plan-only-wrong-commit",
        "plan-only-wrong-digest",
        "plan-only-back-to-an-earlier-state",
        "missing-middle",
        "missing-at-head",
    ],
)
def test_history_check_refuses_with_the_detail_that_applies(counted, detail):
    with pytest.raises(Refused) as info:
        check_history([ts(c, h, T) for c, h in counted], HISTORY)
    assert (info.value.reason, info.value.detail) == (Reason.TIMESTAMP_HISTORY_MISMATCH, detail)


def test_counted_timestamps_are_every_bot_comment_in_creation_order():
    comments = [
        comment(C2, HASH_B, "2026-12-05T12:00:00Z", 3),
        comment(C1, HASH_B, "2026-12-05T09:00:00Z", author="someone"),
        comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z", 1),
        comment(C1, HASH_A, "2026-12-05T11:00:00Z", 2),
    ]
    assert counted_timestamps(comments) == [
        ts(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z", 1),
        ts(C1, HASH_A, "2026-12-05T11:00:00Z", 2),
        ts(C2, HASH_B, "2026-12-05T12:00:00Z", 3),
    ]
