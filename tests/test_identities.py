import pytest
from conftest import assert_no_sentinel

from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.github import FakeGitHub
from specwalk.identities import fetch_repository_and_category, parse_roster, resolve_roster

OWNERS = {
    "alpha-one": {"__typename": "User", "databaseId": 101},
    "Beta2": {"__typename": "User", "databaseId": 202},
    "an-org": {"__typename": "Organization"},
}


def owners_fake() -> FakeGitHub:
    def respond(request):
        return {"data": {"repositoryOwner": OWNERS.get(request.variables["login"])}}

    return FakeGitHub(respond)


def test_roster_logins_resolve_to_account_ids():
    gh = owners_fake()

    assert resolve_roster(gh, ["alpha-one", "Beta2"]) == {"alpha-one": 101, "Beta2": 202}
    assert [r.variables for r in gh.requests] == [{"login": "alpha-one"}, {"login": "Beta2"}]


def test_roster_refuses_and_names_every_login_that_is_not_one_user(capsys):
    with pytest.raises(Refused) as info:
        resolve_roster(owners_fake(), ["alpha-one", "gone-user", "an-org"])

    assert info.value.reason == Reason.ROSTER_UNRESOLVED
    out = capsys.readouterr().out
    assert "gone-user" in out and "an-org" in out and "alpha-one" not in out


WORD = "SENTINEL_33"  # one word that fails the login pattern


@pytest.mark.parametrize(
    "bad", [WORD, "alpha-one\n", "", "a b", None], ids=["word", "newline", "empty", "space", "null"]
)
def test_roster_aborts_on_a_malformed_login_before_any_query(capsys, bad):
    gh = owners_fake()

    with pytest.raises(Aborted) as info:
        resolve_roster(gh, ["alpha-one", bad, "gone-user"])

    assert (info.value.reason, gh.requests) == (Reason.ROSTER_LOGIN_MALFORMED, [])
    assert_no_sentinel(WORD, exc=info.value, capsys=capsys)


def categories_fake(
    *pages: list[str], repository_id="R_repo", category_prefix="DIC_"
) -> FakeGitHub:
    """Serves the repository ID and the given category names, one list per page."""

    def respond(request):
        assert request.variables["owner"] == "renovatebot"
        index = int(request.variables["after"] or 0)
        nodes = [
            {"id": f"{category_prefix}{index}_{n}", "name": name}
            for n, name in enumerate(pages[index])
        ]
        info = {"hasNextPage": index + 1 < len(pages), "endCursor": str(index + 1)}
        categories = {"pageInfo": info, "nodes": nodes}
        return {"data": {"repository": {"id": repository_id, "discussionCategories": categories}}}

    return FakeGitHub(respond)


@pytest.mark.parametrize(
    ("repository_id", "category_prefix"),
    [
        ("MDEwOlJlcG9zaXRvcnkx", "DIC_"),  # legacy repository ID
        ("R_repo", "MDE4OkRpc2N1c3Npb25DYXRlZ29yeT"),  # legacy category ID
        ("DIC_wrongtype", "DIC_"),  # next format, but not a repository
        ("R_repo", "R_"),  # next format, but not a discussion category
    ],
    ids=["legacy-repository", "legacy-category", "repository-wrong-type", "category-wrong-type"],
)
def test_refuses_a_node_id_that_is_not_next_format(repository_id, category_prefix):
    gh = categories_fake(
        ["Request Help"], repository_id=repository_id, category_prefix=category_prefix
    )
    with pytest.raises(Refused) as info:
        fetch_repository_and_category(gh)
    assert info.value.reason == Reason.LEGACY_NODE_ID


def test_category_is_found_across_pages():
    gh = categories_fake(["Announcements", "Ideas"], ["request help", "Request Help"])

    assert fetch_repository_and_category(gh) == ("R_repo", "DIC_1_1")
    assert len(gh.requests) == 2


@pytest.mark.parametrize(
    "pages",
    [
        [["Ideas"], ["request help"]],
        [["Request Help", "Ideas"], ["Request Help"]],
    ],
    ids=["none", "two"],
)
def test_category_refuses_unless_exactly_one_matches(pages):
    with pytest.raises(Refused) as info:
        fetch_repository_and_category(categories_fake(*pages))
    assert info.value.reason == Reason.CATEGORY_NOT_UNIQUE


def raw_categories_fake(
    *pages: tuple[object, object, object], afters: list | None = None
) -> FakeGitHub:
    """Serves (repository ID, hasNextPage, endCursor) pages in call order, whatever the cursor."""

    def respond(request):
        if len(gh.requests) > len(pages):
            raise AssertionError("paged past the last page")
        if afters is not None:  # recorded now: the variables dict is reused across calls
            afters.append(request.variables["after"])
        repository_id, has_next, cursor = pages[len(gh.requests) - 1]
        nodes = [{"id": f"DIC_{len(gh.requests)}", "name": "Request Help"}] if not has_next else []
        info = {"hasNextPage": has_next, "endCursor": cursor}
        categories = {"pageInfo": info, "nodes": nodes}
        return {"data": {"repository": {"id": repository_id, "discussionCategories": categories}}}

    gh = FakeGitHub(respond)
    return gh


def assert_category_aborts(gh: FakeGitHub, detail: Detail) -> None:
    with pytest.raises(Aborted) as info:
        fetch_repository_and_category(gh)
    assert (info.value.reason, info.value.detail) == (Reason.PAGER_INVALID, detail)


@pytest.mark.parametrize("has_next", [None, "true", 1], ids=["null", "string", "int"])
def test_category_pager_aborts_unless_has_next_page_is_a_boolean(has_next):
    gh = raw_categories_fake(("R_repo", has_next, "c1"), ("R_repo", False, None))
    assert_category_aborts(gh, Detail.BAD_HAS_NEXT_PAGE)


@pytest.mark.parametrize("cursor", [None, "", 7], ids=["null", "empty", "not-a-string"])
def test_category_pager_aborts_on_a_missing_or_empty_next_cursor(cursor):
    gh = raw_categories_fake(("R_repo", True, cursor), ("R_repo", False, None))
    assert_category_aborts(gh, Detail.BAD_CURSOR)


def test_category_pager_aborts_on_a_repeated_cursor():
    gh = raw_categories_fake(("R_repo", True, "c1"), ("R_repo", True, "c1"))
    assert_category_aborts(gh, Detail.BAD_CURSOR)


def test_category_pager_aborts_on_a_cursor_cycle():
    gh = raw_categories_fake(("R_repo", True, "c1"), ("R_repo", True, "c2"), ("R_repo", True, "c1"))
    assert_category_aborts(gh, Detail.BAD_CURSOR)


def test_category_pager_aborts_on_missing_page_info():
    def respond(request):
        categories = {"nodes": [{"id": "DIC_1", "name": "Request Help"}]}
        return {"data": {"repository": {"id": "R_repo", "discussionCategories": categories}}}

    assert_category_aborts(FakeGitHub(respond), Detail.BAD_HAS_NEXT_PAGE)


def test_category_pager_aborts_if_the_repository_id_changes_between_pages():
    gh = raw_categories_fake(("R_repo", True, "c1"), ("R_other", False, None))
    assert_category_aborts(gh, Detail.CONNECTION_CHANGED)


def test_category_pager_sends_each_fresh_cursor_and_returns_the_first_page_repository_id():
    afters: list = []
    pages = [("R_repo", True, "c1"), ("R_repo", True, "c2"), ("R_repo", False, None)]
    gh = raw_categories_fake(*pages, afters=afters)
    assert fetch_repository_and_category(gh) == ("R_repo", "DIC_3")
    assert afters == [None, "c1", "c2"]


# Synthetic markdown only (ADR-0006): the layout mirrors the roster file, the names are invented.
ROSTER = """# About us

Prose with a link to [@decoy-prose](https://github.com/decoy-prose).

## Thanks

### Maintainers

The project is maintained by:

- [@alpha-one](https://github.com/alpha-one)
- [@Beta2](https://github.com/Beta2)
- [@alpha-one](https://github.com/alpha-one)
Also see [@decoy-inline](https://github.com/decoy-inline).

### Maintainers for features

- [@gamma](https://github.com/gamma) worked on parsing

## Later

- [@delta](https://github.com/delta)
"""


def test_roster_is_the_maintainers_list_only():
    assert parse_roster(ROSTER) == ["alpha-one", "Beta2"]


def test_roster_drops_a_repeat_that_differs_only_in_case():
    text = "### Maintainers\n\n- [@Alpha](https://github.com/Alpha)\n- [@alpha](https://github.com/alpha)\n"
    assert parse_roster(text) == ["Alpha"]


@pytest.mark.parametrize(
    "item",
    [
        "* [@b](https://github.com/b)",
        "  - [@b](https://github.com/b)",
        "- [@b](http://github.com/b)",
        "- [@b](https://github.com/b/)",
        "- b",
        "- [@b](https://github.com/b) trailing text",
        "- [b](https://github.com/b)",
        "- [@a display name](https://github.com/b)",
        "- [@c](https://github.com/b)",
        "-",
        "1. [@b](https://github.com/b)",
        "2)",
        "- [A display name](https://github.com/alpha) trailing text",
    ],
    ids=[
        "star-bullet",
        "indented",
        "http",
        "trailing-slash",
        "no-link",
        "trailing-text",
        "missing-at",
        "display-not-a-login",
        "display-other-login",
        "empty-bullet",
        "numbered",
        "empty-numbered",
        "audit-probe",
    ],
)
def test_roster_refuses_a_list_item_it_cannot_read(item):
    text = f"### Maintainers\n\n- [@a](https://github.com/a)\n{item}\n"
    with pytest.raises(Refused) as info:
        parse_roster(text)
    assert info.value.reason == Reason.ROSTER_UNPARSEABLE


def test_roster_accepts_trailing_whitespace_and_a_display_login_in_another_case():
    text = (
        "### Maintainers\n\n- [@a](https://github.com/a)  \n- [@BETA](https://github.com/beta)\t\n"
    )
    assert parse_roster(text) == ["a", "beta"]


@pytest.mark.parametrize(
    "heading",
    ["## Next", "### Other", "  ### Other", "   ## Next", "#", "###\tOther"],
    ids=["level-2", "level-3", "indented-2", "indented-3", "bare", "tab"],
)
def test_roster_section_ends_at_a_heading_of_level_1_to_3(heading):
    text = f"### Maintainers\n\n- [@a](https://github.com/a)\n\n{heading}\n\n- [@b](https://github.com/b)\n"
    assert parse_roster(text) == ["a"]


def test_roster_line_indented_4_spaces_is_not_a_heading():
    text = "### Maintainers\n\n- [@a](https://github.com/a)\n    ### code\n- [@b](https://github.com/b)\n"
    assert parse_roster(text) == ["a", "b"]


@pytest.mark.parametrize(
    "line",
    ["#### Sub", "  ###### Sub", "---", "  ===", "___", "***", "-----", "Other\n---"],
    ids=[
        "level-4",
        "level-6-indented",
        "dashes",
        "equals",
        "underscores",
        "stars",
        "long",
        "setext",
    ],
)
def test_roster_refuses_a_sub_heading_or_break_line_inside_the_section(line):
    text = (
        f"### Maintainers\n\n- [@a](https://github.com/a)\n{line}\n- [@b](https://github.com/b)\n"
    )
    with pytest.raises(Refused) as info:
        parse_roster(text)
    assert info.value.reason == Reason.ROSTER_UNPARSEABLE


@pytest.mark.parametrize(
    "text",
    [
        "# About\n\n### Maintainers for features\n\n- [@a](https://github.com/a)\n",
        "### Maintainers\n\nNobody yet.\n\n### Other\n\n- [@a](https://github.com/a)\n",
        "### Maintainers\n\n- [@a](https://github.com/a)\n\n### Maintainers\n\n- [@b](https://github.com/b)\n",
        "### Maintainers\n\n- [@a](https://github.com/a)\n\n  ### Maintainers  \n\n- [@b](https://github.com/b)\n",
    ],
    ids=["section-missing", "section-empty", "two-sections", "indented-second-section"],
)
def test_roster_refuses_without_exactly_one_non_empty_maintainers_section(text):
    with pytest.raises(Refused) as info:
        parse_roster(text)
    assert info.value.reason == Reason.ROSTER_NOT_FOUND
