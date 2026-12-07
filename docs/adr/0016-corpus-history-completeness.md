# 0016. Corpus history completeness checks

**Status:** Accepted (2026-12-07, Binoy)

## Context

ADR 0012 checks the corpus commit with two readings over the full fetched history. An independent audit (2026-12-06, findings F03 and F07, issue #24) showed the check could pass on an incomplete history. A response holding only the pinned commit passed: it named a parent that was absent, and `hasNextPage` was false. Both readings returned the pinned SHA without looking past it. The fetch had four gaps:
- a duplicate OID overwrote the earlier entry;
- each parent list was cut at 100 entries with no check;
- the pager treated any falsy `hasNextPage` as the end;
- the pager reused `endCursor` without checking that it had moved.

## Decision

This extends ADR 0012 and does not replace it.

- **Parent counts.** The history query also asks for each commit's `parents { totalCount }`. A count is metadata, like the SHAs and dates ADR 0012 already allows.
- **Checks while fetching.** The fetch aborts if a commit's parent count is not an integer equal to the number of parents returned. It also aborts if an OID appears twice with different data. An identical repeat is allowed.
- **Strict paging.** `hasNextPage` must be `true` or `false`. When it is `true`, `endCursor` must be a non-empty string that no earlier page used. Anything else aborts. A null flag can't end the fetch early, and a stuck or cycling cursor can't keep it running forever.
- **Closure before either reading.** Before either reading is computed, the head and every parent named by any fetched commit must be in the fetched history.
- **Reachability before either reading.** Every fetched commit must also be reachable from the head. Otherwise an extra commit from a bad fetch could change the date reading and show up as a refusal, not an abort.
- **Outcome.** Every one of these failures aborts with `corpus_history_incomplete`. As in ADR 0012, a fetch that does not cover the history is a failure and not a rule firing. Binoy chose this over a refusal on 2026-12-07. The attempt log's outcome entry records which check failed in a `detail` field, from a closed set: `head_missing`, `parent_missing`, `parents_truncated`, `duplicate_conflict`, `unreachable_commit`, `bad_pager`. It holds no other text, and it is null for every other outcome.

## Consequences

- The audit's probe now aborts, and a regression test keeps it that way.
- The first-parent walk keeps its own abort for a missing SHA. Through setup, the closure check now fires first.
- A real repository is unaffected unless GitHub returns an inconsistent page. Then setup aborts with `corpus_history_incomplete`; the owner decides whether to rerun.
- The pagers in `identities.py` and `protocol_timestamps.py` still have the old paging checks. They are outside issue #24. The follow-ups are #25 (a shared strict pager, used first for the category pager) and #26 (the issue #1 comments pager).
