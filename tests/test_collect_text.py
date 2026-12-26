"""Collector phase 2: the sanctioned text reader and the development-window text collection
(#13, #14; ADR 0045).

Synthetic logins, IDs, times and text only. Sentinels mark text that must never appear where it
isn't meant to.
"""

import contextlib
import hashlib
import io
import json
import re
import subprocess
from datetime import UTC, datetime, timedelta
from typing import cast

import pytest
from conftest import assert_no_sentinel
from test_collect import PINNED_IDS, bot, comment, discussion, reply, user
from test_frozen_setup import stamp
from test_stage_a import SHARED, clean, entries

import specwalk.github
from specwalk import (
    attempts,
    cli,
    collect,
    eligibility,
    paths,
    protocol_timestamps,
    reserve,
    text,
)
from specwalk.attempts import Aborted, Command, Detail, Reason, Refused
from specwalk.corpus import PINNED_SHA
from specwalk.eligibility import Exclusion
from specwalk.github import FakeGitHub, GhTransport, TransportError
from specwalk.text import Read, collect_reserve, collect_text, select_and_fetch
from specwalk.windows import WINDOWS

DEV, PRE = WINDOWS["development"], WINDOWS["pre-window"]
SECOND, HOUR, DAY = timedelta(seconds=1), timedelta(hours=1), timedelta(days=1)
ROSTER = {"maint-a": 11, "maint-b": 22, "maint-c": 33}
ROSTER_IDS = frozenset(ROSTER.values())
SEED = reserve.seed(PINNED_SHA)
ATTEMPT = "a" * 32
RAW_NAME = f"development-{ATTEMPT}.json"
FROZEN_AT = "2026-12-08T10:00:00Z"
LATE = "SENTINEL-late"
NOW = datetime(2026, 12, 9, tzinfo=UTC)
IDENTITIES = json.dumps(PINNED_IDS | {"corpus_sha": PINNED_SHA, "roster": ROSTER}).encode()
PLATFORMS = b'{"override_file": "platform-overrides.json", "platforms": []}\n'
OVERRIDES = b'{"gitea cloud": "gitea"}\n'
EMBEDDING = b'{"model": "x"}\n'
SETUP_FILES = (
    "identities.json",
    "bots.json",
    "platforms.json",
    "platform-overrides.json",
    "embedding.json",
    "reserve-development.json",
)
RESERVE_FILE = "reserve-development.json"
RESERVE_AT = "2026-12-08T12:00:00Z"


def clock():
    return NOW


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


# --- worlds


def case(n: int, end: datetime = DEV[1], *, replies: list | None = None, **changes) -> dict:
    """An eligible discussion numbered n: its answer is DC_c{n}1, a second comment DC_c{n}2
    carries `replies` (DC_r{n}x)."""
    answer = comment(n * 10 + 1, iso(end - DAY), user("maint-a", 11)) | {"isAnswer": True}
    record = {k: answer[k] for k in ("id", "createdAt", "lastEditedAt", "author")}
    other = comment(n * 10 + 2, iso(end - DAY), user("helper", 7), replies or [])
    base = discussion(
        n,
        created=iso(end - 30 * DAY),
        comments=[answer, other],
        answer=record,
        chosen_by=user("maint-b", 22),
        chosen_at=iso(end - 2 * HOUR),
    )
    if "answer" in changes and changes["answer"] is None:  # no answer: no comment is marked
        base["comments"] = [c | {"isAnswer": False} for c in base["comments"]]
    return base | changes


def kid(n: int, k: int, end: datetime = DEV[1], **changes) -> dict:
    """A reply DC_r{n}{k} before the end, with `changes` applied."""
    return reply(n * 10 + k, iso(end - HOUR), user("u", 8)) | changes


def text_nodes(discussions: list[dict]) -> dict[str, dict]:
    """What the text query returns for each node of the world, keyed by ID."""
    nodes: dict[str, dict] = {}
    for d in discussions:
        nodes[d["id"]] = {
            "id": d["id"],
            "createdAt": d["createdAt"],
            "lastEditedAt": d["lastEditedAt"],
            "title": f"title of {d['id']}",
            "body": f"body of {d['id']}",
        }
        for c in d["comments"]:
            for node in (c, *c["replies"]):
                nodes[node["id"]] = {
                    "id": node["id"],
                    "createdAt": node["createdAt"],
                    "lastEditedAt": node["lastEditedAt"],
                    "isAnswer": node.get("isAnswer", False),
                    "body": f"body of {node['id']}",
                }
    return nodes


def text_fake(discussions: list[dict], overrides: dict | None = None, events: list | None = None):
    """Serves the text query from the world; `overrides` maps an ID to a node, a full response
    or an exception to raise."""
    nodes = text_nodes(discussions)

    def respond(request):
        assert request.target == text._TEXT_QUERY
        if events is not None:
            events.append("text")
        entry = (overrides or {}).get(request.variables["id"], nodes[request.variables["id"]])
        if isinstance(entry, BaseException):
            raise entry
        if isinstance(entry, dict) and "data" in entry:
            return entry
        return {"data": {"node": entry}}

    return FakeGitHub(respond, version="2.99.0")


def _member(node_id: str) -> bool:
    """The row's reading, kept apart from `reserve.is_reserved`."""
    return int.from_bytes(hashlib.sha256((SEED + node_id).encode()).digest(), "big") % 5 == 0


def _list_hash(ids) -> str:
    return hashlib.sha256("".join(i + "\n" for i in sorted(ids)).encode()).hexdigest()


def frozen_for(discussions, bots=frozenset(), span=DEV) -> dict:
    """The reserve manifest's checked part, built without `text._screen`, `text._exclude` or
    `reserve.is_reserved`."""
    ids = [
        d["id"] for d in discussions if eligibility.exclusion(d, span[1], ROSTER_IDS, bots) is None
    ]
    held = [i for i in ids if _member(i)]
    rest = [i for i in ids if not _member(i)]
    return {
        "seed": SEED,
        "counts": {
            "discussions": len(discussions),
            "metadata_eligible": len(ids),
            "reserved": len(held),
            "not_reserved": len(rest),
        },
        "ids_sha256": {"reserved": _list_hash(held), "not_reserved": _list_hash(rest)},
    }


DEFAULT = object()


def core(gh, discussions, *, span=DEV, frozen: dict | None | object = DEFAULT, bots=frozenset()):
    # DEFAULT builds `frozen_for`, which calls eligibility.exclusion itself: a test that expects an
    # abort from `eligibility.exclusion` must pass frozen=None or a prebuilt value.
    if frozen is DEFAULT:
        frozen = frozen_for(discussions, bots, span)
    counts: dict[str, int] = {}
    pool, reserved = select_and_fetch(
        gh, discussions, span, ROSTER_IDS, bots, cast("dict | None", frozen), counts
    )
    return pool, reserved, counts


def requested(gh) -> list[str]:
    return [r.variables["id"] for r in gh.requests if r.target == text._TEXT_QUERY]


def not_found(*errors: str) -> TransportError:
    errors = errors or ("NOT_FOUND",)
    return TransportError(1, category="not_found", graphql_errors=errors, null_node=True)


# --- the reader


def meta_of(node: dict) -> dict:
    return {k: node[k] for k in ("id", "createdAt", "lastEditedAt")}


def good(role: str) -> tuple[dict, dict]:
    """(its metadata, the node the query returns) for a question, an answer or a reply."""
    d = case(1, replies=[kid(1, 3)])
    nodes = text_nodes([d])
    ids = {"question": d["id"], "answer": "DC_c11", "reply": "DC_r13"}
    node = nodes[ids[role]]
    return meta_of(node), node


@pytest.mark.parametrize("role", ["question", "answer", "reply"])
def test_the_reader_returns_only_the_kept_keys(role):
    meta, node = good(role)
    kept = text._read_text(FakeGitHub(lambda r: {"data": {"node": node}}), meta, DEV[1], role)
    assert kept == {k: v for k, v in node.items() if k != "isAnswer"}


@pytest.mark.parametrize("field", ["createdAt", "lastEditedAt"])
@pytest.mark.parametrize("offset", [timedelta(0), SECOND])
def test_the_reader_aborts_before_sending_a_node_that_fails_the_time_rule(field, offset):
    meta, _ = good("question")
    gh = text_fake([case(1)])
    with pytest.raises(Aborted) as info:
        text._read_text(gh, meta | {field: iso(DEV[1] + offset)}, DEV[1], "question")
    assert info.value.reason == Reason.TEXT_OUTSIDE_TIME_RULE
    assert gh.requests == []


def test_the_reader_sends_one_single_attempt_request_by_id():
    meta, node = good("answer")
    gh = FakeGitHub(lambda r: {"data": {"node": node}})
    text._read_text(gh, meta, DEV[1], "answer")
    (request,) = gh.requests
    assert request.single_attempt is True and request.variables == {"id": meta["id"]}


BODY = "SENTINEL-body-77"


def edit(**changes):
    return lambda node: node | changes


def drop(key):
    return lambda node: {k: v for k, v in node.items() if k != key}


MALFORMED = [
    ("other_id", "question", edit(id="D_other")),
    ("wrong_type", "question", lambda n: drop("title")(n) | {"isAnswer": True}),
    ("title_not_str", "question", edit(title=5)),
    ("body_not_str", "answer", edit(body=[BODY])),
    ("missing_key", "answer", drop("body")),
    ("extra_key", "answer", edit(extra=BODY)),
    ("created_at_differs", "question", edit(createdAt="2026-01-02T00:00:00Z")),
    ("created_at_naive", "question", edit(createdAt="2026-01-01T00:00:00")),
    ("last_edited_unreadable", "answer", edit(lastEditedAt="not a time")),
    ("last_edited_naive", "answer", edit(lastEditedAt="2026-01-01T00:00:00")),
    ("last_edited_earlier_than_metadata", "answer", None),  # built below
    ("last_edited_became_null", "answer", None),  # built below
    ("is_answer_not_bool", "answer", edit(isAnswer="yes")),
    ("is_answer_null", "reply", edit(isAnswer=None)),
]


def _response(kind: str, role: str):
    meta, node = good(role)
    if kind == "last_edited_earlier_than_metadata":
        meta = meta | {"lastEditedAt": iso(DEV[1] - 3 * HOUR)}
        node = node | {"lastEditedAt": iso(DEV[1] - 4 * HOUR)}
    if kind == "last_edited_became_null":
        meta = meta | {"lastEditedAt": iso(DEV[1] - 3 * HOUR)}
    return meta, node


@pytest.mark.parametrize(("kind", "role", "change"), MALFORMED, ids=[m[0] for m in MALFORMED])
def test_a_malformed_text_node_aborts_and_keeps_its_values_out(kind, role, change):
    meta, node = _response(kind, role)
    node = node | {"body": BODY} if "body" in node else node
    served = change(node) if change else node
    gh = FakeGitHub(lambda r: {"data": {"node": served}})
    with pytest.raises(Aborted) as info:
        text._read_text(gh, meta, DEV[1], role)
    assert info.value.reason == Reason.TEXT_NODE_INVALID
    assert_no_sentinel(BODY, exc=info.value)


@pytest.mark.parametrize(
    "response",
    [{"data": {"node": None}}, {"data": {}}, {"data": None}, {}, [], {"data": {"node": [1]}}],
    ids=["null-node", "no-node", "null-data", "empty", "not-a-dict", "node-not-a-dict"],
)
def test_a_response_without_a_node_aborts_unless_it_is_a_not_found_error(response):
    meta, _ = good("question")
    with pytest.raises(Aborted) as info:
        text._read_text(FakeGitHub(lambda r: response), meta, DEV[1], "question")
    assert info.value.reason == Reason.TEXT_NODE_INVALID


def test_an_edit_in_another_format_of_the_same_instant_is_unchanged():
    meta, node = good("answer")
    edited = iso(DEV[1] - 5 * HOUR)
    meta = meta | {"lastEditedAt": edited}
    node = node | {"lastEditedAt": edited.replace("Z", "+00:00")}
    assert isinstance(
        text._read_text(FakeGitHub(lambda r: {"data": {"node": node}}), meta, DEV[1], "answer"),
        dict,
    )


@pytest.mark.parametrize(
    ("offset", "expected"),
    [(timedelta(0), Read.CHANGED), (SECOND, Read.CHANGED), (-SECOND, "abort")],
    ids=["at-end", "after-end", "before-end"],
)
@pytest.mark.parametrize("role", ["question", "answer", "reply"])
def test_an_edit_since_the_metadata_is_changed_at_or_after_the_end_else_aborts(
    role, offset, expected
):
    meta, node = good(role)
    node = node | {"lastEditedAt": iso(DEV[1] + offset), "body": LATE}
    gh = FakeGitHub(lambda r: {"data": {"node": node}})
    if expected == "abort":
        with pytest.raises(Aborted) as info:
            text._read_text(gh, meta, DEV[1], role)
        assert info.value.reason == Reason.TEXT_NODE_INVALID
        assert_no_sentinel(LATE, exc=info.value)
    else:
        assert text._read_text(gh, meta, DEV[1], role) is expected


@pytest.mark.parametrize(
    ("role", "marked"), [("answer", False), ("reply", True)], ids=["unmarked", "now-marked"]
)
def test_a_changed_answer_status_is_answer_changed(role, marked):
    meta, node = good(role)
    node = node | {"isAnswer": marked, "body": LATE}
    got = text._read_text(FakeGitHub(lambda r: {"data": {"node": node}}), meta, DEV[1], role)
    assert got is Read.ANSWER_CHANGED


def test_changed_wins_when_a_response_is_both_edited_and_unmarked():
    meta, node = good("answer")
    node = node | {"isAnswer": False, "lastEditedAt": iso(DEV[1] + SECOND)}
    got = text._read_text(FakeGitHub(lambda r: {"data": {"node": node}}), meta, DEV[1], "answer")
    assert got is Read.CHANGED


@pytest.mark.parametrize("role", ["question", "answer", "reply"])
def test_an_exact_not_found_error_is_deleted(role):
    meta, _ = good(role)

    def respond(request):
        raise not_found()

    assert text._read_text(FakeGitHub(respond), meta, DEV[1], role) is Read.DELETED


@pytest.mark.parametrize(
    "error", [not_found("FORBIDDEN", "NOT_FOUND"), not_found("FORBIDDEN")], ids=["mixed", "other"]
)
def test_any_other_transport_error_propagates(error):
    meta, _ = good("question")

    def respond(request):
        raise error

    with pytest.raises(TransportError):
        text._read_text(FakeGitHub(respond), meta, DEV[1], "question")


def test_not_found_in_another_transport_category_is_not_a_deletion():
    meta, _ = good("question")

    def respond(request):
        raise TransportError(
            1, category="rate_limit", graphql_errors=("NOT_FOUND",), null_node=True
        )

    with pytest.raises(TransportError):
        text._read_text(FakeGitHub(respond), meta, DEV[1], "question")


@pytest.mark.parametrize("exit_status", [0, 1], ids=["exit0", "exit1"])
def test_gh_transport_turns_a_real_not_found_body_into_the_exclusion(exit_status, monkeypatch):
    meta, _ = good("question")
    body = {
        "data": {"node": None},
        "errors": [{"type": "NOT_FOUND", "path": ["node"], "message": "Could not resolve"}],
    }

    def run(args, stdin):
        return subprocess.CompletedProcess(args, exit_status, json.dumps(body).encode(), b"")

    assert text._read_text(GhTransport(run), meta, DEV[1], "question") is Read.DELETED


@pytest.mark.parametrize("exit_status", [0, 1], ids=["exit0", "exit1"])
@pytest.mark.parametrize(
    ("role", "target"),
    [("question", "D_d2"), ("answer", "DC_c21"), ("reply", "DC_r23")],
    ids=["question", "answer", "reply"],
)
def test_a_not_found_error_beside_a_returned_node_is_not_a_deletion(
    role, target, exit_status, tmp_path, monkeypatch, capsys, caplog
):
    """#177: a partial response aborts. The target is in the last case, so text is already held."""
    run = leak_run(tmp_path, monkeypatch)
    serve = specwalk.github._run_gh
    node = text_nodes(leak_world()[0])[target] | {"body": SECRET_ERROR}
    error = {"type": "NOT_FOUND", "path": ["node"], "message": SECRET_ERROR}
    partial = json.dumps({"data": {"node": node}, "errors": [error]}).encode()

    def runner(args, stdin):
        if stdin and json.loads(stdin)["variables"].get("id") == target:
            return subprocess.CompletedProcess(args, exit_status, partial, b"")
        return serve(args, stdin)

    monkeypatch.setattr(specwalk.github, "_run_gh", runner)
    assert cli.main(["collect", "text"]) == 1
    last = entries(run.manifests)[-1]
    assert (last["outcome"], last["reason"]) == ("aborted", "transport_error")
    assert last["counts"].get("deleted_since_metadata", 0) == 0
    assert last["counts"].get("replies_dropped", 0) == 0
    assert text_files() == [] and not (run.manifests / "text-development.json").exists()
    assert any(paths.ERRORS_DIR.iterdir())
    assert_no_sentinel(SECRET_ERROR, capsys=capsys, caplog=caplog, folder=tmp_path)
    # cli.main swallows the exception, so its texts are checked on a direct call
    with pytest.raises(TransportError) as info:
        text._read_text(GhTransport(runner), meta_of(node), DEV[1], role)
    assert_no_sentinel(SECRET_ERROR, exc=info.value)


# --- the core: one case at a time, in a fixed order


def one(d: dict, overrides: dict | None = None, **options):
    gh = text_fake([d], overrides)
    return (*core(gh, [d], **options), gh)


def test_the_text_of_an_eligible_case_is_fetched_question_then_answer_then_replies():
    d = case(1, replies=[kid(1, 3), kid(1, 4)])
    pool, reserved, counts, gh = one(d, frozen=None)
    assert requested(gh) == ["D_d1", "DC_c11", "DC_c12", "DC_r13", "DC_r14"]
    assert len(pool) == 1 and reserved == []
    assert counts["texts"] == 5 and counts["eligible"] == 1


def test_the_raw_text_records_follow_the_schema():
    d = case(1, replies=[kid(1, 3), kid(1, 4)])
    (record,), _, _, _ = one(d, frozen=None)
    assert sorted(record) == ["answer", "id", "question", "replies"]
    assert sorted(record["question"]) == ["body", "createdAt", "id", "lastEditedAt", "title"]
    assert sorted(record["answer"]) == ["body", "createdAt", "id", "lastEditedAt"]
    assert [sorted(r) for r in record["replies"]] == [
        ["body", "createdAt", "id", "lastEditedAt", "parent_id"]
    ] * 3
    assert [(r["id"], r["parent_id"]) for r in record["replies"]] == [
        ("DC_c12", None),
        ("DC_r13", "DC_c12"),
        ("DC_r14", "DC_c12"),
    ]


def test_cases_are_written_sorted_by_id():
    world = [case(3), case(1), case(2)]
    pool, _, _ = core(text_fake(world), world, frozen=None)
    assert [r["id"] for r in pool] == ["D_d1", "D_d2", "D_d3"]


def test_a_question_changed_since_metadata_excludes_the_case_with_no_further_request():
    d = case(1, replies=[kid(1, 3)])
    changed = text_nodes([d])["D_d1"] | {"lastEditedAt": iso(DEV[1] + HOUR), "body": LATE}
    pool, _, counts, gh = one(d, {"D_d1": changed}, frozen=None)
    assert requested(gh) == ["D_d1"]
    assert (pool, counts["question_or_answer_after_end"], counts["eligible"]) == ([], 1, 0)
    assert LATE not in repr(pool)


def test_a_question_deleted_since_metadata_excludes_the_case_with_no_further_request():
    d = case(1, replies=[kid(1, 3)])
    pool, _, counts, gh = one(d, {"D_d1": not_found()}, frozen=None)
    assert requested(gh) == ["D_d1"]
    assert (pool, counts["deleted_since_metadata"]) == ([], 1)


def test_an_answer_changed_since_metadata_excludes_the_case_and_drops_its_question_text():
    d = case(1, replies=[kid(1, 3)])
    nodes = text_nodes([d])
    answer = nodes["DC_c11"] | {"isAnswer": False, "body": LATE}
    question = nodes["D_d1"] | {"body": "SENTINEL-question-text"}
    pool, reserved, counts, gh = one(d, {"DC_c11": answer, "D_d1": question}, frozen=None)
    assert requested(gh) == ["D_d1", "DC_c11"]  # no reply was requested
    assert (pool, reserved, counts["answer_changed_since_metadata"]) == ([], [], 1)
    assert counts["texts"] == 0
    assert "SENTINEL-question-text" not in repr((pool, reserved)) and LATE not in repr(pool)


def test_an_answer_edited_since_metadata_excludes_the_case():
    d = case(1)
    answer = text_nodes([d])["DC_c11"] | {"lastEditedAt": iso(DEV[1] + SECOND)}
    pool, _, counts, _ = one(d, {"DC_c11": answer}, frozen=None)
    assert (pool, counts["question_or_answer_after_end"]) == ([], 1)


def test_a_reply_edited_since_metadata_is_dropped_and_counted():
    d = case(1, replies=[kid(1, 3), kid(1, 4)])
    edited = text_nodes([d])["DC_r13"] | {"lastEditedAt": iso(DEV[1] + SECOND), "body": LATE}
    (record,), _, counts, gh = one(d, {"DC_r13": edited}, frozen=None)
    assert [r["id"] for r in record["replies"]] == ["DC_c12", "DC_r14"]
    assert counts["replies_dropped"] == 1 and counts["texts"] == 4
    assert LATE not in repr(record)


def test_a_reply_now_chosen_counts_as_answer_changed_since_metadata():
    d = case(1, replies=[kid(1, 3)])
    chosen = text_nodes([d])["DC_r13"] | {"isAnswer": True}
    pool, _, counts, _ = one(d, {"DC_r13": chosen}, frozen=None)
    assert (pool, counts["answer_changed_since_metadata"]) == ([], 1)


@pytest.mark.parametrize("which", ["D_d1", "DC_c11"], ids=["question", "answer"])
def test_a_not_found_question_or_answer_excludes_the_case_as_deleted_since_metadata(which):
    d = case(1, replies=[kid(1, 3)])
    pool, _, counts, _ = one(d, {which: not_found()}, frozen=None)
    assert (pool, counts["deleted_since_metadata"], counts["texts"]) == ([], 1, 0)


def test_a_not_found_reply_is_dropped_and_counted_and_the_case_stays_eligible():
    """Owner decision O3, 2026-12-10: D7 applies to the question and the answer only."""
    d = case(1, replies=[kid(1, 3), kid(1, 4)])
    (record,), _, counts, gh = one(d, {"DC_r13": not_found()}, frozen=None)
    assert [r["id"] for r in record["replies"]] == ["DC_c12", "DC_r14"]
    assert requested(gh)[-1] == "DC_r14"  # later replies are still fetched
    assert (counts["replies_dropped"], counts["deleted_since_metadata"]) == (1, 0)
    assert (counts["eligible"], counts["texts"]) == (1, 4)


@pytest.mark.parametrize("which", ["D_d1", "DC_r13"], ids=["question", "reply"])
@pytest.mark.parametrize(
    "error", [not_found("FORBIDDEN", "NOT_FOUND"), {"data": {"node": None}}], ids=["mixed", "null"]
)
def test_a_mixed_error_or_a_bare_null_node_is_not_a_deletion(error, which):
    d = case(1, replies=[kid(1, 3)])
    with pytest.raises((TransportError, Aborted)) as info:
        one(d, {which: error}, frozen=None)
    expected = Reason.TEXT_NODE_INVALID if isinstance(error, dict) else Reason.TRANSPORT_ERROR
    assert attempts.reason_for(info.value) == expected


def test_a_case_excluded_by_metadata_sends_no_request():
    d = case(1, answer=None)
    pool, _, counts, gh = one(d, frozen=None)
    assert gh.requests == [] and counts["no_current_answer"] == 1 and pool == []


# --- the time rule against the fake metadata (#14)


def test_every_text_request_passes_the_time_rule_against_the_fake_metadata():
    end = DEV[1]
    ok = case(
        1, replies=[kid(1, 3), reply(14, iso(end), user("u", 8)), kid(1, 5, lastEditedAt=iso(end))]
    )
    late_answer = case(2)
    late_answer["answer"] = late_answer["answer"] | {"createdAt": iso(end + HOUR)}
    late_answer["comments"][0] = late_answer["comments"][0] | {"createdAt": iso(end + HOUR)}
    chosen_late = case(3, answerChosenAt=iso(end + HOUR))
    question_edited = case(4, lastEditedAt=iso(end))
    off_roster = case(5)
    off_roster["answer"] = off_roster["answer"] | {"author": user("outsider", 99)}
    plain = case(6)
    world = [ok, late_answer, chosen_late, question_edited, off_roster, plain]
    forbidden = {"DC_r14", "DC_r15"} | {f"DC_c{n}{k}" for n in (2, 3, 4, 5) for k in (1, 2)}
    forbidden |= {f"D_d{n}" for n in (2, 3, 4, 5)}
    overrides = {i: text_nodes(world)[i] | {"body": LATE} for i in forbidden}
    gh = text_fake(world, overrides)
    pool, _, counts = core(gh, world, frozen=None)
    assert sorted(requested(gh)) == sorted(
        ["D_d1", "DC_c11", "DC_c12", "DC_r13", "D_d6", "DC_c61", "DC_c62"]
    )
    index = {n["id"]: n for d in world for c in d["comments"] for n in (c, *c["replies"])}
    index |= {d["id"]: d for d in world}
    assert unsafe_requests(gh, index, end) == []
    assert LATE not in repr(pool)
    assert (
        counts["answer_at_or_after_end"] == 2 and counts["answerer_or_chooser_not_on_roster"] == 1
    )
    assert counts["question_or_answer_after_end"] == 1 and counts["replies_dropped"] == 2


def unsafe_requests(gh, metadata: dict, end: datetime) -> list[str]:
    """Requested text IDs that are unknown to the metadata or fail the time rule against it."""
    from specwalk.eligibility import passes_time_rule

    return [i for i in requested(gh) if i not in metadata or not passes_time_rule(metadata[i], end)]


def test_unsafe_requests_bites_when_a_forbidden_request_is_planted():
    world = [case(1, replies=[reply(14, iso(DEV[1]), user("u", 8))])]
    gh = text_fake(world)
    gh.graphql(text._TEXT_QUERY, {"id": "DC_r14"}, single_attempt=True)
    index = {n["id"]: n for c in world[0]["comments"] for n in (c, *c["replies"])}
    assert unsafe_requests(gh, index, DEV[1]) == ["DC_r14"]


def test_reserve_membership_is_fixed_before_the_first_text_request(monkeypatch):
    events: list[str] = []
    real = reserve.is_reserved
    monkeypatch.setattr(reserve, "is_reserved", lambda s, i: events.append("reserve") or real(s, i))
    world = [case(1), case(2), case(3)]
    core(text_fake(world, events=events), world)
    assert events.count("reserve") == 3 and events.count("text") == 9
    assert events.index("text") > max(i for i, e in enumerate(events) if e == "reserve")


def test_a_pre_window_case_never_asks_the_reserve_and_reserves_none(monkeypatch):
    def forbidden(*args):
        raise AssertionError("the pre-window pool has no reserve (O11)")

    monkeypatch.setattr(reserve, "is_reserved", forbidden)
    world = [case(n, PRE[1]) for n in (1, 2, 3)]
    pool, reserved, counts = core(text_fake(world), world, span=PRE, frozen=None)
    assert (len(pool), reserved, counts["reserved"]) == (3, [], 0)


@pytest.mark.parametrize("window", [DEV, PRE], ids=["development", "pre-window"])
def test_the_same_core_serves_development_and_pre_window(window):
    end = window[1]
    world = [case(1, end), case(2, end, answer=None)]
    seed = None if window is PRE else DEFAULT
    pool, reserved, counts = core(text_fake(world), world, span=window, frozen=seed)
    assert len(pool) + len(reserved) == 1 and counts["no_current_answer"] == 1
    assert counts["discussions"] == 2 and counts["eligible"] == 1


def pick(reserved: bool) -> int:
    return next(n for n in range(1, 200) if reserve.is_reserved(SEED, f"D_d{n}") is reserved)


def test_reserved_and_pool_text_go_to_separate_lists():
    r, p = pick(True), pick(False)
    world = [case(r), case(p)]
    overrides = {
        f"D_d{r}": text_nodes(world)[f"D_d{r}"] | {"body": "SENTINEL-reserved"},
        f"D_d{p}": text_nodes(world)[f"D_d{p}"] | {"body": "SENTINEL-pool"},
    }
    pool, reserved, counts = core(text_fake(world, overrides), world)
    assert "SENTINEL-reserved" in repr(reserved) and "SENTINEL-pool" not in repr(reserved)
    assert "SENTINEL-pool" in repr(pool) and "SENTINEL-reserved" not in repr(pool)
    assert counts["reserved"] == 1 and counts["eligible"] == 2


def test_a_planted_double_count_aborts(monkeypatch):
    def twice(counts, why):
        counts[why] += 2

    world = [case(1, answer=None)]
    frozen = frozen_for(world)
    monkeypatch.setattr(text, "_exclude", twice)
    with pytest.raises(Aborted) as info:
        core(text_fake(world), world, frozen=frozen)
    assert info.value.reason == Reason.COLLECTION_COUNT_MISMATCH
    assert not (paths.RAW_DIR / "text").exists()  # the core writes nothing


def test_a_planted_double_count_end_to_end_writes_no_file(tmp_path, monkeypatch):
    run = Run(tmp_path, WORLD)  # D_d3 has no answer; the reserve step ran before the patch
    monkeypatch.setattr(
        text, "_exclude", lambda counts, why: counts.__setitem__(why, counts[why] + 2)
    )
    assert abort_of(run).reason == Reason.COLLECTION_COUNT_MISMATCH
    assert text_files() == [] and not (run.manifests / "text-development.json").exists()


def test_the_count_invariant_holds_for_a_mixed_world():
    world = [case(1), case(2, answer=None), case(3, locked=True, activeLockReason="SPAM")]
    _, _, counts = core(text_fake(world), world, frozen=None)
    assert counts["discussions"] == 3
    assert (
        counts["eligible"] + counts["no_current_answer"] + counts["locked_spam_or_off_topic"] == 3
    )


def test_an_answer_tree_that_does_not_hold_aborts_before_any_request():
    d = case(1)
    d["comments"][0] = d["comments"][0] | {"isAnswer": False}
    gh = text_fake([d])
    with pytest.raises(Aborted) as info:
        core(gh, [d], frozen=None)  # the abort comes from the core, not from frozen_for
    assert info.value.reason == Reason.METADATA_NODE_INVALID and gh.requests == []


# --- the full command


def world_bots(discussions: list[dict]) -> list[dict]:
    return collect.bot_list(discussions)


class Run:
    """A world on disk: frozen setup outputs, phase 1's raw file and manifest, a fake.

    Three modes. N (default): phase 2, after the real reserve step ran on the untampered world in
    a private folder (its stdout is swallowed), then the tampering options. S (`reserve_bytes=`):
    the same, with those bytes as the reserve manifest and no reserve step. R (`phase="reserve"`):
    the reserve step alone, tampering applied first. Build `Run` before patching anything the
    reserve step uses."""

    def __init__(self, tmp_path, discussions, phase="text", **options):
        self.discussions = discussions
        self.phase = phase
        self.manifests = tmp_path / "manifests"
        self.manifests.mkdir(parents=True, exist_ok=True)
        self.options = options
        self.gh = self._build(tmp_path)

    def _write_world(self, folder, options) -> dict:
        bots_doc = (
            SHARED
            | {"attempt": ATTEMPT, "bots": world_bots(self.discussions)}
            | {"user_additions": collect.USER_ADDITIONS}
            | options.get("bots_changes", {})
        )
        files = {
            "identities.json": options.get("identities", IDENTITIES),
            "bots.json": options.get("bots_bytes", json.dumps(bots_doc).encode()),
            "platforms.json": PLATFORMS,
            "platform-overrides.json": OVERRIDES,
            "embedding.json": EMBEDDING,
        }
        for name, data in files.items():
            (folder / name).write_bytes(data)
        phase1 = {
            "attempt": ATTEMPT,
            "raw_file": RAW_NAME,
            "counts": {"listed": len(self.discussions), "bots": 0, "search_in_category": 0},
        } | options.get("phase1_changes", {})
        if not options.get("no_phase1"):
            (folder / collect.PHASE_MANIFEST).write_text(json.dumps(phase1))
        if options.get("no_raw"):  # the reserve step's run left one behind
            (paths.RAW_DIR / "metadata" / RAW_NAME).unlink(missing_ok=True)
        else:
            raw = options.get("raw", self.discussions)
            target = paths.RAW_DIR / "metadata"
            target.mkdir(parents=True, exist_ok=True)
            (target / RAW_NAME).write_text(json.dumps(raw), encoding="utf-8")
        return files

    @staticmethod
    def _fake(comments, inner: FakeGitHub | None = None) -> FakeGitHub:
        issue = {
            "id": "I_1",
            "comments": {
                "totalCount": len(comments),
                "pageInfo": {"hasNextPage": False, "endCursor": None},
                "nodes": comments,
            },
        }

        def respond(request):
            if request.target == protocol_timestamps._COMMENTS_QUERY:
                return {"data": {"repository": {"issue": issue}}}
            assert inner is not None
            return inner._respond(request)

        return FakeGitHub(respond, version="2.99.0")

    def _build(self, tmp_path) -> FakeGitHub:
        options = self.options
        unfrozen = options.get("unfrozen", ())
        if self.phase == "reserve":
            files = self._write_world(self.manifests, options)
            frozen = {n: d for n, d in files.items() if n not in unfrozen}
            return self._fake([stamp(FROZEN_AT, frozen, "IC_frozen")])
        if "reserve_bytes" in options:
            reserve_bytes = options["reserve_bytes"]
        else:
            private = tmp_path / "reserve-run"
            private.mkdir()
            clean_files = self._write_world(private, {})
            gh = self._fake([stamp(FROZEN_AT, clean_files, "IC_frozen")])
            with contextlib.redirect_stdout(io.StringIO()):
                assert collect_reserve(gh, clock, private, code_state=clean) == 0
            reserve_bytes = (private / RESERVE_FILE).read_bytes()
        if "reserve_changes" in options:
            reserve_bytes = json.dumps(
                options["reserve_changes"](json.loads(reserve_bytes))
            ).encode()
        files = self._write_world(self.manifests, options)
        (self.manifests / RESERVE_FILE).write_bytes(reserve_bytes)
        current = {n: (self.manifests / n).read_bytes() for n in (*files, RESERVE_FILE)}
        frozen = {n: d for n, d in current.items() if n not in unfrozen}
        comments = [
            stamp(FROZEN_AT, {n: d for n, d in frozen.items() if n != RESERVE_FILE}, "IC_frozen"),
            stamp(RESERVE_AT, frozen, "IC_reserve"),
        ]
        inner = text_fake(self.discussions, options.get("overrides"), options.get("events"))
        return self._fake(comments, inner)

    def attempt_id(self) -> str:
        return entries(self.manifests)[-1]["attempt"]

    def go(self):
        if self.phase == "reserve":
            return collect_reserve(self.gh, clock, self.manifests, code_state=clean)
        return collect_text(self.gh, clock, self.manifests, code_state=clean)


def text_files() -> list:
    folder = paths.RAW_DIR / "text"
    return sorted(folder.iterdir()) if folder.exists() else []


def abort_of(run: Run):
    with pytest.raises(Aborted) as info:
        run.go()
    return info.value


WORLD = [case(1, replies=[kid(1, 3)]), case(2), case(3, answer=None)]


@pytest.mark.parametrize("name", SETUP_FILES)
def test_phase_2_refuses_with_no_other_request_unless_every_text_setup_output_is_frozen(
    tmp_path, capsys, name
):
    run = Run(tmp_path, WORLD, unfrozen=(name,))
    with pytest.raises(Refused) as info:
        run.go()
    assert info.value.reason == Reason.SETUP_NOT_FROZEN
    assert [r.target for r in run.gh.requests] == [protocol_timestamps._COMMENTS_QUERY]
    assert all(r.operation == "graphql" for r in run.gh.requests)
    assert f"setup output not frozen: manifests/{name}" in capsys.readouterr().out
    last = entries(run.manifests)[-1]
    assert (last["outcome"], last["reason"]) == ("refused", "setup_not_frozen")
    assert text_files() == [] and not (paths.RAW_DIR / "text").exists()


def test_phase_2_records_each_required_files_admitting_and_attesting_comment(tmp_path):
    run = Run(tmp_path, WORLD)
    run.go()
    gate = json.loads((run.manifests / "text-development.json").read_text(encoding="utf-8"))["gate"]
    setup = {"comment_id": "IC_frozen", "created_at": FROZEN_AT}
    reserve_comment = {"comment_id": "IC_reserve", "created_at": RESERVE_AT}
    assert gate == {
        name: {"admitting": reserve_comment, "attesting": setup}
        for name in SETUP_FILES
        if name != RESERVE_FILE
    } | {RESERVE_FILE: {"admitting": reserve_comment, "attesting": reserve_comment}}


def test_the_text_manifest_records_the_reserve_manifests_freeze_comment(tmp_path):
    run = Run(tmp_path, WORLD)
    run.go()
    gate = read_json(run.manifests / "text-development.json")["gate"]
    cited = {"comment_id": "IC_reserve", "created_at": RESERVE_AT}
    assert gate[RESERVE_FILE] == {"admitting": cited, "attesting": cited}


def test_phase_2_makes_no_rest_or_remote_main_request(tmp_path):
    run = Run(tmp_path, WORLD)
    run.go()
    assert {r.operation for r in run.gh.requests} == {"graphql"}
    targets = {r.target for r in run.gh.requests}
    assert targets == {protocol_timestamps._COMMENTS_QUERY, text._TEXT_QUERY}


BAD_ROSTERS = [
    (None, Detail.ROSTER_MISSING),
    ({}, Detail.ROSTER_MALFORMED),
    ({"maint-a": "11", "maint-b": 22, "maint-c": 33}, Detail.ROSTER_MALFORMED),
    ({"maint-a": 11, "maint-b": 11, "maint-c": 33}, Detail.ROSTER_DUPLICATE_ID),
    ({"maint-a": 11, "maint-b": 22}, Detail.ROSTER_SIZE),
]


@pytest.mark.parametrize(("roster", "detail"), BAD_ROSTERS, ids=lambda v: str(v)[:20])
def test_phase_2_aborts_on_a_bad_roster_before_any_text_request(tmp_path, roster, detail):
    ids = PINNED_IDS | {"corpus_sha": PINNED_SHA}
    if roster is not None:
        ids["roster"] = roster
    run = Run(tmp_path, WORLD, identities=json.dumps(ids).encode())
    error = abort_of(run)
    assert (error.reason, error.detail) == (Reason.IDENTITIES_ROSTER_INVALID, detail)
    assert requested(run.gh) == []


@pytest.mark.parametrize("phase", ["text", "reserve"])
@pytest.mark.parametrize(
    "bad",
    [
        b'{"category_node_id": "SENTINEL-not-json"',
        b"[]",
        b'{"category_node_id": "DIC_pinned", "category_node_id": "SENTINEL-dup-key"}',
    ],
    ids=["not-json", "list", "dup-key"],
)
def test_a_malformed_identities_aborts_before_any_text_request(tmp_path, phase, bad):
    run = Run(tmp_path, WORLD, phase=phase, identities=bad)
    error = abort_of(run)
    assert (error.reason, error.detail) == (Reason.IDENTITIES_MALFORMED, None)
    assert error.__context__ is None and error.__cause__ is None  # the parse error holds the input
    assert requested(run.gh) == [] and text_files() == []
    last = entries(run.manifests)[-1]
    assert (last["outcome"], last["reason"]) == ("aborted", "identities_malformed")
    assert_no_sentinel("SENTINEL", exc=error)
    assert "SENTINEL" not in "".join(cli._error_lines(error))
    assert b"SENTINEL" not in (run.manifests / "attempts.jsonl").read_bytes()


def bots_with(**changes) -> dict:
    return {"bots_changes": changes}


BAD_BOTS = [
    (dict(bots_bytes=b'["not a dict"]'), Detail.BOTS_MALFORMED),
    (bots_with(bots="x"), Detail.BOTS_MALFORMED),
    (bots_with(bots=[{"login": 5, "database_id": 1}]), Detail.BOTS_MALFORMED),
    (bots_with(bots=[{"login": "a-bot", "database_id": "1"}]), Detail.BOTS_MALFORMED),
    (bots_with(bots=[{"login": "a-bot", "database_id": True}]), Detail.BOTS_MALFORMED),
    (bots_with(extracted_at="never"), Detail.BOTS_MALFORMED),
    (
        bots_with(user_additions=collect.USER_ADDITIONS | {"accounts": ["someone"]}),
        Detail.USER_ADDITIONS_NOT_EMPTY,
    ),
    (bots_with(attempt="../x"), Detail.ATTEMPT_MALFORMED),
    (bots_with(attempt="A" * 32), Detail.ATTEMPT_MALFORMED),
    (bots_with(attempt="a" * 31), Detail.ATTEMPT_MALFORMED),
    (bots_with(corpus_sha="0" * 40), Detail.CORPUS_MISMATCH),
    (dict(bots_bytes=b'{"attempt": "x", "attempt": "y"}'), Detail.BOTS_MALFORMED),
]


@pytest.mark.parametrize(
    ("options", "detail"), BAD_BOTS, ids=[str(i) for i in range(len(BAD_BOTS))]
)
def test_a_malformed_frozen_bots_json_aborts(tmp_path, options, detail):
    run = Run(tmp_path, WORLD, **options)
    error = abort_of(run)
    assert (error.reason, error.detail) == (Reason.BOTS_INVALID, detail)
    assert requested(run.gh) == []


def other_category(d: dict) -> dict:
    return d | {"category": {"id": "DIC_other"}}


UNBOUND = [
    (dict(no_raw=True), Detail.RAW_FILE_MISSING),
    (dict(no_phase1=True), Detail.PHASE1_MANIFEST_DIFFERS),
    (dict(phase1_changes={"attempt": "b" * 32}), Detail.PHASE1_MANIFEST_DIFFERS),
    (dict(phase1_changes={"raw_file": "development-other.json"}), Detail.PHASE1_MANIFEST_DIFFERS),
    (dict(phase1_changes={"counts": {}}), Detail.PHASE1_MANIFEST_DIFFERS),
    (dict(phase1_changes={"counts": {"listed": 9}}), Detail.RAW_COUNT_DIFFERS),
    (dict(raw=[other_category(WORLD[0]), *WORLD[1:]]), Detail.RAW_CATEGORY_DIFFERS),
    (
        dict(raw=[*WORLD, WORLD[0]], phase1_changes={"counts": {"listed": 4}}),
        Detail.RAW_DUPLICATE_ID,
    ),
    (
        dict(bots_changes={"bots": [{"login": "x-bot", "database_id": 9}]}),
        Detail.RAW_BOTS_DIFFER,
    ),
]


@pytest.mark.parametrize(("options", "detail"), UNBOUND, ids=[str(i) for i in range(len(UNBOUND))])
def test_phase_2_aborts_unless_the_raw_metadata_is_bound(tmp_path, options, detail):
    run = Run(tmp_path, WORLD, **options)
    error = abort_of(run)
    assert (error.reason, error.detail) == (Reason.METADATA_RAW_UNBOUND, detail)
    assert requested(run.gh) == []


def test_a_bot_that_the_raw_file_shows_but_bots_json_lacks_is_unbound(tmp_path):
    world = [case(1, author=bot("a-bot", 9))]
    run = Run(tmp_path, world, bots_changes={"bots": []})
    assert abort_of(run).detail == Detail.RAW_BOTS_DIFFER


def test_the_binding_passes_when_everything_matches(tmp_path):
    run = Run(tmp_path, [case(1, author=bot("a-bot", 9))])
    assert run.go() == 0


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda d: d | {"extra": "x"}, Reason.METADATA_NODE_INVALID),
        (lambda d: d | {"locked": "no"}, Reason.METADATA_NODE_INVALID),
        (lambda d: d | {"createdAt": iso(DEV[1])}, Reason.METADATA_OUT_OF_WINDOW),
        (lambda d: d | {"createdAt": iso(DEV[0] - SECOND)}, Reason.METADATA_OUT_OF_WINDOW),
    ],
    ids=["extra-key", "bad-scalar", "at-the-end", "before-the-start"],
)
def test_a_raw_record_that_does_not_rebuild_or_lies_outside_the_window_aborts(
    tmp_path, change, reason
):
    # skip mode: phase 2 must abort on the raw file before it reads the reserve manifest
    run = Run(tmp_path, [change(case(1))], reserve_bytes=b"{}\n")
    assert abort_of(run).reason == reason
    assert requested(run.gh) == []


def test_a_raw_file_that_is_not_a_list_of_records_aborts(tmp_path):
    run = Run(tmp_path, WORLD, raw={"not": "a list"})
    assert abort_of(run).reason == Reason.METADATA_NODE_INVALID


def test_a_raw_file_with_a_repeated_key_aborts(tmp_path):
    run = Run(tmp_path, WORLD)
    (paths.RAW_DIR / "metadata" / RAW_NAME).write_text('[{"id": "a", "id": "b"}]')
    assert abort_of(run).reason == Reason.METADATA_NODE_INVALID


# --- the success path


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_reserved_and_pool_text_go_to_separate_files(tmp_path):
    r, p = pick(True), pick(False)
    world = [case(r), case(p)]
    nodes = text_nodes(world)
    overrides = {
        f"D_d{r}": nodes[f"D_d{r}"] | {"body": "SENTINEL-reserved"},
        f"D_d{p}": nodes[f"D_d{p}"] | {"body": "SENTINEL-pool"},
    }
    run = Run(tmp_path, world, overrides=overrides)
    run.go()
    pool = (paths.RAW_DIR / "text" / f"development-{run.attempt_id()}.json").read_text("utf-8")
    kept = (paths.RAW_DIR / "text" / f"development-{run.attempt_id()}-reserved.json").read_text(
        "utf-8"
    )
    assert "SENTINEL-pool" in pool and "SENTINEL-reserved" not in pool
    assert "SENTINEL-reserved" in kept and "SENTINEL-pool" not in kept


def test_the_manifest_records_every_exclusion_reason_including_zero(tmp_path):
    run = Run(tmp_path, [case(1)])
    run.go()
    counts = read_json(run.manifests / "text-development.json")["counts"]
    assert {k for k in counts if k in {e.value for e in Exclusion}} == {e.value for e in Exclusion}
    assert counts["eligible"] == 1 and counts["no_current_answer"] == 0


def test_the_attempt_log_counts_are_the_manifest_counts(tmp_path):
    run = Run(tmp_path, WORLD)
    run.go()
    outcome = entries(run.manifests)[-1]
    assert outcome["outcome"] == "completed"
    assert outcome["counts"] == read_json(run.manifests / "text-development.json")["counts"]
    assert outcome["counts"]["discussions"] == 3 and outcome["counts"]["no_current_answer"] == 1


def test_every_exclusion_key_is_a_permitted_count():
    allowed = attempts.COMMANDS[Command.COLLECT_TEXT].counts
    assert {e.value for e in Exclusion} <= allowed
    assert allowed - {e.value for e in Exclusion} == {
        "discussions",
        "eligible",
        "texts",
        "reserved",
        "replies_dropped",
    }


def test_the_manifest_records_provenance(tmp_path):
    run = Run(tmp_path, WORLD)
    run.go()
    manifest = read_json(run.manifests / "text-development.json")
    attempt_id = run.attempt_id()
    raw = (paths.RAW_DIR / "metadata" / RAW_NAME).read_bytes()
    sha = lambda data: hashlib.sha256(data).hexdigest()  # noqa: E731
    pool = paths.RAW_DIR / "text" / f"development-{attempt_id}.json"
    kept = paths.RAW_DIR / "text" / f"development-{attempt_id}-reserved.json"
    assert manifest["extracted_at"] == "2026-12-09T00:00:00Z"
    assert manifest["metadata_extracted_at"] == SHARED["extracted_at"]
    assert (manifest["gh_version"], manifest["corpus_sha"]) == ("2.99.0", PINNED_SHA)
    assert manifest["specwalk_commit"] == SHARED["specwalk_commit"]
    assert manifest["attempt"] == attempt_id and manifest["metadata_attempt"] == ATTEMPT
    assert manifest["override"] == {"file": "platform-overrides.json", "sha256": sha(OVERRIDES)}
    assert manifest["metadata_raw"] == {"file": RAW_NAME, "sha256": sha(raw)}
    assert manifest["text"] == {
        "pool": {"file": pool.name, "sha256": sha(pool.read_bytes())},
        "reserved": {"file": kept.name, "sha256": sha(kept.read_bytes())},
    }
    assert manifest["window"] == {
        "name": "development",
        "start": "2025-12-01T00:00:00Z",
        "end": "2026-06-01T00:00:00Z",
    }


HEX64, HEX40, HEX32 = (re.compile(p) for p in (r"[0-9a-f]{64}", r"[0-9a-f]{40}", r"[0-9a-f]{32}"))
ISO_Z = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
NAMES = {"development", "text-development.json", "platform-overrides.json"} | {
    f"development-{h}{s}.json" for h in ("a" * 32,) for s in ("", "-reserved")
}


def leaf_ok(value, attempt_id: str, path: tuple = ()) -> bool:
    if value is None:  # only an unnamed override has no file and no hash
        return path in {("override", "file"), ("override", "sha256")}
    if type(value) is int:
        return True
    if not isinstance(value, str):
        return False
    return bool(
        HEX64.fullmatch(value)
        or HEX40.fullmatch(value)
        or HEX32.fullmatch(value)
        or re.fullmatch(r"IC_[A-Za-z0-9_-]+", value)
        or ISO_Z.fullmatch(value)
        or re.fullmatch(r"\d+\.\d+\.\d+", value)  # a gh version
        or value in NAMES
        or value in {f"development-{attempt_id}.json", f"development-{attempt_id}-reserved.json"}
    )


def leaves(value, path: tuple = ()):
    """(path, leaf) pairs; list items share their list's path."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from leaves(item, (*path, key))
    elif isinstance(value, list):
        for item in value:
            yield from leaves(item, path)
    else:
        yield path, value


def test_the_manifest_holds_counts_and_identifiers_only(tmp_path):
    run = Run(tmp_path, WORLD)
    run.go()
    manifest = read_json(run.manifests / "text-development.json")
    attempt_id = run.attempt_id()
    assert all(leaf_ok(leaf, attempt_id, path) for path, leaf in leaves(manifest))
    for planted in ("D_d1", "DC_c11", "free text of a discussion", None):  # negative controls
        assert not leaf_ok(planted, attempt_id, ("planted",))
        assert not all(
            leaf_ok(x, attempt_id, p) for p, x in leaves(manifest | {"planted": planted})
        )
    assert "D_d" not in json.dumps(manifest)


def test_the_completion_line_and_the_commit_instruction_are_all_that_is_printed(tmp_path, capsys):
    Run(tmp_path, WORLD).go()
    out = capsys.readouterr().out.splitlines()
    assert re.fullmatch(
        r"phase 2 complete: 3 discussions, 2 eligible \(\d reserved\), 7 texts, "
        r"0 replies dropped",
        out[0],
    )
    assert out[1].startswith("next: commit manifests/text-development.json")
    assert len(out) == 2


def test_an_abort_records_counts_so_far_and_writes_no_text_file(tmp_path):
    world = [case(1), case(2)]
    boom = TransportError(1, category="server_error")
    run = Run(tmp_path, world, overrides={"D_d2": boom})
    with pytest.raises(TransportError):
        run.go()
    last = entries(run.manifests)[-1]
    assert (last["outcome"], last["reason"]) == ("aborted", "transport_error")
    assert last["counts"]["discussions"] == 2 and last["counts"]["eligible"] == 1  # D_d1 finished
    assert text_files() == [] and not (run.manifests / "text-development.json").exists()


def test_a_failed_second_write_leaves_no_text_file(tmp_path, monkeypatch):
    real, calls = collect.write_atomic, []

    def fail_second(path, content):
        calls.append(path)
        if len(calls) == 2:
            raise OSError("disk full")
        real(path, content)

    run = Run(tmp_path, WORLD)  # its reserve step has already written; patch afterwards
    monkeypatch.setattr(collect, "write_atomic", fail_second)
    with pytest.raises(OSError):
        run.go()
    # the pool file was written, then the reserved file failed and the pool file was deleted
    assert len(calls) == 2 and calls[0].parent.name == "text"
    assert calls[-1].name.endswith("-reserved.json")
    assert text_files() == [] and not (run.manifests / "text-development.json").exists()
    assert entries(run.manifests)[-1]["outcome"] == "aborted"


def test_a_failed_manifest_write_leaves_neither_text_file(tmp_path, monkeypatch):
    real, calls = collect.write_atomic, []

    def fail_third(path, content):
        calls.append(path)
        if len(calls) == 3:
            raise OSError("disk full")
        real(path, content)

    run = Run(tmp_path, WORLD)
    monkeypatch.setattr(collect, "write_atomic", fail_third)
    with pytest.raises(OSError):
        run.go()
    assert len(calls) == 3 and calls[-1].name == "text-development.json"
    assert text_files() == [] and not (run.manifests / "text-development.json").exists()


def test_cli_collect_text_dispatches_and_collect_metadata_still_runs_phase_1(monkeypatch):
    called = []
    monkeypatch.setattr(cli, "collect_metadata", lambda gh: called.append("metadata") or 0)
    monkeypatch.setattr(cli, "collect_text", lambda gh: called.append("text") or 0)
    assert cli.main(["collect", "text"]) == 0
    assert cli.main(["collect", "metadata"]) == 0
    assert called == ["text", "metadata"]


# --- leak tests: through the CLI and the real transport, with a scripted gh

SECRET_TITLE, SECRET_BODY = "SENTINEL-title-91", "SENTINEL-body-91"
SECRET_ANSWER, SECRET_REPLY, SECRET_ERROR = (
    "SENTINEL-answer-91",
    "SENTINEL-reply-91",
    "SENTINEL-error-91",
)


def leak_world():
    world = [case(1, replies=[kid(1, 3)]), case(2, replies=[kid(2, 3)])]
    nodes = text_nodes(world)
    marks = {
        "D_d1": {"title": SECRET_TITLE, "body": SECRET_BODY},
        "DC_c11": {"body": SECRET_ANSWER},
        "DC_r13": {"body": SECRET_REPLY},
    }
    return world, {i: nodes[i] | extra for i, extra in marks.items()}


def scripted(run: Run, failure: str | None = None, fail_on: str = "DC_r23"):
    """gh as a subprocess serving `run`; on `fail_on` it fails the given way, with a sentinel in
    whatever it returns."""

    def runner(args, stdin):
        if args[:2] == ["gh", "--version"]:
            return subprocess.CompletedProcess(args, 0, b"gh version 2.99.0 (2026-01-01)\n", b"")
        body = json.loads(stdin.decode("utf-8"))
        target = body["variables"].get("id")
        if body["query"] == text._TEXT_QUERY and target == fail_on and failure:
            if failure == "transport_error":
                return subprocess.CompletedProcess(
                    args, 1, b"", f"HTTP 502 {SECRET_ERROR}".encode()
                )
            if failure == "graphql_error_with_partial_data":
                partial = {
                    "data": {"node": {"id": target, "body": SECRET_ERROR}},
                    "errors": [{"type": "FORBIDDEN", "message": SECRET_ERROR}],
                }
                return subprocess.CompletedProcess(args, 0, json.dumps(partial).encode(), b"")
            malformed = {"data": {"node": {"id": target, "body": SECRET_ERROR, "createdAt": 5}}}
            return subprocess.CompletedProcess(args, 0, json.dumps(malformed).encode(), b"")
        response = run.gh.graphql(body["query"], body["variables"], single_attempt=True)
        return subprocess.CompletedProcess(args, 0, json.dumps(response).encode(), b"")

    return runner


def leak_run(tmp_path, monkeypatch, failure=None):
    world, overrides = leak_world()
    run = Run(tmp_path, world, overrides=overrides)
    monkeypatch.setattr(specwalk.github, "_run_gh", scripted(run, failure))
    monkeypatch.setattr(
        cli, "collect_text", lambda gh: collect_text(gh, clock, run.manifests, code_state=clean)
    )
    return run


def test_no_sentinel_outside_the_raw_text_files_on_success(tmp_path, monkeypatch, capsys, caplog):
    run = leak_run(tmp_path, monkeypatch)
    assert cli.main(["collect", "text"]) == 0
    raw = "".join(p.read_text(encoding="utf-8") for p in text_files())
    for secret in (SECRET_TITLE, SECRET_BODY, SECRET_ANSWER, SECRET_REPLY):
        assert secret in raw  # the positive control: the text is where it belongs
    captured = capsys.readouterr()
    for secret in (SECRET_TITLE, SECRET_BODY, SECRET_ANSWER, SECRET_REPLY):
        assert secret not in captured.out + captured.err + caplog.text
        for outside in (run.manifests, paths.RAW_DIR / "metadata"):
            assert_no_sentinel(secret, folder=outside)


@pytest.mark.parametrize(
    "failure", ["transport_error", "graphql_error_with_partial_data", "malformed_node"]
)
def test_no_sentinel_leaks_when_a_text_fetch_fails(tmp_path, monkeypatch, capsys, caplog, failure):
    """The failing node is the last one; the nodes before it held sentinel text (S7)."""
    leak_run(tmp_path, monkeypatch, failure)
    assert cli.main(["collect", "text"]) == 1
    assert any(paths.ERRORS_DIR.iterdir())  # the error record is among the files checked
    for secret in (SECRET_ERROR, SECRET_TITLE, SECRET_BODY, SECRET_ANSWER, SECRET_REPLY):
        assert_no_sentinel(secret, capsys=None, caplog=caplog, folder=tmp_path)
    captured = capsys.readouterr()
    for secret in (SECRET_ERROR, SECRET_TITLE, SECRET_BODY, SECRET_ANSWER, SECRET_REPLY):
        assert secret not in captured.out + captured.err
    assert text_files() == []
    last = entries(tmp_path / "manifests")[-1]
    assert last["outcome"] == "aborted"


def test_a_planted_leak_would_be_found_by_the_sentinel_check(tmp_path):
    """The negative control of the leak tests: a sentinel in a file is caught."""
    (tmp_path / "out.txt").write_text(SECRET_BODY)
    with pytest.raises(AssertionError):
        assert_no_sentinel(SECRET_BODY, folder=tmp_path)


# --- the reserve step (#104, mode R) and the reserve gate of phase 2


def picks(reserved: bool, k: int) -> list[int]:
    found = [n for n in range(1, 200) if _member(f"D_d{n}") is reserved]
    return found[:k]


def reserve_run(tmp_path, world, **options) -> Run:
    return Run(tmp_path, world, phase="reserve", **options)


def reserve_manifest(run: Run) -> dict:
    return read_json(run.manifests / RESERVE_FILE)


def test_the_reserve_step_writes_seed_counts_and_list_hashes(tmp_path):
    r, p = pick(True), pick(False)
    world = [
        case(r),
        case(p),
        case(300, answer=None),
        case(301, answerChosenAt=iso(DEV[1])),  # chosen at the end: out
        case(302, answerChosenAt=iso(DEV[1] - SECOND)),  # one second earlier: in
    ]
    run = reserve_run(tmp_path, world)
    assert run.go() == 0
    manifest = reserve_manifest(run)
    inside = [f"D_d{r}", f"D_d{p}", "D_d302"]
    held = [i for i in inside if _member(i)]
    rest = [i for i in inside if not _member(i)]
    assert manifest["counts"] == {
        "discussions": 5,
        "metadata_eligible": 3,
        "reserved": len(held),
        "not_reserved": len(rest),
    }
    assert manifest["seed"] == SEED
    assert manifest["ids_sha256"] == {
        "reserved": _list_hash(held),
        "not_reserved": _list_hash(rest),
    }
    raw = (paths.RAW_DIR / "metadata" / RAW_NAME).read_bytes()
    assert manifest["metadata_raw"] == {"file": RAW_NAME, "sha256": hashlib.sha256(raw).hexdigest()}
    assert manifest["metadata_attempt"] == ATTEMPT
    assert sorted(manifest["gate"]) == ["bots.json", "identities.json"]
    assert manifest["window"]["end"] == iso(DEV[1])


def test_the_reserve_step_prints_its_two_lines_only(tmp_path, capsys):
    run = reserve_run(tmp_path, WORLD)
    run.go()
    out = capsys.readouterr().out.splitlines()
    counts = reserve_manifest(run)["counts"]
    assert out == [
        f"reserve fixed: 3 discussions, 2 eligible at metadata time, {counts['reserved']} reserved,"
        f" {counts['not_reserved']} not reserved",
        "next: commit manifests/reserve-development.json and merge it to main; "
        "phase 2 refuses until it is frozen",
    ]


SEED_LEAF = re.compile(r"[0-9a-f]{16}")


def reserve_leaf_ok(value, path: tuple) -> bool:
    if type(value) is int:
        return True
    if not isinstance(value, str):
        return False
    return bool(
        HEX64.fullmatch(value)
        or HEX40.fullmatch(value)
        or HEX32.fullmatch(value)
        or (path == ("seed",) and SEED_LEAF.fullmatch(value))
        or re.fullmatch(r"IC_[A-Za-z0-9_-]+", value)
        or ISO_Z.fullmatch(value)
        or re.fullmatch(r"\d+\.\d+\.\d+", value)
        or value in {"development", RAW_NAME}
    )


def test_the_reserve_manifest_holds_no_discussion_id_or_login(tmp_path, capsys):
    login = "SENTINEL-login-104"
    world = [case(1, author=user(login, 5)), case(2)]
    run = reserve_run(tmp_path, world)
    run.go()
    manifest = reserve_manifest(run)
    assert all(reserve_leaf_ok(x, p) for p, x in leaves(manifest))
    for planted in ("D_d1", "DC_c11", "maint-a", "free text", None):  # negative controls
        assert not all(reserve_leaf_ok(x, p) for p, x in leaves(manifest | {"planted": planted}))
    assert "D_" not in json.dumps(manifest)
    assert (paths.RAW_DIR / "metadata" / RAW_NAME).read_text("utf-8").count(login)  # it is in raw
    assert_no_sentinel(login, folder=run.manifests, capsys=capsys)


def test_the_reserve_step_sends_only_the_issue_1_comments_query(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("no text, no discussion fetch")

    run = reserve_run(tmp_path, WORLD)
    monkeypatch.setattr(text, "_read_text", forbidden)
    monkeypatch.setattr(collect, "fetch_discussion", forbidden)
    run.go()
    assert [r.target for r in run.gh.requests] == [protocol_timestamps._COMMENTS_QUERY]
    assert all(r.operation == "graphql" for r in run.gh.requests)
    assert requested(run.gh) == []


@pytest.mark.parametrize("name", ["identities.json", "bots.json"])
def test_the_reserve_step_refuses_unless_identities_and_bots_are_frozen(tmp_path, capsys, name):
    run = reserve_run(tmp_path, WORLD, unfrozen=(name,))
    with pytest.raises(Refused) as info:
        run.go()
    assert info.value.reason == Reason.SETUP_NOT_FROZEN
    assert f"setup output not frozen: manifests/{name}" in capsys.readouterr().out
    assert [r.target for r in run.gh.requests] == [protocol_timestamps._COMMENTS_QUERY]
    assert not (run.manifests / RESERVE_FILE).exists()


def test_the_reserve_step_needs_neither_platforms_nor_embedding(tmp_path):
    run = reserve_run(tmp_path, WORLD, unfrozen=("platforms.json", "embedding.json"))
    assert run.go() == 0  # the positive row of the refusal test


@pytest.mark.parametrize(
    ("options", "reason", "detail"),
    [(o, Reason.METADATA_RAW_UNBOUND, d) for o, d in UNBOUND]
    + [(o, Reason.BOTS_INVALID, d) for o, d in BAD_BOTS],
    ids=lambda v: v if isinstance(v, str) else None,
)
def test_the_reserve_step_aborts_unless_the_raw_metadata_is_bound(
    tmp_path, options, reason, detail
):
    run = reserve_run(tmp_path, WORLD, **options)
    error = abort_of(run)
    assert (error.reason, error.detail) == (reason, detail)
    assert not (run.manifests / RESERVE_FILE).exists()


def test_a_planted_double_count_in_the_reserve_step_aborts_and_writes_nothing(
    tmp_path, monkeypatch
):
    run = reserve_run(tmp_path, WORLD)  # D_d3 has no answer
    monkeypatch.setattr(text, "_exclude", lambda c, why: c.__setitem__(why, c[why] + 2))
    assert abort_of(run).reason == Reason.COLLECTION_COUNT_MISMATCH
    assert not (run.manifests / RESERVE_FILE).exists()
    assert entries(run.manifests)[-1]["outcome"] == "aborted"


def test_a_planted_split_defect_in_the_reserve_step_aborts_and_writes_nothing(
    tmp_path, monkeypatch
):
    run = reserve_run(tmp_path, WORLD)
    real = text._reserve_record

    def off_by_one(seed, discussions, ids):
        record, held = real(seed, discussions, ids)
        record["counts"]["reserved"] += 1
        return record, held

    monkeypatch.setattr(text, "_reserve_record", off_by_one)
    assert abort_of(run).reason == Reason.COLLECTION_COUNT_MISMATCH
    assert not (run.manifests / RESERVE_FILE).exists()


def test_the_reserve_step_logs_its_counts(tmp_path):
    run = reserve_run(tmp_path, WORLD)
    run.go()
    start, outcome = entries(run.manifests)[-2:]
    assert (start["command"], start["phase"], start["window"]) == (
        "collect-reserve",
        "reserve",
        "development",
    )
    assert outcome["outcome"] == "completed"
    assert outcome["counts"] == reserve_manifest(run)["counts"]


def test_cli_collect_reserve_dispatches(monkeypatch):
    called = []
    monkeypatch.setattr(cli, "collect_reserve", lambda gh: called.append("reserve") or 0)
    assert cli.main(["collect", "reserve"]) == 0
    assert called == ["reserve"]


# --- phase 2 against the frozen reserve manifest

BIND_R, BIND_P = picks(True, 2), picks(False, 2)
BIND_WORLD = [case(n) for n in (*BIND_R, *BIND_P)]


def edited(*path, value):
    """A change to the parsed manifest that must actually change it (the control of the table)."""

    def change(manifest: dict) -> dict:
        node = manifest
        for key in path[:-1]:
            node = node[key]
        new = value(node[path[-1]]) if callable(value) else value
        assert new != node.get(path[-1], object())
        node[path[-1]] = new
        return manifest

    return {"reserve_changes": change}


def without(key):
    return {"reserve_changes": lambda m: {k: v for k, v in m.items() if k != key}}


def moved_each_way(manifest: dict) -> dict:
    held, rest = [f"D_d{n}" for n in BIND_R], [f"D_d{n}" for n in BIND_P]
    manifest["ids_sha256"] = {
        "reserved": _list_hash([held[0], rest[0]]),
        "not_reserved": _list_hash([held[1], rest[1]]),
    }
    return manifest


def swapped(manifest: dict) -> dict:
    h = manifest["ids_sha256"]
    manifest["ids_sha256"] = {"reserved": h["not_reserved"], "not_reserved": h["reserved"]}
    return manifest


M, INPUT, S = Detail.RESERVE_MALFORMED, Detail.RESERVE_INPUT_DIFFERS, Detail.SEED_DIFFERS
BIND = [
    ("not-json", {"reserve_bytes": b"not json"}, M),
    ("duplicate-key", {"reserve_bytes": b'{"seed": "a", "seed": "b"}'}, M),
    ("ids-missing", without("ids_sha256"), M),
    ("extra-key", {"reserve_changes": lambda m: m | {"ids": ["D_d1"]}}, M),
    ("count-string", edited("counts", "reserved", value="1"), M),
    ("count-bool", edited("counts", "reserved", value=True), M),
    ("count-negative", edited("counts", "reserved", value=-1), M),
    ("seed-upper", edited("seed", value=str.upper), M),
    ("seed-15", edited("seed", value=lambda v: v[:15]), M),
    ("hash-63", edited("ids_sha256", "reserved", value=lambda v: v[:63]), M),
    ("corpus-39", edited("corpus_sha", value=lambda v: v[:39]), M),
    ("corpus-upper", edited("corpus_sha", value=str.upper), M),
    ("other-seed", edited("seed", value="0" * 16), S),
    ("other-corpus", edited("corpus_sha", value="0" * 40), S),
    ("other-attempt", edited("metadata_attempt", value="b" * 32), INPUT),
    ("other-raw-sha", edited("metadata_raw", "sha256", value="0" * 64), INPUT),
    ("other-raw-file", edited("metadata_raw", "file", value="development-other.json"), INPUT),
    ("window-end", edited("window", "end", value="2026-06-01T00:00:01Z"), INPUT),
    ("window-string", edited("window", value="development"), INPUT),
    (
        "counts-reserved",
        edited("counts", "reserved", value=lambda v: v + 1),
        Detail.RESERVE_COUNTS_DIFFER,
    ),
    (
        "counts-discussions",
        edited("counts", "discussions", value=lambda v: v + 1),
        Detail.RESERVE_COUNTS_DIFFER,
    ),
    ("hashes-swapped", {"reserve_changes": swapped}, Detail.RESERVE_IDS_DIFFER),
    ("one-moved-each-way", {"reserve_changes": moved_each_way}, Detail.RESERVE_IDS_DIFFER),
    # provenance fields phase 2 doesn't read (#117)
    ("extracted-naive", edited("extracted_at", value="2026-12-09T00:00:00"), M),
    ("extracted-int", edited("extracted_at", value=0), M),
    ("meta-extracted-naive", edited("metadata_extracted_at", value="2026-12-05T00:00:00"), M),
    ("meta-extracted-null", edited("metadata_extracted_at", value=None), M),
    ("gh-version-empty", edited("gh_version", value=""), M),
    ("gh-version-space", edited("gh_version", value="2.99.0 x"), M),
    ("gh-version-null", edited("gh_version", value=None), M),
    ("commit-39", edited("specwalk_commit", value=lambda v: v[:39]), M),
    ("commit-upper", edited("specwalk_commit", value="A" * 40), M),
    ("attempt-31", edited("attempt", value=lambda v: v[:31]), M),
    ("attempt-int", edited("attempt", value=7), M),
    ("gate-list", edited("gate", value=[]), M),
    ("gate-extra-file", edited("gate", value=lambda g: g | {"platforms.json": g["bots.json"]}), M),
    (
        "gate-missing-file",
        edited("gate", value=lambda g: {k: v for k, v in g.items() if k != "bots.json"}),
        M,
    ),
    ("gate-entry-list", edited("gate", "bots.json", value=[]), M),
    (
        "gate-missing-attesting",
        edited("gate", "bots.json", value=lambda e: {"admitting": e["admitting"]}),
        M,
    ),
    (
        "gate-extra-key",
        edited("gate", "bots.json", value=lambda e: e | {"other": e["admitting"]}),
        M,
    ),
    (
        "gate-record-extra-key",
        edited("gate", "bots.json", "admitting", value=lambda r: r | {"other": "x"}),
        M,
    ),
    ("gate-record-string", edited("gate", "bots.json", "attesting", value="IC_x"), M),
    ("gate-comment-id", edited("gate", "bots.json", "admitting", "comment_id", value="X_1"), M),
    (
        "gate-time-naive",
        edited("gate", "identities.json", "attesting", "created_at", value="2026-12-08T10:00:00"),
        M,
    ),
]


@pytest.mark.parametrize(("options", "detail"), [b[1:] for b in BIND], ids=[b[0] for b in BIND])
def test_phase_2_aborts_on_a_reserve_manifest_that_does_not_bind(tmp_path, options, detail):
    run = Run(
        tmp_path, BIND_WORLD, **options
    )  # IC_reserve stamps the changed file: the gate passes
    error = abort_of(run)
    assert (error.reason, error.detail) == (Reason.RESERVE_UNBOUND, detail)
    assert requested(run.gh) == [] and text_files() == []
    assert entries(run.manifests)[-1]["reason"] == "reserve_unbound"


def test_the_binding_accepts_any_offset_the_reserve_step_could_copy(tmp_path):
    offset = "2026-12-05T05:30:00+05:30"

    def change(m):
        m["metadata_extracted_at"] = offset
        m["gate"]["bots.json"]["attesting"]["created_at"] = offset
        return m

    assert Run(tmp_path, BIND_WORLD, reserve_changes=change).go() == 0


def test_the_binding_table_starts_from_a_world_with_both_kinds():
    assert len(BIND_R) == len(BIND_P) == 2
    run_world = frozen_for(BIND_WORLD)["counts"]
    assert (run_world["reserved"], run_world["not_reserved"]) == (2, 2)


def test_reserve_and_phase_2_select_the_same_eligible_set(tmp_path, monkeypatch):
    world = [
        case(pick(True)),
        case(pick(False)),
        case(300, answer=None),  # no_current_answer
        case(301, locked=True, activeLockReason="SPAM"),  # locked_spam_or_off_topic
        case(302, answerChosenBy=None),  # null_actor_or_missing_timestamp
        case(303, answerChosenAt=iso(DEV[1])),  # answer_at_or_after_end
        case(304, answerChosenBy=user("outsider", 99)),  # answerer_or_chooser_not_on_roster
        case(305, author=bot("a-bot", 9)),  # question_author_on_roster_bot_or_deleted
        case(306, lastEditedAt=iso(DEV[1])),  # question_or_answer_after_end
    ]
    ok = Run(tmp_path / "ok", world)
    assert ok.go() == 0
    counts = read_json(ok.manifests / "text-development.json")["counts"]
    assert counts["eligible"] == 2 and counts["discussions"] == 9
    assert [counts[e.value] for e in list(Exclusion)[:7]] == [1] * 7  # one case per exclusion
    run = Run(tmp_path / "bad", world)
    real = text.exclusion
    target = f"D_d{pick(False)}"
    monkeypatch.setattr(
        text,
        "exclusion",
        lambda d, *a: Exclusion.NO_CURRENT_ANSWER if d["id"] == target else real(d, *a),
    )
    assert abort_of(run).detail == Detail.RESERVE_COUNTS_DIFFER
    assert requested(run.gh) == []


def test_the_reserve_check_runs_before_the_first_text_request(monkeypatch):
    events: list[str] = []
    real = reserve.is_reserved
    monkeypatch.setattr(reserve, "is_reserved", lambda s, i: events.append("reserve") or real(s, i))
    world = [case(1), case(2)]
    frozen = frozen_for(world)
    core(text_fake(world, events=events), world, frozen=frozen)
    assert events.index("text") > max(i for i, e in enumerate(events) if e == "reserve")
    # negative control: a counts mismatch stops the run before any request
    bad = frozen | {"counts": frozen["counts"] | {"reserved": frozen["counts"]["reserved"] + 1}}
    gh = text_fake(world)
    with pytest.raises(Aborted) as info:
        core(gh, world, frozen=bad)
    assert info.value.detail == Detail.RESERVE_COUNTS_DIFFER and gh.requests == []


# --- pins from before the #150 rewrite: each handler's code, which no test had held


def test_a_phase_1_manifest_that_is_not_json_is_unbound(tmp_path):
    run = Run(tmp_path, WORLD)
    (run.manifests / collect.PHASE_MANIFEST).write_bytes(b"not json")
    error = abort_of(run)
    assert (error.reason, error.detail) == (
        Reason.METADATA_RAW_UNBOUND,
        Detail.PHASE1_MANIFEST_DIFFERS,
    )


def test_a_raw_record_without_comments_is_invalid(tmp_path):
    record = {k: v for k, v in case(1).items() if k != "comments"}
    run = Run(tmp_path, [case(1)], raw=[record])
    assert abort_of(run).reason == Reason.METADATA_NODE_INVALID
