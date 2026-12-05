# 0012. Determining the authoritative corpus commit

**Status:** Accepted (2026-12-05, Binoy)

## Context

Pre-registration section 4 defines the authoritative corpus commit as "the last commit on the default branch with a committer date before 2026-06-01T00:00:00Z". Exploration found `6f9411c7d48238544861baca9b6b484d73899b39`, and the setup script must recompute it and stop on a mismatch. The rule can be read two ways:
- the **first-parent reading** walks the default branch's first parents;
- the **date reading** takes the latest committer date across the whole history.

The stage A spec (#5) and ticket #7 require both readings to equal the pinned SHA, and say API date filters must never be trusted. Building it raised questions the protocol text does not answer:
- what to fetch;
- whether to narrow it by date;
- what a tie means;
- how to treat a history that ends early;
- what order the API lists parents in.

## Decision

- **Metadata only.** Setup fetches the default branch head and its history through the GitHub GraphQL API, and asks only for each commit's SHA, committer date and parent SHAs. It never asks for messages, authors or any other text. Messages of commits after the cutoff can quote or link holdout discussions, which must not reach the workspace. The head SHA is read once, and history is paged from that SHA, so a push during the run cannot mix two heads.
- **Full history, no date filter.** The history query has no `since` or `until`. Both readings are computed client-side over the complete history. Setup runs once, so the paging cost is worth being independent of how the server handles dates.
- **A tie refuses.** If two or more commits share the latest committer date before the cutoff, the date reading is ambiguous. Setup refuses with `corpus_date_tie` and leaves the decision to the owner.
- **Running past the fetched history aborts.** If the first-parent walk reaches a SHA that is not in the fetched history, the fetch has failed: no rule fired. The run is aborted with `corpus_history_incomplete`. A walk that reaches a root commit with no commit before the cutoff, or a history with no commit before the cutoff, is refused with `corpus_commit_not_found`.
- **Parent order is assumed.** The first-parent walk assumes the GraphQL `parents` connection lists parents in git order, first parent first. The tests use synthetic data, so they can't check this.

## Consequences

- The first step of setup makes one GraphQL call per 100 commits on the default branch, which is several hundred calls. That is slow but acceptable for a run made once.
- No text of any commit after the cutoff is downloaded. SHAs and dates of commits after the cutoff are, an accepted exposure like the phase 1 metadata in the stage A spec.
- The first real run cross-checks the parent-order assumption, because `6f9411c` was found independently, by a different method, during exploration. This catches a wrong order only if it changes the walk's result: on a mostly linear history a wrong order could still give the pinned SHA. If the assumption proves wrong, a later ADR supersedes this one.
- Any tie or incomplete history stops stage A until the owner decides. The script never resolves either by itself.
