"""The authoritative corpus commit (pre-registration section 4), checked under both readings."""

from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from specwalk.attempts import Reason, Refused
from specwalk.clock import iso_z
from specwalk.github import GitHub

OWNER, NAME = "renovatebot", "renovate"
CUTOFF = datetime(2026, 6, 1, tzinfo=UTC)
PINNED_SHA = "6f9411c7d48238544861baca9b6b484d73899b39"
# shortcut: the server-side `since` filter only narrows paging; both readings re-check every
# date client-side, and a first-parent walk that leaves the fetched set refuses. Widen the
# margin if a run refuses with corpus_commit_not_found.
_HISTORY_SINCE = CUTOFF - timedelta(days=31)

# Only IDs, dates and parents: commit messages after the cutoff may quote holdout discussions.
_HEAD_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) { defaultBranchRef { target { oid } } }
}
"""
_HISTORY_QUERY = """
query($owner: String!, $name: String!, $oid: GitObjectID!, $since: GitTimestamp!, $after: String) {
  repository(owner: $owner, name: $name) {
    object(oid: $oid) {
      ... on Commit {
        history(first: 100, after: $after, since: $since) {
          pageInfo { hasNextPage endCursor }
          nodes { oid committedDate parents(first: 100) { nodes { oid } } }
        }
      }
    }
  }
}
"""


class Commit(NamedTuple):
    committed: datetime  # committer date, tz-aware
    parents: tuple[str, ...]  # in git order: parents[0] is the first parent


def first_parent_reading(commits: dict[str, Commit], head: str) -> str:
    """Walk parent 0 from the head to the first commit committed before the cutoff."""
    sha = head
    while sha in commits:
        commit = commits[sha]
        if commit.committed < CUTOFF:
            return sha
        if not commit.parents:
            break
        sha = commit.parents[0]
    raise Refused(Reason.CORPUS_COMMIT_NOT_FOUND)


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


def fetch_history(gh: GitHub) -> tuple[str, dict[str, Commit]]:
    """The default branch head and its history back to the paging margin, by SHA."""
    repo = {"owner": OWNER, "name": NAME}
    data = gh.graphql(_HEAD_QUERY, repo)["data"]
    head = data["repository"]["defaultBranchRef"]["target"]["oid"]
    commits: dict[str, Commit] = {}
    variables = {**repo, "oid": head, "since": iso_z(_HISTORY_SINCE), "after": None}
    while True:
        data = gh.graphql(_HISTORY_QUERY, variables)["data"]
        history = data["repository"]["object"]["history"]
        for node in history["nodes"]:
            parents = tuple(p["oid"] for p in node["parents"]["nodes"])
            commits[node["oid"]] = Commit(_committer_date(node["committedDate"]), parents)
        if not history["pageInfo"]["hasNextPage"]:
            return head, commits
        variables["after"] = history["pageInfo"]["endCursor"]


def check_corpus_commit(gh: GitHub) -> str:
    """Recompute both readings; refuse unless both equal the pinned SHA. Prints SHAs only."""
    head, commits = fetch_history(gh)
    first_parent, by_date = first_parent_reading(commits, head), date_reading(commits)
    print(f"first-parent reading: {first_parent}")
    print(f"date reading:         {by_date}")
    print(f"pinned:               {PINNED_SHA}")
    if first_parent != by_date:
        raise Refused(Reason.CORPUS_READINGS_DISAGREE)
    if first_parent != PINNED_SHA:
        raise Refused(Reason.CORPUS_NOT_PINNED)
    return first_parent


_OBJECT_QUERY = """
query($owner: String!, $name: String!, $expression: String!) {
  repository(owner: $owner, name: $name) {
    object(expression: $expression) {
      __typename
      ... on Blob { text isBinary isTruncated }
      ... on Tree { entries { name type } }
    }
  }
}
"""


def read_at_pinned(gh: GitHub, path: str) -> str | dict[str, str]:
    """A text file's content, or a directory's entry names and types, at the pinned commit only."""
    variables = {"owner": OWNER, "name": NAME, "expression": f"{PINNED_SHA}:{path}"}
    obj = gh.graphql(_OBJECT_QUERY, variables)["data"]["repository"]["object"]
    if obj is not None and obj["__typename"] == "Tree":
        return {entry["name"]: entry["type"] for entry in obj["entries"]}
    if obj is None or obj["__typename"] != "Blob" or obj["isTruncated"] or obj["text"] is None:
        raise ValueError("no complete text file or directory at the pinned commit")
    return obj["text"]
