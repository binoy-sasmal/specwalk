"""Collector phase 1: development-window metadata and the bot list (ADR 0021, ADR 0028).

Metadata only: IDs, timestamps, category, lock state and actor identities. No title, body or body
variant is requested, and nothing read here is printed.
"""

import contextlib
import json
import re
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path

from specwalk import paths
from specwalk.attempts import (
    Aborted,
    Command,
    Detail,
    Reason,
    Refused,
    attempt,
    require_counts,
)
from specwalk.clock import Clock, iso_z, utc_now
from specwalk.corpus import CUTOFF, PINNED_SHA
from specwalk.frozen_setup import Phase, require_frozen
from specwalk.github import GitHub, _unique_pairs
from specwalk.listing import check_against_search, list_discussions, same_instant
from specwalk.manifests import shared_fields, write_atomic
from specwalk.paging import next_cursor
from specwalk.protocol_timestamps import fetch_comments
from specwalk.windows import WINDOWS, Span, contains
from specwalk.worktree import clean_head

WINDOW = "development"  # the bot list is built from this window only (ADR 0021)
PHASE_MANIFEST = "metadata-development.json"
# Reconciliation (ADR 0034, pre-registration section 16, 2026-12-09): exploration counted 631
# Request Help discussions in the development window through the listing
# (docs/exploration/2026-12-05-reference-project-selection.md, Renovate row). A listing that
# differs by more than 15 is refused, and its output isn't used until investigated.
EXPLORATION_DEVELOPMENT_COUNT = 631
RECONCILIATION_TOLERANCE = 15
# about-us.md at the corpus commit names no account as automation (pre-registration §16,
# 2026-12-07), checked by the author; a constant, so phase 1 reads no file text.
USER_ADDITIONS = {
    "path": "docs/usage/about-us.md",
    "corpus_sha": PINNED_SHA,
    "result": "none",
    "accounts": [],
}
# The roster login pattern (ADR 0020) with an optional literal `[bot]` suffix (ADR 0030).
_LOGIN = re.compile(r"[A-Za-z0-9-]+(?:\[bot\])?")
MAX_PAGES = 100  # per connection: 5,000 comments, or 20 + 99 × 100 = 9,920 replies (ADR 0033)

_ACTOR = "__typename login ... on User { databaseId } ... on Bot { databaseId }"
_REPLY = f"id createdAt lastEditedAt author {{ {_ACTOR} }}"
_REPLIES = f"totalCount pageInfo {{ hasNextPage endCursor }} nodes {{ {_REPLY} }}"
# Metadata only: no title, body or body variant (pre-registration section 16, 2026-12-07).
_DISCUSSION_QUERY = f"""
query($id: ID!, $after: String) {{
  node(id: $id) {{
    ... on Discussion {{
      id createdAt lastEditedAt category {{ id }} locked activeLockReason
      author {{ {_ACTOR} }}
      answer {{ id createdAt lastEditedAt author {{ {_ACTOR} }} }}
      answerChosenAt answerChosenBy {{ {_ACTOR} }}
      comments(first: 50, after: $after) {{
        totalCount
        pageInfo {{ hasNextPage endCursor }}
        nodes {{
          id createdAt lastEditedAt isAnswer author {{ {_ACTOR} }}
          replies(first: 20) {{ {_REPLIES} }}
        }}
      }}
    }}
  }}
}}
"""
_REPLIES_QUERY = f"""
query($id: ID!, $after: String) {{
  node(id: $id) {{
    ... on DiscussionComment {{ id replies(first: 100, after: $after) {{ {_REPLIES} }} }}
  }}
}}
"""


# The keys kept per level: exactly what the queries select, so the raw file has its own field
# boundary. Each is required; an explicit null is a value. Connections are paged separately.
_DISCUSSION_KEYS = (
    "id",
    "createdAt",
    "lastEditedAt",
    "category",
    "locked",
    "activeLockReason",
    "author",
    "answer",
    "answerChosenAt",
    "answerChosenBy",
)
_COMMENT_KEYS = ("id", "createdAt", "lastEditedAt", "isAnswer", "author")
_POST_KEYS = ("id", "createdAt", "lastEditedAt", "author")  # an answer or a reply
_LOCK_REASONS = ("OFF_TOPIC", "RESOLVED", "SPAM", "TOO_HEATED")  # the schema's LockReason enum


def _completion_line(counts: dict[str, int]) -> str:
    """The phase-1 completion line: counts only, each noun singular for 1 (ADR 0039)."""

    def n(count: int, noun: str) -> str:
        return f"{count} {noun}" + ("" if count == 1 else "s")

    return (
        f"phase 1 complete: {n(counts['listed'], 'discussion')} listed and kept, "
        f"{n(counts['bots'], 'bot')}, "
        f"{n(counts['search_in_category'], 'search hit')} confirmed in the listing"
    )


def _utc(value: object) -> bool:
    moment = _moment(value)
    return moment is not None and moment.utcoffset() == timedelta(0)


# Each kept scalar's type and nullability (ADR 0032): nothing else reaches the raw file.
_SCALARS: dict[str, Callable[[object], bool]] = {
    "createdAt": _utc,
    "lastEditedAt": lambda v: v is None or _utc(v),
    "answerChosenAt": lambda v: v is None or _utc(v),
    "locked": lambda v: type(v) is bool,
    "isAnswer": lambda v: type(v) is bool,
    "activeLockReason": lambda v: v is None or (isinstance(v, str) and v in _LOCK_REASONS),
}


def _fields(value: object, keys: tuple[str, ...], reason: Reason, optional=()) -> dict:
    """Only `keys` (each required) and any `optional` keys present; aborts if a key is missing."""
    if not isinstance(value, dict) or not all(key in value for key in keys):
        raise Aborted(reason)
    return {key: value[key] for key in (*keys, *optional) if key in value}


def _actor(value: object) -> dict | None:
    if value is None:
        return None
    # databaseId is selected on User and Bot only, so other actor types legitimately lack it.
    kept = _fields(value, ("__typename", "login"), Reason.METADATA_ACTOR_INVALID, ("databaseId",))
    key = kept.get("databaseId")
    if not (
        isinstance(kept["__typename"], str)
        and isinstance(kept["login"], str)
        and (key is None or type(key) is int)
    ):
        raise Aborted(Reason.METADATA_ACTOR_INVALID)
    return kept


def _authored(value: object, keys: tuple[str, ...], prefix: str) -> dict:
    """A node (discussion, answer, comment or reply) reduced to `keys`, its author to an actor.
    Its ID must carry `prefix` and every kept scalar must have its type."""
    kept = _fields(value, keys, Reason.METADATA_NODE_INVALID)
    if not _pinned(kept["id"], prefix) or not all(
        check(kept[key]) for key, check in _SCALARS.items() if key in kept
    ):
        raise Aborted(Reason.METADATA_NODE_INVALID)
    return kept | {"author": _actor(kept["author"])}


def _discussion(node: dict) -> dict:
    """A discussion's own fields, without its comments. A category without a well-formed ID is
    malformed, not a genuine category mismatch."""
    kept = _authored(node, _DISCUSSION_KEYS, "D_")
    category, answer = kept["category"], kept["answer"]
    if not (isinstance(category, dict) and _pinned(category.get("id"), "DIC_")):
        raise Aborted(Reason.METADATA_NODE_INVALID)
    return kept | {
        "category": {"id": category["id"]},
        "answer": None if answer is None else _authored(answer, _POST_KEYS, "DC_"),
        "answerChosenBy": _actor(kept["answerChosenBy"]),
    }


def _comment(node: dict) -> dict:
    return _authored(node, _COMMENT_KEYS, "DC_") | {"replies": node.get("replies")}  # paged next


def _reply(node: dict) -> dict:
    return _authored(node, _POST_KEYS, "DC_")


def _connection(value: object) -> dict:
    """A connection page with its count and nodes; aborts on any other shape."""
    if not (
        isinstance(value, dict)
        and type(value.get("totalCount")) is int
        and isinstance(value.get("nodes"), list)
    ):
        raise Aborted(Reason.METADATA_RESPONSE_INVALID)
    return value


def _page_through(
    first: object, more: Callable[[str], object], project: Callable[[dict], dict]
) -> list[dict]:
    """Every unique node of a connection, each reduced by `project`.

    Aborts unless every page reports the same totalCount and the unique nodes number exactly
    that, or if two records for one ID disagree on a kept field.
    """
    first = _connection(first)
    nodes: dict[str, dict] = {}
    cursors: set[str] = set()
    page, pages = first, 1
    while True:
        for node in page["nodes"]:
            if node and isinstance(node.get("id"), str):  # anything else: the count check fails
                kept = project(node)
                if nodes.setdefault(node["id"], kept) != kept:
                    raise Aborted(Reason.METADATA_ID_CONFLICT)
        cursor = next_cursor(page.get("pageInfo"), cursors)
        if cursor is None:
            break
        if pages >= MAX_PAGES:
            raise Aborted(Reason.METADATA_WORK_LIMIT)
        pages += 1
        page = _connection(more(cursor))
        if page["totalCount"] != first["totalCount"]:  # the connection changed mid-run
            raise Aborted(Reason.METADATA_INCOMPLETE)
    if len(nodes) != first["totalCount"]:
        raise Aborted(Reason.METADATA_INCOMPLETE)
    return list(nodes.values())


def _requested(response: object, node_id: str) -> dict:
    """The requested node; aborts on a malformed response, a null node, another type or ID."""
    data = response.get("data") if isinstance(response, dict) else None
    if not isinstance(data, dict) or "node" not in data:
        raise Aborted(Reason.METADATA_RESPONSE_INVALID)
    node = data["node"]
    if not isinstance(node, dict) or node.get("id") != node_id:
        raise Aborted(Reason.METADATA_NODE_INVALID)
    return node


def fetch_discussion(gh: GitHub, discussion_id: str, span: Span, category_id: str) -> dict | None:
    """One discussion's metadata with every comment and reply; None if outside the category.

    The window and category are checked on the first page, before anything is kept or paged.
    """

    def discussion_page(after: str | None) -> dict:
        variables = {"id": discussion_id, "after": after}
        node = _requested(gh.graphql(_DISCUSSION_QUERY, variables), discussion_id)
        created = _moment(node.get("createdAt"))
        if created is None:
            raise Aborted(Reason.METADATA_NODE_INVALID)
        if not contains(span, created):  # fetch by ID has no server-side date bound
            raise Aborted(Reason.METADATA_OUT_OF_WINDOW)
        return node

    def replies_page(comment_id: str, after: str) -> object:
        variables = {"id": comment_id, "after": after}
        return _requested(gh.graphql(_REPLIES_QUERY, variables), comment_id).get("replies")

    first = discussion_page(None)
    kept = _discussion(first)
    if kept["category"]["id"] != category_id:
        return None

    def later_comments(after: str) -> object:
        page = discussion_page(after)
        if _discussion(page) != kept:  # the discussion comes back on every comments page
            raise Aborted(Reason.METADATA_ID_CONFLICT)
        return page.get("comments")

    comments = _page_through(first.get("comments"), later_comments, _comment)
    for comment in comments:
        comment["replies"] = _page_through(
            comment["replies"], lambda c, i=comment["id"]: replies_page(i, c), _reply
        )
    return kept | {"comments": comments}


def _moment(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return moment if moment is not None and moment.utcoffset() is not None else None


def _actions(discussion: dict) -> Iterator[tuple[dict | None, object]]:
    """Every (actor, time) action of a discussion: question, comments, replies, answer, chooser."""
    yield discussion.get("author"), discussion.get("createdAt")
    answer = discussion.get("answer") or {}
    yield answer.get("author"), answer.get("createdAt")
    yield discussion.get("answerChosenBy"), discussion.get("answerChosenAt")
    for comment in discussion.get("comments", []):
        yield comment.get("author"), comment.get("createdAt")
        for reply in comment.get("replies", []):
            yield reply.get("author"), reply.get("createdAt")


def bot_list(discussions: list[dict]) -> list[dict]:
    """The Bot-typed actors, each counted only for an action dated before the cutoff."""
    bots: dict[int, str] = {}
    for discussion in discussions:
        for actor, time in _actions(discussion):
            if actor is None:  # an explicit null: a deleted account
                continue
            if not (isinstance(actor, dict) and isinstance(actor.get("__typename"), str)):
                raise Aborted(Reason.METADATA_ACTOR_INVALID)  # not silently a non-bot
            moment = _moment(time)
            if actor["__typename"] != "Bot" or moment is None or moment >= CUTOFF:
                continue
            login, key = actor.get("login"), actor.get("databaseId")
            if type(key) is not int or not isinstance(login, str) or not _LOGIN.fullmatch(login):
                raise Aborted(Reason.METADATA_ACTOR_INVALID)  # never shows the value
            if bots.setdefault(key, login) != login:  # one account, two logins
                raise Aborted(Reason.METADATA_ID_CONFLICT)
    return sorted(
        ({"login": login, "database_id": key} for key, login in bots.items()),
        key=lambda bot: bot["login"],
    )


def _pinned(value: object, prefix: str) -> bool:
    """A next-format node ID: its type prefix and more (legacy IDs are base64, ADR 0015)."""
    return isinstance(value, str) and value.startswith(prefix) and len(value) > len(prefix)


def _dump(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True) + "\n"


def _write_json(path: Path, value: object) -> None:
    write_atomic(path, _dump(value))


def _pinned_identities(verified: dict[str, bytes]) -> dict:
    """The frozen identities.json, from the bytes the gate verified (not a re-read): its corpus
    SHA must be the pinned one and its repository and category IDs next-format, so a bad ID can't
    pass as an empty run. A file that is not a JSON object aborts, as does a duplicate key: a later
    one would hide an earlier. The abort is raised outside the handler, since the parse error holds
    the input."""
    identities = None
    with contextlib.suppress(ValueError, RecursionError):
        identities = json.loads(verified["identities.json"], object_pairs_hook=_unique_pairs)
    if not isinstance(identities, dict):
        raise Aborted(Reason.IDENTITIES_MALFORMED)
    if identities.get("corpus_sha") != PINNED_SHA:  # frozen at stage A; no history re-fetch
        raise Aborted(Reason.IDENTITIES_CORPUS_MISMATCH)
    if not (
        _pinned(identities.get("repository_node_id"), "R_")
        and _pinned(identities.get("category_node_id"), "DIC_")
    ):
        raise Aborted(Reason.IDENTITIES_IDS_INVALID)
    return identities


def collect_metadata(
    gh: GitHub,
    clock: Clock = utc_now,
    manifests_dir: Path | None = None,
    code_state: Callable[[], str] = clean_head,
) -> int:
    """`specwalk collect metadata`: phase 1, then stop so the author can merge the bot list.

    The corpus SHA comes from the frozen identities.json, which stage A checked against history.
    """
    manifests_dir = paths.MANIFESTS_DIR if manifests_dir is None else manifests_dir
    log = manifests_dir / "attempts.jsonl"
    with attempt(log, clock, Command.COLLECT_METADATA, phase=Phase.METADATA, window=WINDOW) as run:
        specwalk_commit = code_state()
        gate, verified = require_frozen(
            Phase.METADATA, fetch_comments(gh), manifests_dir
        )  # before any listing
        identities = _pinned_identities(verified)  # before any listing
        span = WINDOWS[WINDOW]
        category_id = identities["category_node_id"]
        run.counts = {}  # a crossing records `crossed` here before it aborts (ADR 0034)
        listed, listing = list_discussions(gh, category_id, span, run.counts)
        search_check, search_in_category = check_against_search(
            gh, category_id, span, listed, run.counts
        )
        checked = {"search_in_category": search_in_category}  # recorded from here on (ADR 0037)
        if abs(len(listed) - EXPLORATION_DEVELOPMENT_COUNT) > RECONCILIATION_TOLERANCE:
            run.counts = {"listed": len(listed)} | checked  # the counts the refusal records
            raise Refused(Reason.LISTING_RECONCILIATION)
        kept = []
        run.counts = {"fetched": 0} | checked  # what an abort records; replaced by the final counts
        for discussion_id, listed_at in listed.items():
            fetched = fetch_discussion(gh, discussion_id, span, category_id)
            if fetched is None:  # moved out of the category since it was listed
                raise Aborted(Reason.LISTING_UNSTABLE, Detail.CATEGORY_CHANGED)
            if not same_instant(fetched["createdAt"], listed_at):
                raise Aborted(Reason.LISTING_UNSTABLE, Detail.TIME_MISMATCH)
            run.counts["fetched"] += 1  # fetched in full
            kept.append(fetched)
        bots = bot_list(kept)
        run.counts = {"listed": len(listed), "bots": len(bots)} | checked
        require_counts(Command.COLLECT_METADATA, run.counts)  # before any file is written (#85)
        # Provenance first: a failure here must leave no raw file behind (ADR 0030).
        shared = shared_fields(clock, gh, specwalk_commit, identities["corpus_sha"])
        shared["attempt"] = run.id  # binds both manifests and the raw file to this one attempt
        raw_name = f"{WINDOW}-{run.id}.json"
        _write_json(paths.RAW_DIR / "metadata" / raw_name, kept)
        _write_json(
            manifests_dir / "bots.json", shared | {"bots": bots, "user_additions": USER_ADDITIONS}
        )
        _write_json(
            manifests_dir / PHASE_MANIFEST,
            shared
            | {
                "window": {"name": WINDOW, "start": iso_z(span[0]), "end": iso_z(span[1])},
                "gate": gate,
                "listing": listing,
                "search_check": search_check,
                "counts": run.counts,
                "raw_file": raw_name,
            },
        )
    print(_completion_line(run.counts))
    print(
        f"next: commit manifests/bots.json and manifests/{PHASE_MANIFEST} and merge them to main, "
        "then run specwalk collect reserve; the reserve step and phase 2 refuse until bots.json "
        "is frozen"
    )
    return 0
