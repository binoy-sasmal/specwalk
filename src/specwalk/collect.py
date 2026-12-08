"""Collector phase 1: development-window metadata and the bot list (ADR 0021, ADR 0028).

Metadata only: IDs, timestamps, category, lock state and actor identities. No title, body or body
variant is requested, and nothing read here is printed.
"""

import json
import re
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

from specwalk import paths
from specwalk.attempts import Aborted, Command, Reason, attempt
from specwalk.clock import Clock, iso_z, utc_now
from specwalk.corpus import CUTOFF, PINNED_SHA
from specwalk.frozen_setup import Phase, require_frozen
from specwalk.github import GitHub
from specwalk.manifests import shared_fields, write_atomic
from specwalk.paging import next_cursor
from specwalk.protocol_timestamps import fetch_comments
from specwalk.search import find_discussions
from specwalk.windows import WINDOWS, Span, contains
from specwalk.worktree import clean_head

WINDOW = "development"  # the bot list is built from this window only (ADR 0021)
PHASE_MANIFEST = "metadata-development.json"
# about-us.md at the corpus commit names no account as automation (pre-registration §16,
# 2026-12-07), checked by the author; a constant, so phase 1 reads no file text.
USER_ADDITIONS = {
    "path": "docs/usage/about-us.md",
    "corpus_sha": PINNED_SHA,
    "result": "none",
    "accounts": [],
}
_LOGIN = re.compile(r"[A-Za-z0-9-]+")  # the roster login pattern (ADR 0020)
MAX_PAGES = 100  # per connection: 10,000 comments, or replies to one comment (ADR 0028)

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
      comments(first: 100, after: $after) {{
        totalCount
        pageInfo {{ hasNextPage endCursor }}
        nodes {{
          id createdAt lastEditedAt isAnswer author {{ {_ACTOR} }}
          replies(first: 100) {{ {_REPLIES} }}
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


def _connection(value: object) -> dict:
    """A connection page with its count and nodes; aborts on any other shape."""
    if not (
        isinstance(value, dict)
        and type(value.get("totalCount")) is int
        and isinstance(value.get("nodes"), list)
    ):
        raise Aborted(Reason.METADATA_RESPONSE_INVALID)
    return value


def _page_through(first: object, more: Callable[[str], object]) -> list[dict]:
    """Every unique node of a connection; aborts unless their number equals its totalCount."""
    first = _connection(first)
    nodes: dict[str, dict] = {}
    cursors: set[str] = set()
    page, pages = first, 1
    while True:
        for node in page["nodes"]:
            if node and isinstance(node.get("id"), str):  # anything else: the count check fails
                nodes[node["id"]] = node
        cursor = next_cursor(page.get("pageInfo"), cursors)
        if cursor is None:
            break
        if pages >= MAX_PAGES:
            raise Aborted(Reason.METADATA_WORK_LIMIT)
        pages += 1
        page = _connection(more(cursor))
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
    if (first.get("category") or {}).get("id") != category_id:
        return None
    comments = _page_through(first.get("comments"), lambda c: discussion_page(c).get("comments"))
    for comment in comments:
        comment["replies"] = _page_through(
            comment.get("replies"), lambda c, i=comment["id"]: replies_page(i, c)
        )
    return first | {"comments": comments}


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
            moment = _moment(time)
            if not actor or actor.get("__typename") != "Bot" or moment is None or moment >= CUTOFF:
                continue
            login, key = actor.get("login"), actor.get("databaseId")
            if type(key) is not int or not isinstance(login, str) or not _LOGIN.fullmatch(login):
                raise Aborted(Reason.METADATA_ACTOR_INVALID)  # never shows the value
            bots[key] = login
    return sorted(
        ({"login": login, "database_id": key} for key, login in bots.items()),
        key=lambda bot: bot["login"],
    )


def _write_json(path: Path, value: object) -> None:
    write_atomic(path, json.dumps(value, indent=2, sort_keys=True) + "\n")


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
        gate = require_frozen(
            Phase.METADATA, fetch_comments(gh), manifests_dir
        )  # before any search
        identities = json.loads((manifests_dir / "identities.json").read_bytes())
        if identities.get("corpus_sha") != PINNED_SHA:  # frozen at stage A; no history re-fetch
            raise Aborted(Reason.IDENTITIES_CORPUS_MISMATCH)
        span = WINDOWS[WINDOW]
        found, slices = find_discussions(gh, span)
        kept = []
        for discussion_id in found:
            fetched = fetch_discussion(gh, discussion_id, span, identities["category_node_id"])
            if fetched is not None:
                kept.append(fetched)
        bots = bot_list(kept)
        run.counts = {
            "found": len(found),
            "out_of_category": len(found) - len(kept),
            "in_category": len(kept),
            "bots": len(bots),
        }
        raw_name = f"{WINDOW}-{run.id}.json"
        _write_json(paths.RAW_DIR / "metadata" / raw_name, kept)
        shared = shared_fields(clock, gh, specwalk_commit, identities["corpus_sha"])
        _write_json(
            manifests_dir / "bots.json", shared | {"bots": bots, "user_additions": USER_ADDITIONS}
        )
        _write_json(
            manifests_dir / PHASE_MANIFEST,
            shared
            | {
                "window": {"name": WINDOW, "start": iso_z(span[0]), "end": iso_z(span[1])},
                "gate": gate,
                "slices": slices,
                "counts": run.counts,
                "raw_file": raw_name,
            },
        )
    counts = run.counts
    print(
        f"phase 1 complete: {counts['found']} discussions found, "
        f"{counts['out_of_category']} outside the category, {counts['in_category']} kept, "
        f"{counts['bots']} bots"
    )
    print(
        f"next: commit manifests/bots.json and manifests/{PHASE_MANIFEST} and merge them to main; "
        "phase 2 refuses until bots.json is frozen"
    )
    return 0
