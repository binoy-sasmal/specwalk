"""D1 probe: does a title-only edit move a discussion's `lastEditedAt` (milestone A1)?

Run by the owner, once, on a scratch repository of their own with Discussions enabled:

    uv run python scripts/probe_title_edit.py OWNER/SCRATCH-REPO

It creates one discussion with synthetic text, then reads its edit state three times:
after creation, after a title-only edit, and after a body-only edit (the positive control:
a body edit must move `lastEditedAt`, or the probe can't detect anything). `userContentEdits`
is read as `editedAt` only, never `diff`. The discussion is left in place.

This script sends mutations, so it is outside the `specwalk` package and its query registry
(ADR 0036): it calls `gh` directly and never touches renovatebot/renovate or this repository.
"""

import json
import subprocess
import sys
import time

_REFUSED_OWNERS = {"renovatebot"}
_REFUSED_REPOS = {"binoy-sasmal/specwalk"}
_PAUSE_SECONDS = 5  # apart, so each edit gets its own timestamp

_REPO_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    id
    hasDiscussionsEnabled
    discussionCategories(first: 25) { nodes { id } }
  }
}
"""
_CREATE = """
mutation($repo: ID!, $category: ID!, $title: String!, $body: String!) {
  createDiscussion(
    input: {repositoryId: $repo, categoryId: $category, title: $title, body: $body}
  ) { discussion { id url } }
}
"""
_EDIT_TITLE = """
mutation($id: ID!, $title: String!) {
  updateDiscussion(input: {discussionId: $id, title: $title}) { discussion { id } }
}
"""
_EDIT_BODY = """
mutation($id: ID!, $body: String!) {
  updateDiscussion(input: {discussionId: $id, body: $body}) { discussion { id } }
}
"""
_STATE = """
query($id: ID!) {
  node(id: $id) {
    ... on Discussion {
      title
      createdAt
      updatedAt
      lastEditedAt
      userContentEdits(first: 10) { totalCount nodes { editedAt } }
    }
  }
}
"""


def check_target(repo: str) -> tuple[str, str]:
    """(owner, name) of a scratch repository; refuses Renovate and this repository."""
    owner, _, name = repo.partition("/")
    if not owner or not name or "/" in name:
        raise SystemExit("usage: probe_title_edit.py OWNER/SCRATCH-REPO")
    if owner.lower() in _REFUSED_OWNERS or repo.lower() in _REFUSED_REPOS:
        raise SystemExit("refused: run the probe on a scratch repository only")
    return owner, name


def _graphql(query: str, variables: dict) -> dict:
    body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    result = subprocess.run(
        ["gh", "api", "graphql", "--input", "-"], input=body, capture_output=True, check=False
    )
    if result.returncode != 0:
        raise SystemExit(f"gh failed with exit status {result.returncode}")
    return json.loads(result.stdout.decode("utf-8"))["data"]


def _state(discussion_id: str) -> dict:
    node = _graphql(_STATE, {"id": discussion_id})["node"]
    edits = node["userContentEdits"]
    return {
        "title": node["title"],
        "createdAt": node["createdAt"],
        "updatedAt": node["updatedAt"],
        "lastEditedAt": node["lastEditedAt"],
        "userContentEdits.totalCount": edits["totalCount"],
        "userContentEdits.editedAt": [edit["editedAt"] for edit in edits["nodes"]],
    }


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        raise SystemExit("usage: probe_title_edit.py OWNER/SCRATCH-REPO")
    owner, name = check_target(argv[0])
    repo = _graphql(_REPO_QUERY, {"owner": owner, "name": name})["repository"]
    if not repo["hasDiscussionsEnabled"] or not repo["discussionCategories"]["nodes"]:
        raise SystemExit("refused: the scratch repository has no discussion category")
    created = _graphql(
        _CREATE,
        {
            "repo": repo["id"],
            "category": repo["discussionCategories"]["nodes"][0]["id"],
            "title": "probe: original title",
            "body": "probe: original body",
        },
    )["createDiscussion"]["discussion"]
    print(f"created {created['url']}")
    states = {"1 after creation": _state(created["id"])}
    time.sleep(_PAUSE_SECONDS)
    _graphql(_EDIT_TITLE, {"id": created["id"], "title": "probe: edited title"})
    states["2 after a title-only edit"] = _state(created["id"])
    time.sleep(_PAUSE_SECONDS)
    _graphql(_EDIT_BODY, {"id": created["id"], "body": "probe: edited body"})
    states["3 after a body-only edit (control)"] = _state(created["id"])
    print(json.dumps(states, indent=2))
    for line in summary(list(states.values())):
        print(line)
    return 0


def summary(states: list[dict]) -> list[str]:
    """Whether each edit moved lastEditedAt and the userContentEdits count, step to step."""
    created, titled, bodied = states
    lines = []
    for label, before, after in (
        ("title-only edit", created, titled),
        ("body-only edit (control)", titled, bodied),
    ):
        for key in ("lastEditedAt", "userContentEdits.totalCount"):
            lines.append(f"{label} moved {key}: {before[key] != after[key]}")
    return lines


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
