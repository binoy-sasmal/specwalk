# 0034. Discovery by category listing, with a boundary probe and a search check

**Status:** Accepted (2026-12-09, Binoy)

## Context

Phase 1 found its discussions with the search of ADR 0027 and ADR 0029. Both 2026-12-08 attempts ran on it (#57); the second completed with 20 Request Help discussions in the development window. Exploration had counted 631 through the repository's discussion listing. A counts-only diagnostic confirmed the gap for 2025-01 to 2025-11: the listing gives 1,664 Request Help discussions, search 48, so search finds 2.9% (`docs/audit/2026-12-09-discovery-diagnostic.md`). The search passed its own completeness check throughout, because it compared its results with the count it reported about itself.

The listing (`Repository.discussions`, filtered by category and ordered by creation time) has no date argument. Read oldest first, it can only tell that it has reached a window's end by reading a discussion at or after it. For the development window that end is the cutoff, which the self-blind-holdout rule in CLAUDE.md protects.

The pre-registration change is the 2026-12-09 entry in section 16 (#70). This ADR is #71; the code is #72. The Codex audit of 2026-12-09 (`docs/audit/codex-audit-2026-12-09-discovery-listing.md`, K01–K08) found the first version's exposure bound unenforced at request time; the owner's decisions on it are folded in below.

## Decision

Binoy decided on 2026-12-09 (#57, #71). This supersedes the discovery role of ADR 0027 and ADR 0029, and amends ADR 0019, ADR 0023, ADR 0027, ADR 0028 and ADR 0033.

- **Source.** `specwalk.listing` lists the pinned category (`categoryId` from `manifests/identities.json`), ordered by `CREATED_AT` ascending, selecting `id` and `createdAt` only. Windows are applied client-side: a discussion before the window's start is read, counted as `before_window` and dropped. The span first passes `window()`, so a forbidden span makes zero calls.
- **Boundary rule.** Measured against the window's end, which for the development window is the cutoff. The pre-window pool's end is 2025-12-01T00:00:00Z; phase 1 runs the development window only.
  - **Paging:** pages of 10 (`id createdAt pageInfo`) while the last discussion read is earlier than 120 days before the end. The first request is always a page of 10.
  - **Probe mode:** from then on, each step is two requests at the same cursor.
    1. A **probe**, `first: 1`, selecting `nodes { createdAt }` and nothing else: no `id`, no `pageInfo`, no cursor. GitHub's cursors are opaque but usually encode the sort key, so a cursor from a post-cutoff node would carry post-cutoff data.
    2. If the probed time is before the end, a **fetch**, `first: 1`, selecting `id createdAt pageInfo`. It must return exactly one discussion at the same instant, or `listing_unstable` / `probe_mismatch`. Only a shift to a *different instant* is detected: two discussions tied at the probed instant are indistinguishable to the probe.
  - **Stop.** A probe at or after the end stops the listing; the value is discarded, never stored, logged or shown. A fetch whose `hasNextPage` is false also stops it, with no post-end value received.
  - **Premature end.** Each request after the first is made because the last fetch advertised a next page. An empty probe, or an empty page after an advertised next page, or an empty page that itself advertises more, aborts with `listing_unstable` / `premature_end`.
  - **Crossing.** A fetched page, in either mode, holding a discussion at or after the end aborts with `listing_boundary_crossed`. Before raising, the run sets the count `crossed` (the number of such discussions) and nothing else from the page. An oversized probe holding a post-end time is a crossing too.
  - **Single attempt (amends ADR 0033).** Listing fetches, probes and search pages are boundary-sensitive: each is sent with `single_attempt=True`, and the transport does not retry it. A server error or a timeout on one aborts the run. Other calls keep ADR 0033's bounded retry.
  - **Search pages of 10 (amends ADR 0027).** Search pages ask for `first: 10` (a variable, `PAGE` in `specwalk.search`), not 100. A slice under the cap therefore needs up to 100 pages, and the request ceiling becomes the slice ceiling × 100: December allows 186 slices and 18,600 requests. A search page with more nodes than asked for aborts with `search_response_invalid`, after the boundary pass.
  - **Exposure: one bound for every boundary-sensitive call.** Every listing page, probe and search page receives at most 10 nodes plus one cursor (`endCursor`); the probe receives one node and no cursor. Normal case: a run receives exactly one creation time at or after the end, the probe's, and no other field of that discussion, or none if the category ends first. Worst case, a crossing page from either the listing or search: at most 10 post-window IDs and creation times and one cursor, received in memory; none is stored, logged or shown. A crossing, from the listing or from search (the server ignoring its date bound), records only `crossed`, the number of post-window discussions in the parsed response, as an incident; a listing crossing aborts with `listing_boundary_crossed`, a search crossing with `search_boundary_violation` (ADR 0027, ADR 0029). A probe-mode fetch can cross with one ID, one time and one cursor if the position shifts after its probe. A failed response (a server error, a timeout after partial output, or GraphQL errors beside partial data) is received at most once, since it isn't retried, and can carry up to the requested page size of post-window values; the transport discards it before any check, so no `crossed` can be recorded for it, and the run aborts. These bounds assume the server honours `first`: a larger page aborts with `listing_response_invalid` or `search_response_invalid`, but only after it was received. Titles, bodies and answers are never requested.
- **Pass order on every received node array,** as in ADR 0029:
  1. **Boundary.** `nodes` must be a list, or `listing_response_invalid`. Every node whose `createdAt` parses is checked against the end, so no other fault can hide a crossing.
  2. **Size.** More nodes than `first` asked for aborts with `listing_response_invalid`; a probe with more than one node likewise, after the boundary pass.
  3. **Nodes.** A node that isn't an object with a string `id` and an aware, parseable `createdAt` aborts with `listing_response_invalid`. A decodable legacy ID is refused with `legacy_node_id` (ADR 0015, ADR 0032).
  4. **Order and identity.** `createdAt` must never decrease across the whole listing (equal times are allowed), or `listing_unstable` / `order_decreased`. An ID read twice aborts with `listing_unstable` / `duplicate_id`.
  5. **Pager.** The strict pager (ADR 0016, ADR 0017), on the fetch only; the probe has no pager.
- **Work limit.** At most 3,000 listing requests per call, or `listing_work_limit` before the next request. A run needs about 1,700 (see Consequences); the limit stops a pager that keeps offering new cursors.
- **Completeness against an independent source.** The search of ADR 0027 and ADR 0029 runs over the same window, as a check only, with single-attempt pages. Every date-bounded search hit in the pinned category must be in the listing:
  - A hit the listing has must carry the same instant, or `listing_unstable` / `time_mismatch`.
  - Every hit missing from the listing has its category read with a batched `nodes(ids:)` lookup (at most 100 IDs a request, selecting `id` and `category { id }`). Each returned item must be a Discussion with the requested ID and a well-formed category ID (`DIC_` and more). Anything else, an empty category ID included, aborts with `listing_response_invalid`.
  - A hit in the pinned category that the listing lacks aborts with `listing_incomplete`. Hits in other categories are not counted or recorded.
  - The check is one-way: search finds about 3% of the category, so it can show the listing incomplete but never complete.
- **Reconciliation (rule 11).** Before any discussion is fetched, `listed` for the development window is compared with the exploration's count of 631 (`docs/exploration/2026-12-05-reference-project-selection.md`, Renovate row). A difference of more than 15 is refused with `listing_reconciliation`: the rule judged complete data, and the output is not used until investigated. The refusal records `{"listed": n}`, the one refusal that records a count (amends ADR 0019 and ADR 0033, under which a refusal records `{}`). The constants are `EXPLORATION_DEVELOPMENT_COUNT = 631` and `RECONCILIATION_TOLERANCE = 15` in `specwalk.collect`.
- **Fetch (amends ADR 0033).** Each listed discussion is fetched as in ADR 0028 and ADR 0033.
  - One found outside the pinned category moved during the run: `listing_unstable` / `category_changed`, instead of being counted.
  - One whose `createdAt` is another instant than listed: `listing_unstable` / `time_mismatch`.
  - `fetched` counts discussions fetched in full and passing both checks; ADR 0033's "in or out of the category" no longer applies.
- **Counts (amends ADR 0028 and ADR 0019).** The out-of-category count is dropped (pre-registration section 16, 2026-12-09).
  - A completed run records `listed` (the in-window discussions of the listing) and `bots`.
  - An aborted run may also record `fetched` (ADR 0033) and `crossed`; a reconciliation refusal records `listed`.
  - The permitted keys of `collect-metadata` become `listed`, `bots`, `fetched` and `crossed`. `found`, `out_of_category` and `in_category` were ADR 0028's keys; the four 2026-12-08 attempt-log lines keep them, since counts are checked only when written.
- **Manifest (amends ADR 0028).** `metadata-development.json` replaces `slices` with:
  - `listing`: `page_size` (10), `margin_days` (120), `pages` (pages of 10), `probes`, `before_window` and `listed`;
  - `search_check`: the search's slice records (ADR 0027), unchanged.
- **Allow-list (amends ADR 0023).** Four pairs are added: `Repository.discussions`, `DiscussionConnection.pageInfo`, `DiscussionConnection.nodes` and `Query.nodes`. The other fields the three new queries select were already allowed.
- **Reasons.** New aborts: `listing_response_invalid`, `listing_boundary_crossed`, `listing_work_limit` and `listing_incomplete`, with no detail; and `listing_unstable`, with a detail from the closed set `order_decreased`, `probe_mismatch`, `duplicate_id`, `category_changed`, `premature_end` and `time_mismatch`. New refusal: `listing_reconciliation`, with no detail.
- **Tests.**
  - An autouse guard checks every fake's boundary-sensitive traffic by query kind: listing, probe and search requests are single attempts; a listing or search page asks for at most 10; a probe receives `createdAt` alone, and probes receive at most one post-cutoff time per test; a listing or search page receives no post-cutoff discussion unless the test is marked `crosses_cutoff`, and never more than 10 in one response. Tests marked `plants_guard_violation` break the guard on purpose and assert that it trips.
  - Counterexamples: an all-post-cutoff page after a gap receives 10; a search whose server ignores its date bound receives exactly 10, records `crossed` = 10 and aborts; an oversized search page aborts; a crossing page's IDs, times and cursor appear in no output; an oversized page; an empty probe or page after an advertised next page, including one whose missing discussions search also misses; a 502 carrying partial post-cutoff data is received once (and three times for an ordinary call).
  - A static test checks that the probe selects `nodes { createdAt }` and nothing else, with negative controls.

## Consequences

- **Unverified assumptions,** checked by the first real run:
  - `categoryId` with `orderBy: CREATED_AT ASC` returns every discussion in the category, in creation order. The order check catches a violation that it reads, not an omission.
  - The position after a cursor is the same for the probe and the fetch. The `createdAt` comparison catches a shift to another instant.
  - GitHub honours `first`.
- **Residual coverage gap.** A discussion absent from both the listing and search can't be detected. The subset check covers search's hits only, and the reconciliation compares one count with the exploration's, which also came from the listing. A run that passes every check shows that the checks passed, not that no discussion is missing.
- **Cost.** About 880 pages of 10 from the category's oldest discussion to 120 days before the cutoff (the diagnostic needed 86 pages of 100 to reach 2025-12-01), about 840 probe-mode requests (about 420 discussions in the last 120 days at 105 a month) and a terminal probe: about 1,720 listing requests, against the 3,000 limit. Plus the search (ADR 0027), the category lookups and one metadata fetch per listed discussion. A pre-window run needs about 1,800.
- **Fragility.** A single 5xx or timeout on any of about 1,700 single-attempt requests aborts the run; reruns start over, and each one reads the terminal probe's value again.
- **Search cost.** Pages of 10 make the search about ten times as many requests as with pages of 100: about 30 for the development window's 245 hits across categories, plus one per month slice.
- **Holdout.** This ADR covers the development window and the pre-window pool. Holdout collection (pre-registration stage B, step 8) is specified with the stage B collector.
- **CLAUDE.md** records the listing as the one exception to the two hard rules on reading and querying the holdout window, with the exposure above, and adds a decision rule: completeness is checked against an independent source.
