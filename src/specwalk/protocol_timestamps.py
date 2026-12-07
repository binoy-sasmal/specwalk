"""Protocol timestamps: the protocol-timestamp workflow's comments on this repository's issue #1.

Each comment records a commit, its workflow run and the SHA-256 of the protocol files. The
stage A summary lists every change of the pre-registration hash, starting with stage A (ADR-0014).
"""

import re
from datetime import datetime
from itertools import pairwise
from typing import Any, NamedTuple, NoReturn

from specwalk.attempts import Aborted, Detail, Reason, Refused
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
        nodes { author { login } createdAt body }
      }
    }
  }
}
"""
_FIELDS = {
    "commit": r"^- Commit: `([0-9a-f]{40})`$",
    "run_url": rf"^- Workflow run: (https://github\.com/{REPO_OWNER}/{REPO_NAME}/actions/runs/\d+)$",
    "started": r"^- Run started \(UTC\): (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)$",
    "prereg_sha256": r"^([0-9a-f]{64})  docs/pre-registration\.md$",
}


class Timestamp(NamedTuple):
    commit: str
    run_url: str
    started: str  # the runner's clock in the hash step, labelled "Run started" (ADR-0018)
    prereg_sha256: str
    created_at: str  # the comment's creation time, set by GitHub


def fetch_comments(gh: GitHub) -> list[dict[str, Any]]:
    """Every comment on issue #1: author login, creation time and body."""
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


def _parse(body: str, created_at: str) -> Timestamp:
    body = body.replace("\r\n", "\n")
    values = {}
    for name, pattern in _FIELDS.items():
        match = re.search(pattern, body, re.MULTILINE)
        if match is None:
            raise ValueError("protocol timestamp comment is missing a field")
        values[name] = match[1]
    return Timestamp(**values, created_at=created_at)


def protocol_timestamps(comments: list[dict[str, Any]]) -> list[Timestamp]:
    """The bot's timestamps at each change of the pre-registration hash, oldest first.

    Refuses unless the first is the stage A commit.
    """
    ours = [
        c
        for c in comments
        if (c.get("author") or {}).get("login") == BOT and c["body"].startswith(HEADER)
    ]
    ours.sort(key=lambda c: datetime.fromisoformat(c["createdAt"]))
    parsed = [_parse(c["body"], c["createdAt"]) for c in ours]
    if not any(t.commit == STAGE_A_COMMIT for t in parsed):
        raise Refused(Reason.TIMESTAMP_MISSING)
    kept: list[Timestamp] = []
    for timestamp in parsed:
        if not kept or timestamp.prereg_sha256 != kept[-1].prereg_sha256:
            kept.append(timestamp)
    if kept[0].commit != STAGE_A_COMMIT:
        raise Refused(Reason.TIMESTAMP_NOT_FIRST)
    return kept


def check_history(timestamps: list[Timestamp], history: list[tuple[str, str]]) -> None:
    """Refuses unless each run of one pre-registration hash on first-parent history has exactly
    one row, in order, for a commit in that run (ADR-0018).

    `history` is (commit, SHA-256) for each first-parent commit from stage A, oldest first.
    """
    run_of: dict[str, int] = {}
    digests: list[str] = []
    for commit, digest in history:
        if not digests or digest != digests[-1]:
            digests.append(digest)
        run_of[commit] = len(digests) - 1
    if any(row.commit not in run_of for row in timestamps):
        _mismatch(Detail.COMMIT_OUTSIDE_RUN)
    runs = [run_of[row.commit] for row in timestamps]
    if any(row.prereg_sha256 != digests[run] for row, run in zip(timestamps, runs, strict=True)):
        _mismatch(Detail.DIGEST_MISMATCH)
    pairs = list(pairwise(runs))
    if any(later < earlier for earlier, later in pairs):
        _mismatch(Detail.OUT_OF_ORDER)
    if any(later == earlier for earlier, later in pairs):
        _mismatch(Detail.EXTRA_ROW)
    if runs != list(range(len(digests))):
        _mismatch(Detail.MISSING_ROW)


def _mismatch(detail: Detail) -> NoReturn:
    raise Refused(Reason.TIMESTAMP_HISTORY_MISMATCH, detail)
