"""Every GraphQL query Specwalk sends, checked offline against a pinned GitHub schema (ADR-0023)."""

import ast
import hashlib
import importlib
from pathlib import Path

import pytest
from graphql import (
    FieldNode,
    GraphQLField,
    GraphQLSchema,
    TypeInfo,
    TypeInfoVisitor,
    Visitor,
    build_schema,
    get_named_type,
    parse,
    validate,
    visit,
)

import specwalk

SCHEMA = Path(__file__).parent / "fixtures" / "github-schema.docs.graphql"
# Source and licence: tests/fixtures/NOTICE.md
SCHEMA_SHA256 = "2d1e72e608b866a977e522db4e6f3d2fe7950af9f4a5def843939757718a1277"
SRC = Path(specwalk.__file__).parent


def _module_key(path: Path, root: Path) -> str:
    """A source file's key relative to its package: "corpus", "llm.adapters.x", "__init__"."""
    return ".".join(path.relative_to(root).with_suffix("").parts)


def _sources(root: Path) -> list[Path]:
    """Every source file in the package, subpackages included; __main__ would run on import."""
    return sorted(p for p in root.rglob("*.py") if p.name != "__main__.py")


def _queries(root: Path, package: str) -> dict[str, str]:
    """Every module-level `*_QUERY` string in the package, keyed "module._NAME_QUERY"."""
    found = {}
    for path in _sources(root):
        parts = path.relative_to(root).with_suffix("").parts
        dotted = ".".join((package, *(parts[:-1] if parts[-1] == "__init__" else parts)))
        for name, value in vars(importlib.import_module(dotted)).items():
            if name.endswith("_QUERY") and isinstance(value, str):
                found[f"{_module_key(path, root)}.{name}"] = value
    return found


def _uncollected_calls(source: str, module_key: str, collected: dict[str, str]) -> list[int]:
    """Lines of `graphql(...)` calls whose first argument is not a collected query of the module."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        if "graphql" not in (getattr(node.func, "attr", None), getattr(node.func, "id", None)):
            continue
        first = node.args[0] if node.args else None
        if not (isinstance(first, ast.Name) and f"{module_key}.{first.id}" in collected):
            lines.append(node.lineno)
    return lines


QUERIES = _queries(SRC, "specwalk")
HISTORY = QUERIES["corpus._HISTORY_QUERY"]


@pytest.fixture(scope="session")
def schema() -> GraphQLSchema:
    # GitHub's schema breaks one newer spec rule (deprecated implementations of non-deprecated
    # interface fields); we check queries against it, not the schema itself.
    return build_schema(SCHEMA.read_text(encoding="utf-8"), assume_valid=True)


def _selected(schema: GraphQLSchema, query: str) -> list[tuple[str, str, GraphQLField | None]]:
    """(parent type, field name, field definition) for every field selected, fragments included.

    The field name is the schema's, so an alias can't hide it.
    """
    type_info = TypeInfo(schema)
    found = []

    class Fields(Visitor):
        def enter_field(self, node: FieldNode, *_):
            parent = type_info.get_parent_type()
            name = parent.name if parent else "?"
            found.append((name, node.name.value, type_info.get_field_def()))

    visit(parse(query), TypeInfoVisitor(type_info, Fields()))
    return found


def _unlisted(schema: GraphQLSchema, query: str) -> list[tuple[str, str]]:
    return [(p, f) for p, f, _ in _selected(schema, query) if (p, f) not in ALLOWED]


def _git_actor(field: GraphQLField | None) -> bool:
    """A commit's author or committer (name, email), unlike an `Actor` identity (ADR 0028)."""
    return field is None or get_named_type(field.type).name == "GitActor"


def _text_fields(schema: GraphQLSchema, query: str) -> list[str]:
    """Selected fields that carry text: titles, bodies, commit messages, blob text, git authors."""
    return [
        f
        for _, f, d in _selected(schema, query)
        if f.startswith(("title", "body", "message"))
        or f == "text"
        or (f in {"author", "committer"} and _git_actor(d))
    ]


def _deprecated(schema: GraphQLSchema, query: str) -> list[tuple[str, str]]:
    selected = _selected(schema, query)
    return [(p, f) for p, f, d in selected if d and d.deprecation_reason is not None]


def _history_with(selection: str) -> str:
    """The history query with `selection` added to its commit nodes."""
    anchor = "nodes { oid committedDate"
    assert HISTORY.count(anchor) == 1
    return HISTORY.replace(anchor, f"{anchor} {selection}")


def _discussion_with(selection: str) -> str:
    """A synthetic query selecting `selection` on one discussion."""
    discussion = f"discussion(number: 1) {{ {selection} }}"
    return f'query {{ repository(owner: "o", name: "n") {{ {discussion} }} }}'


def test_schema_copy_matches_its_pinned_sha256():
    assert hashlib.sha256(SCHEMA.read_bytes()).hexdigest() == SCHEMA_SHA256


KNOWN = {
    "collect._DISCUSSION_QUERY",
    "collect._REPLIES_QUERY",
    "corpus._HEAD_QUERY",
    "corpus._HISTORY_QUERY",
    "corpus._OBJECT_QUERY",
    "identities._CATEGORIES_QUERY",
    "identities._OWNER_QUERY",
    "protocol_timestamps._COMMENTS_QUERY",
    "search._SEARCH_QUERY",
    "listing._LISTING_QUERY",
    "listing._PROBE_QUERY",
    "listing._CATEGORY_QUERY",
}


def test_the_collector_finds_every_known_query():
    assert KNOWN <= QUERIES.keys()


def test_a_query_in_a_subpackage_is_collected(tmp_path, monkeypatch):
    package = tmp_path / "synthetic18"
    (package / "sub").mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "sub" / "__init__.py").write_text("")
    (package / "sub" / "deep.py").write_text('_DEEP_QUERY = "query { viewer { login } }"\n')
    monkeypatch.syspath_prepend(str(tmp_path))
    assert _queries(package, "synthetic18") == {
        "sub.deep._DEEP_QUERY": "query { viewer { login } }"
    }


def test_every_graphql_call_passes_a_collected_query():
    """An inline or function-local query would escape the collector, so every call names one."""
    for path in _sources(SRC):
        source = path.read_text(encoding="utf-8")
        assert _uncollected_calls(source, _module_key(path, SRC), QUERIES) == [], path.name


@pytest.mark.parametrize(
    ("source", "line"),
    [
        ('def f(gh):\n    gh.graphql("query { viewer { login } }", {})\n', 2),
        ('def f(gh):\n    _LOCAL_QUERY = "query { a }"\n    gh.graphql(_LOCAL_QUERY, {})\n', 3),
        ("def f(gh):\n    gh.graphql(query=_A_QUERY, variables={})\n", 2),
    ],
    ids=["inline-string", "function-local", "keyword-argument"],
)
def test_a_graphql_call_without_a_collected_query_is_caught(source, line):
    collected = {"m._A_QUERY": "query { a }"}
    assert _uncollected_calls(f"_A_QUERY = 'query {{ a }}'\n{source}", "m", collected) == [line + 1]


@pytest.mark.parametrize("name", sorted(QUERIES))
def test_every_query_validates_against_the_schema(schema, name):
    assert validate(schema, parse(QUERIES[name])) == []


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [
        ("committedDate", "commitedDate", "Cannot query field 'commitedDate' on type 'Commit'"),
        ("$oid: GitObjectID!", "$oid: String!", "Variable '$oid' of type 'String!'"),
    ],
    ids=["misspelled-field", "wrong-variable-type"],
)
def test_a_broken_query_fails_validation(schema, old, new, error):
    assert old in HISTORY
    errors = validate(schema, parse(HISTORY.replace(old, new)))
    assert any(error in e.message for e in errors), errors


EXEMPT = {
    "corpus._OBJECT_QUERY": "reads file text at the pinned commit on purpose",
    "protocol_timestamps._COMMENTS_QUERY": "reads this repo's issue #1 comment bodies on purpose",
}
# Fails closed: any query not exempted, phase 1's (#12) included, must be metadata only.
METADATA_ONLY = sorted(QUERIES.keys() - EXEMPT.keys())
# Every (parent type, field) a metadata-only query may select; add new ones deliberately.
ALLOWED = frozenset(
    {
        ("Query", "repository"),
        ("Query", "repositoryOwner"),
        ("PageInfo", "hasNextPage"),
        ("PageInfo", "endCursor"),
        # Head and history: IDs, dates and parents only (ADR-0012, ADR-0016).
        ("Repository", "defaultBranchRef"),
        ("Ref", "target"),
        ("GitObject", "oid"),
        ("Repository", "object"),
        ("Commit", "history"),
        ("CommitHistoryConnection", "pageInfo"),
        ("CommitHistoryConnection", "nodes"),
        ("Commit", "oid"),
        ("Commit", "committedDate"),
        ("Commit", "parents"),
        ("CommitConnection", "totalCount"),
        ("CommitConnection", "nodes"),
        # Repository and category IDs (ADR-0014, ADR-0017).
        ("Repository", "id"),
        ("Repository", "discussionCategories"),
        ("DiscussionCategoryConnection", "pageInfo"),
        ("DiscussionCategoryConnection", "nodes"),
        ("DiscussionCategory", "id"),
        ("DiscussionCategory", "name"),
        # Roster account IDs (ADR-0014).
        ("RepositoryOwner", "__typename"),
        ("User", "databaseId"),
        # Discussion-ID search: counts, IDs and creation times only (ADR 0027).
        ("Query", "search"),
        ("SearchResultItemConnection", "discussionCount"),
        ("SearchResultItemConnection", "pageInfo"),
        ("SearchResultItemConnection", "nodes"),
        ("Discussion", "id"),
        ("Discussion", "createdAt"),
        # Category listing and the search check's category lookup (ADR 0034).
        ("Repository", "discussions"),
        ("DiscussionConnection", "pageInfo"),
        ("DiscussionConnection", "nodes"),
        ("Query", "nodes"),
        # Phase 1 metadata: IDs, times, category, lock state and actor identities (ADR 0028).
        ("Query", "node"),
        ("Discussion", "lastEditedAt"),
        ("Discussion", "category"),
        ("Discussion", "locked"),
        ("Discussion", "activeLockReason"),
        ("Discussion", "author"),
        ("Discussion", "answer"),
        ("Discussion", "answerChosenAt"),
        ("Discussion", "answerChosenBy"),
        ("Discussion", "comments"),
        ("DiscussionCommentConnection", "totalCount"),
        ("DiscussionCommentConnection", "pageInfo"),
        ("DiscussionCommentConnection", "nodes"),
        ("DiscussionComment", "id"),
        ("DiscussionComment", "createdAt"),
        ("DiscussionComment", "lastEditedAt"),
        ("DiscussionComment", "isAnswer"),
        ("DiscussionComment", "author"),
        ("DiscussionComment", "replies"),
        ("Actor", "__typename"),
        ("Actor", "login"),
        ("Bot", "databaseId"),
    }
)


def test_every_exemption_names_an_existing_query():
    assert EXEMPT.keys() <= QUERIES.keys()


def test_the_history_query_is_checked_as_metadata_only():
    assert "corpus._HISTORY_QUERY" in METADATA_ONLY


@pytest.mark.parametrize("name", METADATA_ONLY)
def test_metadata_only_queries_select_only_allowed_fields(schema, name):
    assert _unlisted(schema, QUERIES[name]) == []


def test_an_unlisted_field_fails_the_allow_list(schema):
    query = _discussion_with("upvoteCount")
    assert validate(schema, parse(query)) == []
    assert ("Discussion", "upvoteCount") in _unlisted(schema, query)


@pytest.mark.parametrize("name", METADATA_ONLY)
def test_metadata_only_queries_select_no_text_field(schema, name):
    assert _text_fields(schema, QUERIES[name]) == []


BLOB_TEXT = (
    'query { repository(owner: "o", name: "n") '
    '{ object(expression: "x") { ... on Blob { text } } } }'
)


@pytest.mark.parametrize(
    ("query", "field"),
    [
        (_history_with("message"), "message"),
        (_history_with("messageHeadline"), "messageHeadline"),
        (_history_with("author { name }"), "author"),
        (_history_with("committer { date }"), "committer"),
        (_history_with("m: messageBody"), "messageBody"),
        (_history_with("... on Commit { messageBody }"), "messageBody"),
        (_discussion_with("title"), "title"),
        (_discussion_with("body"), "body"),
        (_discussion_with("bodyText"), "bodyText"),
        (BLOB_TEXT, "text"),
    ],
    ids=lambda value: value if len(value) < 20 else None,
)
def test_a_text_field_in_a_metadata_query_is_caught(schema, query, field):
    assert validate(schema, parse(query)) == []
    assert field in _text_fields(schema, query)


@pytest.mark.parametrize(
    "selection",
    [
        "author { login }",
        "answerChosenBy { __typename login }",
        "comments(first: 1) { nodes { author { login } } }",
    ],
    ids=["discussion-author", "chooser", "comment-author"],
)
def test_an_actor_identity_is_not_a_text_field(schema, selection):
    """`author` returning the Actor interface is an identity, not commit text (ADR 0028)."""
    query = _discussion_with(selection)
    assert validate(schema, parse(query)) == []
    assert _text_fields(schema, query) == []


@pytest.mark.parametrize("name", sorted(QUERIES))
def test_no_query_selects_a_deprecated_field(schema, name):
    assert _deprecated(schema, QUERIES[name]) == []


def test_a_deprecated_field_is_caught(schema):
    query = _history_with("pushedDate")  # Commit.pushedDate is deprecated in the pinned schema
    assert validate(schema, parse(query)) == []
    assert _deprecated(schema, query) == [("Commit", "pushedDate")]
