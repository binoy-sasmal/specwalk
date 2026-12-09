# 0036. Per-class allow-lists, pinned normalized documents and a query registry

**Status:** Accepted (2026-12-09, Binoy)

Amends ADR 0023: call discovery, the single `ALLOWED` list and whole-document exemptions. ADR 0023 is otherwise unchanged.

## Context

Audit G09 (2026-12-08) found that the queries in use were clean, but the checks of ADR 0023 were weaker than they claimed:

- **One allow-list.** A single `ALLOWED` list served every query. A collection query could select `Discussion.category { text: name }`, because setup needs `DiscussionCategory.name`.
- **Unchecked exemptions.** An exemption covered a whole named document. A field added to `corpus._OBJECT_QUERY` or `protocol_timestamps._COMMENTS_QUERY` passed. The second also runs in collection's gate.
- **Call discovery by name.** Calls were found by the name `graphql` in each module's syntax tree. `__main__.py` was skipped, and a local variable that shadowed an approved module-level `*_QUERY` passed.

Ticket #55.

## Decision

Binoy decided on 2026-12-09 (plan for #55).

- **Query registry.**
  - `specwalk/queries.py` holds `REGISTRY`, a read-only mapping (`MappingProxyType`) from name to document, for every query Specwalk sends. `DOCUMENTS` is its frozen set of documents.
  - `GhTransport.graphql` and `FakeGitHub.graphql` refuse any other document. They raise `UnregisteredQuery` before building the request body, before the retry loop and before the runner. The fake checks too, so every test that drives a query path checks its document.
  - The check is on the value sent, not on syntax. Shadowed names, inline strings, keyword arguments, aliases of the method and calls from `__main__.py` are all covered.
  - Only a plain `str` is accepted. A list or dict would otherwise raise `TypeError`, and a `str` subclass can fake equality with a registered document.
  - `UnregisteredQuery` has a fixed message and never carries the query. It is not a `ValueError`, `KeyError`, `TypeError` or `TransportError`, so no handler around a transport call catches it. The attempt log records it as Aborted with `unexpected_error`: it is a code defect, not a protocol decision, so it gets no new reason code.
  - `github.py` imports the registry at call time, because every query module imports `github`.
  - The syntax-tree call check of ADR 0023 is removed.
- **Each module sends only its own documents.** The registry accepts any registered document, whichever module sends it. So a test reads every source file except `queries.py`, `__main__.py` included, and fails on any reference to another module's `*_QUERY`: an attribute, an import (a star import too) or a name string such as a registry key or a `getattr` name. Collection code therefore can't send a setup or exempt document. This test checks references; it does not find calls.
- **Query classes.** The tests give every registered document exactly one class, by document, not by command:
  - **collection:** the documents that read renovatebot/renovate discussions (`collect`, `listing`, `search`);
  - **setup:** stage A's (`corpus` head and history, `identities`);
  - **exempt:** `corpus._OBJECT_QUERY` and `protocol_timestamps._COMMENTS_QUERY`.

  Three lists must hold the same names: the discovered `*_QUERY` constants, the registry and the class map. Any name missing from one fails.
- **Per-class allow-lists.**
  - `COLLECTION_ALLOWED` and `SETUP_ALLOWED` replace `ALLOWED`. Each holds exactly the (parent type, field) pairs its class selects. A test fails on a pair that no query of the class uses.
  - `DiscussionCategory.name` is allowed in setup only.
  - The text-field deny-list and the deprecation check apply as before.
- **Pinned normalized documents.**
  - Each exempt document is pinned as its normalized text, `print_ast(parse(document))` from graphql-core.
  - A changed field, alias or argument fails. A change to whitespace alone does not.
- **One query operation.** Every registered document has exactly one operation, and it is a `query`. A mutation, a subscription or a second operation fails.
- **Negative controls:**
  - `Discussion.category { text: name }`;
  - a disallowed field in a named fragment and in an inline fragment;
  - an added field, an alias and a changed argument in an exempt document;
  - a mutation, a subscription and a two-operation document;
  - an inline document, a shadowed approved name, a keyword argument and a single-attempt call, through both transports, with 0 runner calls and 0 recorded requests;
  - a retried call, with 0 runner calls and 0 sleeps;
  - a call from a synthetic `__main__.py`;
  - a list, a dict and a `str` subclass equal to a registered document;
  - another module's document reached by attribute, import, star import, registry key or `getattr`.

## Consequences

- **A new query needs three entries:** one in the registry, one in a class, and its pairs in that class's allow-list. Reviewers can see all three.
- **A runtime rejection aborts a run with `unexpected_error`.** The rejected request is never sent, but earlier requests in the same run may have been.
- **The registry check fires only on code paths that run.** An unregistered document on a path no test reaches passes CI and is rejected on a live run, before its request is sent.
- **Not covered by the registry:**
  - variables: window bounds and search strings remain the collector's responsibility, with their own tests;
  - `rest_get`, which takes REST paths, not GraphQL documents;
  - code that runs `gh` without going through the transport;
  - a reference to another module's document built from string pieces, which the reference test can't see.
- The registry is read-only, but Python can't stop code from rebinding `queries.REGISTRY` or `queries.DOCUMENTS` itself. Review has to catch that.
