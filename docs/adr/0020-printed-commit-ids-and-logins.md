# 0020. Printed commit IDs and roster logins are checked first

**Status:** Accepted (2026-12-07, Binoy)

## Context

ADR 0019 keeps data-derived text out of the transport, the warning printer and the attempt log. The #27 review found two other console prints that show values from GitHub or the corpus without checking their format first (issue #33):

- `check_corpus_commit` prints the default branch head (the `oid` GitHub returns) and the two readings taken from the fetched history.
- `resolve_roster` prints each login it can't resolve. It accepts any list, so it doesn't itself guarantee the login passed `parse_roster`'s pattern.

## Decision

Binoy decided the codes and outcomes on 2026-12-07. This extends ADR 0019 to the console. It amends ADR 0014: a login is now checked before it is resolved.

- **Commit IDs.** A commit ID is printed only if it is exactly 40 lowercase hex characters. The check covers every SHA `check_corpus_commit` prints: the pinned SHA, the head, the first-parent reading and the date reading. A bad head aborts before the history is fetched. A bad reading aborts before it is printed or compared. Anything else aborts with `commit_id_malformed`.
- **Roster logins.** `resolve_roster` checks every login against the roster login pattern, `[A-Za-z0-9-]+`, the same pattern `parse_roster` uses. It checks before any query. A login that fails aborts with `roster_login_malformed`.
- Both are `Aborted`, not `Refused`: a check found bad data; no protocol rule fired. Neither takes a detail, so ADR 0019's table is unchanged. Neither prints any part of the value.

## Consequences

- A malformed head or reading can't be inspected from the console. Finding it needs a manual query outside Specwalk.
- A caller that passes `resolve_roster` unchecked logins gets an abort, not a partial roster.
