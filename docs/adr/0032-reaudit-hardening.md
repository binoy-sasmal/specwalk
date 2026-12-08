# 0032. Re-audit hardening: typed raw scalars, capped-page IDs, issue #1 comment shape, legacy IDs

**Status:** Accepted (2026-12-08, Binoy)

## Context

The Codex re-audit of `3869728` (`docs/audit/codex-reaudit-2026-12-08.md`, section B) gave a NO-GO for the first real phase-1 run. It found three ways a run could succeed despite invalid evidence, and two blurred reasons:
- **H01.** The raw projection kept every selected key but not its type. On a kept discussion, `locked: {"body": …}` reached the raw file. A category ID `""` was counted as off-category.
- **H02.** A capped parent showed ID A. Its leaves returned the same number of other IDs, so every count reconciled and A was silently lost.
- **H03.** A newer timestamp-shaped comment on issue #1 had no `author` key. The bot filter skipped it, so an older stamp admitted the file.
- **H04.** Only the first issue #1 page's `totalCount` was type-checked. `2` then `2.0`, or `1` then `true`, compared equal.
- **H05.** Any ID without the expected prefix, including `""`, was refused as `legacy_node_id`. That is the same outcome as a genuine legacy ID.

Ticket #64 closes these before the first real phase-1 run.

## Decision

Binoy decided on 2026-12-08 (ticket #64). This amends ADR 0015, ADR 0024, ADR 0027, ADR 0029, ADR 0030 and ADR 0031.

- **Typed raw scalars (H01; amends ADR 0030).** Before a value is kept, each one must have its type. Otherwise the run aborts with `metadata_node_invalid`, or with `metadata_actor_invalid` for an actor field.
  - IDs carry their next-format prefix with something after it: `D_` (discussion) and `DC_` (answer, comment, reply).
  - `createdAt` is a timestamp with offset zero. `lastEditedAt` and `answerChosenAt` are such a timestamp or null.
  - `locked` and `isAnswer` are booleans.
  - `activeLockReason` is null or one of the schema's `LockReason` values: `OFF_TOPIC`, `RESOLVED`, `SPAM`, `TOO_HEATED`.
  - An actor's `__typename` and `login` are strings. Its `databaseId`, when selected, is an exact integer or null.
  - The category ID must be a well-formed `DIC_` ID before the category comparison. So `""` aborts; it is never counted as `out_of_category`.
- **Capped-page IDs (H02; amends ADR 0029).**
  - Every ID that a capped page shows inside its own slice must be among the IDs that the search keeps. Otherwise the run aborts with `search_split_mismatch` and a new detail, `id_missing`.
  - The check runs once, after the last leaf. Leaves are disjoint, and each ID has one instant (`time_conflict`), so only a leaf inside the capped parent can keep that ID.
- **Issue #1 comment shape (H03, H04; amends ADR 0031).** All of these abort with `timestamps_incomplete`. Like the existing count rules, they run before any comment is filtered or parsed:
  - On every page, `totalCount` must be an exact non-negative integer, before it is compared with the first page's. A `bool`, a float or a negative count aborts.
  - Every comment must have:
    - an ID that is a string, either `IC_` with something after it or a decodable legacy ID;
    - an `author` key, holding an explicit null (a deleted account) or an object with a string `login`;
    - a string `body`;
    - an offset-aware `createdAt`.
    A missing `author` key, or an author without a `login`, aborts.
  - Here a legacy ID passes the shape check. Only the gate refuses it, and only for a comment it cites, so a legacy ID on an unrelated comment doesn't block the gate.
- **Legacy IDs (H05; amends ADR 0015, ADR 0024, ADR 0027, ADR 0029).** `legacy_node_id` is reserved for an ID that decodes as a legacy ID. The decoder is the one the warning check uses: base64 of `0<digits>:<Type><digits>`. Any other ID without its prefix, or with nothing after the prefix, is malformed:
  - In the search, it aborts with `search_response_invalid`.
  - For a comment the gate cites, it aborts with `timestamps_incomplete`.

## Consequences

- **Not in scope.** `identities.py` (stage A setup) still refuses any repository or category ID without its prefix as `legacy_node_id`. Stage A has already run; this is left as a follow-up.
- A response that GitHub would never send, such as an offset other than `Z`, now aborts collection instead of being written. Every abort is recorded only by its reason code.
- The test harness no longer lists `data/` to detect writes. An audit hook fails any test that writes under the repo's `data/` or `manifests/`, but it does not see writes made by a subprocess.
