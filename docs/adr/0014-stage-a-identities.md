# 0014. Stage A identities: the roster, the protocol timestamps and the clean worktree

**Status:** Accepted (2026-12-06, Binoy)

## Context

Pre-registration section 4 pins the reference case by identities recorded at stage A: the repository node ID, the "Request Help" category node ID and the roster as GitHub account IDs. Ticket #8 also requires:
- a stage A summary that cites the protocol timestamps on issue #1;
- the Specwalk commit and the corpus SHA on every manifest.

Building it raised questions the protocol text does not answer:
- which list in `docs/usage/about-us.md` is "core maintainers";
- how a login becomes an account;
- which issue #1 comments count;
- how a recorded commit can be trusted to match the code that ran.

## Decision

- **Roster scope.** The roster is the list under the `### Maintainers` heading of `docs/usage/about-us.md` at the authoritative corpus commit. This is recorded as a deviation-log clarification in pre-registration section 16, in its own pull request, merged before any collection. Lists under other headings ("Maintainers for features", "Valuable contributions") are not on the roster.
- **Roster parsing.**
  - Setup requires exactly one line that reads `### Maintainers`.
  - It takes the list items of the form `- [@x](https://github.com/<login>)` up to the next heading of level 1 to 3.
  - The login comes from the URL. Repeats are dropped.
  - Links in prose are ignored.
  - Repeats that differ only in case are dropped.
  - Any list item in the section that doesn't have that exact form refuses with `roster_unparseable`, so a format change can't shorten the roster silently.
  - A missing, repeated or empty section refuses with `roster_not_found`.
- **Login resolution.**
  - Each login is looked up with GraphQL `repositoryOwner(login:)`, which returns null for an unknown login instead of a GraphQL error.
  - A login resolves only if the result is a `User` with a `databaseId`. That ID is the account ID recorded.
  - Any other result is printed by login and refuses with `roster_unresolved`.
- **Repository and category.**
  - Setup pages through every discussion category.
  - The name must match "Request Help" exactly, case included, for exactly one category. Otherwise it refuses with `category_not_unique`.
- **Protocol timestamps.**
  - Only comments on issue #1 by `github-actions` that start with `**Protocol timestamp**` count. Comments by anyone else are ignored.
  - They are ordered by creation time.
  - A comment is kept when its `docs/pre-registration.md` SHA-256 differs from the previous kept comment's, so a revert (A, B, A) shows as three changes.
  - The first kept comment must be the stage A commit `a0198ed1919666e8b23adf21aefa257bc351a166`.
    - If no counted comment is for that commit, setup refuses with `timestamp_missing`.
    - If any earlier comment exists, even one with the same hash, it refuses with `timestamp_not_first`.
  - A counted comment missing a field aborts the run.
  - `manifests/stage-a.md` lists every kept comment.
- **Clean worktree.**
  - Setup refuses with `worktree_dirty`, before any external call, if a tracked file outside `manifests/` differs from HEAD.
  - Otherwise it records HEAD as the Specwalk commit.
  - `manifests/` is excluded because every run appends to the attempt log there, this run's start entry included.
  - Untracked files are not checked.
- **Writing.**
  - Every check runs before replacing either result manifest.
  - Each manifest is written to a temporary file in `manifests/` and renamed into place. Temporary files are gitignored.
  - The two files are replaced one after the other, not together. If the second write fails, the run is logged as aborted, and the author reruns setup before committing.
  - Every manifest carries the extraction time, the gh version, the Specwalk commit and the corpus SHA.

## Consequences

- **Logins are resolved at extraction time, not as of the cutoff.** A login renamed since the cutoff refuses. A login renamed and then taken by someone else would resolve to the wrong account, so the owner reviews the committed account IDs before collection.
- **`@rarkins` is not on the roster** (the file says he maintained Renovate through August 2025). Cases whose answer he wrote or accepted are not eligible in either window.
- **The timestamp rule depends on the workflow's comment format.** Changing `protocol-timestamp.yml` can make setup abort until this parser follows.
- **The worktree check has limits.** It doesn't see untracked files or changes under `manifests/`, so an untracked module that changes behaviour would go unnoticed. That is accepted for a run the author makes deliberately.

## Errata

- Erratum 2026-12-06 (#8): 'Pre-window cases whose answer he wrote or accepted are not eligible' corrected to 'Cases whose answer he wrote or accepted are not eligible in either window'; decision unchanged.
- Erratum 2026-12-07 (#28): 'before the first write' corrected to 'before replacing either result manifest'; decision unchanged.
