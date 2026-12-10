"""Protocol timestamps: the protocol-timestamp workflow's comments on this repository's issue #1.

Each comment records a commit, its workflow run and the SHA-256 of the protocol files. The
stage A summary lists every change of the pre-registration hash, starting with stage A (ADR-0014).
"""

import re
from datetime import datetime
from itertools import pairwise
from typing import Any, NamedTuple, NoReturn

from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.corpus import COMMIT_ID
from specwalk.github import GitHub, is_legacy_id
from specwalk.paging import next_cursor

REPO_OWNER, REPO_NAME, ISSUE = "binoy-sasmal", "specwalk", 1
STAGE_A_COMMIT = "a0198ed1919666e8b23adf21aefa257bc351a166"
BOT = "github-actions"  # the Actions bot's login as GraphQL reports it
HEADER = "**Protocol timestamp**"

# This repository's issue #1 is fixed in the document (ADR 0038).
_COMMENTS_QUERY = f"""
query($after: String) {{
  repository(owner: "{REPO_OWNER}", name: "{REPO_NAME}") {{
    issue(number: {ISSUE}) {{
      id
      comments(first: 100, after: $after) {{
        totalCount
        pageInfo {{ hasNextPage endCursor }}
        nodes {{ id author {{ login }} createdAt body }}
      }}
    }}
  }}
}}
"""
# Each field: its line's label, then the pattern the rest of that one line must match.
_FIELDS = {
    "commit": ("- Commit:", rf" `({COMMIT_ID})`"),
    "run_url": (
        "- Workflow run:",
        rf" (https://github\.com/{REPO_OWNER}/{REPO_NAME}/actions/runs/\d+)",
    ),
    "started": ("- Run started (UTC):", r" (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)"),
}
_BLOCK = re.compile(r"^```\n(.*?)^```$", re.MULTILINE | re.DOTALL)
_HASH_LINE = re.compile(r"([0-9a-f]{64})  ([A-Za-z0-9._/-]+)")  # sha256sum's output (ADR-0024)
PREREG = "docs/pre-registration.md"
MAX_PAGES = 10  # 1,000 comments; issue #1 gets one per protocol-timestamp run (ADR 0031)


class Timestamp(NamedTuple):
    commit: str
    run_url: str
    started: str  # the runner's clock in the hash step, labelled "Run started" (ADR-0018)
    prereg_sha256: str
    created_at: str  # the comment's creation time, set by GitHub
    comment_id: str
    hashes: dict[str, str]  # every file in the comment's hash block: path -> SHA-256


def fetch_comments(gh: GitHub) -> list[dict[str, Any]]:
    """Every comment on issue #1: node ID, author login, creation time and body.

    Aborts unless every page reports the first page's totalCount and the comments are exactly
    that many distinct IDs (ADR 0031).
    """
    comments: list[dict[str, Any]] = []
    issue_ids: set[str] = set()
    cursors: set[str] = set()
    variables: dict[str, Any] = {"after": None}
    total, pages = None, 0
    while True:
        pages += 1
        issue = gh.graphql(_COMMENTS_QUERY, variables)["data"]["repository"]["issue"]
        issue_ids.add(issue["id"])
        if len(issue_ids) > 1:  # comments from two issues can't be combined
            raise Aborted(Reason.PAGER_INVALID, Detail.CONNECTION_CHANGED)
        connection = issue["comments"]
        count = connection.get("totalCount")
        if type(count) is not int or count < 0:  # on every page: 2.0 or True would compare equal
            raise Aborted(Reason.TIMESTAMPS_INCOMPLETE)
        if pages == 1:
            total = count
        elif count != total:  # the issue changed mid-run
            raise Aborted(Reason.PAGER_INVALID, Detail.COUNT_CHANGED)
        comments += connection["nodes"]
        cursor = next_cursor(connection.get("pageInfo"), cursors)
        if cursor is None:
            break
        if pages >= MAX_PAGES:
            raise Aborted(Reason.TIMESTAMPS_WORK_LIMIT)
        variables["after"] = cursor
    if not all(_well_formed(c) for c in comments):  # before any filter can skip one
        raise Aborted(Reason.TIMESTAMPS_INCOMPLETE)
    ids = {c["id"] for c in comments}
    if len(comments) != total or len(ids) != total:
        raise Aborted(Reason.TIMESTAMPS_INCOMPLETE)
    return comments


def _well_formed(comment: object) -> bool:
    """Every selected field present and typed: an `IC_` or legacy ID, an author that is an
    explicit null or has a string login, a string body and an offset-aware creation time.
    The legacy refusal is the gate's, for the comments it cites (ADR 0032)."""
    if not (isinstance(comment, dict) and "author" in comment):
        return False
    author, comment_id, created = comment["author"], comment.get("id"), comment.get("createdAt")
    try:
        moment = datetime.fromisoformat(created) if isinstance(created, str) else None
    except ValueError:
        moment = None
    return (
        isinstance(comment_id, str)
        and ((comment_id.startswith("IC_") and len(comment_id) > 3) or is_legacy_id(comment_id))
        and (author is None or (isinstance(author, dict) and isinstance(author.get("login"), str)))
        and isinstance(comment.get("body"), str)
        and moment is not None
        and moment.utcoffset() is not None
    )


def _hashes(body: str) -> dict[str, str]:
    """The one fenced block's hash lines; any other block shape or line is an error (ADR-0024)."""
    blocks = _BLOCK.findall(body)
    if len(blocks) != 1:
        raise ValueError("protocol timestamp comment needs exactly one hash block")
    hashes: dict[str, str] = {}
    for line in blocks[0].splitlines():
        match = _HASH_LINE.fullmatch(line)
        if match is None or match[2] in hashes:
            raise ValueError("protocol timestamp comment has a malformed hash line")
        hashes[match[2]] = match[1]
    return hashes


def _parse(comment: dict[str, Any]) -> Timestamp:
    body = comment["body"].replace("\r\n", "\n")
    lines = body.split("\n")
    values = {}
    for name, (label, pattern) in _FIELDS.items():
        found = [line.removeprefix(label) for line in lines if line.startswith(label)]
        match = re.fullmatch(pattern, found[0]) if len(found) == 1 else None
        if match is None:  # missing, malformed or repeated (ADR 0031)
            raise ValueError("protocol timestamp comment is missing a field")
        values[name] = match[1]
    hashes = _hashes(body)
    comment_id = comment.get("id")
    if PREREG not in hashes or not isinstance(comment_id, str):
        raise ValueError("protocol timestamp comment is missing a field")
    return Timestamp(
        **values,
        prereg_sha256=hashes[PREREG],
        created_at=comment["createdAt"],
        comment_id=comment_id,
        hashes=hashes,
    )


def counted_timestamps(comments: list[dict[str, Any]]) -> list[Timestamp]:
    """Every counted comment's timestamp: the bot's, with the header, in creation order."""
    ours = [
        c
        for c in comments
        if (c.get("author") or {}).get("login") == BOT and c["body"].startswith(HEADER)
    ]
    ours.sort(key=lambda c: datetime.fromisoformat(c["createdAt"]))
    return [_parse(c) for c in ours]


def _changes(counted: list[Timestamp]) -> list[Timestamp]:
    """The timestamps where the pre-registration hash differs from the one before."""
    kept: list[Timestamp] = []
    for timestamp in counted:
        if not kept or timestamp.prereg_sha256 != kept[-1].prereg_sha256:
            kept.append(timestamp)
    return kept


def protocol_timestamps(comments: list[dict[str, Any]]) -> list[Timestamp]:
    """The bot's timestamps at each change of the pre-registration hash, oldest first.

    Refuses unless the first is the stage A commit.
    """
    counted = counted_timestamps(comments)
    if not any(t.commit == STAGE_A_COMMIT for t in counted):
        raise Refused(Reason.TIMESTAMP_MISSING)
    kept = _changes(counted)
    if kept[0].commit != STAGE_A_COMMIT:
        raise Refused(Reason.TIMESTAMP_NOT_FIRST)
    return kept


def check_history(counted: list[Timestamp], history: list[tuple[str, str]]) -> None:
    """Refuses unless every counted timestamp agrees with first-parent history and the changes
    give exactly one row per protocol state, in order (ADR-0018, ADR-0022).

    `history` is (commit, SHA-256) for each first-parent commit from stage A, oldest first.
    """
    position: dict[str, int] = {}
    state_of: dict[str, int] = {}
    digests: list[str] = []  # one per protocol state
    for index, (commit, digest) in enumerate(history):
        if not digests or digest != digests[-1]:
            digests.append(digest)
        position[commit], state_of[commit] = index, len(digests) - 1
    if any(t.commit not in position for t in counted):
        _mismatch(Detail.COMMIT_OUTSIDE_RUN)
    if any(t.prereg_sha256 != digests[state_of[t.commit]] for t in counted):
        _mismatch(Detail.DIGEST_MISMATCH)
    # Within one protocol state any commit order is allowed: runs can start late (ADR-0022).
    if any(later < earlier for earlier, later in pairwise(state_of[t.commit] for t in counted)):
        _mismatch(Detail.OUT_OF_ORDER)
    states = [state_of[row.commit] for row in _changes(counted)]
    # A guard only: after the checks above, adjacent rows differ in hash, so never in state.
    if any(later == earlier for earlier, later in pairwise(states)):
        _mismatch(Detail.EXTRA_ROW)
    if states != list(range(len(digests))):
        _mismatch(Detail.MISSING_ROW)


def _mismatch(detail: Detail) -> NoReturn:
    raise Refused(Reason.TIMESTAMP_HISTORY_MISMATCH, detail)
