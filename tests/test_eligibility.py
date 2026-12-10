"""Section 5 eligibility and the time rule, on synthetic discussions (pre-registration section 5).

Every table runs against both windows' ends. Logins, IDs and times are invented.
"""

import copy
from datetime import UTC, datetime, timedelta

import pytest
from test_collect import bot, comment, discussion, reply, user

from specwalk.attempts import Aborted, Detail, Reason
from specwalk.eligibility import (
    Exclusion,
    check_answer_tree,
    deleted,
    exclusion,
    is_bot,
    on_roster,
    passes_time_rule,
    roster_ids,
    text_plan,
)

DEV_END = datetime(2026, 6, 1, tzinfo=UTC)
PRE_END = datetime(2025, 12, 1, tzinfo=UTC)
ROSTER = frozenset({11, 22, 33})
BOTS = frozenset({5})
SECOND, DAY = timedelta(seconds=1), timedelta(days=1)


@pytest.fixture(params=[DEV_END, PRE_END], ids=["development", "pre-window"])
def end(request):
    return request.param


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def base(end: datetime) -> dict:
    """An eligible discussion, the negative control of every exclusion row."""
    answer = comment(1, iso(end - DAY), user("maint-a", 11)) | {"isAnswer": True}
    record = {k: answer[k] for k in ("id", "createdAt", "lastEditedAt", "author")}
    other = comment(2, iso(end - DAY), user("helper", 7), [reply(3, iso(end - DAY), user("u", 8))])
    return discussion(
        1,
        created=iso(end - 30 * DAY),
        comments=[answer, other],
        answer=record,
        chosen_by=user("maint-b", 22),
        chosen_at=iso(end - 2 * SECOND),
    )


def with_answer(d: dict, **changes) -> dict:
    return d | {"answer": d["answer"] | changes}


# --- the time rule


@pytest.mark.parametrize(
    ("field", "offset", "passes"),
    [
        ("createdAt", -SECOND, True),
        ("createdAt", timedelta(0), False),
        ("createdAt", SECOND, False),
        ("lastEditedAt", None, True),
        ("lastEditedAt", -SECOND, True),
        ("lastEditedAt", timedelta(0), False),
        ("lastEditedAt", SECOND, False),
    ],
)
def test_time_rule_at_and_around_the_end(end, field, offset, passes):
    node = {"createdAt": iso(end - DAY), "lastEditedAt": None}
    node[field] = None if offset is None else iso(end + offset)
    assert passes_time_rule(node, end) is passes


@pytest.mark.parametrize("bad", ["2026-01-01T00:00:00", "not a time", 5, ""])
@pytest.mark.parametrize("field", ["createdAt", "lastEditedAt"])
def test_time_rule_aborts_on_an_unreadable_time(end, field, bad):
    node = {"createdAt": iso(end - DAY), "lastEditedAt": None} | {field: bad}
    with pytest.raises(Aborted) as info:
        passes_time_rule(node, end)
    assert info.value.reason == Reason.METADATA_NODE_INVALID


def test_a_missing_created_time_aborts(end):
    with pytest.raises(Aborted):
        passes_time_rule({"lastEditedAt": None}, end)


# --- the roster (B1)

GOOD_ROSTER = {"maint-a": 11, "maint-b": 22, "maint-c": 33}


def test_a_valid_roster_gives_its_account_ids():
    assert roster_ids({"roster": GOOD_ROSTER}) == frozenset({11, 22, 33})


@pytest.mark.parametrize(
    ("identities", "detail"),
    [
        ({}, Detail.ROSTER_MISSING),
        ({"roster": None}, Detail.ROSTER_MISSING),
        ("not a dict", Detail.ROSTER_MISSING),
        ({"roster": {}}, Detail.ROSTER_MALFORMED),
        ({"roster": [11, 22, 33]}, Detail.ROSTER_MALFORMED),
        ({"roster": GOOD_ROSTER | {"maint-c": "33"}}, Detail.ROSTER_MALFORMED),
        ({"roster": GOOD_ROSTER | {"maint-c": True}}, Detail.ROSTER_MALFORMED),
        ({"roster": GOOD_ROSTER | {"maint-c": 0}}, Detail.ROSTER_MALFORMED),
        ({"roster": GOOD_ROSTER | {"maint-c": -1}}, Detail.ROSTER_MALFORMED),
        ({"roster": GOOD_ROSTER | {"maint-c": 3.0}}, Detail.ROSTER_MALFORMED),
        ({"roster": {"maint-a": 11, "maint-b": 22, "bad login": 33}}, Detail.ROSTER_MALFORMED),
        ({"roster": {"maint-a": 11, "maint-b": 22, "x[bot]": 33}}, Detail.ROSTER_MALFORMED),
        ({"roster": GOOD_ROSTER | {"maint-c": 22}}, Detail.ROSTER_DUPLICATE_ID),
        ({"roster": {"maint-a": 11, "maint-b": 22}}, Detail.ROSTER_SIZE),
        ({"roster": GOOD_ROSTER | {"maint-d": 44}}, Detail.ROSTER_SIZE),
    ],
)
def test_a_bad_roster_aborts_with_its_detail(identities, detail):
    with pytest.raises(Aborted) as info:
        roster_ids(identities)
    assert (info.value.reason, info.value.detail) == (Reason.IDENTITIES_ROSTER_INVALID, detail)


# --- actors


@pytest.mark.parametrize(
    ("actor", "expected"),
    [
        (bot("x", 1), True),
        (user("x[bot]", 2), True),
        (user("listed", 5), True),
        (user("plain", 3), False),
        (user("maint-a", 11), False),  # on the roster, not on the list
        (None, False),
    ],
    ids=["bot-type", "bot-suffix", "listed", "plain-user", "roster-not-listed", "null"],
)
def test_bot_rule(actor, expected):
    assert is_bot(actor, BOTS) is expected


@pytest.mark.parametrize(
    ("actor", "expected"),
    [
        (user("anything", 11), True),
        (user("maint-a", 99), False),  # the same login with another ID
        (bot("maint-a", 11), False),  # a Bot that carries a roster ID
        (None, False),
        ({"__typename": "Mannequin", "login": "maint-a"}, False),
    ],
    ids=["by-id-not-login", "login-other-id", "bot-with-roster-id", "null", "no-id"],
)
def test_roster_is_matched_by_user_type_and_account_id(actor, expected):
    assert on_roster(actor, ROSTER) is expected


@pytest.mark.parametrize(
    ("actor", "expected"),
    [(None, True), (user("ghost", 10137), True), (user("alive", 1), False)],
)
def test_deleted(actor, expected):
    assert deleted(actor) is expected


# --- the exclusion order: one table, each row failing only its own rule

SPAM_LOCK = {"locked": True, "activeLockReason": "SPAM"}


def _edited(d: dict, key: str, moment: str) -> dict:
    return with_answer(d, lastEditedAt=moment) if key == "answer" else d | {"lastEditedAt": moment}


ROWS = [
    ("eligible-base", lambda d, e: d, None),
    ("answer-null", lambda d, e: d | {"answer": None}, Exclusion.NO_CURRENT_ANSWER),
    (
        "answer-author-null",
        lambda d, e: with_answer(d, author=None),
        Exclusion.NULL_ACTOR_OR_MISSING_TIMESTAMP,
    ),
    (
        "chooser-null",
        lambda d, e: d | {"answerChosenBy": None},
        Exclusion.NULL_ACTOR_OR_MISSING_TIMESTAMP,
    ),
    (
        "chosen-at-null",
        lambda d, e: d | {"answerChosenAt": None},
        Exclusion.NULL_ACTOR_OR_MISSING_TIMESTAMP,
    ),
    (
        "answer-created-at-end",
        lambda d, e: with_answer(d, createdAt=iso(e)),
        Exclusion.ANSWER_AT_OR_AFTER_END,
    ),
    (
        "answer-created-after-end",
        lambda d, e: with_answer(d, createdAt=iso(e + SECOND)),
        Exclusion.ANSWER_AT_OR_AFTER_END,
    ),
    ("answer-created-just-before", lambda d, e: with_answer(d, createdAt=iso(e - SECOND)), None),
    (
        "answer-chosen-at-end",
        lambda d, e: d | {"answerChosenAt": iso(e)},
        Exclusion.ANSWER_AT_OR_AFTER_END,
    ),
    (
        "answer-chosen-after-end",
        lambda d, e: d | {"answerChosenAt": iso(e + SECOND)},
        Exclusion.ANSWER_AT_OR_AFTER_END,
    ),
    ("answer-chosen-just-before", lambda d, e: d | {"answerChosenAt": iso(e - SECOND)}, None),
    (
        "answerer-off-roster",
        lambda d, e: with_answer(d, author=user("outsider", 99)),
        Exclusion.ANSWERER_OR_CHOOSER_NOT_ON_ROSTER,
    ),
    (
        "chooser-off-roster",
        lambda d, e: d | {"answerChosenBy": user("outsider", 99)},
        Exclusion.ANSWERER_OR_CHOOSER_NOT_ON_ROSTER,
    ),
    ("chooser-another-member", lambda d, e: d | {"answerChosenBy": user("maint-c", 33)}, None),
    (
        "question-author-on-roster",
        lambda d, e: d | {"author": user("maint-c", 33)},
        Exclusion.QUESTION_AUTHOR_ON_ROSTER_BOT_OR_DELETED,
    ),
    (
        "question-author-bot-type",
        lambda d, e: d | {"author": bot("a-bot", 6)},
        Exclusion.QUESTION_AUTHOR_ON_ROSTER_BOT_OR_DELETED,
    ),
    (
        "question-author-bot-suffix",
        lambda d, e: d | {"author": user("tool[bot]", 6)},
        Exclusion.QUESTION_AUTHOR_ON_ROSTER_BOT_OR_DELETED,
    ),
    (
        "question-author-on-the-list",
        lambda d, e: d | {"author": user("listed", 5)},
        Exclusion.QUESTION_AUTHOR_ON_ROSTER_BOT_OR_DELETED,
    ),
    (
        "question-author-null",
        lambda d, e: d | {"author": None},
        Exclusion.QUESTION_AUTHOR_ON_ROSTER_BOT_OR_DELETED,
    ),
    (
        "question-author-ghost",
        lambda d, e: d | {"author": user("ghost", 10137)},
        Exclusion.QUESTION_AUTHOR_ON_ROSTER_BOT_OR_DELETED,
    ),
    (
        "question-edited-at-end",
        lambda d, e: _edited(d, "question", iso(e)),
        Exclusion.QUESTION_OR_ANSWER_AFTER_END,
    ),
    ("question-edited-just-before", lambda d, e: _edited(d, "question", iso(e - SECOND)), None),
    (
        "answer-edited-at-end",
        lambda d, e: _edited(d, "answer", iso(e)),
        Exclusion.QUESTION_OR_ANSWER_AFTER_END,
    ),
    ("answer-edited-just-before", lambda d, e: _edited(d, "answer", iso(e - SECOND)), None),
    (
        "question-created-at-end",
        lambda d, e: d | {"createdAt": iso(e)},
        Exclusion.QUESTION_OR_ANSWER_AFTER_END,
    ),
    ("locked-spam", lambda d, e: d | SPAM_LOCK, Exclusion.LOCKED_SPAM_OR_OFF_TOPIC),
    (
        "locked-off-topic",
        lambda d, e: d | {"locked": True, "activeLockReason": "OFF_TOPIC"},
        Exclusion.LOCKED_SPAM_OR_OFF_TOPIC,
    ),
    ("locked-resolved", lambda d, e: d | {"locked": True, "activeLockReason": "RESOLVED"}, None),
    (
        "locked-too-heated",
        lambda d, e: d | {"locked": True, "activeLockReason": "TOO_HEATED"},
        None,
    ),
]


@pytest.mark.parametrize(("mutate", "expected"), [r[1:] for r in ROWS], ids=[r[0] for r in ROWS])
def test_each_exclusion_from_a_case_that_fails_only_that_rule(end, mutate, expected):
    assert exclusion(mutate(base(end), end), end, ROSTER, BOTS) == expected


def test_the_exclusion_keys_are_the_five_plus_text_time_ones_in_order():
    assert [e.value for e in Exclusion] == [
        "no_current_answer",
        "null_actor_or_missing_timestamp",
        "answer_at_or_after_end",
        "answerer_or_chooser_not_on_roster",
        "question_author_on_roster_bot_or_deleted",
        "question_or_answer_after_end",
        "locked_spam_or_off_topic",
        "deleted_since_metadata",
        "answer_changed_since_metadata",
    ]


def test_a_case_failing_several_rules_counts_once_under_the_first_in_order(end):
    d = base(end)
    ladder = [
        (Exclusion.LOCKED_SPAM_OR_OFF_TOPIC, SPAM_LOCK),
        (Exclusion.QUESTION_OR_ANSWER_AFTER_END, {"lastEditedAt": iso(end)}),
        (Exclusion.QUESTION_AUTHOR_ON_ROSTER_BOT_OR_DELETED, {"author": None}),
        (Exclusion.ANSWERER_OR_CHOOSER_NOT_ON_ROSTER, {"answerChosenBy": user("o", 99)}),
        (Exclusion.ANSWER_AT_OR_AFTER_END, {"answerChosenAt": iso(end)}),
        (Exclusion.NULL_ACTOR_OR_MISSING_TIMESTAMP, {"answerChosenBy": None}),
        (Exclusion.NO_CURRENT_ANSWER, {"answer": None}),
    ]
    accumulated: dict = {}
    for expected, change in ladder:  # each step adds a failure that ranks earlier than the last
        accumulated |= change
        assert exclusion(d | accumulated, end, ROSTER, BOTS) == expected


def test_locked_false_with_a_lock_reason_aborts(end):
    assert exclusion(base(end), end, ROSTER, BOTS) is None  # unlocked with no reason is fine
    with pytest.raises(Aborted) as info:
        exclusion(base(end) | {"locked": False, "activeLockReason": "SPAM"}, end, ROSTER, BOTS)
    assert info.value.reason == Reason.METADATA_NODE_INVALID


# --- the answer tree (S2)


def _second_is_answer(d):
    comments = copy.deepcopy(d["comments"])
    comments[1]["isAnswer"] = True
    return d | {"comments": comments}


def _answer_only_among_replies(d):
    answer = d["comments"][0]
    nested = {k: answer[k] for k in ("id", "createdAt", "lastEditedAt", "author")}
    other = d["comments"][1] | {"replies": [nested]}
    return d | {"comments": [other]}


def _answer_twice(d):
    return d | {"comments": [d["comments"][0], d["comments"][0], d["comments"][1]]}


def _answer_in_a_comment_and_a_reply(d):
    nested = {k: d["comments"][0][k] for k in ("id", "createdAt", "lastEditedAt", "author")}
    return d | {"comments": [d["comments"][0], d["comments"][1] | {"replies": [nested]}]}


def _comment_field(d, **changes):
    return d | {"comments": [d["comments"][0] | changes, d["comments"][1]]}


TREE_ROWS = [
    ("answer-id-missing", lambda d: with_answer(d, id="DC_c99")),
    ("answer-twice-among-comments", _answer_twice),
    ("answer-only-among-replies", _answer_only_among_replies),
    ("answer-in-a-comment-and-a-reply", _answer_in_a_comment_and_a_reply),
    ("node-not-marked-answer", lambda d: _comment_field(d, isAnswer=False)),
    ("created-differs", lambda d: _comment_field(d, createdAt="2025-12-02T00:00:00Z")),
    ("edited-differs", lambda d: _comment_field(d, lastEditedAt="2025-12-02T00:00:00Z")),
    ("second-comment-is-answer", _second_is_answer),
    ("no-answer-but-a-comment-is", lambda d: d | {"answer": None}),
]


@pytest.mark.parametrize("mutate", [r[1] for r in TREE_ROWS], ids=[r[0] for r in TREE_ROWS])
def test_the_answer_must_appear_once_in_the_tree_as_recorded(end, mutate):
    assert check_answer_tree(base(end)) is None  # the negative control: the base tree passes
    with pytest.raises(Aborted) as info:
        check_answer_tree(mutate(base(end)))
    assert info.value.reason == Reason.METADATA_NODE_INVALID


def test_the_same_instant_in_another_format_still_matches(end):
    d = base(end)
    plus_zero = iso(end - DAY).replace("Z", "+00:00")
    assert check_answer_tree(with_answer(d, createdAt=plus_zero)) is None


def test_a_discussion_with_no_answer_and_no_marked_comment_passes(end):
    d = base(end)
    comments = [c | {"isAnswer": False} for c in d["comments"]]
    assert check_answer_tree(d | {"answer": None, "comments": comments}) is None


# --- the text plan


def planned(end: datetime):
    answer = comment(1, iso(end - DAY), user("maint-a", 11)) | {"isAnswer": True}
    kept = reply(10, iso(end - SECOND), user("u", 1))
    created_late = reply(11, iso(end), user("u", 1))
    edited_late = reply(12, iso(end - DAY), user("u", 1)) | {"lastEditedAt": iso(end)}
    nested = reply(13, iso(end - DAY), user("u", 1))
    top = comment(2, iso(end - DAY), user("u", 2), [kept, created_late, edited_late])
    under_answer = {**answer, "replies": [nested]}
    record = {k: answer[k] for k in ("id", "createdAt", "lastEditedAt", "author")}
    d = base(end) | {"comments": [under_answer, top], "answer": record}
    return d


def test_the_text_plan_holds_question_answer_and_passing_replies_only(end):
    d = planned(end)
    question, answer, replies, dropped = text_plan(d, end)
    assert question["id"] == d["id"] and answer["id"] == "DC_c1"
    assert [(node["id"], parent) for node, parent in replies] == [
        ("DC_r13", "DC_c1"),  # under the answer: its parent is the answer comment
        ("DC_c2", None),  # a top-level comment
        ("DC_r10", "DC_c2"),
    ]
    assert dropped == 2  # created at the end, and edited at the end
    assert all("DC_c1" != node["id"] for node, _ in replies)  # the answer is never a reply


def test_a_top_level_comment_failing_the_time_rule_is_dropped_and_counted(end):
    d = base(end)
    late = comment(5, iso(end), user("u", 2))
    _, _, replies, dropped = text_plan(d | {"comments": [*d["comments"], late]}, end)
    assert "DC_c5" not in [node["id"] for node, _ in replies] and dropped == 1


def test_a_failing_reply_never_excludes_its_case(end):
    assert exclusion(planned(end), end, ROSTER, BOTS) is None
