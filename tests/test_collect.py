"""Collector phase 1: metadata only, the category drop and the bot list (ADR 0028).

Synthetic logins, IDs and times only.
"""

import dataclasses
import json
import subprocess
from datetime import datetime

import pytest
from conftest import assert_no_sentinel, search_bounds
from test_frozen_setup import stamp
from test_listing import page as listing_page
from test_search import search_page
from test_stage_a import SHARED, clean, clock, entries

import specwalk.github
from specwalk import attempts, cli, collect, listing, paths, protocol_timestamps, search
from specwalk.attempts import Aborted, Command, Detail, Reason, Refused
from specwalk.collect import bot_list, collect_metadata, fetch_discussion
from specwalk.corpus import PINNED_SHA
from specwalk.github import FakeGitHub
from specwalk.windows import WINDOWS

DEVELOPMENT = WINDOWS["development"]
REAL_RECONCILIATION = (collect.EXPLORATION_DEVELOPMENT_COUNT, collect.RECONCILIATION_TOLERANCE)


@pytest.fixture(autouse=True)
def reconciliation_off(monkeypatch):
    """Synthetic worlds list a handful of discussions; the 631 ± 15 rule has its own tests."""
    monkeypatch.setattr(collect, "RECONCILIATION_TOLERANCE", 10**9)


PINNED = "DIC_pinned"

BEFORE = "2026-05-31T23:59:59Z"
AT_CUTOFF = "2026-06-01T00:00:00Z"
LATER = "2026-07-01T00:00:00Z"


def bot(login: str, database_id: int) -> dict:
    return {"__typename": "Bot", "login": login, "databaseId": database_id}


def user(login: str, database_id: int) -> dict:
    return {"__typename": "User", "login": login, "databaseId": database_id}


def comment(number: int, created: str, author: dict | None, replies: list | None = None) -> dict:
    return {
        "id": f"DC_c{number}",
        "createdAt": created,
        "lastEditedAt": None,
        "isAnswer": False,
        "author": author,
        "replies": replies or [],
    }


def reply(number: int, created: str, author: dict | None) -> dict:
    """A reply has only the keys the query selects for one: no isAnswer, no replies."""
    return {"id": f"DC_r{number}", "createdAt": created, "lastEditedAt": None, "author": author}


def discussion(
    number: int = 1,
    *,
    author: dict | None = None,
    created: str = "2026-01-10T00:00:00Z",
    comments: list | None = None,
    answer: dict | None = None,
    chosen_by: dict | None = None,
    chosen_at: str | None = None,
) -> dict:
    return {
        "id": f"D_d{number}",
        "createdAt": created,
        "lastEditedAt": None,
        "category": {"id": PINNED},
        "locked": False,
        "activeLockReason": None,
        "author": author or user("asker", 100),
        "answer": answer,
        "answerChosenBy": chosen_by,
        "answerChosenAt": chosen_at,
        "comments": comments or [],
    }


def test_bot_question_reply_and_answer_authors_are_listed():
    answer = comment(2, BEFORE, bot("answer-bot", 3))
    discussions = [
        discussion(1, author=bot("asker-bot", 1)),
        discussion(
            2,
            comments=[comment(1, BEFORE, user("u", 9), [comment(3, BEFORE, bot("reply-bot", 2))])],
            answer=answer,
        ),
    ]
    assert bot_list(discussions) == [
        {"login": "answer-bot", "database_id": 3},
        {"login": "asker-bot", "database_id": 1},
        {"login": "reply-bot", "database_id": 2},
    ]


def test_an_action_exactly_at_the_cutoff_does_not_count():
    discussions = [discussion(comments=[comment(1, AT_CUTOFF, bot("edge-bot", 1))])]
    assert bot_list(discussions) == []


def test_a_bot_seen_only_in_a_later_reply_is_not_listed():
    later = comment(2, LATER, bot("late-bot", 1))
    discussions = [discussion(comments=[comment(1, BEFORE, user("u", 9), [later])])]
    assert bot_list(discussions) == []


def test_a_bot_that_chose_an_answer_after_the_cutoff_is_not_listed():
    answer = comment(1, BEFORE, user("maintainer", 9))  # written before, chosen later
    discussions = [
        discussion(comments=[answer], answer=answer, chosen_by=bot("chooser", 1), chosen_at=LATER)
    ]
    assert bot_list(discussions) == []


def test_a_bot_that_chose_an_answer_before_the_cutoff_is_listed():
    discussions = [discussion(chosen_by=bot("chooser", 1), chosen_at=BEFORE)]
    assert bot_list(discussions) == [{"login": "chooser", "database_id": 1}]


def test_users_null_actors_and_unreadable_times_are_not_listed():
    discussions = [
        discussion(
            comments=[
                comment(1, BEFORE, user("person", 1)),
                comment(2, BEFORE, None),  # a deleted account
                comment(3, "2026-01-01T00:00:00", bot("naive-bot", 2)),  # no offset
                comment(4, None, bot("timeless-bot", 3)),  # type: ignore[arg-type]
            ],
            chosen_by=bot("unchosen", 4),
            chosen_at=None,
        )
    ]
    assert bot_list(discussions) == []


def test_an_account_seen_many_times_is_listed_once():
    seen = [comment(i, BEFORE, bot("busy-bot", 7)) for i in range(3)]
    assert bot_list([discussion(author=bot("busy-bot", 7), comments=seen)]) == [
        {"login": "busy-bot", "database_id": 7}
    ]


# --- fetch_discussion, against a server that pages the shape it returns


def connection(items: list, offset: int, page: int, extra: int = 0) -> dict:
    more = offset + page < len(items)
    return {
        "totalCount": len(items) + extra,
        "pageInfo": {"hasNextPage": more, "endCursor": str(offset + page) if more else None},
        "nodes": items[offset : offset + page],
    }


def server(discussions: list[dict], **options) -> FakeGitHub:
    return FakeGitHub(serve(discussions, **options))


def serve(
    discussions: list[dict], *, page: int = 100, extra_comments: int = 0, extra_replies: int = 0
):
    """Serves synthetic discussions, in fetch_discussion's output shape, `page` nodes per page.

    `extra_*` inflate a connection's reported totalCount, so a page comes back short.
    """
    by_id = {d["id"]: d for d in discussions}
    comments = {c["id"]: c for d in discussions for c in d["comments"]}

    def replies(comment: dict, offset: int = 0) -> dict:
        return connection(comment["replies"], offset, page, extra_replies)

    def respond(request):
        offset = int(request.variables["after"] or 0)
        if request.target == collect._DISCUSSION_QUERY:
            found = by_id.get(request.variables["id"])
            if found is None:
                return {"data": {"node": None}}
            nodes = [c | {"replies": replies(c)} for c in found["comments"]]
            node = found | {"comments": connection(nodes, offset, page, extra_comments)}
            return {"data": {"node": node}}
        assert request.target == collect._REPLIES_QUERY
        comment = comments[request.variables["id"]]
        return {"data": {"node": {"id": comment["id"], "replies": replies(comment, offset)}}}

    return respond


def threaded(number: int = 1, comments: int = 5, replies: int = 5) -> dict:
    """A discussion whose first comment has `replies` replies."""
    thread = [comment(i, BEFORE, user(f"u{i}", i)) for i in range(comments)]
    thread[0]["replies"] = [reply(100 + i, BEFORE, user("r", 1)) for i in range(replies)]
    return discussion(number, comments=thread)


def fetch(gh: FakeGitHub, discussion_id: str = "D_d1") -> dict | None:
    return fetch_discussion(gh, discussion_id, DEVELOPMENT, PINNED)


def test_fetch_pages_comments_and_replies_into_one_discussion():
    wanted = threaded()
    gh = server([wanted], page=2)
    assert fetch(gh) == wanted
    targets = [r.target for r in gh.requests]
    # Three pages of five comments, then two more pages of the first comment's five replies.
    assert targets == [collect._DISCUSSION_QUERY] * 3 + [collect._REPLIES_QUERY] * 2


def test_an_off_category_discussion_is_dropped_after_one_request():
    other = threaded() | {"category": {"id": "DIC_other"}}
    gh = server([other], page=2)
    assert fetch(gh) is None
    assert len(gh.requests) == 1


@pytest.mark.parametrize(
    "node",
    [None, {}, discussion(2)],
    ids=["null", "not-a-discussion", "another-id"],
)
def test_a_node_that_is_not_the_requested_discussion_aborts(node):
    gh = FakeGitHub(lambda request: {"data": {"node": node}})
    with pytest.raises(Aborted) as info:
        fetch(gh)
    assert info.value.reason == Reason.METADATA_NODE_INVALID


@pytest.mark.parametrize(
    "created",
    [AT_CUTOFF, LATER, "2025-11-30T23:59:59Z"],
    ids=["at-cutoff", "after", "before-window"],
)
def test_a_discussion_created_outside_the_window_aborts(created):
    gh = server([discussion(created=created)])
    with pytest.raises(Aborted) as info:
        fetch(gh)
    assert info.value.reason == Reason.METADATA_OUT_OF_WINDOW


@pytest.mark.parametrize(
    "short",
    [{"extra_comments": 1}, {"extra_replies": 1}],
    ids=["comments", "replies"],
)
def test_a_connection_shorter_than_its_total_count_aborts(short):
    gh = server([threaded()], page=2, **short)
    with pytest.raises(Aborted) as info:
        fetch(gh)
    assert info.value.reason == Reason.METADATA_INCOMPLETE


def test_a_pager_that_never_ends_aborts_at_the_page_ceiling():
    endless = discussion()

    def respond(request):
        cursor = str(int(request.variables["after"] or 0) + 1)
        page_info = {"hasNextPage": True, "endCursor": cursor}
        comments = {"totalCount": 0, "pageInfo": page_info, "nodes": []}
        return {"data": {"node": endless | {"comments": comments}}}

    gh = FakeGitHub(respond)
    with pytest.raises(Aborted) as info:
        fetch(gh)
    assert info.value.reason == Reason.METADATA_WORK_LIMIT
    assert len(gh.requests) == collect.MAX_PAGES


# --- pages that disagree with one another (#51)

EMPTY = {"totalCount": 0, "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}


def pages(*served: tuple[int, list]):
    """A connection served page by page: each page is (its reported totalCount, its nodes)."""

    def page(after: str | None) -> dict:
        index = int(after or 0)
        total, nodes = served[index]
        more = index + 1 < len(served)
        page_info = {"hasNextPage": more, "endCursor": str(index + 1) if more else None}
        return {"totalCount": total, "pageInfo": page_info, "nodes": nodes}

    return page


def paged(comments, replies=None) -> FakeGitHub:
    """Serves one discussion whose comments, and one comment's later replies, come from `pages`."""

    def respond(request):
        after = request.variables["after"]
        if request.target == collect._DISCUSSION_QUERY:
            return {"data": {"node": discussion() | {"comments": comments(after)}}}
        assert replies is not None
        return {"data": {"node": {"id": request.variables["id"], "replies": replies(after)}}}

    return FakeGitHub(respond)


def with_replies(node: dict, replies: dict = EMPTY) -> dict:
    return node | {"replies": replies}


A = comment(1, BEFORE, user("a", 1))
B = comment(2, BEFORE, user("b", 2))


def drifting_comments() -> FakeGitHub:
    return paged(pages((2, [with_replies(A)]), (3, [with_replies(B)])))


def drifting_replies() -> FakeGitHub:
    replies = pages((2, [reply(1, BEFORE, user("a", 1))]), (3, [reply(2, BEFORE, user("b", 2))]))
    return paged(pages((1, [with_replies(A, replies(None))])), replies)


@pytest.mark.parametrize("gh", [drifting_comments, drifting_replies], ids=["comments", "replies"])
def test_a_page_whose_total_count_differs_from_the_first_aborts(gh):
    with pytest.raises(Aborted) as info:
        fetch(gh())
    assert info.value.reason == Reason.METADATA_INCOMPLETE


def repeated_comment(again: dict) -> FakeGitHub:
    """Comment A on page one, `again` (A's ID) on page two; both pages report one comment."""
    return paged(pages((1, [with_replies(A)]), (1, [with_replies(again)])))


def repeated_reply(again: dict) -> FakeGitHub:
    first = reply(1, BEFORE, user("a", 1))
    replies = pages((1, [first]), (1, [again]))
    return paged(pages((1, [with_replies(A, replies(None))])), replies)


@pytest.mark.parametrize(
    "gh",
    [
        repeated_comment(A | {"author": user("other", 3)}),
        repeated_comment(A | {"createdAt": "2026-01-02T00:00:00Z"}),
        repeated_reply(reply(1, BEFORE, user("other", 3))),
        repeated_reply(reply(1, "2026-01-02T00:00:00Z", user("a", 1))),
    ],
    ids=["comment-author", "comment-time", "reply-author", "reply-time"],
)
def test_two_records_for_one_id_that_disagree_abort(gh):
    with pytest.raises(Aborted) as info:
        fetch(gh)
    assert info.value.reason == Reason.METADATA_ID_CONFLICT


@pytest.mark.parametrize(
    "change",
    [{"author": user("other", 3)}, {"lastEditedAt": BEFORE}, {"locked": True}],
    ids=["author", "edited", "locked"],
)
def test_a_discussion_that_changes_between_comment_pages_aborts(change):
    comments = pages((2, [with_replies(A)]), (2, [with_replies(B)]))

    def respond(request):
        after = request.variables["after"]
        node = discussion() | (change if after else {})  # page two returns it changed
        return {"data": {"node": node | {"comments": comments(after)}}}

    with pytest.raises(Aborted) as info:
        fetch(FakeGitHub(respond))
    assert info.value.reason == Reason.METADATA_ID_CONFLICT


@pytest.mark.parametrize(
    "gh",
    [repeated_comment(A), repeated_reply(reply(1, BEFORE, user("a", 1)))],
    ids=["comment", "reply"],
)
def test_an_identical_repeat_is_kept_once(gh):
    fetched = fetch(gh)
    assert fetched is not None
    (kept,) = fetched["comments"]
    assert kept["id"] == A["id"]


# --- missing required fields and the raw field boundary (#51)


@pytest.mark.parametrize(
    "category",
    [None, {}, {"id": None}, {"id": 7}, "missing", {"id": ""}, {"id": "DIC_"}, {"id": "MDE4"}],
    ids=["null", "empty", "null-id", "int-id", "missing", "empty-id", "prefix-only", "unprefixed"],
)
def test_a_discussion_without_a_readable_category_id_aborts(category):
    node = discussion()
    if category == "missing":
        del node["category"]
    else:
        node["category"] = category
    with pytest.raises(Aborted) as info:
        fetch(server([node]))
    assert info.value.reason == Reason.METADATA_NODE_INVALID


@pytest.mark.parametrize("time", [BEFORE, LATER], ids=["before-cutoff", "after-cutoff"])
@pytest.mark.parametrize(
    "actor",
    [{}, {"login": "typeless", "databaseId": 1}, {"__typename": None, "login": "x"}, "Bot"],
    ids=["empty", "no-typename", "null-typename", "not-an-object"],
)
def test_an_actor_without_a_type_aborts_rather_than_counting_as_a_non_bot(actor, time):
    with pytest.raises(Aborted) as info:
        bot_list([discussion(comments=[comment(1, time, actor)])])  # type: ignore[arg-type]
    assert info.value.reason == Reason.METADATA_ACTOR_INVALID


ANSWER = {"id": "DC_c0", "createdAt": BEFORE, "lastEditedAt": None, "author": user("helper", 8)}


def full() -> dict:
    """A discussion with an answer, a comment and a reply: every level the query selects."""
    thread = [comment(0, BEFORE, user("helper", 8), [reply(1, BEFORE, user("r", 1))])]
    return discussion(comments=thread, answer=ANSWER)


COMMENT0 = ("data", "node", "comments", "nodes", 0)


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        (("data", "node", "author"), Reason.METADATA_NODE_INVALID),
        (("data", "node", "lastEditedAt"), Reason.METADATA_NODE_INVALID),
        (("data", "node", "answer", "id"), Reason.METADATA_NODE_INVALID),
        ((*COMMENT0, "isAnswer"), Reason.METADATA_NODE_INVALID),
        ((*COMMENT0, "replies", "nodes", 0, "author"), Reason.METADATA_NODE_INVALID),
        (("data", "node", "author", "login"), Reason.METADATA_ACTOR_INVALID),
        (("data", "node", "answer", "author", "__typename"), Reason.METADATA_ACTOR_INVALID),
    ],
    ids=["author", "last-edited", "answer-id", "is-answer", "reply-author", "login", "typename"],
)
def test_a_missing_required_key_aborts_where_a_null_would_not(path, reason):
    respond = serve([full()])
    with pytest.raises(Aborted) as info:
        fetch(FakeGitHub(lambda request: _without(path, respond(request))))
    assert info.value.reason == reason


def test_explicit_nulls_are_kept():
    nulls = full() | {"author": None, "answer": None, "answerChosenBy": None, "lastEditedAt": None}
    assert fetch(server([nulls])) == nulls


def test_an_actor_without_a_database_id_is_kept_without_one():
    mannequin = {"__typename": "Mannequin", "login": "ghost"}  # _ACTOR selects no ID on it
    wanted = full() | {"author": mannequin}
    assert fetch(server([wanted])) == wanted


BODY = "SENTINEL-body-51"


def layered(extra: dict) -> dict:
    """`full()`, with `extra` merged into every object: discussion, category, answer, actors,
    comment and reply."""
    answer = ANSWER | extra | {"author": user("helper", 8) | extra}
    replies = [reply(1, BEFORE, user("r", 1) | extra) | extra]
    thread = [comment(0, BEFORE, bot("helper-bot", 5) | extra, replies) | extra]
    asker = user("asker", 100) | extra
    noisy = discussion(author=asker, comments=thread, answer=answer)
    return noisy | extra | {"category": {"id": PINNED} | extra}


def test_unknown_keys_at_any_depth_never_reach_the_raw_file(tmp_path, capsys):
    run_phase1(tmp_path, phase1_fake([layered({"body": BODY})]))
    (raw,) = (paths.RAW_DIR / "metadata").iterdir()
    assert json.loads(raw.read_text(encoding="utf-8")) == [layered({})]
    assert_no_sentinel(BODY, capsys=capsys, folder=tmp_path)


# --- collect_metadata: the gate, the category drop, the raw file and the manifests

PINNED_IDS = {"repository_node_id": "R_pinned", "category_node_id": PINNED}
IDENTITIES = json.dumps(PINNED_IDS | {"corpus_sha": PINNED_SHA}).encode()
FROZEN_AT = "2026-12-08T10:00:00Z"
FROZEN_BY = {"comment_id": "IC_frozen", "created_at": FROZEN_AT}
SENTINEL = "SENTINEL-login-12"
COUNTS = {"listed": 2, "bots": 1, "search_in_category": 2}  # d2: off-category hit


def phase1_fake(discussions: list[dict], frozen: bytes = IDENTITIES, **options) -> FakeGitHub:
    """Issue #1 comments freezing `frozen` as identities.json, the listing, the search, the
    category lookup and the discussions."""
    stamped = stamp(FROZEN_AT, {"identities.json": frozen}, "IC_frozen")
    issue = {
        "id": "I_1",
        "comments": {
            "totalCount": 1,
            "pageInfo": {"hasNextPage": False, "endCursor": None},
            "nodes": [stamped],
        },
    }
    nodes = serve(discussions, **options)

    def respond(request):
        if request.target == protocol_timestamps._COMMENTS_QUERY:
            return {"data": {"repository": {"issue": issue}}}
        if request.target == search._SEARCH_QUERY:
            start, last = search_bounds(request.variables["query"])
            hits = [
                {"id": d["id"], "createdAt": d["createdAt"]}
                for d in discussions
                if start <= datetime.fromisoformat(d["createdAt"]) <= last
            ]
            offset, size = int(request.variables["after"] or 0), request.variables["first"]
            more = offset + size < len(hits)
            return search_page(len(hits), hits[offset : offset + size], str(offset + size), more)
        if request.target == listing._LISTING_QUERY:
            mine = sorted(
                (d for d in discussions if (d.get("category") or {}).get("id") == PINNED),
                key=lambda d: d["createdAt"],
            )
            start = int(request.variables["after"][1:]) if request.variables["after"] else 0
            chunk = mine[start : start + request.variables["first"]]
            nodes_ = [{"id": d["id"], "createdAt": d["createdAt"]} for d in chunk]
            return listing_page(nodes_, start + len(chunk), start + len(chunk) < len(mine))
        if request.target == listing._PROBE_QUERY:
            mine = sorted(
                (d for d in discussions if (d.get("category") or {}).get("id") == PINNED),
                key=lambda d: d["createdAt"],
            )
            start = int(request.variables["after"][1:]) if request.variables["after"] else 0
            nodes_ = [{"createdAt": mine[start]["createdAt"]}] if start < len(mine) else []
            return {"data": {"repository": {"discussions": {"nodes": nodes_}}}}
        if request.target == listing._CATEGORY_QUERY:
            by_id = {d["id"]: d for d in discussions}
            items = [{"id": i, "category": by_id[i]["category"]} for i in request.variables["ids"]]
            return {"data": {"nodes": items}}
        return nodes(request)

    return FakeGitHub(respond, version="2.99.0")


def run_phase1(tmp_path, gh, identities: bytes = IDENTITIES):
    manifests = tmp_path / "manifests"
    manifests.mkdir(exist_ok=True)
    (manifests / "identities.json").write_bytes(identities)
    return collect_metadata(gh, clock, manifests, code_state=clean), manifests


HELPER = bot("helper-bot", 5)
WORLD = [
    discussion(
        1, comments=[comment(1, BEFORE, user(SENTINEL, 4242), [comment(2, BEFORE, HELPER)])]
    ),
    discussion(2, author=bot("elsewhere-bot", 6)) | {"category": {"id": "DIC_other"}},
    discussion(3, created="2026-03-03T03:03:03Z", comments=[comment(3, LATER, bot("late-bot", 7))]),
]


@pytest.mark.parametrize(
    "bad",
    [
        b'{"category_node_id": "SENTINEL-not-json"',
        b"SENTINEL-utf8\xff",
        b"",
        b"[" * 100_000,
        b"[]",
        b'"x"',
        b"null",
        b'{"category_node_id": "DIC_pinned", "category_node_id": "SENTINEL-dup-key"}',
    ],
    ids=["not-json", "bad-utf8", "empty", "deep", "list", "string", "null", "dup-key"],
)
def test_a_malformed_frozen_identities_aborts_before_any_listing(tmp_path, bad):
    """The control is the `missing` case of the pinned-corpus test below: a well-formed object
    gets past this check and aborts as `identities_corpus_mismatch`."""
    gh = phase1_fake(WORLD, frozen=bad)
    with pytest.raises(Aborted) as info:
        run_phase1(tmp_path, gh, identities=bad)
    error = info.value
    assert (error.reason, error.detail) == (Reason.IDENTITIES_MALFORMED, None)
    assert error.__context__ is None and error.__cause__ is None  # the parse error holds the input
    assert [r.target for r in gh.requests] == [protocol_timestamps._COMMENTS_QUERY]
    assert not paths.RAW_DIR.exists()
    manifests = tmp_path / "manifests"
    last = entries(manifests)[-1]
    assert (last["outcome"], last["reason"]) == ("aborted", "identities_malformed")
    assert_no_sentinel("SENTINEL", exc=error)
    assert "SENTINEL" not in "".join(cli._error_lines(error))
    assert b"SENTINEL" not in (manifests / "attempts.jsonl").read_bytes()


def test_phase_1_refuses_before_any_discussion_call_unless_identities_is_frozen(tmp_path):
    gh = phase1_fake(WORLD, frozen=b"an older identities.json")
    with pytest.raises(Refused) as info:
        run_phase1(tmp_path, gh)
    assert info.value.reason == Reason.SETUP_NOT_FROZEN
    assert [r.target for r in gh.requests] == [protocol_timestamps._COMMENTS_QUERY]
    manifests = tmp_path / "manifests"
    assert sorted(p.name for p in manifests.iterdir()) == ["attempts.jsonl", "identities.json"]
    assert not paths.RAW_DIR.exists()
    assert entries(manifests)[-1]["reason"] == "setup_not_frozen"


def test_a_newer_malformed_timestamp_comment_aborts_before_any_search(tmp_path):
    older = stamp(FROZEN_AT, {"identities.json": IDENTITIES}, "IC_frozen")
    newer = stamp("2026-12-08T11:00:00Z", {"identities.json": b"other bytes"}, "IC_newer")
    del newer["author"]  # who wrote it can't be established, so it can't be skipped
    page_info = {"hasNextPage": False, "endCursor": None}
    comments = {"totalCount": 2, "pageInfo": page_info, "nodes": [older, newer]}
    issue = {"data": {"repository": {"issue": {"id": "I_1", "comments": comments}}}}
    gh = phase1_fake(WORLD)
    respond = gh._respond
    gh._respond = lambda r: issue if r.target == protocol_timestamps._COMMENTS_QUERY else respond(r)
    with pytest.raises(Aborted) as info:
        run_phase1(tmp_path, gh)
    assert info.value.reason == Reason.TIMESTAMPS_INCOMPLETE
    assert [r.target for r in gh.requests] == [protocol_timestamps._COMMENTS_QUERY]
    assert entries(tmp_path / "manifests")[-1]["outcome"] == "aborted"


def test_phase_1_writes_the_bot_list_from_in_category_discussions(tmp_path):
    code, manifests = run_phase1(tmp_path, phase1_fake(WORLD))
    assert code == 0
    assert json.loads((manifests / "bots.json").read_text(encoding="utf-8")) == SHARED | {
        "attempt": entries(manifests)[-1]["attempt"],
        "bots": [{"login": "helper-bot", "database_id": 5}],
        "user_additions": {
            "path": "docs/usage/about-us.md",
            "corpus_sha": PINNED_SHA,
            "result": "none",
            "accounts": [],
        },
    }


def test_phase_1_records_the_gate_slices_and_counts(tmp_path):
    _, manifests = run_phase1(tmp_path, phase1_fake(WORLD))
    manifest = json.loads((manifests / "metadata-development.json").read_text(encoding="utf-8"))
    (raw,) = (paths.RAW_DIR / "metadata").iterdir()
    assert manifest == SHARED | {
        "attempt": entries(manifests)[-1]["attempt"],
        "window": {
            "name": "development",
            "start": "2025-12-01T00:00:00Z",
            "end": "2026-06-01T00:00:00Z",
        },
        "gate": {"identities.json": {"admitting": FROZEN_BY, "attesting": FROZEN_BY}},
        "listing": {
            "page_size": 10,
            "margin_days": 120,
            "pages": 1,
            "probes": 0,
            "before_window": 0,
            "listed": 2,
        },
        "search_check": manifest["search_check"],
        "counts": COUNTS,
        "raw_file": raw.name,
    }
    # The search check's slices, one per month; its hits include the off-category discussion.
    assert [s["kept"] for s in manifest["search_check"]] == [0, 2, 0, 1, 0, 0]
    outcome = entries(manifests)[-1]
    assert (outcome["outcome"], outcome["counts"]) == ("completed", COUNTS)


def test_raw_metadata_lives_only_under_the_raw_folder_and_holds_in_category_discussions(tmp_path):
    _, manifests = run_phase1(tmp_path, phase1_fake(WORLD))
    (raw,) = (paths.RAW_DIR / "metadata").iterdir()
    assert [d["id"] for d in json.loads(raw.read_text(encoding="utf-8"))] == ["D_d1", "D_d3"]
    assert sorted(p.name for p in manifests.iterdir()) == [
        "attempts.jsonl",
        "bots.json",
        "identities.json",
        "metadata-development.json",
    ]
    for name in ("bots.json", "metadata-development.json"):  # no off-category ID, no user login
        text = (manifests / name).read_text(encoding="utf-8")
        assert "D_d2" not in text and SENTINEL not in text and "4242" not in text


def test_phase_1_reads_identities_from_the_bytes_the_gate_verified(tmp_path, monkeypatch):
    swapped = json.dumps({"category_node_id": "DIC_other", "corpus_sha": "0" * 40}).encode()
    real_gate = collect.require_frozen

    def gate_then_swap(phase, comments, manifests_dir):
        gated = real_gate(phase, comments, manifests_dir)
        (manifests_dir / "identities.json").write_bytes(swapped)  # changed after hashing
        return gated

    monkeypatch.setattr(collect, "require_frozen", gate_then_swap)
    _, manifests = run_phase1(tmp_path, phase1_fake(WORLD))
    assert entries(manifests)[-1]["counts"] == COUNTS


def test_phase_1_sends_only_metadata_queries_besides_the_gate(tmp_path):
    gh = phase1_fake(WORLD)
    run_phase1(tmp_path, gh)
    gate, *rest = gh.requests
    assert gate.target == protocol_timestamps._COMMENTS_QUERY
    assert gate.variables == {"after": None}  # issue #1 of this repo is fixed in the document
    metadata = {
        listing._LISTING_QUERY,
        listing._PROBE_QUERY,
        listing._CATEGORY_QUERY,
        search._SEARCH_QUERY,
        collect._DISCUSSION_QUERY,
        collect._REPLIES_QUERY,
    }
    assert rest and all(r.target in metadata for r in rest)
    for query in metadata:
        assert "title" not in query and "body" not in query


def test_phase_1_prints_counts_and_the_merge_instruction_only(tmp_path, capsys):
    run_phase1(tmp_path, phase1_fake(WORLD))
    assert capsys.readouterr().out.splitlines() == [
        "phase 1 complete: 2 discussions listed and kept, 1 bot, 2 search hits confirmed in "
        "the listing",
        "next: commit manifests/bots.json and manifests/metadata-development.json and merge them "
        "to main, then run specwalk collect reserve; the reserve step and phase 2 refuse until "
        "bots.json is frozen",
    ]


def test_an_aborted_phase_1_shows_no_login_and_writes_no_manifest(tmp_path, capsys):
    gh = phase1_fake(WORLD, extra_replies=1)  # a reply in the sentinel's thread never arrives
    with pytest.raises(Aborted) as info:
        run_phase1(tmp_path, gh)
    assert info.value.reason == Reason.METADATA_INCOMPLETE
    manifests = tmp_path / "manifests"
    assert sorted(p.name for p in manifests.iterdir()) == ["attempts.jsonl", "identities.json"]
    assert entries(manifests)[-1]["reason"] == "metadata_incomplete"
    assert_no_sentinel(SENTINEL, exc=info.value, capsys=capsys, folder=tmp_path)


def test_cli_collect_metadata_runs_phase_1_and_never_stage_a_setup(monkeypatch):
    called = []
    monkeypatch.setattr(cli, "collect_metadata", lambda gh: called.append("collect") or 0)
    monkeypatch.setattr(cli, "setup", lambda gh: called.append("setup") or 0)
    assert cli.main(["collect", "metadata"]) == 0
    assert called == ["collect"]


def test_cli_reports_a_phase_1_refusal_by_its_code(monkeypatch, capsys):
    def refuse(gh):
        raise Refused(Reason.SETUP_NOT_FROZEN)

    monkeypatch.setattr(cli, "collect_metadata", refuse)
    assert cli.main(["collect", "metadata"]) == 1
    assert capsys.readouterr().err == "refused: setup_not_frozen\n"


# --- review fixes: actor shape, window start, response shape, corpus SHA


@pytest.mark.parametrize(
    "actor",
    [
        {"__typename": "Bot", "login": "no-id-bot", "databaseId": None},
        {"__typename": "Bot", "login": "keyless-bot"},
        {"__typename": "Bot", "login": "bad login!", "databaseId": 1},
        {"__typename": "Bot", "login": None, "databaseId": 1},
    ],
    ids=["null-id", "missing-id", "malformed-login", "null-login"],
)
def test_a_counted_bot_without_an_id_or_a_well_formed_login_aborts(actor):
    with pytest.raises(Aborted) as info:
        bot_list([discussion(comments=[comment(1, BEFORE, actor)])])
    assert info.value.reason == Reason.METADATA_ACTOR_INVALID
    assert_no_sentinel("bad login!", exc=info.value)


@pytest.mark.parametrize("logins", [("a-bot", "b-bot"), ("b-bot", "a-bot")], ids=["ab", "ba"])
def test_one_bot_id_seen_with_two_logins_aborts(logins):
    seen = [comment(i, BEFORE, bot(login, 7)) for i, login in enumerate(logins)]
    with pytest.raises(Aborted) as info:
        bot_list([discussion(comments=seen)])
    assert info.value.reason == Reason.METADATA_ID_CONFLICT


def test_a_bot_login_with_a_literal_bot_suffix_is_listed_as_returned():
    discussions = [discussion(comments=[comment(1, BEFORE, bot("helper[bot]", 5))])]
    assert bot_list(discussions) == [{"login": "helper[bot]", "database_id": 5}]


@pytest.mark.parametrize("login", ["[bot]", "x[bot][bot]", "x[BOT]", "x[bot", "x bot]"])
def test_a_bot_suffix_that_is_not_one_literal_bot_after_a_stem_aborts(login):
    with pytest.raises(Aborted) as info:
        bot_list([discussion(comments=[comment(1, BEFORE, bot(login, 5))])])
    assert info.value.reason == Reason.METADATA_ACTOR_INVALID


def test_a_discussion_created_exactly_at_the_window_start_is_kept():
    first = discussion(created="2025-12-01T00:00:00Z")
    assert fetch(server([first])) == first


def _without(path: tuple, value: dict) -> dict:
    """A copy of `value` with the key at `path` removed."""
    copy = json.loads(json.dumps(value))
    target = copy
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return copy


def _with(path: tuple, value: object, node: dict) -> dict:
    """A copy of `node` with the key at `path` set to `value`."""
    copy = json.loads(json.dumps(node))
    target = copy
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return copy


BAD = "SENTINEL-scalar-64"
C0 = ("comments", 0)


@pytest.mark.parametrize(
    ("path", "value", "reason"),
    [
        (("locked",), {"body": BAD}, Reason.METADATA_NODE_INVALID),
        (("locked",), "true", Reason.METADATA_NODE_INVALID),
        (("activeLockReason",), BAD, Reason.METADATA_NODE_INVALID),
        (("lastEditedAt",), {"body": BAD}, Reason.METADATA_NODE_INVALID),
        (("answerChosenAt",), BAD, Reason.METADATA_NODE_INVALID),
        ((*C0, "id"), BAD, Reason.METADATA_NODE_INVALID),
        ((*C0, "isAnswer"), {"body": BAD}, Reason.METADATA_NODE_INVALID),
        ((*C0, "isAnswer"), 0, Reason.METADATA_NODE_INVALID),
        ((*C0, "createdAt"), "2026-01-01T00:00:00+02:00", Reason.METADATA_NODE_INVALID),
        ((*C0, "createdAt"), "2026-01-01T00:00:00", Reason.METADATA_NODE_INVALID),
        ((*C0, "replies", 0, "lastEditedAt"), {"body": BAD}, Reason.METADATA_NODE_INVALID),
        ((*C0, "replies", 0, "id"), "DC_", Reason.METADATA_NODE_INVALID),
        (("answer", "id"), "D_" + BAD, Reason.METADATA_NODE_INVALID),
        (("author", "login"), {"body": BAD}, Reason.METADATA_ACTOR_INVALID),
        (("answer", "author", "__typename"), {"body": BAD}, Reason.METADATA_ACTOR_INVALID),
        ((*C0, "author", "databaseId"), BAD, Reason.METADATA_ACTOR_INVALID),
        ((*C0, "author", "databaseId"), True, Reason.METADATA_ACTOR_INVALID),
    ],
    ids=[
        "locked-object",
        "locked-string",
        "lock-reason",
        "last-edited",
        "answer-chosen-at",
        "comment-id",
        "is-answer-object",
        "is-answer-int",
        "comment-time-offset",
        "comment-time-naive",
        "reply-last-edited",
        "reply-id-prefix-only",
        "answer-id-prefix",
        "login",
        "typename",
        "database-id",
        "database-id-bool",
    ],
)
def test_a_malformed_kept_scalar_aborts_before_anything_reaches_disk(
    tmp_path, capsys, path, value, reason
):
    gh = phase1_fake([_with(path, value, full())])
    with pytest.raises(Aborted) as info:
        run_phase1(tmp_path, gh)
    assert info.value.reason == reason
    assert not paths.RAW_DIR.exists()
    counts = entries(tmp_path / "manifests")[-1]["counts"]
    assert counts == {"fetched": 0, "search_in_category": 1}  # #66, ADR 0037
    assert_no_sentinel(BAD, exc=info.value, capsys=capsys, folder=tmp_path)


@pytest.mark.parametrize("lock_reason", [None, "OFF_TOPIC", "RESOLVED", "SPAM", "TOO_HEATED"])
def test_every_lock_reason_in_the_schema_is_kept(lock_reason):
    locked = full() | {"locked": lock_reason is not None, "activeLockReason": lock_reason}
    assert fetch(server([locked])) == locked


def test_the_discussion_query_asks_for_50_comments_and_20_replies_per_page():
    # Lighter node query (#66); the follow-up replies query still pages 100 at a time.
    assert "comments(first: 50, after: $after)" in collect._DISCUSSION_QUERY
    assert "replies(first: 20)" in collect._DISCUSSION_QUERY
    assert "first: 100" not in collect._DISCUSSION_QUERY
    assert "replies(first: 100, after: $after)" in collect._REPLIES_QUERY


def test_an_aborted_fetch_records_how_many_discussions_were_fetched(tmp_path):
    gh = phase1_fake(WORLD)
    respond = gh._respond

    def fail_on_d3(request):
        if request.target == collect._DISCUSSION_QUERY and request.variables["id"] == "D_d3":
            raise specwalk.github.TransportError(1, category="server_error")
        return respond(request)

    gh._respond = fail_on_d3
    with pytest.raises(specwalk.github.TransportError):
        run_phase1(tmp_path, gh)
    outcome = entries(tmp_path / "manifests")[-1]
    # Only listed discussions are fetched: d1 in full, then d3 fails; d2 is in another category.
    assert (outcome["reason"], outcome["counts"]) == (
        "transport_error",
        {"fetched": 1, "search_in_category": 2},  # the search check had completed (ADR 0037)
    )
    assert not paths.RAW_DIR.exists()


def test_a_run_refused_before_fetching_records_no_counts(tmp_path):
    gh = phase1_fake(WORLD, frozen=b"an older identities.json")
    with pytest.raises(Refused):
        run_phase1(tmp_path, gh)
    assert entries(tmp_path / "manifests")[-1]["counts"] == {}


def test_an_empty_category_id_aborts_rather_than_passing_the_search_check(tmp_path):
    gh = phase1_fake([*WORLD, discussion(4) | {"category": {"id": ""}}])
    with pytest.raises(Aborted) as info:
        run_phase1(tmp_path, gh)
    assert info.value.reason == Reason.LISTING_RESPONSE_INVALID
    assert entries(tmp_path / "manifests")[-1]["outcome"] == "aborted"
    assert not paths.RAW_DIR.exists()


@pytest.mark.parametrize(
    "path",
    [
        ("data",),
        ("data", "node", "comments"),
        ("data", "node", "comments", "totalCount"),
        ("data", "node", "comments", "nodes"),
        ("data", "node", "comments", "nodes", 0, "replies"),
        ("data", "node", "comments", "nodes", 0, "replies", "totalCount"),
    ],
    ids=["data", "comments", "comments-total", "comments-nodes", "replies", "replies-total"],
)
def test_a_response_missing_a_connection_field_aborts_with_a_fixed_reason(path):
    respond = serve([threaded()])
    gh = FakeGitHub(lambda request: _without(path, respond(request)))
    with pytest.raises(Aborted) as info:
        fetch(gh)
    assert info.value.reason == Reason.METADATA_RESPONSE_INVALID


@pytest.mark.parametrize(
    "identities",
    [
        json.dumps({"category_node_id": PINNED, "corpus_sha": "0" * 40}).encode(),
        json.dumps({"category_node_id": PINNED}).encode(),
    ],
    ids=["other-sha", "missing"],
)
def test_phase_1_aborts_before_any_search_unless_identities_records_the_pinned_corpus(
    tmp_path, identities
):
    gh = phase1_fake(WORLD, frozen=identities)
    with pytest.raises(Aborted) as info:
        run_phase1(tmp_path, gh, identities)
    assert info.value.reason == Reason.IDENTITIES_CORPUS_MISMATCH
    assert [r.target for r in gh.requests] == [protocol_timestamps._COMMENTS_QUERY]
    assert not (tmp_path / "manifests" / "bots.json").exists()


@pytest.mark.parametrize(
    "ids",
    [
        {"category_node_id": PINNED},
        {"repository_node_id": None, "category_node_id": PINNED},
        {"repository_node_id": "MDEwOlJlcG9zaXRvcnkx", "category_node_id": PINNED},
        {"repository_node_id": 7, "category_node_id": PINNED},
        {"repository_node_id": "R_", "category_node_id": PINNED},
        {"repository_node_id": "R_pinned"},
        {"repository_node_id": "R_pinned", "category_node_id": 7},
        {"repository_node_id": "R_pinned", "category_node_id": "MDE4OkRpc2N1c3Npb24="},
        {"repository_node_id": "R_pinned", "category_node_id": "DIC_"},
    ],
    ids=[
        "repo-missing",
        "repo-null",
        "repo-legacy",
        "repo-int",
        "repo-prefix-only",
        "category-missing",
        "category-int",
        "category-legacy",
        "category-prefix-only",
    ],
)
def test_phase_1_aborts_before_any_search_unless_both_pinned_ids_are_well_formed(tmp_path, ids):
    identities = json.dumps(ids | {"corpus_sha": PINNED_SHA}).encode()
    gh = phase1_fake(WORLD, frozen=identities)
    with pytest.raises(Aborted) as info:
        run_phase1(tmp_path, gh, identities)
    assert info.value.reason == Reason.IDENTITIES_IDS_INVALID
    assert [r.target for r in gh.requests] == [protocol_timestamps._COMMENTS_QUERY]
    assert not paths.RAW_DIR.exists()


def test_provenance_is_fetched_before_any_file_is_written(tmp_path):
    gh = phase1_fake(WORLD)

    def version() -> str:
        raise RuntimeError("gh version unavailable")

    gh.version = version  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        run_phase1(tmp_path, gh)
    assert not paths.RAW_DIR.exists()
    manifests = tmp_path / "manifests"
    assert sorted(p.name for p in manifests.iterdir()) == ["attempts.jsonl", "identities.json"]


def test_both_manifests_name_the_one_attempt_that_wrote_them(tmp_path):
    _, manifests = run_phase1(tmp_path, phase1_fake(WORLD))
    attempt_id = entries(manifests)[-1]["attempt"]
    (raw,) = (paths.RAW_DIR / "metadata").iterdir()
    assert raw.name == f"development-{attempt_id}.json"
    for name in ("bots.json", "metadata-development.json"):
        assert json.loads((manifests / name).read_text(encoding="utf-8"))["attempt"] == attempt_id


# --- #52: GraphQL warnings while collecting print only their type (ADR 0031)

HOLDOUT_ID = "D_kwDOAAAAAM4AAAAA"  # invented, but a valid next-format ID: today's printer shows it


def warned_boundary_runner(fake: FakeGitHub):
    """gh as a subprocess: serves `fake`, but every search page also carries a result at the cutoff
    and a DEPRECATION warning naming that same result's ID."""

    def run(args, stdin):
        body = json.loads(stdin.decode("utf-8"))
        # Behind GhTransport the retry policy is the transport's (test_github); flag the request
        # as sent so the listing guard checks fields and counts, not a flag gh never sees.
        response = fake.graphql(body["query"], body["variables"], single_attempt=True)
        if body["query"] == search._SEARCH_QUERY:
            response["data"]["search"]["nodes"].append({"id": HOLDOUT_ID, "createdAt": AT_CUTOFF})
            warning = {"type": "DEPRECATION", "data": {"next_global_id": HOLDOUT_ID}}
            response["extensions"] = {"warnings": [warning]}
        return subprocess.CompletedProcess(args, 0, json.dumps(response).encode(), b"")

    return run


@pytest.mark.crosses_cutoff
def test_a_warning_naming_a_boundary_result_never_shows_its_id(monkeypatch, tmp_path, capsys):
    # The CLI builds its own GhTransport; only gh itself and the git check are stood in for.
    monkeypatch.setattr(specwalk.github, "_run_gh", warned_boundary_runner(phase1_fake(WORLD)))
    monkeypatch.setattr(cli, "collect_metadata", lambda gh: run_phase1(tmp_path, gh)[0])
    assert cli.main(["collect", "metadata"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    err = captured.err.splitlines()
    assert err[0] == "graphql warning: DEPRECATION"  # the first slice aborts
    assert err[1].startswith("aborted: search_boundary_violation (error record: ")
    outcome = entries(tmp_path / "manifests")[-1]  # the same count a listing crossing records
    assert (outcome["reason"], outcome["counts"]) == ("search_boundary_violation", {"crossed": 1})
    assert any(paths.ERRORS_DIR.iterdir())  # the error record is among the files checked
    assert all(HOLDOUT_ID not in line for line in err)
    assert_no_sentinel(HOLDOUT_ID, folder=tmp_path)


def plain_runner(fake: FakeGitHub):
    """gh as a subprocess that serves `fake`."""

    def run(args, stdin):
        body = json.loads(stdin.decode("utf-8"))
        # Behind GhTransport the retry policy is the transport's (test_github); flag the request
        # as sent so the listing guard checks fields and counts, not a flag gh never sees.
        response = fake.graphql(body["query"], body["variables"], single_attempt=True)
        return subprocess.CompletedProcess(args, 0, json.dumps(response).encode(), b"")

    return run


LATE = "2026-07-17T13:13:13Z"  # a post-cutoff time that must never be shown


@pytest.mark.crosses_cutoff
def test_a_crossing_records_only_its_count_and_shows_nothing_of_the_discussion(
    monkeypatch, tmp_path, capsys
):
    late = discussion(9, created=LATE) | {"id": HOLDOUT_ID}  # same page of 10 as WORLD
    monkeypatch.setattr(specwalk.github, "_run_gh", plain_runner(phase1_fake([*WORLD, late])))
    monkeypatch.setattr(cli, "collect_metadata", lambda gh: run_phase1(tmp_path, gh)[0])
    assert cli.main(["collect", "metadata"]) == 1
    captured = capsys.readouterr()
    assert captured.err.startswith("aborted: listing_boundary_crossed (error record: ")
    outcome = entries(tmp_path / "manifests")[-1]
    assert (outcome["reason"], outcome["counts"]) == ("listing_boundary_crossed", {"crossed": 1})
    assert any(paths.ERRORS_DIR.iterdir())  # the error record is among the files checked
    assert not (paths.RAW_DIR / "metadata").exists()
    for sentinel in (HOLDOUT_ID, LATE, LATE[:10]):
        assert sentinel not in captured.out + captured.err
        assert_no_sentinel(sentinel, folder=tmp_path)


def test_phase_1_reaches_probe_mode_and_stops_at_the_cutoff_end_to_end(tmp_path, capsys):
    # Four a day through May, then one after the cutoff: pages of 10, then probe and fetch.
    dense = [
        discussion(100 + i, created=f"2026-05-{1 + i // 4:02d}T{6 * (i % 4):02d}:00:00Z")
        for i in range(124)
    ]
    late = discussion(9, created=LATE) | {"id": HOLDOUT_ID}
    gh = phase1_fake([*WORLD, *dense, late])
    run_phase1(tmp_path, gh)
    manifest = json.loads(
        (tmp_path / "manifests" / "metadata-development.json").read_text(encoding="utf-8")
    )
    assert manifest["counts"] == {"listed": 126, "bots": 1, "search_in_category": 126}
    assert manifest["listing"]["probes"] > 0 and manifest["listing"]["pages"] == 1
    assert gh.requests[-1].target != listing._PROBE_QUERY  # fetches follow the listing
    assert (
        sum(r.target == listing._PROBE_QUERY for r in gh.requests)
        == (manifest["listing"]["probes"])
    )
    for sentinel in (HOLDOUT_ID, LATE, LATE[:10]):
        assert_no_sentinel(sentinel, capsys=capsys, folder=tmp_path)


def test_a_listed_discussion_found_in_another_category_aborts(tmp_path):
    gh = phase1_fake(WORLD)
    respond = gh._respond

    def moved(request):
        response = respond(request)
        if request.target == collect._DISCUSSION_QUERY and request.variables["id"] == "D_d3":
            response["data"]["node"]["category"] = {"id": "DIC_other"}
        return response

    gh._respond = moved
    with pytest.raises(Aborted) as info:
        run_phase1(tmp_path, gh)
    assert (info.value.reason, info.value.detail) == (
        Reason.LISTING_UNSTABLE,
        Detail.CATEGORY_CHANGED,
    )
    assert entries(tmp_path / "manifests")[-1]["counts"] == {"fetched": 1, "search_in_category": 2}
    assert not paths.RAW_DIR.exists()


def test_a_fetched_discussion_at_another_instant_than_listed_aborts(tmp_path):
    gh = phase1_fake(WORLD)
    respond = gh._respond

    def shifted(request):
        response = respond(request)
        if request.target == collect._DISCUSSION_QUERY and request.variables["id"] == "D_d3":
            response["data"]["node"]["createdAt"] = "2026-03-03T03:03:04Z"
        return response

    gh._respond = shifted
    with pytest.raises(Aborted) as info:
        run_phase1(tmp_path, gh)
    assert (info.value.reason, info.value.detail) == (Reason.LISTING_UNSTABLE, Detail.TIME_MISMATCH)
    assert entries(tmp_path / "manifests")[-1]["counts"] == {"fetched": 1, "search_in_category": 2}


FRACTIONAL = "2026-03-03T03:03:03.500Z"


@pytest.mark.parametrize(
    ("fetched_at", "passes"), [(FRACTIONAL, True), ("2026-03-03T03:03:03.000Z", False)]
)
def test_a_fractional_creation_time_is_compared_in_full_against_the_fetch(
    tmp_path, fetched_at, passes
):
    """Counterexample L02: listed at .500Z; the same instant passes, .000Z aborts."""
    gh = phase1_fake([*WORLD[:2], WORLD[2] | {"createdAt": FRACTIONAL}])
    respond = gh._respond

    def fetched(request):
        response = respond(request)
        if request.target == collect._DISCUSSION_QUERY and request.variables["id"] == "D_d3":
            response["data"]["node"]["createdAt"] = fetched_at
        return response

    gh._respond = fetched
    if passes:
        run_phase1(tmp_path, gh)
        return
    with pytest.raises(Aborted) as info:
        run_phase1(tmp_path, gh)
    assert (info.value.reason, info.value.detail) == (Reason.LISTING_UNSTABLE, Detail.TIME_MISMATCH)
    assert entries(tmp_path / "manifests")[-1]["counts"] == {"fetched": 1, "search_in_category": 2}


def test_a_transport_failure_in_the_listing_records_how_far_it_got(tmp_path):
    """#77: the attempt log carries listed_so_far and probe_mode for a listing abort."""
    gh = phase1_fake(WORLD)
    respond = gh._respond

    def failing(request):
        if request.target == listing._LISTING_QUERY:
            raise specwalk.github.TransportError(1, category="other")
        return respond(request)

    gh._respond = failing
    with pytest.raises(specwalk.github.TransportError):
        run_phase1(tmp_path, gh)
    last = entries(tmp_path / "manifests")[-1]
    assert (last["outcome"], last["reason"]) == ("aborted", "transport_error")
    assert last["counts"] == {"listed_so_far": 0, "probe_mode": 0}


def test_the_reconciliation_constants_are_the_exploration_count_and_15():
    assert REAL_RECONCILIATION == (631, 15)


@pytest.mark.parametrize(
    ("expected", "refused"), [(17, False), (18, True), (-13, False), (-14, True)]
)
def test_a_listing_more_than_15_from_the_exploration_count_is_refused(
    tmp_path, monkeypatch, expected, refused
):
    monkeypatch.setattr(collect, "EXPLORATION_DEVELOPMENT_COUNT", expected)
    monkeypatch.setattr(collect, "RECONCILIATION_TOLERANCE", 15)
    gh = phase1_fake(WORLD)  # lists 2
    if not refused:
        run_phase1(tmp_path, gh)
        return
    with pytest.raises(Refused) as info:
        run_phase1(tmp_path, gh)
    assert info.value.reason == Reason.LISTING_RECONCILIATION
    outcome = entries(tmp_path / "manifests")[-1]
    assert (outcome["outcome"], outcome["counts"]) == (
        "refused",
        {"listed": 2, "search_in_category": 2},  # amends ADR 0034 (ADR 0037)
    )
    assert not paths.RAW_DIR.exists()
    assert not any(gh_request.target == collect._DISCUSSION_QUERY for gh_request in gh.requests)


def test_an_advertised_next_page_that_comes_back_empty_aborts_though_search_misses_it(tmp_path):
    dense = [discussion(100 + i, created=f"2026-05-{1 + i // 4:02d}T00:00:00Z") for i in range(40)]
    gh = phase1_fake([*WORLD, *dense])
    respond = gh._respond

    def cut(request):
        if request.target == listing._PROBE_QUERY:  # the rest of the category goes missing
            return {"data": {"repository": {"discussions": {"nodes": []}}}}
        if request.target == search._SEARCH_QUERY:  # and search never saw it
            return search_page(0, [])
        return respond(request)

    gh._respond = cut
    with pytest.raises(Aborted) as info:
        run_phase1(tmp_path, gh)
    assert (info.value.reason, info.value.detail) == (Reason.LISTING_UNSTABLE, Detail.PREMATURE_END)
    assert not paths.RAW_DIR.exists()


@pytest.mark.parametrize(
    ("argv", "kwargs"),
    [
        (["collect", "metadata"], {}),
        (["stage-a", "setup"], {"warning_ids": True}),
        (["stage-a", "platforms"], {"warning_ids": True}),
        (["stage-a", "embedding"], {"warning_ids": True}),
    ],
)
def test_only_stage_a_commands_print_warning_ids(monkeypatch, argv, kwargs):
    made = []
    monkeypatch.setattr(cli, "GhTransport", lambda **options: made.append(options))
    for name in ("collect_metadata", "setup", "setup_platforms"):
        monkeypatch.setattr(cli, name, lambda gh: 0)
    monkeypatch.setattr(cli, "setup_embedding", lambda gh, hub: 0)
    monkeypatch.setattr(cli, "HubDownloader", lambda: None)
    assert cli.main(argv) == 0
    assert made == [kwargs]


# --- the in-category search-check count (#81, ADR 0037)


def _search_hits(response: dict) -> list[dict]:
    return response["data"]["search"]["nodes"]


@pytest.mark.parametrize(
    "keep",
    [lambda hit: hit["id"] == "D_d2", lambda hit: False],
    ids=["only-off-category-hits", "no-hits"],
)
def test_a_run_whose_search_checks_nothing_in_the_category_completes_and_records_zero(
    tmp_path, keep
):
    gh = phase1_fake(WORLD)
    respond = gh._respond

    def filtered(request):
        if request.target == search._SEARCH_QUERY:
            hits = [h for h in _search_hits(respond(request)) if keep(h)]
            return search_page(len(hits), hits)
        return respond(request)

    gh._respond = filtered
    assert run_phase1(tmp_path, gh)[0] == 0  # neither refused nor aborted (#81 leaves that open)
    manifests = tmp_path / "manifests"
    manifest = json.loads((manifests / "metadata-development.json").read_text(encoding="utf-8"))
    zero = {"listed": 2, "bots": 1, "search_in_category": 0}
    assert manifest["counts"] == zero
    assert (entries(manifests)[-1]["outcome"], entries(manifests)[-1]["counts"]) == (
        "completed",
        zero,
    )


def _listing_without_d3(request, response):
    if request.target == listing._LISTING_QUERY:
        page = response["data"]["repository"]["discussions"]
        page["nodes"] = [n for n in page["nodes"] if n["id"] != "D_d3"]
    return response


def _search_shifts_d3(request, response):
    if request.target == search._SEARCH_QUERY:
        for hit in _search_hits(response):
            if hit["id"] == "D_d3":
                hit["createdAt"] = "2026-03-03T03:03:04Z"  # listed at :03
    return response


def _lookup_without_category(request, response):
    if request.target == listing._CATEGORY_QUERY:
        response["data"]["nodes"] = [
            n | {"category": {"id": ""}} for n in response["data"]["nodes"]
        ]
    return response


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (_listing_without_d3, Reason.LISTING_INCOMPLETE),  # search found d3; the listing lacks it
        (_search_shifts_d3, Reason.LISTING_UNSTABLE),  # time_mismatch inside the search check
        (_lookup_without_category, Reason.LISTING_RESPONSE_INVALID),  # d2's lookup
    ],
    ids=["listing-incomplete", "time-mismatch", "lookup-invalid"],
)
def test_an_abort_in_the_search_check_records_no_in_category_count(tmp_path, change, reason):
    """A search crossing records {"crossed": 1} only: see the crossing test above."""
    gh = phase1_fake(WORLD)
    respond = gh._respond
    gh._respond = lambda request: change(request, respond(request))
    with pytest.raises(Aborted) as info:
        run_phase1(tmp_path, gh)
    assert info.value.reason == reason
    assert entries(tmp_path / "manifests")[-1]["counts"] == {}


# --- counts are validated before any file is written (#85, ADR 0039)


def test_a_final_count_the_command_does_not_permit_aborts_before_any_file_is_written(
    tmp_path, monkeypatch
):
    permitted = attempts.COMMANDS[Command.COLLECT_METADATA]
    without_bots = dataclasses.replace(permitted, counts=permitted.counts - {"bots"})
    monkeypatch.setitem(attempts.COMMANDS, Command.COLLECT_METADATA, without_bots)

    with pytest.raises(ValueError, match="attempt log counts must be the command's keys"):
        run_phase1(tmp_path, phase1_fake(WORLD))

    manifests = tmp_path / "manifests"
    assert not paths.RAW_DIR.exists()
    assert not (manifests / "bots.json").exists()
    assert not (manifests / "metadata-development.json").exists()
    outcome = entries(manifests)[-1]
    assert (outcome["outcome"], outcome["reason"], outcome["counts"]) == (
        "aborted",
        "unexpected_error",
        {},  # the unpermitted counts are not logged either
    )


@pytest.mark.parametrize(
    ("listed", "bots", "hits", "line"),
    [
        (1, 1, 1, "1 discussion listed and kept, 1 bot, 1 search hit confirmed in the listing"),
        (2, 2, 2, "2 discussions listed and kept, 2 bots, 2 search hits confirmed in the listing"),
        (
            631,
            0,
            0,
            "631 discussions listed and kept, 0 bots, 0 search hits confirmed in the listing",
        ),
    ],
)
def test_the_completion_line_counts_each_noun_in_the_right_number(listed, bots, hits, line):
    counts = {"listed": listed, "bots": bots, "search_in_category": hits}
    assert collect._completion_line(counts) == "phase 1 complete: " + line
