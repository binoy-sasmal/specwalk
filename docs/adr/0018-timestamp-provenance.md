# 0018. Timestamp provenance: rows checked against first-parent history

**Status:** Accepted (2026-12-07, Binoy)

## Context

An independent audit (2026-12-06, findings F08 and F09, issue #26) found that the stage A summary's protocol-timestamp rows are less well grounded than they look.

- **F08.**
  - The protocol-timestamp workflow can be dispatched manually from any ref.
  - Setup trusts the commit, run URL and SHA-256 that a bot comment states. It doesn't check them against `main`.
  - A manual run on another ref, a missing comment, or comments posted out of push order can produce a well-formed summary that does not match `main`.
- **F09.** The column labelled "Run started" is `date -u` run inside the hash step. That is the runner's clock at that step, not GitHub's run start.

The audit checked the current three rows offline. It walked `main`'s first-parent history, hashed the `docs/pre-registration.md` blob at each commit and kept each change. The three change points matched the rows.

Issue #26 also moves the issue #1 comments pager onto the shared strict pager, as ADR 0017 noted.

## Decision

This amends ADR 0014's protocol timestamp rules and extends ADR 0017's detail rule. Binoy decided each point on 2026-12-07.

- **What a timestamp attests.**
  - A timestamp attests to `main`'s state at the pushed tip.
  - Intermediate commits inside one push are not protocol states.
- **Runs.**
  - Setup reads the local first-parent history of HEAD, the Specwalk commit it records.
  - It reads from the stage A commit to HEAD, and hashes the exact `docs/pre-registration.md` blob bytes at each commit.
  - Consecutive commits with the same hash form a run, so a revert (A, B, A) is three runs.
  - Each run must have exactly one kept row, in order, whose commit is in that run. The pushed tip can be any commit of the run.
- **Refusal.** Setup refuses with `timestamp_history_mismatch` when the local history is complete but disagrees with the rows. It records the first detail that applies:
  - `commit_outside_run`: a row's commit is not on that history, for example a run from another ref.
  - `digest_mismatch`: a row's SHA-256 differs from its commit's blob.
  - `out_of_order`: a later row is for an earlier run.
  - `extra_row`: two rows fall in one run.
  - `missing_row`: a run has no row, including a pre-registration change at HEAD that no comment covers.
- **Abort.** Setup aborts with `local_history_incomplete` when the local history can't answer:
  - `shallow_repository`: the clone is shallow.
  - `stage_a_not_on_first_parent`: the stage A commit is not on HEAD's first-parent history.
  - `prereg_missing`: a commit from stage A on has no `docs/pre-registration.md` blob.
- **Order.** Both checks run after the comments are read and before any write.
- **Columns.** `manifests/stage-a.md` has these columns:
  - "Runner time at hash step (UTC)": the comment's "Run started" line, which is the runner's clock inside the hash step.
  - "Comment created (UTC)": the comment's `createdAt`, set by GitHub.
  - The workflow's comment format is unchanged, so historical comments still parse.
- **Dispatch.** The workflow's job runs only when `github.ref` is `refs/heads/main`. A manual run on another ref records nothing.
- **Comments pager.**
  - The issue #1 comments pager uses `specwalk.paging.next_cursor`.
  - It aborts with `pager_invalid` / `connection_changed` if the issue ID differs between pages.
- **Detail.**
  - `detail` may now be non-null on a refusal.
  - It is non-null only for these reasons:
    - `corpus_history_incomplete`
    - `pager_invalid`
    - `timestamp_history_mismatch`
    - `local_history_incomplete`
  - It is null for every other outcome.

## Consequences

- **The rule assumes `main` changes only through PR merges**, so each push adds one first-parent commit.
  - The assumption is enforced by repository settings: a PR is required for `main`, and rebase merging is disabled.
  - A direct push that changes the pre-registration twice leaves a run with no row, and setup refuses with `missing_row`. Local git can't tell that apart from a lost comment, so the strict reading is the safe one.
- **Setup must run from a full clone** whose HEAD contains every timestamped commit. It also fails when HEAD carries an untimestamped pre-registration change: a branch behind `main` refuses with `commit_outside_run`, and a branch with an unpushed change refuses with `missing_row`.
- **The check proves agreement with local git, not with GitHub's `main`.** A rewritten local history would need matching comments to pass, and GitHub sets the comment creation time.
- **Neither time is GitHub's run start.**
  - The runner time is the runner's clock.
  - The comment creation time is server-set, but comes after the run.
- **Some audit points are not done here.**
  - The parser does not check for repeated fields in a comment (F08).
  - Mapping each detail to its reasons is still not checked in code (#27).
