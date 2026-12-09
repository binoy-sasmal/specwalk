# 0037. The search check records how many hits it checked against the listing

**Status:** Accepted (2026-12-09, Binoy)

Amends ADR 0034's Counts bullet and its reconciliation refusal, which records `listed` only.

## Context

`listing.check_against_search` (ADR 0034) is phase 1's independent completeness check. Every in-window search hit the listing has must carry the same instant. Every hit the listing lacks gets a category lookup, and a miss in the pinned category aborts with `listing_incomplete`.

The check recorded nothing about how many of its hits were in the pinned category, so nothing showed how much it corroborated:
- the manifest's `search_check` slice records count hits across all categories;
- the attempt log recorded `listed` and `bots`;
- hit IDs are kept in memory only.

With no hit in the pinned category, the check passes vacuously, even when search returns nothing at all, and no record shows that. Ticket #81.

## Decision

Binoy decided on 2026-12-09 (plan for #81).

- **Definition.** `search_in_category` is the number of in-window search hits that the listing has: `len(hits ∩ listed)`.
  - `check_against_search` returns it with the slice records, only after every category lookup has passed.
  - Every counted hit is therefore in the pinned category and was checked for the same instant. A pinned-category hit missing from the listing has already aborted the run.
- **Name.** It is not `in_category`. ADR 0028 used `in_category` as an attempt-log key with another meaning, and the four 2026-12-08 attempt-log lines still carry it (ADR 0034). One key keeps one meaning.
- **Where it is recorded.** It goes in the run's `counts`, wherever the search check has completed:
  - **completed run:** `{"listed": n, "bots": b, "search_in_category": m}`. The manifest's `counts` and the attempt log's outcome are the same dict, so `metadata-<window>.json` and the attempt log both carry it;
  - **reconciliation refusal:** `{"listed": n, "search_in_category": m}` (amends ADR 0034's `{"listed": n}`);
  - **abort during the discussion fetch:** `{"fetched": k, "search_in_category": m}`.

  It is not recorded for aborts before or during the search check. A listing abort keeps `listed_so_far` and `probe_mode` (ADR 0035), a crossing keeps `crossed` only, and a `listing_incomplete` abort records `{}`.
- **Unchanged.** The manifest's `search_check` stays the list of slice records ADR 0034 defines.
- **Permitted keys.** `search_in_category` is added to the permitted counts of `collect-metadata`.
- **Zero.** A run with `search_in_category: 0` completes. Nothing refuses or aborts on it.
- **Tests.** All with synthetic data:
  - all, some and none of the hits in the category, and no hits at all;
  - negative controls showing that the count is the intersection, not the number listed or the number of hits;
  - end to end: a completed run, the refusal and a fetch abort;
  - end to end, a run that completes with 0: once with only off-category hits, once with no hits;
  - end to end, three aborts inside the search check (`listing_incomplete`, a time mismatch and an invalid category lookup) that record `{}`. A search crossing still records `{"crossed": 1}` only.

## Consequences

- A reader can now see how much the independent check corroborated, and a vacuous pass shows as 0.
- **The development run's value is unknown, and can't be recovered without a rerun.** Its manifest (attempt `7382b6d5…`) predates the key, and search hit IDs were kept in memory only. That run's evidence is the abort-on-miss guarantee over its 246 search hits across all categories: any of them in the pinned category and missing from the listing would have aborted it.
- **Still open in #81:** whether zero should refuse a run, since the check then corroborates nothing. That is a protocol decision that would need a §16 row and an ADR.
- No §16 row: this records a count and changes no exposure, population, gate or decision.
