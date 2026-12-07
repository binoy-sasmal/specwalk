# 0023. GraphQL queries are validated offline against a pinned GitHub schema

**Status:** Accepted (2026-12-07, Binoy)

## Context

`FakeGitHub` never reads query text. A misspelled field or a variable of the wrong type passes every test and would surface only on the author's first real run (found in the PR #17 review). Audit F04 adds that the field selections must be checked before collection is enabled. Text fields matter most: commit messages after the cutoff can quote holdout discussions (ADR 0012), and phase 1 (#12) must stay metadata only.

## Decision

Binoy decided on 2026-12-07 (ticket #18).

- **Validator.** graphql-core, as a dev dependency only. Specwalk's runtime never parses GraphQL.
- **Pinned schema.** `tests/fixtures/github-schema.docs.graphql` is GitHub's published public schema:
  - source `https://docs.github.com/public/fpt/schema.docs.graphql`, retrieved 2026-12-07;
  - SHA-256 `2d1e72e608b866a977e522db4e6f3d2fe7950af9f4a5def843939757718a1277`, over the bytes as downloaded. They are LF only, so `.gitattributes` needs no exception.
  - Copyright GitHub, Inc., unmodified. github/docs is dual-licensed: CC-BY 4.0 for its `assets/`, `content/` and `data/` folders, and MIT for its code. The schema is generated under `src/graphql/`, so MIT most likely applies. `tests/fixtures/NOTICE.md` satisfies both: it gives attribution, the source, the retrieval date, the full MIT text and a link to CC-BY 4.0. Nothing is added inside the schema file.
  - A test checks the SHA-256. Updating the schema means re-downloading it and changing the fixture, the test's `SCHEMA_SHA256` and the NOTICE together, in one pull request.
- **Every query.** Tests collect every module-level `*_QUERY` string in `src/specwalk`, subpackages included. They check two things:
  - every `graphql(...)` call passes, as its first argument, a collected constant of its own module, so an inline or function-local query fails;
  - each query validates against the schema, variables included.
- **The schema itself is not validated.** It is built with `assume_valid=True`, because GitHub's schema breaks a newer spec rule: deprecated implementations of non-deprecated interface fields. Query validation runs in full.
- **Metadata-only queries.** Every collected query is metadata only unless the test's `EXEMPT` dict names it with a reason. Today two queries are exempt:
  - `corpus._OBJECT_QUERY`, which reads file text at the pinned commit;
  - `protocol_timestamps._COMMENTS_QUERY`, which reads this repository's issue #1.

  An exemption that names no existing query fails. A metadata-only query is checked twice, from the parsed query with graphql-core's `TypeInfo`:
  - **Allow-list.** Every selected (parent type, field) pair must be on `ALLOWED`. A new field must be added deliberately.
  - **Deny-list.** No selected field may start with `title`, `body` or `message`, or be `text`, `author` or `committer`. `author` and `committer` follow ADR 0012, which rules out authors as well as messages. Aliases and fragments can't hide a field.
- **Deprecated fields.** No query, exempt or not, may select a field the pinned schema marks deprecated.
- Every check has negative controls that show it fails:
  - a misspelled field;
  - a wrong variable type;
  - each kind of text field;
  - the unlisted `Discussion.upvoteCount`;
  - the deprecated `Commit.pushedDate`;
  - an inline string, a function-local query and a keyword argument passed to `graphql(...)`;
  - a `*_QUERY` in a synthetic subpackage, which must be collected.

## Consequences

- Phase 1's queries (#12) are checked as metadata only without anyone editing the test. Each field they select must be added to `ALLOWED`, where review can see it.
- Rules GitHub enforces only at run time are not caught: required `first`/`last` on connections, node limits, rate limits and permissions.
- The published schema has no version. The retrieval date and SHA-256 stand in for one, and the copy can fall behind GitHub's live API.
- The repository gains a 1.6 MB fixture. Building the schema adds about one second to the test run, once per session.
