# 0029. Search hardening: boundary first, exact counts, split reconciliation, ID conflicts

**Status:** Accepted (2026-12-08, Binoy)

## Context

The Codex pre-collection audit of 2026-12-08 found two blockers in the discussion search of ADR 0027:
- **G02.** A first page that reports 1,000 or more goes to the split branch before any node is read. A result at or after the cutoff on that page is either ignored, when the clean children complete, or reported as `search_cap_reached`.
- **G05.** A split parent's count is never compared with its children's, so a parent reporting 1,000 whose children all report 0 completes with nothing found. A second `createdAt` for an ID silently overwrites the first. A Python `bool` passes as a count.

Ticket #50 closes both before the first real phase-1 run.

## Decision

Binoy decided on 2026-12-08 (ticket #50). This amends ADR 0027 and extends the ADR 0019 detail table.

- **Three ordered passes on every returned page:** the first page, a capped page that will be discarded, and every later page.
  - **Boundary.** A page whose `nodes` field is missing, null or not a list aborts with `search_response_invalid`. Otherwise every node whose `createdAt` parses is checked against the cutoff. At or after it, the run aborts with `search_boundary_violation`. Only the time is read, so a missing or legacy ID, a malformed node or a changed count elsewhere on the page can't hide the boundary evidence. Nothing from the page has been stored yet.
  - **Count.** `discussionCount` must be an exact non-negative `int`. A `bool`, a negative number, a float, a string or a missing count aborts with a new reason, `search_response_invalid`. A later page's count is then compared with the first page's, as before (`pager_invalid` / `count_changed`).
  - **Nodes.** A null node or an empty object `{}` is skipped, as before. A malformed node (any other non-dict, such as `0`, `""` or `[]`; a missing or non-string `id`; a missing, naive or unparseable `createdAt`) now aborts with `search_response_invalid`. Before this ADR it raised a fixed-message `ValueError`, which the attempt log recorded as `unexpected_error`. An ID without the `D_` prefix is still refused with `legacy_node_id`.
- **Before the cap branch.** All three passes run on a slice's first page before the split decision. A capped page that holds a boundary node therefore makes exactly one request and aborts with `search_boundary_violation`. A capped one-day slice with such a node aborts the same way, not with `search_cap_reached`.
- **Split reconciliation.** When a slice splits, the sum of its children's reported counts must equal its own reported count. The check runs once the last child's first page has arrived, before that child's own cap branch, and it holds at every level of nesting. A mismatch aborts with a new reason, `search_split_mismatch`, whose detail comes from a closed set: `children_exceed` (the children's sum is above the parent's count) or `children_short` (it is below).
- **ID conflicts.** A new reason, `search_id_conflict`, takes a detail from a closed set:
  - `time_conflict`: one ID arrives with two different `createdAt` instants, within one slice or across slices, capped pages included. Times are compared as parsed instants, so `Z` and `+00:00` agree.
  - `leaf_overlap`: one kept ID appears in two leaves. Slices are disjoint, so this only fires if the slicing itself is wrong.

  The ticket asked for these as aborts with no detail; the owner chose a reason with two details instead.
- **Reasons and details.** `search_response_invalid` is an abort without a detail. `search_split_mismatch` is an abort that may carry `children_exceed` or `children_short`. `search_id_conflict` is an abort that may carry `time_conflict` or `leaf_overlap`. The reason-to-detail map lists all four details.

## Consequences

- **Unverified assumptions behind reconciliation.** Two assumptions can't be checked offline:
  - `discussionCount` is the total number of matches, not a number capped at 1,000.
  - `created:` ranges are second-granular, so the children partition their parent exactly.

  If either is false, every split aborts with `search_split_mismatch`, most likely with `children_exceed` for a capped count (the parent shows 1,000 while its children add up to more) and either detail for a rounded range. That failure is safe, and the first live run shows which assumption holds.
- **IDs held in memory.** For the whole call, the run-wide time map holds every checked ID: kept ones, dropped `out_of_window` ones and those on capped pages. They are used for the conflict check only and are never written to a record, message or file. ADR 0027's rule now covers this map too: error handling never records frame locals.
- **Changed outcomes.**
  - A malformed node, or a page whose `nodes` field isn't a list, is now recorded as `search_response_invalid` rather than `unexpected_error`.
  - A capped page with a legacy ID used to split. It is now refused with `legacy_node_id`, because the node pass runs before the split.
  - Conflicts compare parsed instants, not raw strings: `2025-12-02T00:00:00Z` and `2025-12-02T01:00:00+01:00` are the same time.
- **Naive times.** A naive `createdAt` is malformed, even one that would read as past the cutoff: it aborts with `search_response_invalid`, not `search_boundary_violation`. Either way the run stops before anything is stored.
- **Reason precedence.** Reconciliation runs when the last child's first page arrives, so an earlier child can abort first with `search_cap_reached` or `search_incomplete`. The run aborts either way.
- **Cost.** One more pass over each page's nodes, which is negligible next to the requests.
