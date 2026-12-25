# 0062. A classified reason for a malformed identities.json

**Status:** Proposed (2026-12-25; ticket #103). Accepted when the PR that adds it is merged.

## Context

A frozen `identities.json` that isn't JSON, isn't an object or has a duplicate key aborted as `unexpected_error`. The same defects in `bots.json` abort as `bots_invalid` / `bots_malformed`. `unexpected_error` means a code defect (ADR 0036, 0038), not bad data.

## Decision

- **One new aborted reason, `identities_malformed`.** It has one meaning: the gate-verified `identities.json` is not a duplicate-free JSON object. It is aborted, not refused: the data is malformed and no rule judged it.
- **No detail,** like its siblings `identities_corpus_mismatch` and `identities_ids_invalid`. Telling the cases apart would rest on exception types, and nothing depends on the difference.
- **Covered:** text that isn't JSON (an empty file included), bytes that don't decode, a duplicate key, nesting too deep to parse (`RecursionError`, as `github._body` treats it) and a top-level value that isn't an object. `_bots` and the reserve manifest check don't classify deep nesting; they are unchanged.
- **One place.** The check is in `collect._pinned_identities`, which every reader of the file shares. It raises outside the exception handler, so the parse error, which holds the input, stays out of the abort's chain (ADR 0057).

## Consequences

- Phase 1, the reserve step, phase 2, `tune draw` and `tune label` now record `identities_malformed` where they recorded `unexpected_error`.
- No new request: the check reads the local bytes the gate verified, after the issue #1 comments query and before any listing or text request. Only the fixed code is shown or logged.
