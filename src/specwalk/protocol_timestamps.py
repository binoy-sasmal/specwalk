"""Protocol timestamps: the protocol-timestamp workflow's comments on this repository's issue #1.

Each comment records a commit, its workflow run and the SHA-256 of the protocol files. The
stage A summary lists every change of the pre-registration hash, starting with stage A (ADR-0014).
"""

import re
from datetime import datetime
from typing import Any, NamedTuple

from specwalk.attempts import Reason, Refused
from specwalk.github import GitHub

REPO_OWNER, REPO_NAME, ISSUE = "binoy-sasmal", "specwalk", 1
STAGE_A_COMMIT = "a0198ed1919666e8b23adf21aefa257bc351a166"
BOT = "github-actions"  # the Actions bot's login as GraphQL reports it
HEADER = "**Protocol timestamp**"

_COMMENTS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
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
    started: str
    prereg_sha256: str


def fetch_comments(gh: GitHub) -> list[dict[str, Any]]:
    """Every comment on issue #1: author login, creation time and body."""
    comments: list[dict[str, Any]] = []
    variables = {"owner": REPO_OWNER, "name": REPO_NAME, "number": ISSUE, "after": None}
    while True:
        data = gh.graphql(_COMMENTS_QUERY, variables)["data"]
        page = data["repository"]["issue"]["comments"]
        comments += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return comments
        variables["after"] = page["pageInfo"]["endCursor"]


def _parse(body: str) -> Timestamp:
    body = body.replace("\r\n", "\n")
    values = {}
    for name, pattern in _FIELDS.items():
        match = re.search(pattern, body, re.MULTILINE)
        if match is None:
            raise ValueError("protocol timestamp comment is missing a field")
        values[name] = match[1]
    return Timestamp(**values)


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
    parsed = [_parse(c["body"]) for c in ours]
    if not any(t.commit == STAGE_A_COMMIT for t in parsed):
        raise Refused(Reason.TIMESTAMP_MISSING)
    kept: list[Timestamp] = []
    for timestamp in parsed:
        if not kept or timestamp.prereg_sha256 != kept[-1].prereg_sha256:
            kept.append(timestamp)
    if kept[0].commit != STAGE_A_COMMIT:
        raise Refused(Reason.TIMESTAMP_NOT_FIRST)
    return kept
