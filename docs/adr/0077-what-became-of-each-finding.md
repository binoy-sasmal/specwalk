# 0077. v0.2: `spec.md` says what became of each finding and what a gap rests on

**Status:** Proposed (2026-12-26; ticket #187). Accepted when the PR that adds it is merged. It departs from ADR 0056 ("IDs only, never the queries") and follows ADR 0059 (rebuild from the log, don't log), without editing them. No pinned model, provider, generation parameter, corpus SHA, threshold, seed, budget or prompt cap changes.

## Context

`spec.md` listed findings and the requirements that cite them, and no more. A reader could not tell a finding the generator ignored from one its prompt never held (findings are hidden from the tail to fit the cap), and a gap showed only search IDs, so nobody could judge what had been searched for.

## Decision

- Every finding has one status line: `not shown to the generator (prompt limit)`, `shown, cited by no requirement`, or `shown, cited by R1, R3`.
- A fixed line under Findings says a citation is a link the generator chose, not proof that the requirement deals with the finding.
- Each gap lists the searches it cites, each with the number of blocks it returned and the scout's query, quoted and escaped. A fixed line under Gaps says a gap is unresolved until the source owner confirms it. It appears only when a gap is listed. A search cited by two gaps is printed under both.
- What was shown is rebuilt, not logged: `engine._spec_text` builds the generator's prompt from the log before the accepted draft. The state after it has lost the retry note, which takes prompt space. The write, a resume and `--verify` all use it.
- `spec.md` is rendered with `spec-md-v4`. The limitations now name the block counts among the numbers code writes.
- No new reason code. Judging whether a source supports a requirement, matching keywords, the order in which findings are hidden and refusing a draft are unchanged.

## Consequences

- **Older logs no longer resume or verify** with a build that has this change: the fingerprint differs (`templates`).
- `spec.md` is longer, and repeats a query when several gaps cite its search.
- A query may quote the public docs, as a claim already may.
- A search's block count says how many blocks came back, not that they were relevant.
- Pre-registration section 16: no row (v0.2 is not an evaluation run).

## Independent source (decision rule 11)

For what was shown: the prompt rebuilt from the corpus index, the fingerprinted template and the prompt cap, the same computation `--verify` and a resume check a logged draft's citations against. The queries and returned locators come from the log, and the replay of every tool call checks them against the corpus index.
