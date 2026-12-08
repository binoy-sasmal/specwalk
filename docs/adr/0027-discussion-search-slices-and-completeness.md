# 0027. Discussion search: slices, split, re-check and completeness

**Status:** Accepted (2026-12-08, Binoy)

## Context

Pre-registration section 9, stage A step 2, requires a date-safe collection: GitHub's discussion search with a server-side creation-date range, split so no query exceeds the result cap, plus a completeness check against the counts. Section 5 defines the windows. The 2026-12-05 deviation-log entry adds the pre-window pool, collected the same way. Ticket #11 builds this search. Audit F04 adds two requirements: only validated windows and approved metadata fields are accepted, and a forbidden window makes zero transport calls.

## Decision

Binoy decided on 2026-12-08 (ticket #11).

- **Scope.** `specwalk.windows` and `specwalk.search` form a library. `find_discussions(gh, span)` returns the kept IDs (`id → createdAt`) and one record per slice. #12 owns:
  - the `specwalk collect` subcommand;
  - the freeze gate;
  - the attempt-log command, with its windows and count keys;
  - writing the records into the collection manifest.
- **Windows.** The named windows are `development` [2025-12-01, 2026-06-01) and `pre-window` [2025-06-01, 2025-12-01), half-open and in UTC.
  - `window()` rejects naive datetimes and normalises offsets to UTC.
  - It refuses with `window_guard` unless start < 2026-06-01T00:00:00Z and end ≤ it.
- **Query builder, guarded on its own.** Search ranges are inclusive, so a slice [start, end) becomes `repo:renovatebot/renovate created:<start>..<end − 1 s>`.
  - Both bounds are written in full as `YYYY-MM-DDTHH:MM:SS+00:00`.
  - Bounds must be whole seconds, so the last included second is exact.
  - The builder refuses with `window_guard` unless both the start and the last included second are before the cutoff.
  - There is no category qualifier: #12 checks the category client-side by node ID.
- **Guards before any call.** `find_discussions` first passes its span through `window()`. An empty or reversed span is therefore an error, not an empty result, and the slices are UTC months whatever offset the span was given in. It then builds the query for every month slice before its first request. A forbidden span therefore makes zero transport calls. Split pieces are sub-ranges of a checked slice and are checked again when built.
- **Slices and split.**
  - The first slices are calendar months in UTC.
  - If a slice's first page reports a count at or above 1,000, that page is discarded and the slice is never paged. It is recorded with `split: true` and replaced, in order, by smaller pieces.
  - A slice longer than 7 days splits into consecutive 7-day runs from its start, the last one shorter. A shorter slice splits into 1-day runs.
  - A slice of one day or less at the cap aborts with `search_cap_reached`.
- **Paging.** Each slice is paged 100 at a time with the strict pager rule (ADR 0016, ADR 0017).
  - A reported count that differs between pages of one slice aborts with `pager_invalid` and a new detail, `count_changed`. This extends the ADR 0019 detail table: `pager_invalid` now allows `bad_has_next_page`, `bad_cursor`, `connection_changed` and `count_changed`.
  - A rerun starts over: retries belong to stage B (section 9.4).
- **Nodes.**
  - A null or empty node (a result type other than Discussion) is skipped. The completeness check then fails if the slice is short.
  - A node missing `id` or `createdAt`, or with a naive or unparseable time, raises a fixed-message error, never chained to the value.
  - A `createdAt` at or after the cutoff aborts at once with a new reason, `search_boundary_violation`: the server didn't honour the bound. The check runs before the ID is stored, so the ID and time are in no set, record, message or file.
  - An ID without the `D_` prefix is refused with `legacy_node_id` (ADR 0015).
- **Completeness, before the drop.** Duplicates are removed first, then the slice's unique retrieved IDs must equal its reported count, or the run aborts with a new reason, `search_incomplete`. A duplicate therefore fails the check when it took the place of a missing ID: count 3 with pages `[a,b]`, `[b]` aborts, while `[a,b]`, `[b,c]` passes with one duplicate counted.
- **Client-side re-check, against the slice.** Each unique result is re-checked against its own slice, which lies inside the window. Results outside it are dropped and counted as `out_of_window`, never kept as IDs. Slices don't overlap, so the kept IDs of different slices are disjoint.
- **Records.** A completed slice records `query`, `start`, `end`, `reported`, `split: false`, `unique`, `duplicates`, `out_of_window` and `kept`. A split slice records `query`, `start`, `end`, `reported` and `split: true`. Records hold counts, never a dropped ID.
- **Work ceilings.** Each call has a hard ceiling derived from its span.
  - **Slices:** `2 × 3 × days`, where days is the span's length in days, rounded up. The month, week and day levels each split the span into at most one slice per day, and the result is then doubled.
  - **Requests:** the slice ceiling × 10, because `first: 100` means a slice under the cap fits in 10 pages.
  - Reaching either ceiling aborts with a new reason, `search_work_limit`, before the next slice or request.
  - December, for example, allows 186 slices and 1,860 requests, and the development window 1,092 and 10,920.
  - This stops a pager that keeps offering new cursors (the strict pager only refuses a repeated one) and a split that never shrinks.
- **Test timeout.** pytest-timeout, a dev dependency, fails any test after 60 s (`timeout = 60` in `pyproject.toml`), so a hang fails the run instead of stalling CI. It was shown with a planted bug that made a one-day slice split into itself: the run failed on the timeout after 62 s, and with the ceilings in place it fails in 1 s with `search_work_limit`.
- **New reasons.** `search_cap_reached`, `search_incomplete`, `search_boundary_violation` and `search_work_limit` are aborts and take no detail.
- **Metadata only.** The query selects `discussionCount`, the pager fields, and `id` and `createdAt` on `Discussion`. Those six pairs are on the ADR 0023 allow-list.
- **Tests.**
  - An autouse fixture checks, after every test, that every recorded search request carries exactly one `created:` range and that both bounds are before the cutoff.
  - Sentinel tests show that neither a boundary-violating result nor a dropped result appears in any exception, console stream, log record or file.

## Consequences

- **Unverified assumption.** GitHub's acceptance of `created:<datetime>..<datetime>` with an explicit `+00:00` offset can't be checked offline. The author's first real development run confirms it.
- **What the checks can't see.** The completeness check can't detect a server-side shift of a boundary, because a shifted slice can still be complete. Only `out_of_window` hints at a shift, and `search_boundary_violation` catches the one that matters: a result past the cutoff.
- A slice whose count changes mid-run fails the whole run. On a closed past window this should be rare: a discussion deleted or transferred during the run.
- Each slice of 1,000 results or more costs one discarded request before it splits.
- A `search_boundary_violation` traceback's frame locals still hold the offending node. Error handling must never record locals: the CLI's error record lists frames only (ADR 0019), and #12 must keep it that way.
