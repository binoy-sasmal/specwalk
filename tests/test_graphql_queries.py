"""Every GraphQL query Specwalk sends, checked offline against a pinned GitHub schema.

ADR 0023, amended by ADR 0036: per-class allow-lists, pinned exempt documents and a registry
the transports enforce at call time.
"""

import ast
import hashlib
import importlib
from pathlib import Path

import pytest
from graphql import (
    FieldNode,
    GraphQLField,
    GraphQLSchema,
    OperationDefinitionNode,
    OperationType,
    TypeInfo,
    TypeInfoVisitor,
    Visitor,
    build_schema,
    get_named_type,
    parse,
    print_ast,
    validate,
    visit,
)

import specwalk
from specwalk import queries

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


def _unlisted(
    schema: GraphQLSchema, query: str, allowed: frozenset[tuple[str, str]]
) -> list[tuple[str, str]]:
    return [(p, f) for p, f, _ in _selected(schema, query) if (p, f) not in allowed]


def _normalised(query: str) -> str:
    """The document as graphql-core prints it: whitespace and layout no longer matter."""
    return print_ast(parse(query))


def _operations(query: str) -> list[OperationType]:
    return [d.operation for d in parse(query).definitions if isinstance(d, OperationDefinitionNode)]


def _unclassified(discovered: set[str], registered: set[str], classified: set[str]) -> set[str]:
    """Names missing from any of: the discovered constants, the registry, the class map."""
    return (discovered | registered | classified) - (discovered & registered & classified)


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


# Every document has exactly one class, by document, not by command (ADR 0036). Collection
# documents read renovatebot/renovate discussions; setup documents serve stage A.
COLLECTION = frozenset(
    {
        "collect._DISCUSSION_QUERY",
        "collect._REPLIES_QUERY",
        "listing._LISTING_QUERY",
        "listing._PROBE_QUERY",
        "listing._CATEGORY_QUERY",
        "search._SEARCH_QUERY",
    }
)
SETUP = frozenset(
    {
        "corpus._HEAD_QUERY",
        "corpus._HISTORY_QUERY",
        "identities._CATEGORIES_QUERY",
        "identities._OWNER_QUERY",
    }
)
# Text documents read discussion text on purpose, by node ID and scalar fields only (ADR 0045,
# amending ADR 0036). Only the sanctioned reader sends them, after the reserve gate.
TEXT = frozenset({"text._TEXT_QUERY"})
# Exempt documents read text on purpose. Each is pinned as its normalised text, so any change
# to a field, alias or argument fails; whitespace does not (ADR 0036).
EXEMPT = {
    # File text at the pinned commit.
    "corpus._OBJECT_QUERY": """
query ($expression: String!) {
  repository(owner: "renovatebot", name: "renovate") {
    object(expression: $expression) {
      __typename
      ... on Blob {
        text
        isTruncated
      }
      ... on Tree {
        entries {
          name
          type
        }
      }
    }
  }
}""".removeprefix("\n"),
    # This repository's issue #1 comment bodies; the gate runs it in setup and collection.
    "protocol_timestamps._COMMENTS_QUERY": """
query ($after: String) {
  repository(owner: "binoy-sasmal", name: "specwalk") {
    issue(number: 1) {
      id
      comments(first: 100, after: $after) {
        totalCount
        pageInfo {
          hasNextPage
          endCursor
        }
        nodes {
          id
          author {
            login
          }
          createdAt
          body
        }
      }
    }
  }
}""".removeprefix("\n"),
}
CLASSIFIED = COLLECTION | SETUP | TEXT | EXEMPT.keys()


def test_the_classes_are_disjoint():
    classes = [COLLECTION, SETUP, TEXT, frozenset(EXEMPT)]
    assert sum(len(c) for c in classes) == len(frozenset().union(*classes))


def test_every_query_is_discovered_registered_and_classified():
    assert _unclassified(set(QUERIES), set(queries.REGISTRY), set(CLASSIFIED)) == set()


@pytest.mark.parametrize("where", ["discovered", "registered", "classified"])
def test_a_query_missing_from_one_list_is_caught(where):
    lists = {"discovered": set(QUERIES), "registered": set(queries.REGISTRY)}
    lists["classified"] = set(CLASSIFIED)
    for name in lists:
        if name != where:
            lists[name].add("m._NEW_QUERY")
    assert _unclassified(*lists.values()) == {"m._NEW_QUERY"}


@pytest.mark.parametrize("name", sorted(queries.REGISTRY))
def test_each_registry_entry_is_its_modules_constant(name):
    assert queries.REGISTRY[name] is QUERIES[name]


def _foreign_query_references(source: str) -> list[int]:
    """Lines that reach a `*_QUERY` of another module: an attribute, an import (a star import
    too) or a name string such as a registry key or a getattr name. A module's own constants are
    bare names, so they never match; only queries.py may gather them all (ADR 0036)."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if (
            (isinstance(node, ast.Attribute) and node.attr.endswith("_QUERY"))
            or (
                isinstance(node, ast.ImportFrom)
                and any(a.name == "*" or a.name.endswith("_QUERY") for a in node.names)
            )
            or (isinstance(node, ast.Constant) and str(node.value).endswith("_QUERY"))
        ):
            lines.append(node.lineno)
    return lines


def test_no_module_sends_another_modules_query():
    """The registry accepts any registered document; this keeps each module to its own, so
    collection code can't send a setup or exempt document (ADR 0036)."""
    for path in sorted(SRC.rglob("*.py")):  # __main__.py included: its source is only read
        if path != SRC / "queries.py":
            source = path.read_text(encoding="utf-8")
            assert _foreign_query_references(source) == [], path.name


@pytest.mark.parametrize(
    "source",
    [
        "from specwalk import identities\ngh.graphql(identities._CATEGORIES_QUERY, {})\n",
        "from specwalk.identities import _CATEGORIES_QUERY\n",
        "from specwalk.identities import *\n",
        'from specwalk import queries\nq = queries.REGISTRY["identities._CATEGORIES_QUERY"]\n',
        'from specwalk import identities\nq = getattr(identities, "_CATEGORIES_QUERY")\n',
    ],
    ids=["attribute", "import", "star-import", "registry-key", "getattr"],
)
def test_a_reference_to_another_modules_query_is_caught(source):
    assert _foreign_query_references(source) != []


def test_a_modules_own_query_is_not_a_foreign_reference():
    source = '_A_QUERY = "query { a }"\ndef f(gh):\n    return gh.graphql(_A_QUERY, {})\n'
    assert _foreign_query_references(source) == []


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


METADATA_ONLY = sorted(COLLECTION | SETUP)
# The (parent type, field) pairs each class may select: exactly what its documents select today.
# Add new ones deliberately, to the class that needs them.
SETUP_ALLOWED = frozenset(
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
        # Repository and category IDs (ADR-0014, ADR-0017); category names are setup's only.
        ("Repository", "id"),
        ("Repository", "discussionCategories"),
        ("DiscussionCategoryConnection", "pageInfo"),
        ("DiscussionCategoryConnection", "nodes"),
        ("DiscussionCategory", "id"),
        ("DiscussionCategory", "name"),
        # Roster account IDs (ADR-0014).
        ("RepositoryOwner", "__typename"),
        ("User", "databaseId"),
    }
)
COLLECTION_ALLOWED = frozenset(
    {
        ("Query", "repository"),
        ("PageInfo", "hasNextPage"),
        ("PageInfo", "endCursor"),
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
        ("DiscussionCategory", "id"),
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
        ("User", "databaseId"),
        ("Bot", "databaseId"),
    }
)
TEXT_ALLOWED = frozenset(
    {
        ("Query", "node"),
        ("Discussion", "id"),
        ("Discussion", "createdAt"),
        ("Discussion", "lastEditedAt"),
        ("Discussion", "title"),
        ("Discussion", "body"),
        ("DiscussionComment", "id"),
        ("DiscussionComment", "createdAt"),
        ("DiscussionComment", "lastEditedAt"),
        ("DiscussionComment", "isAnswer"),
        ("DiscussionComment", "body"),
    }
)
TEXT_PINNED = """
query ($id: ID!) {
  node(id: $id) {
    ... on Discussion {
      id
      createdAt
      lastEditedAt
      title
      body
    }
    ... on DiscussionComment {
      id
      createdAt
      lastEditedAt
      isAnswer
      body
    }
  }
}""".removeprefix("\n")
ALLOWED_BY_CLASS = {
    "collection": (COLLECTION, COLLECTION_ALLOWED),
    "setup": (SETUP, SETUP_ALLOWED),
    "text": (TEXT, TEXT_ALLOWED),
}


@pytest.mark.parametrize("name", sorted(COLLECTION))
def test_collection_queries_select_only_collection_pairs(schema, name):
    assert _unlisted(schema, QUERIES[name], COLLECTION_ALLOWED) == []


@pytest.mark.parametrize("name", sorted(SETUP))
def test_setup_queries_select_only_setup_pairs(schema, name):
    assert _unlisted(schema, QUERIES[name], SETUP_ALLOWED) == []


@pytest.mark.parametrize("kind", sorted(ALLOWED_BY_CLASS))
def test_every_allowed_pair_is_selected_by_a_query_of_its_class(schema, kind):
    names, allowed = ALLOWED_BY_CLASS[kind]
    used = {(p, f) for name in names for p, f, _ in _selected(schema, QUERIES[name])}
    assert allowed - used == set()


def test_an_unlisted_field_fails_the_allow_list(schema):
    query = _discussion_with("upvoteCount")
    assert validate(schema, parse(query)) == []
    assert ("Discussion", "upvoteCount") in _unlisted(schema, query, COLLECTION_ALLOWED)


DISCUSSION = QUERIES["collect._DISCUSSION_QUERY"]
REPLIES = QUERIES["collect._REPLIES_QUERY"]
CATEGORY = QUERIES["listing._CATEGORY_QUERY"]


def _replaced(query: str, old: str, new: str) -> str:
    assert query.count(old) == 1
    return query.replace(old, new)


def test_a_category_name_fails_collection_but_passed_the_shared_list(schema):
    """Audit G09: one shared allow-list let a collection query read category free text."""
    query = _replaced(DISCUSSION, "category { id }", "category { id text: name }")
    assert validate(schema, parse(query)) == []
    assert _unlisted(schema, query, COLLECTION_ALLOWED) == [("DiscussionCategory", "name")]
    assert _unlisted(schema, query, COLLECTION_ALLOWED | SETUP_ALLOWED) == []


@pytest.mark.parametrize(
    ("query", "pair"),
    [
        (
            _replaced(CATEGORY, "id category { id }", "id ...F")
            + "\nfragment F on Discussion { category { id name } }",
            ("DiscussionCategory", "name"),
        ),
        (
            _replaced(REPLIES, "... on User { databaseId }", "...U")
            + "\nfragment U on User { databaseId email }",
            ("User", "email"),
        ),
        (
            _replaced(
                CATEGORY,
                "category { id }",
                "category { id } ... on Discussion { category { name } }",
            ),
            ("DiscussionCategory", "name"),
        ),
    ],
    ids=["named-fragment-category-name", "named-fragment-user-email", "inline-fragment"],
)
def test_a_disallowed_field_in_a_fragment_fails_collection(schema, query, pair):
    assert validate(schema, parse(query)) == []
    assert pair in _unlisted(schema, query, COLLECTION_ALLOWED)


@pytest.mark.parametrize("name", sorted(EXEMPT))
def test_each_exempt_document_matches_its_pin(name):
    assert _normalised(QUERIES[name]) == EXEMPT[name]


COMMENTS = QUERIES["protocol_timestamps._COMMENTS_QUERY"]
OBJECT = QUERIES["corpus._OBJECT_QUERY"]


@pytest.mark.parametrize(
    ("name", "changed"),
    [
        (
            "protocol_timestamps._COMMENTS_QUERY",
            _replaced(COMMENTS, "      id\n", "      id title\n"),
        ),
        (
            "protocol_timestamps._COMMENTS_QUERY",
            _replaced(COMMENTS, "createdAt body", "createdAt b: body"),
        ),
        ("protocol_timestamps._COMMENTS_QUERY", _replaced(COMMENTS, "first: 100", "first: 1")),
        (
            "corpus._OBJECT_QUERY",
            _replaced(OBJECT, "text isTruncated", "text isTruncated byteSize"),
        ),
        # Another target (ADR 0038): the repository and issue are part of the pinned text.
        ("corpus._OBJECT_QUERY", _replaced(OBJECT, '"renovatebot"', '"someone"')),
        ("corpus._OBJECT_QUERY", _replaced(OBJECT, '"renovate"', '"other"')),
        ("protocol_timestamps._COMMENTS_QUERY", _replaced(COMMENTS, '"binoy-sasmal"', '"someone"')),
        ("protocol_timestamps._COMMENTS_QUERY", _replaced(COMMENTS, '"specwalk"', '"other"')),
        ("protocol_timestamps._COMMENTS_QUERY", _replaced(COMMENTS, "number: 1)", "number: 2)")),
    ],
    ids=[
        "added-field",
        "alias",
        "argument",
        "added-blob-field",
        "object-owner",
        "object-name",
        "comments-owner",
        "comments-name",
        "comments-issue",
    ],
)
def test_a_changed_exempt_document_fails_its_pin(schema, name, changed):
    assert validate(schema, parse(changed)) == []
    assert _normalised(changed) != EXEMPT[name]


def test_a_whitespace_change_keeps_an_exempt_pin():
    changed = COMMENTS.replace("\n", "\n\n  ")
    assert changed != COMMENTS
    assert _normalised(changed) == EXEMPT["protocol_timestamps._COMMENTS_QUERY"]


@pytest.mark.parametrize("name", sorted(QUERIES))
def test_every_query_is_one_query_operation(name):
    assert _operations(QUERIES[name]) == [OperationType.QUERY]


@pytest.mark.parametrize(
    "document",
    [
        'mutation { addStar(input: {starrableId: "x"}) { clientMutationId } }',
        "subscription { s }",
        "query A { viewer { login } } query B { viewer { login } }",
    ],
    ids=["mutation", "subscription", "two-operations"],
)
def test_a_non_query_or_multi_operation_document_is_caught(document):
    assert _operations(document) != [OperationType.QUERY]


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


def _variables(query: str) -> set[str]:
    return {
        v.variable.name.value
        for d in parse(query).definitions
        if isinstance(d, OperationDefinitionNode)
        for v in d.variable_definitions or ()
    }


# The exempt documents take no target as a variable: their repository and issue are fixed in
# the pinned text (ADR 0038).
EXEMPT_VARIABLES = {
    "corpus._OBJECT_QUERY": {"expression"},
    "protocol_timestamps._COMMENTS_QUERY": {"after"},
}


@pytest.mark.parametrize("name", sorted(EXEMPT))
def test_an_exempt_document_takes_no_target_variable(name):
    assert _variables(QUERIES[name]) == EXEMPT_VARIABLES[name]


@pytest.mark.parametrize(
    ("name", "changed"),
    [
        (
            "protocol_timestamps._COMMENTS_QUERY",
            _replaced(COMMENTS, '"binoy-sasmal"', "$owner").replace(
                "query($after: String)", "query($after: String, $owner: String!)"
            ),
        ),
        (
            "corpus._OBJECT_QUERY",
            _replaced(OBJECT, '"renovatebot"', "$owner").replace(
                "query($expression: String!)", "query($expression: String!, $owner: String!)"
            ),
        ),
    ],
    ids=["comments-owner", "object-owner"],
)
def test_an_exempt_document_with_a_target_variable_is_caught(schema, name, changed):
    assert validate(schema, parse(changed)) == []
    assert _variables(changed) != EXEMPT_VARIABLES[name]


def _loading_functions(source: str, name: str) -> set[str]:
    """The functions that load `name`, with "<module>" for a load at module level."""
    found: set[str] = set()

    def walk(node: ast.AST, where: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
                walk(child, getattr(child, "name", "<lambda>"))
                continue
            if isinstance(child, ast.Name) and child.id == name and isinstance(child.ctx, ast.Load):
                found.add(where)
            walk(child, where)

    walk(ast.parse(source), "<module>")
    return found


def test_only_the_guarded_reader_sends_the_object_query():
    """`_read_object` refuses an expression not at the pinned commit (ADR 0038)."""
    source = (SRC / "corpus.py").read_text(encoding="utf-8")
    assert _loading_functions(source, "_OBJECT_QUERY") == {"_read_object"}


def test_a_second_function_loading_the_object_query_is_caught():
    source = (
        '_OBJECT_QUERY = "query { a }"\n'
        "def _read_object(gh, e):\n    return gh.graphql(_OBJECT_QUERY, {})\n"
        "def other(gh):\n    return gh.graphql(_OBJECT_QUERY, {})\n"
    )
    assert _loading_functions(source, "_OBJECT_QUERY") == {"_read_object", "other"}


# --- the text class (ADR 0045)

TEXT_QUERY = QUERIES["text._TEXT_QUERY"]


@pytest.mark.parametrize("name", sorted(TEXT))
def test_text_queries_select_only_text_pairs(schema, name):
    assert _unlisted(schema, QUERIES[name], TEXT_ALLOWED) == []


def test_text_query_matches_its_pin():
    assert _normalised(TEXT_QUERY) == TEXT_PINNED


@pytest.mark.parametrize(
    "changed",
    [
        _replaced(TEXT_QUERY, "title body", "title body comments(first: 1) { nodes { body } }"),
        _replaced(
            TEXT_QUERY,
            "id createdAt lastEditedAt title body",
            "id createdAt lastEditedAt title body answer { body }",
        ),
        _replaced(TEXT_QUERY, "isAnswer body", "isAnswer body replies(first: 1) { nodes { id } }"),
        _replaced(TEXT_QUERY, "isAnswer body", "isAnswer b: body"),
        _replaced(TEXT_QUERY, "isAnswer body", "isAnswer body bodyHTML"),
        _replaced(TEXT_QUERY, "node(id: $id)", "node(id: $id) { id }\n  nodes(ids: [$id])"),
    ],
    ids=["comments", "nested-answer", "replies", "alias", "body-html", "nodes"],
)
def test_a_changed_text_query_fails_its_pin_or_list(schema, changed):
    assert validate(schema, parse(changed)) == []
    assert _normalised(changed) != TEXT_PINNED
    if "b: body" not in changed:  # an alias is caught by the pin alone: the field is allowed
        assert _unlisted(schema, changed, TEXT_ALLOWED) != []


def test_the_text_query_selects_no_connection(schema):
    connections = [
        f
        for p, f, d in _selected(schema, TEXT_QUERY)
        if d and get_named_type(d.type).name.endswith("Connection")
    ]
    assert connections == []
    with_comments = _replaced(
        TEXT_QUERY, "title body", "title body comments(first: 1) { nodes { body } }"
    )
    assert [
        f
        for _, f, d in _selected(schema, with_comments)
        if d and get_named_type(d.type).name.endswith("Connection")
    ]


def test_the_text_query_takes_only_an_id():
    assert _variables(TEXT_QUERY) == {"id"}


def test_only_the_sanctioned_reader_sends_the_text_query():
    source = (SRC / "text.py").read_text(encoding="utf-8")
    assert _loading_functions(source, "_TEXT_QUERY") == {"_read_text"}


def test_a_text_pair_in_a_collection_query_fails(schema):
    query = _replaced(
        DISCUSSION, "id createdAt lastEditedAt category", "id title createdAt lastEditedAt category"
    )
    assert validate(schema, parse(query)) == []
    assert ("Discussion", "title") in _unlisted(schema, query, COLLECTION_ALLOWED)
