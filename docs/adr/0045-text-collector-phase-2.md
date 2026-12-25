# 0045. Text collector, phase 2

**Status:** Proposed (2026-12-10). Accepted when Binoy merges the PR that adds it.

## Context

Phase 1 (ADR 0028) collects metadata only. Phase 2 (#13, #14) fetches the text of eligible development discussions, so it is the first code that may receive discussion text. The §16 row of 2026-12-10 (merged in #97) fixes the P1a reserve formula and says the reserve is computed from IDs alone, before any text is requested, with reserved and pool text in separate files.

## Decision

- **Fourth query class, "text"** (amends ADR 0036). `text._TEXT_QUERY` is one `node(id:)` with an inline fragment on `Discussion` (`id createdAt lastEditedAt title body`) and one on `DiscussionComment` (`id createdAt lastEditedAt isAnswer body`): no connection, no nested node. It has its own allow-list and a pinned normalised text, is not metadata-only, and only `_read_text` loads it (tested by AST). It reads `body`, not `bodyText`, because §7.4 keeps code blocks.
- **The gate replaces the remote-main check** (ADR 0021, ADR 0024). Phase 2 calls `require_frozen(Phase.TEXT, ...)` before any request other than the issue #1 comments, and reads identities and bots from the bytes it verified. JSON from those files is parsed rejecting duplicate keys (this also applies to phase 1's identities read, which now shares the helper).
- **Binding to phase 1.** Phase 2 re-reads no listing. It binds to phase 1's raw file by `bots.json`'s `attempt` (32 lowercase hex), cross-checks the committed `metadata-development.json` (same attempt and `raw_file`, `counts.listed` equals the record count), rebuilds every record through phase 1's own projection, checks the window, the category, duplicate IDs and that `bot_list(raw)` equals the frozen bots, and records the raw file's SHA-256. Limit: `metadata-development.json` is committed but not gate-verified, so this is a consistency check, not an attestation, and phase 1 recorded no raw hash.
- **Roster.** `roster_ids` requires exactly three login-to-positive-int entries with no duplicate ID (the three-account roster of §16, 2026-12-06). Roster and bot matching use `databaseId` and actor type, never logins; `ghost` and null count as deleted. `user_additions.accounts` must be empty (shortcut: no format exists).
- **Exclusions** are counted once per case, the first that applies: no current answer; null actor or missing timestamp; answer created or chosen at or after the end; answerer or chooser off the roster; question author on the roster, a bot or deleted; question or answer created or edited at or after the end; locked as spam or off-topic; then, at text time, `deleted_since_metadata` (D7) and `answer_changed_since_metadata` (O5). An unreadable time aborts (O7). `locked` false with a lock reason aborts. The answer must be one top-level comment with `isAnswer` and the answer record's times; one found only among replies fails.
- **Text-time re-check.** The same-instant `lastEditedAt` passes. A different value at or after the end is `CHANGED`; a different value before the end, or one that became null, aborts. `CHANGED` wins over a changed answer status in one response. Order is question, answer, replies; once a case is excluded no further request is sent for it and its held texts are dropped. A changed or deleted reply is dropped and counted in `replies_dropped` and the case stays eligible; D7 (`deleted_since_metadata`) applies to the question and the answer only (owner decision O3, 2026-12-10).
- **One reason, one meaning.** `text_node_invalid` deliberately merges what phase 1 splits between `_response_invalid` and `_node_invalid`. New reasons: `reserve_missing` (a refusal), `text_outside_time_rule`, `text_node_invalid`, `identities_roster_invalid`, `bots_invalid`, `metadata_raw_unbound`, `collection_count_mismatch`, each detail belonging to one reason. A non-`D_` ID reaching `reserve.is_reserved` is an internal `ValueError`, logged as `unexpected_error`.
- **File-level defects.** A raw metadata file that is not JSON, not a list or holds a duplicate key aborts as `metadata_node_invalid`, although that is a file defect and not a node defect; a finer detail can follow.
- **Count invariant.** `discussions == eligible + sum(exclusions)` and `texts` equals the nodes written; a mismatch aborts.
- **The reader always refuses today.** `_reserve_ready()` returns False (shortcut): no P1a reserve manifest is defined yet (O1). A live run stops at its first text request with `reserve_missing`.
- **Files.** Pool and reserved text go to `data/raw/text/development-{attempt}.json` and `...-reserved.json` (gitignored), then `manifests/text-development.json` last, which holds counts, hashes, `IC_` IDs, times and fixed names only. A failed write deletes the files this run wrote.
- **D1 (do title edits move `lastEditedAt`?)** is pending the owner's probe. The code reads `lastEditedAt` either way. If edits move it: no gap. If a title edit does not move it: a title edited after the end is received and kept undetectably, and a §16 row must disclose it.

## Consequences

- **Exposure bound.** Phase 2 lists nothing. `_TEXT_QUERY` is sent only for a node of an eligible case that passed the time rule against phase 1's metadata, after the reserve gate, once per run (`single_attempt`). Worst case: one node edited after phase 1's read is received once per run, dropped before any write, and only a count is recorded; a rerun can receive it again.
- A gate-verified file is trusted; the phase 1 manifest cross-check is not.
- Independent source for completeness (rule 11): the record count equals phase 1's `counts.listed`, which came from the category listing checked against search (ADR 0034, 0037); phase 2 adds no new completeness claim.
- Owner decisions of 2026-12-10 (O2 order as built, O3 above, O5 separate key, O6 every comment and reply, O7 abort, O9 §5 mechanically, O10 (a), O11 no pre-window reserve, O12 next-format IDs) are built as stated. Still open: the reserve ticket (O1 (c); `_reserve_ready` stays False here), a §16 row for the text-time rules (O4, its own PR before any live run), and D1 (the probe).

**Note 2026-12-11 (#104):** the reader no longer always refuses and `reserve_missing` is retired; phase 2 now requires the frozen P1a reserve manifest and verifies membership against it. See ADR 0047. The decision text above is unchanged.

**Note 2026-12-25 (#177):** a `NOT_FOUND` is a deletion only beside `data` equal to `{"node": null}`; any other shape aborts. See ADR 0066. The decision text above is unchanged.
