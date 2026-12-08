"""Collector phase 1: metadata only, the category drop and the bot list (ADR 0028).

Synthetic logins, IDs and times only.
"""

import json
from datetime import datetime

import pytest
from conftest import assert_no_sentinel, search_bounds
from test_frozen_setup import stamp
from test_search import search_page
from test_stage_a import SHARED, clean, clock, entries

from specwalk import cli, collect, paths, protocol_timestamps, search
from specwalk.attempts import Aborted, Reason, Refused
from specwalk.collect import bot_list, collect_metadata, fetch_discussion
from specwalk.corpus import PINNED_SHA
from specwalk.github import FakeGitHub
from specwalk.windows import WINDOWS

DEVELOPMENT = WINDOWS["development"]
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
    thread[0]["replies"] = [comment(100 + i, BEFORE, user("r", 1)) for i in range(replies)]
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


# --- collect_metadata: the gate, the category drop, the raw file and the manifests

IDENTITIES = json.dumps({"category_node_id": PINNED, "corpus_sha": PINNED_SHA}).encode()
FROZEN_AT = "2026-12-08T10:00:00Z"
SENTINEL = "SENTINEL-login-12"
COUNTS = {"found": 3, "out_of_category": 1, "in_category": 2, "bots": 1}


def phase1_fake(discussions: list[dict], frozen: bytes = IDENTITIES, **options) -> FakeGitHub:
    """Issue #1 comments freezing `frozen` as identities.json, the search, and the discussions."""
    stamped = stamp(FROZEN_AT, {"identities.json": frozen}, "IC_frozen")
    issue = {
        "id": "I_1",
        "comments": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [stamped]},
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
            return search_page(len(hits), hits)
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


def test_phase_1_writes_the_bot_list_from_in_category_discussions(tmp_path):
    code, manifests = run_phase1(tmp_path, phase1_fake(WORLD))
    assert code == 0
    assert json.loads((manifests / "bots.json").read_text(encoding="utf-8")) == SHARED | {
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
        "window": {
            "name": "development",
            "start": "2025-12-01T00:00:00Z",
            "end": "2026-06-01T00:00:00Z",
        },
        "gate": {"identities.json": {"comment_id": "IC_frozen", "created_at": FROZEN_AT}},
        "slices": manifest["slices"],
        "counts": COUNTS,
        "raw_file": raw.name,
    }
    assert [s["kept"] for s in manifest["slices"]] == [0, 2, 0, 1, 0, 0]  # one per month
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


def test_phase_1_sends_only_metadata_queries_besides_the_gate(tmp_path):
    gh = phase1_fake(WORLD)
    run_phase1(tmp_path, gh)
    gate, *rest = gh.requests
    assert gate.target == protocol_timestamps._COMMENTS_QUERY
    assert gate.variables == {
        "owner": "binoy-sasmal",
        "name": "specwalk",
        "number": 1,
        "after": None,
    }
    metadata = {search._SEARCH_QUERY, collect._DISCUSSION_QUERY, collect._REPLIES_QUERY}
    assert rest and all(r.target in metadata for r in rest)
    for query in metadata:
        assert "title" not in query and "body" not in query


def test_phase_1_prints_counts_and_the_merge_instruction_only(tmp_path, capsys):
    run_phase1(tmp_path, phase1_fake(WORLD))
    assert capsys.readouterr().out.splitlines() == [
        "phase 1 complete: 3 discussions found, 1 outside the category, 2 kept, 1 bots",
        "next: commit manifests/bots.json and manifests/metadata-development.json and merge them "
        "to main; phase 2 refuses until bots.json is frozen",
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
