# 0022. Comment order is checked by protocol state, not by commit

**Status:** Accepted (2026-12-07, Binoy)

## Context

ADR 0018 requires that successive counted comments' commits "must not go backwards along first-parent history". On 2026-12-07 GitHub Actions failed to start runs from about 19:27Z.

- PR #38 merged at 19:35:37Z as `df7c6d1`; it changed the pre-registration. PR #39 merged next as `e819c2a`, with the pre-registration unchanged.
- A manual `workflow_dispatch` run stamped `e819c2a` at 19:46:57Z. #38's push run, delayed by about 12 minutes, then stamped `df7c6d1` at 19:47:28Z.
- Both comments carry the same pre-registration hash: they cover one protocol state, in reverse commit order. The next setup run would refuse with `out_of_order`.

No protocol rule is affected: both comments attest the same pre-registration state, and the row for that state is still one of its commits.

## Decision

Binoy decided on 2026-12-07. This amends ADR 0018's ordering rule.

- **Order.** Successive counted comments must not go backwards in protocol-state index. Within one protocol state, any commit order is allowed.
- **Refusal.** `out_of_order` now means: a comment's commit is in an earlier protocol state than the comment before it. Its place in the order of details is unchanged.
- **Unchanged.** Row selection (the change-point reduction), the other details and their order.

## Consequences

- A late or re-run workflow inside one protocol state no longer blocks setup.
- A comment that goes back to an earlier protocol state still refuses, including a revert's earlier state with the same hash.
- The row for a protocol state can now be a later commit than another comment of that state. ADR 0018 already allows any commit of the state as its row.
