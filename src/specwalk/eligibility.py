"""Section 5 eligibility and the time rule, applied to phase 1's metadata records (ADR 0045).

Pure functions over the records `collect.fetch_discussion` keeps: no request, no file, no text.
Actors are matched by account type and ID, never by login (pre-registration section 4).
"""

import re
from collections.abc import Collection
from datetime import datetime
from enum import StrEnum
from typing import NamedTuple

from specwalk.attempts import Aborted, Detail, Reason
from specwalk.collect import _moment
from specwalk.listing import same_instant

_ROSTER_LOGIN = re.compile(r"[A-Za-z0-9-]+")  # ADR 0020: no `[bot]` suffix on a roster login
ROSTER_SIZE = 3  # the three-account roster (pre-registration section 16, 2026-12-06)


class Exclusion(StrEnum):
    """Why a case is left out; one per case, the first that applies, in this order (ADR 0045)."""

    NO_CURRENT_ANSWER = "no_current_answer"
    NULL_ACTOR_OR_MISSING_TIMESTAMP = "null_actor_or_missing_timestamp"
    ANSWER_AT_OR_AFTER_END = "answer_at_or_after_end"
    ANSWERER_OR_CHOOSER_NOT_ON_ROSTER = "answerer_or_chooser_not_on_roster"
    QUESTION_AUTHOR_ON_ROSTER_BOT_OR_DELETED = "question_author_on_roster_bot_or_deleted"
    QUESTION_OR_ANSWER_AFTER_END = "question_or_answer_after_end"
    LOCKED_SPAM_OR_OFF_TOPIC = "locked_spam_or_off_topic"
    DELETED_SINCE_METADATA = "deleted_since_metadata"  # text time only
    ANSWER_CHANGED_SINCE_METADATA = "answer_changed_since_metadata"  # text time only


def roster_ids(identities: object) -> frozenset[int]:
    """The roster's account IDs from the gate-verified identities.json (parsed). Aborts unless
    `roster` is a non-empty login -> positive int map of exactly three distinct accounts."""
    roster = identities.get("roster") if isinstance(identities, dict) else None
    if roster is None:
        raise Aborted(Reason.IDENTITIES_ROSTER_INVALID, Detail.ROSTER_MISSING)
    if not (
        isinstance(roster, dict)
        and roster
        and all(isinstance(login, str) and _ROSTER_LOGIN.fullmatch(login) for login in roster)
        and all(type(key) is int and key > 0 for key in roster.values())
    ):
        raise Aborted(Reason.IDENTITIES_ROSTER_INVALID, Detail.ROSTER_MALFORMED)
    ids = frozenset(roster.values())
    if len(ids) != len(roster):
        raise Aborted(Reason.IDENTITIES_ROSTER_INVALID, Detail.ROSTER_DUPLICATE_ID)
    if len(roster) != ROSTER_SIZE:
        raise Aborted(Reason.IDENTITIES_ROSTER_INVALID, Detail.ROSTER_SIZE)
    return ids


def is_bot(actor: dict | None, bot_ids: Collection[int]) -> bool:
    if actor is None:
        return False
    return (
        actor.get("__typename") == "Bot"
        or actor["login"].endswith("[bot]")
        or actor.get("databaseId") in bot_ids
    )


def on_roster(actor: dict | None, ids: Collection[int]) -> bool:
    """A User whose account ID is on the roster; a login is never matched."""
    return (
        actor is not None and actor.get("__typename") == "User" and actor.get("databaseId") in ids
    )


def deleted(actor: dict | None) -> bool:
    return actor is None or actor["login"] == "ghost"


def _time(value: object) -> datetime:
    moment = _moment(value)
    if moment is None:  # naive, unparseable or missing: the edit state can't be read (O7)
        raise Aborted(Reason.METADATA_NODE_INVALID)
    return moment


def passes_time_rule(node: dict, end: datetime) -> bool:
    """Created before `end`, and `lastEditedAt` absent or before `end` (pre-registration section 5).
    Aborts on a time it can't read, rather than counting the node out."""
    created = _time(node.get("createdAt"))
    edited = node.get("lastEditedAt")
    edited_before = edited is None or _time(edited) < end  # read even when created fails
    return created < end and edited_before


def check_answer_tree(discussion: dict) -> None:
    """Aborts with `metadata_node_invalid` unless the chosen answer is one top-level comment,
    marked `isAnswer`, with the answer record's times, and no other comment is marked.

    A reply carries no `isAnswer` (phase 1 doesn't select it), so an answer found only among
    replies fails here, and so does an ID that appears twice."""
    answer = discussion["answer"]
    comments = discussion["comments"]
    marked = [c["id"] for c in comments if c["isAnswer"]]
    if answer is None:
        if marked:
            raise Aborted(Reason.METADATA_NODE_INVALID)
        return
    seen = [c for c in comments if c["id"] == answer["id"]]
    seen += [r for c in comments for r in c["replies"] if r["id"] == answer["id"]]
    if len(seen) != 1 or seen[0] not in comments:
        raise Aborted(Reason.METADATA_NODE_INVALID)
    node = seen[0]
    same_edit = (node["lastEditedAt"] is None and answer["lastEditedAt"] is None) or same_instant(
        node["lastEditedAt"], answer["lastEditedAt"]
    )
    if (
        not node["isAnswer"]
        or marked != [answer["id"]]
        or not same_instant(node["createdAt"], answer["createdAt"])
        or not same_edit
    ):
        raise Aborted(Reason.METADATA_NODE_INVALID)


def exclusion(
    discussion: dict, end: datetime, roster: Collection[int], bots: Collection[int]
) -> Exclusion | None:
    """The first rule the case fails, in `Exclusion` order; None if it is eligible."""
    if discussion["locked"] is False and discussion["activeLockReason"] is not None:
        raise Aborted(Reason.METADATA_NODE_INVALID)
    answer = discussion["answer"]
    if answer is None:
        return Exclusion.NO_CURRENT_ANSWER
    chooser, chosen_at = discussion["answerChosenBy"], discussion["answerChosenAt"]
    if answer["author"] is None or chooser is None or chosen_at is None:
        return Exclusion.NULL_ACTOR_OR_MISSING_TIMESTAMP
    if _time(answer["createdAt"]) >= end or _time(chosen_at) >= end:
        return Exclusion.ANSWER_AT_OR_AFTER_END
    if not (on_roster(answer["author"], roster) and on_roster(chooser, roster)):
        return Exclusion.ANSWERER_OR_CHOOSER_NOT_ON_ROSTER
    author = discussion["author"]
    if deleted(author) or is_bot(author, bots) or on_roster(author, roster):
        return Exclusion.QUESTION_AUTHOR_ON_ROSTER_BOT_OR_DELETED
    if not (passes_time_rule(discussion, end) and passes_time_rule(answer, end)):
        return Exclusion.QUESTION_OR_ANSWER_AFTER_END
    if discussion["locked"] and discussion["activeLockReason"] in ("SPAM", "OFF_TOPIC"):
        return Exclusion.LOCKED_SPAM_OR_OFF_TOPIC
    return None


class Plan(NamedTuple):
    question: dict
    answer: dict
    replies: list[tuple[dict, str | None]]  # (node, parent comment ID or None), in phase 1's order
    dropped: int  # replies that fail the time rule


def text_plan(discussion: dict, end: datetime) -> Plan:
    """What text to fetch for an eligible case: the question, the answer, and every other comment
    and nested reply that passes the time rule, each comment followed by its replies (O6)."""
    answer_id = discussion["answer"]["id"]
    replies: list[tuple[dict, str | None]] = []
    dropped = 0

    def consider(node: dict, parent: str | None) -> None:
        nonlocal dropped
        if passes_time_rule(node, end):
            replies.append((node, parent))
        else:
            dropped += 1

    for comment in discussion["comments"]:
        if comment["id"] != answer_id:
            consider(comment, None)
        for reply in comment["replies"]:
            consider(reply, comment["id"])
    return Plan(discussion, discussion["answer"], replies, dropped)
