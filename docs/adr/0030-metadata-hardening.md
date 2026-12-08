# 0030. Metadata hardening: stable totals, conflicts, required keys, raw projection, gate bytes

**Status:** Accepted (2026-12-08, Binoy)

## Context

The Codex pre-collection audit of 2026-12-08 found five problems in collector phase 1 (ADR 0028).
Some can let a run freeze an incomplete or inconsistent bot list; others leave the raw file without
a field boundary of its own:
- **G03.** Paging compares only the first page's `totalCount` with the final count. A record that
  repeats an ID overwrites the earlier one, even when the two disagree.
- **G04.** A missing category ID counts as a genuine category mismatch. An actor without
  `__typename` silently counts as a non-bot. Unknown keys reach the raw file.
- **G06.** A `Bot` login with the literal `[bot]` suffix aborts with `metadata_actor_invalid`.
- **G07.** `identities.json` is reopened after the gate hashed it. The category ID is first read
  after the search, and the repository ID is never checked.
- **G10, in part.** The raw file is written before `gh.version()`. Neither manifest names the
  attempt that wrote it.

Ticket #51 closes these before the first real phase-1 run.

## Decision

Binoy decided on 2026-12-08 (ticket #51). This amends ADR 0028.

- **Stable totals.** On every later page of a comments or replies connection, `totalCount` must
  equal the first page's, before any node of that page is stored. Otherwise the run aborts with
  `metadata_incomplete`.
- **Conflicting records.** Two records for one comment or reply ID that disagree on any kept field
  abort with a new reason, `metadata_id_conflict`. Identical repeats are still kept once. The check
  is per connection, not run-wide: an answer and its comment share an ID but have different key
  sets.
- **The discussion across comment pages.** Every comments page returns the discussion again. Its
  kept fields on each later page (author, times, lock state, category, answer and chooser) must
  equal page 1's, or the run aborts with `metadata_id_conflict`. Ticket #51 left a per-page
  category check out of scope; it comes with this comparison at no extra request. The owner asked
  for this check after review.
- **One bot, two logins.** One `databaseId` seen with two different logins also aborts with
  `metadata_id_conflict`, whatever the order. Before, the last login was kept.
- **Required keys.** Every key the query selects is required at each level; an explicit `null` is a
  value.
  - A node (discussion, answer, comment, reply) missing a key aborts with `metadata_node_invalid`.
    An actor missing `__typename` or `login` aborts with `metadata_actor_invalid`.
  - An actor's `databaseId` stays optional, because `_ACTOR` selects it on `User` and `Bot` only.
  - The `comments` and `replies` connections are checked by the connection guard first, so a
    missing one is still `metadata_response_invalid`.
- **Category.** A missing category, a `null` or `{}` category, or a non-string category ID aborts
  with `metadata_node_invalid`. Only a well-formed, different ID counts as `out_of_category`.
- **Actors in the bot list.** An explicit `null` actor still doesn't count. Any other actor that is
  not an object with a string `__typename` aborts with `metadata_actor_invalid`, whatever the
  action's time.
- **Raw projection.** The raw file is built from the selected keys only, at every level:
  discussion, category (`id` only), answer, actor, comment and reply. Unknown keys are dropped. The
  queries don't change.
- **`[bot]` suffix (amends ADR 0028's login rule).** A counted `Bot` login must match the roster
  login pattern `[A-Za-z0-9-]+` (ADR 0020), optionally followed by the literal suffix `[bot]`. The
  login is stored as returned, with the suffix kept. The roster pattern itself is unchanged. The
  `[bot]` test for question-author eligibility (pre-registration section 4) stays separate: it
  belongs to the later eligibility phase.
- **Gate bytes.** `require_frozen` returns the gate record and the exact bytes it hashed for each
  file. Collection parses `identities.json` from those bytes and never reopens the file.
- **Pinned IDs before search.** After the corpus SHA check, `repository_node_id` must be a string
  starting `R_` and `category_node_id` a string starting `DIC_`, each with more after the prefix
  (ADR 0015). Otherwise the run aborts with a new reason, `identities_ids_invalid`, before the
  first search request. It is an abort, like `identities_corpus_mismatch`, because a frozen file
  holding a bad value is bad data (ADR 0028).
- **Provenance before writes.** The shared provenance fields, including `gh_version`, are taken
  after the fetches and before the raw file is written. A failure there leaves no raw file and no
  manifest.
- **One attempt.** `bots.json` and `metadata-development.json` gain an `attempt` field: the attempt
  log's ID, which is also in the raw file's name. Other manifests are unchanged.
- **Reasons.** `metadata_id_conflict` and `identities_ids_invalid` are aborts and take no detail.

## Consequences

- **Not in scope.** As ticket #51 states:
  - repository identity is not rechecked on any node page, and category identity only on the
    discussion's own comment pages (see above), not on reply pages;
  - the manifest pair is not checked against a completed outcome before commit;
  - publication is not serialised.
- **Off-category discussions are projected first.** A discussion is reduced to its kept fields
  before its category is compared, so an off-category discussion with a missing key aborts rather
  than being dropped. It is still dropped before any paging.
- **Format, not identity.** The pinned IDs are checked for format only. The live check stays in
  stage A (`fetch_repository_and_category`).
- **Stricter shape.** A response that leaves out a selected key now aborts rather than reading as
  `null`. If GitHub omits a key that the schema declares, the first live run shows it as
  `metadata_node_invalid` or `metadata_actor_invalid`.
- **Comment conflicts include the first replies page.** While comments are paged, a comment's
  record still holds its first replies page exactly as returned (cursors, counts and reply nodes
  before projection). Two copies of one comment that differ there, even only in a cursor or an
  unknown reply key, abort with `metadata_id_conflict`. This fails safe.
- **What else is compared.** An answer is not compared with the comment that has its ID. A comment
  or reply node with no `id` is still skipped by the pager, so the run aborts with
  `metadata_incomplete`, not `metadata_node_invalid`.
- **The attempt log comes first.** "Before any file is written" excludes `attempts.jsonl`, whose
  start entry is written before any external call (ADR 0019).
- **`require_frozen` returns a pair.** Phase 2 callers get the verified bytes the same way.
