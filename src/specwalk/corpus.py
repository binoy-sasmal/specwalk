"""The authoritative corpus commit (pre-registration section 4), checked under both readings."""

import re
from datetime import UTC, datetime
from typing import NamedTuple

from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.github import GitHub
from specwalk.paging import next_cursor

OWNER, NAME = "renovatebot", "renovate"
_INCOMPLETE = Reason.CORPUS_HISTORY_INCOMPLETE
CUTOFF = datetime(2026, 6, 1, tzinfo=UTC)
PINNED_SHA = "6f9411c7d48238544861baca9b6b484d73899b39"
COMMIT_ID = "[0-9a-f]{40}"  # a full commit SHA; match the whole value, e.g. with re.fullmatch

# Full history with no date filter (ADR-0012), and only IDs, dates and parents: commit
# messages after the cutoff may quote holdout discussions.
_HEAD_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) { defaultBranchRef { target { oid } } }
}
"""
_HISTORY_QUERY = """
query($owner: String!, $name: String!, $oid: GitObjectID!, $after: String) {
  repository(owner: $owner, name: $name) {
    object(oid: $oid) {
      ... on Commit {
        history(first: 100, after: $after) {
          pageInfo { hasNextPage endCursor }
          nodes { oid committedDate parents(first: 100) { totalCount nodes { oid } } }
        }
      }
    }
  }
}
"""


class Commit(NamedTuple):
    committed: datetime  # committer date, tz-aware
    parents: tuple[str, ...]  # assumed git order, parents[0] first (ADR-0012)


def first_parent_reading(commits: dict[str, Commit], head: str) -> str:
    """Walk parent 0 from the head to the first commit committed before the cutoff."""
    sha = head
    while sha in commits:
        commit = commits[sha]
        if commit.committed < CUTOFF:
            return sha
        if not commit.parents:
            raise Refused(Reason.CORPUS_COMMIT_NOT_FOUND)
        sha = commit.parents[0]
    raise Aborted(_INCOMPLETE, Detail.HEAD_MISSING if sha == head else Detail.PARENT_MISSING)


def date_reading(commits: dict[str, Commit]) -> str:
    """The commit with the latest committer date before the cutoff; a tie refuses."""
    before = [(c.committed, sha) for sha, c in commits.items() if c.committed < CUTOFF]
    if not before:
        raise Refused(Reason.CORPUS_COMMIT_NOT_FOUND)
    latest = max(date for date, _ in before)
    shas = [sha for date, sha in before if date == latest]
    if len(shas) > 1:
        raise Refused(Reason.CORPUS_DATE_TIE)
    return shas[0]


def _committer_date(text: str) -> datetime:
    date = datetime.fromisoformat(text)
    if date.tzinfo is None:
        raise ValueError("committer date without an offset")
    return date


def fetch_head(gh: GitHub) -> str:
    """The default branch head's SHA, read once so paging can't mix two heads."""
    data = gh.graphql(_HEAD_QUERY, {"owner": OWNER, "name": NAME})["data"]
    return data["repository"]["defaultBranchRef"]["target"]["oid"]


def fetch_history(gh: GitHub, head: str) -> dict[str, Commit]:
    """The full history of `head`, by SHA; aborts on a truncated, conflicting or stuck page."""
    commits: dict[str, Commit] = {}
    cursors: set[str] = set()
    variables = {"owner": OWNER, "name": NAME, "oid": head, "after": None}
    while True:
        data = gh.graphql(_HISTORY_QUERY, variables)["data"]
        history = data["repository"]["object"]["history"]
        for node in history["nodes"]:
            parents = tuple(p["oid"] for p in node["parents"]["nodes"])
            total = node["parents"]["totalCount"]
            if type(total) is not int or total != len(parents):  # truncated or unreadable
                raise Aborted(_INCOMPLETE, Detail.PARENTS_TRUNCATED)
            commit = Commit(_committer_date(node["committedDate"]), parents)
            if commits.setdefault(node["oid"], commit) != commit:
                raise Aborted(_INCOMPLETE, Detail.DUPLICATE_CONFLICT)
        cursor, bad_pager = None, False  # a flag: a `None` cursor means the last page
        try:
            cursor = next_cursor(history.get("pageInfo"), cursors)
        except Aborted:  # the corpus keeps its own code (ADR-0016)
            bad_pager = True
        if bad_pager:  # raised outside the handler (ADR 0057)
            raise Aborted(_INCOMPLETE, Detail.BAD_PAGER)
        if cursor is None:
            return commits
        variables["after"] = cursor


def check_complete(commits: dict[str, Commit], head: str) -> None:
    """Abort unless the fetched history is exactly what the head reaches: no gaps, no extras."""
    reached: set[str] = set()
    pending = [head]
    while pending:
        sha = pending.pop()
        if sha in reached:
            continue
        if sha not in commits:
            raise Aborted(
                _INCOMPLETE, Detail.HEAD_MISSING if sha == head else Detail.PARENT_MISSING
            )
        reached.add(sha)
        pending.extend(commits[sha].parents)
    if reached != commits.keys():
        raise Aborted(_INCOMPLETE, Detail.UNREACHABLE_COMMIT)


def require_commit_id(sha: object) -> str:
    """The value, if it is a full commit ID; anything else aborts without showing it (ADR-0020)."""
    if not (type(sha) is str and re.fullmatch(COMMIT_ID, sha)):
        raise Aborted(Reason.COMMIT_ID_MALFORMED)
    return sha


def _print_commit_id(label: str, sha: object) -> None:
    """Print a commit ID only if it is one; anything else aborts without showing it (ADR-0020)."""
    print(f"{label:<22}{require_commit_id(sha)}")


def check_corpus_commit(gh: GitHub) -> str:
    """Recompute both readings; refuse unless both equal the pinned SHA. Prints SHAs only."""
    _print_commit_id("pinned:", PINNED_SHA)
    head = fetch_head(gh)
    _print_commit_id("default branch head:", head)
    commits = fetch_history(gh, head)
    check_complete(commits, head)
    first_parent = first_parent_reading(commits, head)
    _print_commit_id("first-parent reading:", first_parent)
    by_date = date_reading(commits)
    _print_commit_id("date reading:", by_date)
    if first_parent != by_date:
        raise Refused(Reason.CORPUS_READINGS_DISAGREE)
    if first_parent != PINNED_SHA:
        raise Refused(Reason.CORPUS_NOT_PINNED)
    return first_parent


# The repository is fixed in the document, and _read_object fixes the commit (ADR 0038).
_OBJECT_QUERY = f"""
query($expression: String!) {{
  repository(owner: "{OWNER}", name: "{NAME}") {{
    object(expression: $expression) {{
      __typename
      ... on Blob {{ text isTruncated }}
      ... on Tree {{ entries {{ name type }} }}
    }}
  }}
}}
"""


class UnpinnedExpression(Exception):
    """An object expression not at the pinned commit (ADR 0038). Deliberately no ValueError,
    which read_at_pinned raises for a missing file, so no missing-file handler can catch it."""

    def __init__(self) -> None:
        super().__init__("expression is not at the pinned commit")


def read_at_pinned(gh: GitHub, path: str) -> str | dict[str, str]:
    """A text file's content, or a directory's entry names and types, at the pinned commit only."""
    return _read_object(gh, f"{PINNED_SHA}:{path}")


def _read_object(gh: GitHub, expression: str) -> str | dict[str, str]:
    """The only sender of _OBJECT_QUERY: `<rev>:<path>` splits at the first colon, so the full
    pinned SHA and a colon fix the revision; `^`, `~` and short SHAs are refused."""
    if type(expression) is not str or not expression.startswith(f"{PINNED_SHA}:"):
        raise UnpinnedExpression
    obj = gh.graphql(_OBJECT_QUERY, {"expression": expression})["data"]["repository"]["object"]
    if obj is not None and obj["__typename"] == "Tree":
        return {entry["name"]: entry["type"] for entry in obj["entries"]}
    if obj is None or obj["__typename"] != "Blob" or obj["isTruncated"] or obj["text"] is None:
        raise ValueError("no complete text file or directory at the pinned commit")
    return obj["text"]
