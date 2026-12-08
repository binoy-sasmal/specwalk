# 0028. Collector phase 1: metadata and the bot list

**Status:** Accepted (2026-12-08, Binoy)

## Context

Pre-registration section 4, its two 2026-12-07 entries in section 16, and ADR 0021 call for a metadata-only pass over development-window discussions that builds `manifests/bots.json`. This pass must:

- fetch no title, body or body variant;
- start only once `identities.json` is frozen;
- stop so the author can merge the list.

ADR 0027 gives #12 the `specwalk collect` command, the gate call, the attempt-log command and the collection manifest. The pass needs the authors of questions, comments and replies, and the account that chose the answer. ADR 0023's deny-list bans every field named `author`, so its test would reject the phase 1 query.

## Decision

Binoy decided on 2026-12-08 (ticket #12).

- **Command.** `specwalk collect metadata` runs these steps in order:
  1. log the attempt as `collect-metadata`, with phase `metadata` and window `development`;
  2. refuse a dirty worktree;
  3. fetch the issue #1 comments and call the freeze gate for `Phase.METADATA`. The gate makes no search or discussion call, so a refusal is `setup_not_frozen`;
  4. read the category node ID and the corpus SHA from the frozen `identities.json`. If the SHA isn't the pinned one, or is missing, the run aborts with a new reason, `identities_corpus_mismatch`, before any search. Stage A already checked the SHA against history, so phase 1 doesn't fetch the history again. It is an abort, not a refusal, because a frozen file holding a wrong value is bad data (ADR 0020). It doesn't reuse `corpus_not_pinned`, which stage A setup raises as a refusal, so each code means one thing in the attempt log;
  5. run `find_discussions` over the development window;
  6. fetch each found discussion by ID.
- **Query.** Each request fetches one discussion with `node(id:)`. It selects:
  - IDs, `createdAt`, `lastEditedAt`, the category ID, `locked` and `activeLockReason`;
  - the answer's ID, times and author, plus `answerChosenAt` and `answerChosenBy`;
  - its comments, 100 per page. Each comment carries its ID, times, `isAnswer`, author and first 100 replies.

  Another query pages one comment's replies past 100. An actor is `__typename`, `login`, and `databaseId` on `User` or `Bot`.
- **Guards, before anything is kept.**
  - **`metadata_response_invalid`.** A response with no `data.node`, or a comments or replies connection without an integer `totalCount` and a `nodes` list.
  - **`metadata_node_invalid`.** A null node, a node of another type, a node with a different ID, or an unreadable `createdAt`.
  - **`metadata_out_of_window`.** A discussion created outside the window. Fetch by ID has no server-side date bound, so this check takes the place of the search's re-check.
  - **Pager.** The strict pager rule (ADR 0016, ADR 0017).
  - **`metadata_work_limit`.** More than 100 pages on one connection.
  - **`metadata_incomplete`.** The unique comment IDs retrieved must equal the comments' `totalCount`, and each comment's unique reply IDs must equal its replies' `totalCount`.

  All five reasons, `metadata_actor_invalid` below and `identities_corpus_mismatch` above are aborts and take no detail.
- **Category.** A discussion is checked on its first page, against the pinned category node ID. If it is in another category, it is dropped and counted as `out_of_category` before any paging. Its actors never reach the list or the raw file.
- **Bot list.** `manifests/bots.json` holds the shared provenance fields, plus:
  - `bots`: one `{login, database_id}` per `Bot`-typed actor, deduplicated by database ID and sorted by login. An actor counts only for an action dated before 2026-06-01T00:00:00Z:
    - a question, comment, reply or answer, by its `createdAt`;
    - for the chooser, by `answerChosenAt`.

    A null actor, or a missing or naive time, doesn't count. A counted Bot without an integer `databaseId`, or whose login doesn't match the roster login pattern `[A-Za-z0-9-]+` (ADR 0020), aborts with `metadata_actor_invalid`. The value is never shown. A null ID can't merge two bots into one entry, and nothing unchecked reaches the committed list.
  - `user_additions`: `{path: docs/usage/about-us.md, corpus_sha, result: none, accounts: []}`. It has no `line` field: the 2026-12-07 entry asks for the line that names an account, and none does. This is a constant, recording the author's check of 2026-12-07. Phase 1 doesn't re-read the file, so it reads no file text.
- **Phase manifest.** `manifests/metadata-development.json` holds the shared fields and:
  - the window's name and bounds;
  - the gate record (the comment ID and `createdAt` per frozen file, ADR 0024);
  - the search slice records (ADR 0027);
  - the counts: `found`, `out_of_category`, `in_category` and `bots`;
  - the raw file's name.

  The attempt log records the same four counts.
- **Raw.** The in-category discussions, as fetched, are written to `data/raw/metadata/development-<attempt>.json` and nowhere else. Until `bots.json` is frozen, they feed only the list and the category count.
- **Console.** Fixed text and counts only: no login, no ID. The run ends by telling the author to commit both manifests and merge them to main. Phase 2 refuses until `bots.json` is frozen.
- **Amends ADR 0023.** The deny-list bans `author` and `committer` only when the field returns `GitActor` (a commit's name and email), or when its definition can't be resolved. A field returning the `Actor` interface is an identity, and the allow-list limits its subfields to `__typename`, `login` and `databaseId`. The commit-author and committer negative controls still fail. New positive controls show that `Discussion.author`, `answerChosenBy` and `DiscussionComment.author` pass.

## Consequences

- One request per discussion, plus extra pages: a few thousand requests for one run. The run is made once, so speed was traded for simpler paging code.
- Comment and reply timestamps and logins after the cutoff, on development-window discussions, reach the raw file. This is accepted metadata exposure, like ADR 0012's commit dates. They never enter the list.
- A discussion whose comments change during the run fails the whole run with `metadata_incomplete`. A rerun starts over.
- `totalCount` is trusted as GitHub reports it. If its definition differs from the nodes returned, for example by counting deleted comments, every affected run aborts. The author's first real run shows whether that happens.
- Rerunning phase 1 after `bots.json` is frozen rewrites the working copy. Committing that change would be a deviation, so it must be caught in review.
