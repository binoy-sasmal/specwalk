import json
import re
from datetime import datetime
from pathlib import Path

import pytest
from conftest import assert_no_sentinel

from specwalk import corpus
from specwalk.attempts import Aborted, Detail, Reason, Refused, reason_for
from specwalk.corpus import (
    PINNED_SHA,
    Commit,
    UnpinnedExpression,
    check_complete,
    date_reading,
    fetch_history,
    first_parent_reading,
    read_at_pinned,
)
from specwalk.github import FakeGitHub


def history(**commits: tuple[str, list[str]]) -> dict[str, Commit]:
    return {
        sha: Commit(datetime.fromisoformat(date), tuple(parents))
        for sha, (date, parents) in commits.items()
    }


AGREE = history(
    a=("2026-05-30T12:00:00Z", []),
    b=("2026-05-31T23:59:59Z", ["a"]),
    c=("2026-06-01T00:00:00Z", ["b"]),
)
AGREE_OFFSETS = history(
    a=("2026-05-30T12:00:00Z", []),
    b=("2026-06-01T00:59:59+01:00", ["a"]),  # 23:59:59Z: before the cutoff
    c=("2026-06-01T01:00:00+01:00", ["b"]),  # exactly the cutoff: not before it
)
AGREE_NEGATIVE_OFFSETS = history(
    a=("2026-05-30T12:00:00Z", []),
    b=("2026-05-31T18:59:59-05:00", ["a"]),  # 23:59:59Z: before the cutoff
    c=("2026-05-31T19:00:00-05:00", ["b"]),  # reads 31 May but is the cutoff instant
    d=("2026-05-31T20:00:00-05:00", ["c"]),  # reads 31 May but is after the cutoff
)
SIDE_BRANCH = history(
    a=("2026-05-01T00:00:00Z", []),
    b=("2026-05-20T00:00:00Z", ["a"]),
    s=("2026-05-31T00:00:00Z", ["a"]),
    m=("2026-06-02T00:00:00Z", ["b", "s"]),
)
NON_MONOTONIC = history(
    z=("2026-05-01T00:00:00Z", []),
    y=("2026-05-25T00:00:00Z", ["z"]),
    x=("2026-05-10T00:00:00Z", ["y"]),  # committed "before" its own parent
    h=("2026-06-02T00:00:00Z", ["x"]),
)


@pytest.mark.parametrize(
    ("commits", "head", "first_parent", "by_date"),
    [
        (AGREE, "c", "b", "b"),
        (AGREE_OFFSETS, "c", "b", "b"),
        (AGREE_NEGATIVE_OFFSETS, "d", "b", "b"),
        (SIDE_BRANCH, "m", "b", "s"),
        (NON_MONOTONIC, "h", "x", "y"),
    ],
    ids=[
        "agree",
        "agree-offsets",
        "agree-negative-offsets",
        "later-dated-side-branch",
        "non-monotonic",
    ],
)
def test_both_readings(commits, head, first_parent, by_date):
    assert first_parent_reading(commits, head) == first_parent
    assert date_reading(commits) == by_date


def test_first_parent_walk_aborts_on_a_commit_missing_from_the_history():
    commits = history(h=("2026-06-02T00:00:00Z", ["gone"]))
    with pytest.raises(Aborted) as info:
        first_parent_reading(commits, "h")
    assert (info.value.reason, info.value.detail) == (
        Reason.CORPUS_HISTORY_INCOMPLETE,
        Detail.PARENT_MISSING,
    )


def test_first_parent_walk_refuses_when_the_root_is_after_the_cutoff():
    commits = history(r=("2026-06-01T00:00:00Z", []), h=("2026-06-02T00:00:00Z", ["r"]))
    with pytest.raises(Refused) as info:
        first_parent_reading(commits, "h")
    assert info.value.reason == Reason.CORPUS_COMMIT_NOT_FOUND


def test_date_reading_refuses_when_no_commit_is_before_the_cutoff():
    with pytest.raises(Refused) as info:
        date_reading(history(h=("2026-06-01T00:00:00Z", [])))
    assert info.value.reason == Reason.CORPUS_COMMIT_NOT_FOUND


def test_date_reading_refuses_a_tie_for_the_latest_date():
    commits = history(
        a=("2026-05-31T10:00:00Z", []),
        b=("2026-05-31T11:00:00+01:00", ["a"]),  # the same instant as a
    )
    with pytest.raises(Refused) as info:
        date_reading(commits)
    assert info.value.reason == Reason.CORPUS_DATE_TIE


def test_complete_history_passes():
    check_complete(SIDE_BRANCH, "m")


@pytest.mark.parametrize(
    ("commits", "head", "detail"),
    [
        (SIDE_BRANCH, "absent-head", Detail.HEAD_MISSING),
        (history(h=("2026-05-31T00:00:00Z", ["gone"])), "h", Detail.PARENT_MISSING),
        (
            history(a=("2026-05-01T00:00:00Z", []), m=("2026-06-02T00:00:00Z", ["a", "gone"])),
            "m",
            Detail.PARENT_MISSING,
        ),
        (
            {**SIDE_BRANCH, **history(x=("2026-05-30T00:00:00Z", ["a"]))},
            "m",
            Detail.UNREACHABLE_COMMIT,
        ),
    ],
    ids=["head-absent", "first-parent-absent", "second-parent-absent", "unreachable-commit"],
)
def test_incomplete_history_aborts(commits, head, detail):
    with pytest.raises(Aborted) as info:
        check_complete(commits, head)
    assert (info.value.reason, info.value.detail) == (Reason.CORPUS_HISTORY_INCOMPLETE, detail)


def node(oid: str, parents: list[str], date: str = "2026-05-31T00:00:00Z") -> dict:
    links = {"totalCount": len(parents), "nodes": [{"oid": p} for p in parents]}
    return {"oid": oid, "committedDate": date, "parents": links}


def pages_fake(*pages: tuple[list[dict], object, object], afters: list | None = None) -> FakeGitHub:
    """Serves (nodes, hasNextPage, endCursor) pages in call order, whatever the cursor."""

    def respond(request):
        if len(gh.requests) > len(pages):
            raise AssertionError("paged past the last page")
        if afters is not None:  # recorded now: the variables dict is reused across calls
            afters.append(request.variables["after"])
        nodes, has_next, cursor = pages[len(gh.requests) - 1]
        page = {"pageInfo": {"hasNextPage": has_next, "endCursor": cursor}, "nodes": nodes}
        return {"data": {"repository": {"object": {"history": page}}}}

    gh = FakeGitHub(respond)
    return gh


def assert_fetch_aborts(gh: FakeGitHub, detail: Detail) -> None:
    with pytest.raises(Aborted) as info:
        fetch_history(gh, "h")
    assert (info.value.reason, info.value.detail) == (Reason.CORPUS_HISTORY_INCOMPLETE, detail)


def test_fetch_history_pages_by_fresh_cursors_and_keeps_identical_duplicates():
    afters: list = []
    gh = pages_fake(
        ([node("h", ["a"]), node("a", [])], True, "c1"),
        ([node("a", [])], False, None),  # an identical repeat of a, then the end
        afters=afters,
    )

    commits = fetch_history(gh, "h")

    assert commits == history(h=("2026-05-31T00:00:00Z", ["a"]), a=("2026-05-31T00:00:00Z", []))
    assert afters == [None, "c1"]


def test_fetch_history_aborts_on_a_duplicate_with_conflicting_data():
    assert_fetch_aborts(
        pages_fake(
            ([node("h", ["a"]), node("a", [])], True, "c1"),
            ([node("a", ["other"])], False, None),
        ),
        Detail.DUPLICATE_CONFLICT,
    )


@pytest.mark.parametrize("total", [2, 0, None, True, "1"])
def test_fetch_history_aborts_on_a_truncated_or_unreadable_parent_count(total):
    truncated = node("h", ["a"])
    truncated["parents"]["totalCount"] = total
    assert_fetch_aborts(
        pages_fake(([truncated, node("a", [])], False, None)), Detail.PARENTS_TRUNCATED
    )


@pytest.mark.parametrize("has_next", [None, 1, "true", 0])
def test_fetch_history_aborts_unless_has_next_page_is_a_boolean(has_next):
    assert_fetch_aborts(
        pages_fake(([node("h", [])], has_next, "c1"), ([], False, None)), Detail.BAD_PAGER
    )


@pytest.mark.parametrize("cursor", [None, "", 7])
def test_fetch_history_aborts_on_a_missing_or_empty_next_cursor(cursor):
    assert_fetch_aborts(
        pages_fake(([node("h", [])], True, cursor), ([], False, None)), Detail.BAD_PAGER
    )


@pytest.mark.parametrize("page_info", [None, "page"], ids=["null", "not-an-object"])
def test_fetch_history_aborts_on_an_unreadable_page_info(page_info):
    def respond(request):
        history = {"pageInfo": page_info, "nodes": [node("h", [])]}
        return {"data": {"repository": {"object": {"history": history}}}}

    assert_fetch_aborts(FakeGitHub(respond), Detail.BAD_PAGER)


def test_fetch_history_aborts_on_a_repeated_cursor():
    assert_fetch_aborts(
        pages_fake(([node("h", [])], True, "c1"), ([], True, "c1"), ([], False, None)),
        Detail.BAD_PAGER,
    )


def test_fetch_history_aborts_on_a_cursor_cycle():
    assert_fetch_aborts(
        pages_fake(
            ([node("h", [])], True, "c1"),
            ([], True, "c2"),
            ([], True, "c1"),
            ([], False, None),
        ),
        Detail.BAD_PAGER,
    )


TREE = {
    f"{PINNED_SHA}:docs/usage/about-us.md": {
        "__typename": "Blob",
        "text": "# About us\n",
        "isTruncated": False,
    },
    f"{PINNED_SHA}:lib/modules/platform": {
        "__typename": "Tree",
        "entries": [{"name": "github", "type": "tree"}, {"name": "index.ts", "type": "blob"}],
    },
    f"{PINNED_SHA}:logo.png": {
        "__typename": "Blob",
        "text": None,
        "isTruncated": False,
    },
    f"{PINNED_SHA}:big.md": {
        "__typename": "Blob",
        "text": "partial",
        "isTruncated": True,
    },
}


def tree_fake() -> FakeGitHub:
    def respond(request):
        expression = request.variables["expression"]
        return {"data": {"repository": {"object": TREE.get(expression)}}}

    return FakeGitHub(respond)


def test_read_at_pinned_returns_file_text_and_directory_listing():
    gh = tree_fake()

    assert read_at_pinned(gh, "docs/usage/about-us.md") == "# About us\n"
    assert read_at_pinned(gh, "lib/modules/platform") == {"github": "tree", "index.ts": "blob"}
    assert [r.variables for r in gh.requests] == [
        {"expression": f"{PINNED_SHA}:docs/usage/about-us.md"},  # the repository is fixed
        {"expression": f"{PINNED_SHA}:lib/modules/platform"},  # in the document (ADR 0038)
    ]


@pytest.mark.parametrize("path", ["missing.md", "logo.png", "big.md"])
def test_read_at_pinned_rejects_missing_binary_or_truncated(path):
    with pytest.raises(ValueError):
        read_at_pinned(tree_fake(), path)


# The object reader refuses any expression not at the pinned commit, before sending (ADR 0038).
SENTINEL = "SENTINEL-expression-83"


@pytest.mark.parametrize(
    "expression",
    [
        f"{'0' * 40}:x",
        "HEAD:x",
        "x",
        ":x",
        PINNED_SHA,
        f"{PINNED_SHA[:7]}:x",
        f"{PINNED_SHA}^:x",
        f"{PINNED_SHA}~1:x",
        f"{PINNED_SHA.upper()}:x",
        None,
        [f"{PINNED_SHA}:x"],
    ],
    ids=[
        "another-sha",
        "head",
        "no-sha",
        "empty-revision",
        "no-colon",
        "abbreviated",
        "parent",
        "ancestor",
        "uppercase",
        "none",
        "list",
    ],
)
def test_an_expression_not_at_the_pinned_commit_is_refused_before_sending(expression):
    gh = tree_fake()
    with pytest.raises(UnpinnedExpression):
        corpus._read_object(gh, expression)
    assert gh.requests == []


def test_the_refusal_carries_a_fixed_message_and_no_expression():
    with pytest.raises(UnpinnedExpression) as info:
        corpus._read_object(tree_fake(), f"HEAD:{SENTINEL}")
    assert str(info.value) == "expression is not at the pinned commit"
    assert_no_sentinel(SENTINEL, exc=info.value)


def test_the_refusal_is_an_unexpected_error_no_file_handler_catches():
    error = UnpinnedExpression()
    assert not isinstance(error, ValueError)  # read_at_pinned's missing-file error is one
    assert reason_for(error) == Reason.UNEXPECTED_ERROR


def test_an_expression_at_the_pinned_commit_is_sent():
    gh = tree_fake()
    assert corpus._read_object(gh, f"{PINNED_SHA}:docs/usage/about-us.md") == "# About us\n"
    assert len(gh.requests) == 1


# The pinned SHA itself: a full commit ID, and the one every frozen manifest records.
MANIFESTS = Path(__file__).parents[1] / "manifests"  # the committed files, read only


def test_the_pinned_sha_is_a_full_lowercase_commit_id():
    assert re.fullmatch("[0-9a-f]{40}", PINNED_SHA)


@pytest.mark.parametrize(
    "name",
    [
        "identities.json",  # stage A's record, which collection checks (the source of truth)
        "bots.json",
        "embedding.json",
        "platforms.json",
        "metadata-development.json",
    ],
)
def test_the_pinned_sha_is_the_one_the_frozen_manifests_record(name):
    manifest = json.loads((MANIFESTS / name).read_text(encoding="utf-8"))
    assert manifest["corpus_sha"] == PINNED_SHA
