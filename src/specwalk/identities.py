"""Identities that pin the reference case (pre-registration section 4, ADR-0014)."""

import re

from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.corpus import NAME, OWNER
from specwalk.github import GitHub
from specwalk.paging import next_cursor

CATEGORY = "Request Help"
ROSTER_HEADING = "### Maintainers"

_CATEGORIES_QUERY = """
query($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    id
    discussionCategories(first: 100, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes { id name }
    }
  }
}
"""


def fetch_repository_and_category(gh: GitHub) -> tuple[str, str]:
    """The repository node ID and the node ID of the one category named exactly `CATEGORY`."""
    matches: list[str] = []
    repository_ids: set[str] = set()
    cursors: set[str] = set()
    variables = {"owner": OWNER, "name": NAME, "after": None}
    while True:
        repository = gh.graphql(_CATEGORIES_QUERY, variables)["data"]["repository"]
        repository_ids.add(repository["id"])
        if len(repository_ids) > 1:  # matches from two repositories can't be combined
            raise Aborted(Reason.PAGER_INVALID, Detail.CONNECTION_CHANGED)
        categories = repository["discussionCategories"]
        matches += [node["id"] for node in categories["nodes"] if node["name"] == CATEGORY]
        cursor = next_cursor(categories.get("pageInfo"), cursors)
        if cursor is None:
            break
        variables["after"] = cursor
    repository_id: str = repository["id"]  # the same on every page
    if len(matches) != 1:
        raise Refused(Reason.CATEGORY_NOT_UNIQUE)
    # Next-format IDs carry their type prefix; legacy IDs are base64, which has no "_" (ADR 0015).
    # shortcut: any unprefixed ID is refused as legacy, deferred by ADR 0032; split it if rerun.
    if not (repository_id.startswith("R_") and matches[0].startswith("DIC_")):
        raise Refused(Reason.LEGACY_NODE_ID)
    return repository_id, matches[0]


# CommonMark: up to 3 spaces of indent; 4 or more makes a code block.
_HEADING = re.compile(r" {0,3}(?P<hashes>#{1,6})(?:[ \t]|$)")
_BREAK = re.compile(r" {0,3}[-=_*]{3,}\s*")  # setext underline or thematic break
_LIST_ITEM = re.compile(r"\s*([-*+]|\d+[.)])(\s|$)")
_LOGIN = "[A-Za-z0-9-]+"
_MEMBER = re.compile(rf"- \[@(?P<display>{_LOGIN})\]\(https://github\.com/(?P<login>{_LOGIN})\)")


_OWNER_QUERY = """
query($login: String!) {
  repositoryOwner(login: $login) { __typename ... on User { databaseId } }
}
"""


def resolve_roster(gh: GitHub, logins: list[str]) -> dict[str, int]:
    """Each login's GitHub account ID; refuses, naming them, if any is not exactly one user.

    Aborts, naming none, if any login fails the roster login pattern.
    """
    # Only a login that fits the roster pattern is ever queried or printed (ADR-0020).
    if not all(type(login) is str and re.fullmatch(_LOGIN, login) for login in logins):
        raise Aborted(Reason.ROSTER_LOGIN_MALFORMED)
    # repositoryOwner returns null for an unknown login instead of a GraphQL error.
    roster: dict[str, int] = {}
    unresolved: list[str] = []
    for login in logins:
        owner = gh.graphql(_OWNER_QUERY, {"login": login})["data"]["repositoryOwner"]
        if owner and owner["__typename"] == "User" and type(owner.get("databaseId")) is int:
            roster[login] = owner["databaseId"]
        else:
            unresolved.append(login)
    for login in unresolved:
        print(f"unresolved roster login: {login}")
    if unresolved:
        raise Refused(Reason.ROSTER_UNRESOLVED)
    return roster


def parse_roster(markdown: str) -> list[str]:
    """Logins listed under the one `### Maintainers` heading, in order, without repeats."""
    lines = markdown.splitlines()
    starts = [
        i for i, line in enumerate(lines) if _HEADING.match(line) and line.strip() == ROSTER_HEADING
    ]
    if len(starts) != 1:
        raise Refused(Reason.ROSTER_NOT_FOUND)
    logins: list[str] = []
    for line in lines[starts[0] + 1 :]:
        heading = _HEADING.match(line)
        if heading and len(heading["hashes"]) <= 3:
            break
        if heading or _BREAK.fullmatch(line):  # a sub-section or break we can't place
            raise Refused(Reason.ROSTER_UNPARSEABLE)
        if not _LIST_ITEM.match(line):
            continue
        member = _MEMBER.fullmatch(line.rstrip())
        # A list item we can't read would silently shorten the roster.
        if member is None or member["display"].lower() != member["login"].lower():
            raise Refused(Reason.ROSTER_UNPARSEABLE)
        if member["login"].lower() not in (login.lower() for login in logins):  # ignore case
            logins.append(member["login"])
    if not logins:
        raise Refused(Reason.ROSTER_NOT_FOUND)
    return logins
