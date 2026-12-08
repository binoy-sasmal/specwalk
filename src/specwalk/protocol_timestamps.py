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
from specwalk.github import GitHub
from specwalk.paging import next_cursor

REPO_OWNER, REPO_NAME, ISSUE = "binoy-sasmal", "specwalk", 1
STAGE_A_COMMIT = "a0198ed1919666e8b23adf21aefa257bc351a166"
BOT = "github-actions"  # the Actions bot's login as GraphQL reports it
HEADER = "**Protocol timestamp**"

_COMMENTS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      id
      comments(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { id author { login } createdAt body }
      }
    }
  }
}
"""
_FIELDS = {
    "commit": rf"^- Commit: `({COMMIT_ID})`$",
    "run_url": rf"^- Workflow run: (https://github\.com/{REPO_OWNER}/{REPO_NAME}/actions/runs/\d+)$",
    "started": r"^- Run started \(UTC\): (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)$",
}
_BLOCK = re.compile(r"^```\n(.*?)^```$", re.MULTILINE | re.DOTALL)
_HASH_LINE = re.compile(r"([0-9a-f]{64})  ([A-Za-z0-9._/-]+)")  # sha256sum's output (ADR-0024)
PREREG = "docs/pre-registration.md"


class Timestamp(NamedTuple):
    commit: str
    run_url: str
    started: str  # the runner's clock in the hash step, labelled "Run started" (ADR-0018)
    prereg_sha256: str
    created_at: str  # the comment's creation time, set by GitHub
    comment_id: str
    hashes: dict[str, str]  # every file in the comment's hash block: path -> SHA-256


def fetch_comments(gh: GitHub) -> list[dict[str, Any]]:
    """Every comment on issue #1: node ID, author login, creation time and body."""
    comments: list[dict[str, Any]] = []
    issue_ids: set[str] = set()
    cursors: set[str] = set()
    variables = {"owner": REPO_OWNER, "name": REPO_NAME, "number": ISSUE, "after": None}
    while True:
        issue = gh.graphql(_COMMENTS_QUERY, variables)["data"]["repository"]["issue"]
        issue_ids.add(issue["id"])
        if len(issue_ids) > 1:  # comments from two issues can't be combined
            raise Aborted(Reason.PAGER_INVALID, Detail.CONNECTION_CHANGED)
        comments += issue["comments"]["nodes"]
        cursor = next_cursor(issue["comments"].get("pageInfo"), cursors)
        if cursor is None:
            return comments
        variables["after"] = cursor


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
    values = {}
    for name, pattern in _FIELDS.items():
        match = re.search(pattern, body, re.MULTILINE)
        if match is None:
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
