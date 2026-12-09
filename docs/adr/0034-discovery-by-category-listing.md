# 0034. Discovery by category listing, with a boundary probe and a search check

**Status:** Accepted (2026-12-09, Binoy)

## Context

Phase 1 found its discussions with the search of ADR 0027 and ADR 0029. Both 2026-12-08 attempts ran on it (#57); the second completed with 20 Request Help discussions in the development window. Exploration had counted 631 through the repository's discussion listing. A counts-only diagnostic confirmed the gap for 2025-01 to 2025-11: the listing gives 1,664 Request Help discussions, search 48, so search finds 2.9% (`docs/audit/2026-12-09-discovery-diagnostic.md`). The search passed its own completeness check throughout, because it compared its results with the count it reported about itself.

The listing (`Repository.discussions`, filtered by category and ordered by creation time) has no date argument. Read oldest first, it can only tell that it has reached a window's end by reading a discussion at or after it. For the development window that end is the cutoff, which the self-blind-holdout rule in CLAUDE.md protects.

The pre-registration change is the 2026-12-09 entry in section 16 (#70). This ADR is #71; the code is #72.

## Decision

Binoy decided on 2026-12-09 (#57, #71). This supersedes the discovery role of ADR 0027 and ADR 0029, and amends ADR 0019, ADR 0023, ADR 0028 and ADR 0033.

- **Source.** `specwalk.listing` lists the pinned category (`categoryId` from `manifests/identities.json`), ordered by `CREATED_AT` ascending, selecting `id` and `createdAt` only. Windows are applied client-side: a discussion before the window's start is read, counted as `before_window` and dropped. The span first passes `window()`, so a forbidden span makes zero calls.
- **Boundary rule.** Measured against the window's end, which for the development window is the cutoff.
  - **Far mode:** pages of 100 (`id createdAt pageInfo`) while the last discussion read is earlier than 60 days before the end.
  - **Near mode:** from then on, each step is two requests at the same cursor.
    1. A **probe**, `first: 1`, selecting `nodes { createdAt }` and nothing else: no `id`, no `pageInfo`, no cursor. GitHub's cursors are opaque but usually encode the sort key, so a cursor from a post-cutoff node would carry post-cutoff data.
    2. If the probed time is before the end, a **fetch**, `first: 1`, selecting `id createdAt pageInfo`. It must return exactly one discussion with the same instant, or the run aborts with `listing_unstable` / `probe_mismatch`.
  - **Stop.** A probe at or after the end, or an empty probe, ends the listing. The probed value is discarded: never stored, logged or shown.
  - **Crossing.** Any fetched page, in either mode, holding a discussion at or after the end aborts with `listing_boundary_crossed`. Before raising, the run sets the count `crossed` (the number of such discussions) and nothing else from the page.
  - **Exposure.** In the normal case a run reads exactly one creation time from the holdout window and no other field. In the abort case it receives up to 99 holdout-window IDs and creation times in memory; none is stored, logged or shown. Titles, bodies and answers are never requested.
- **Pass order on every fetched page,** as in ADR 0029:
  1. **Boundary.** `nodes` must be a list, or `listing_response_invalid`. Every node whose `createdAt` parses is checked against the end, so no other fault can hide a crossing.
  2. **Nodes.** A node that isn't an object with a string `id` and an aware, parseable `createdAt` aborts with `listing_response_invalid`. A decodable legacy ID is refused with `legacy_node_id` (ADR 0015, ADR 0032).
  3. **Order and identity.** `createdAt` must never decrease across the whole listing (equal times are allowed), or `listing_unstable` / `order_decreased`. An ID read twice aborts with `listing_unstable` / `duplicate_id`.
  4. **Pager.** The strict pager (ADR 0016, ADR 0017), on the fetch only; the probe has no pager.
- **Work limit.** At most 3,000 listing requests per call, or `listing_work_limit` before the next request. A run needs about 100 far pages and a few hundred near-mode requests (see Consequences); the limit stops a pager that keeps offering new cursors.
- **Completeness against an independent source.** The search of ADR 0027 and ADR 0029 runs unchanged over the same window, as a check only. Every search hit missing from the listing has its category read with a batched `nodes(ids:)` lookup (at most 100 IDs a request, selecting `id` and `category { id }`).
  - Each returned item must be a Discussion with the requested ID and a well-formed category ID (`DIC_` and more). Anything else, an empty category ID included, aborts with `listing_response_invalid`.
  - A hit in the pinned category that the listing lacks aborts with `listing_incomplete`.
  - Hits in other categories are not counted or recorded.
  - The check is one-way: search finds about 3% of the category, so it can show the listing incomplete but never complete.
- **Fetch (amends ADR 0033).** Each listed discussion is fetched as in ADR 0028 and ADR 0033. A listed discussion that `fetch_discussion` finds outside the pinned category moved during the run; it aborts with `listing_unstable` / `category_changed` instead of being counted. `fetched` therefore counts listed discussions fetched in full; ADR 0033's "in or out of the category" no longer applies.
- **Counts (amends ADR 0028 and ADR 0019).** The out-of-category count is dropped (pre-registration section 16, 2026-12-09).
  - A completed run records `listed` (the in-window discussions of the listing) and `bots`.
  - An aborted run may also record `fetched` (ADR 0033) and `crossed`.
  - The permitted keys of `collect-metadata` become `listed`, `bots`, `fetched` and `crossed`. `found`, `out_of_category` and `in_category` were ADR 0028's keys; the four 2026-12-08 attempt-log lines keep them, since counts are checked only when written.
- **Manifest (amends ADR 0028).** `metadata-development.json` replaces `slices` with:
  - `listing`: `page_size`, `margin_days`, `pages`, `probes`, `before_window` and `listed`;
  - `search_check`: the search's slice records (ADR 0027), unchanged.
- **Allow-list (amends ADR 0023).** Four pairs are added: `Repository.discussions`, `DiscussionConnection.pageInfo`, `DiscussionConnection.nodes` and `Query.nodes`. The other fields the three new queries select were already allowed.
- **Reasons.** New aborts: `listing_response_invalid`, `listing_boundary_crossed`, `listing_work_limit` and `listing_incomplete`, with no detail; and `listing_unstable`, with a detail from the closed set `order_decreased`, `probe_mismatch`, `duplicate_id` and `category_changed`.
- **Tests.**
  - An autouse fixture counts every discussion at or after the cutoff that the fake serves to a listing query, and fails a test in which it served more than one. Tests that cross on purpose opt out and assert the abort and its count.
  - A static test checks that the probe selects `nodes { createdAt }` and nothing else, with a negative control.
  - Sentinel tests show that a post-cutoff probe value appears in no exception, console stream, log record or file.

## Consequences

- **Unverified assumptions,** checked by the first real run:
  - `categoryId` with `orderBy: CREATED_AT ASC` returns every discussion in the category, in creation order. The order check catches a violation that it reads.
  - The position after a cursor is the same for the probe and the fetch. The `createdAt` comparison catches a shift.
  - The 60-day margin holds: a far page crosses only if fewer than about 100 Request Help discussions fall in the last 60 days before the cutoff. The development window averages about 105 a month (631 over six months, exploration), so about 210 are expected: about 2× headroom. (The figure of about 320 given when the margin was chosen used 2025's volume; volume fell through 2025, to 107 in November.) A crossing aborts safely.
- **Cost.** About 100 far pages, about 420 near-mode requests and a few category lookups, plus the search as before (ADR 0027).
- **The check is weak by design.** A listing that silently drops discussions search also misses goes unnoticed; the diagnostic's monthly comparison is the evidence that the listing is the more complete source.
- **Holdout.** This ADR covers the development window and the pre-window pool. Holdout collection (pre-registration stage B, step 8) is specified with the stage B collector.
- **CLAUDE.md** records the boundary probe as the one exception to the hard rule on querying the holdout window, and adds a decision rule: completeness is checked against an independent source.
