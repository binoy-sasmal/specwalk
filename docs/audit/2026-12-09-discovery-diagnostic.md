# Discovery diagnostic: search against the category listing

*Counts only. No discussion ID, title, body, answer or login appears here. Evidence for the 2026-12-09 entry in section 16 of `docs/pre-registration.md` (#70, tracking #57).*

## Why this was run

The second phase-1 metadata attempt of 2026-12-08 (search-based, ADR 0027) completed with 245 development-window discussions found, of which 20 were in Request Help. Exploration had counted 631 Request Help questions in the same window through the repository's discussion listing (`docs/exploration/2026-12-05-reference-project-selection.md`, Renovate row). The two diagnostics below check whether search under-reports.

## Diagnostic 1: search counts by category (2026-12-08)

- **Query:** `repo:renovatebot/renovate category:"<name>" created:<range>`, selecting `discussionCount` only, over the development window [2025-12-01, 2026-06-01).
- **Result:**

  | Category | Search count |
  |---|---:|
  | Suggest an Idea | 202 |
  | Request Help | 20 |
  | Mend Hosted Request | 18 |
  | Feedback megathreads | 3 |
  | Maintainer announcements | 2 |
  | Contributor announcements | 0 |
  | **Sum** | **245** |

- The sum equals the collector's `found`. The Request Help category ID matched `manifests/identities.json`.

## Diagnostic 2: listing against search, Request Help, 2025-01 to 2025-11

First run 2026-12-08; rerun 2026-12-09 (owner-approved) with totals computed in code. Both runs gave the same monthly figures.

- **Listing:** `repository(owner: "renovatebot", name: "renovate").discussions(categoryId: <Request Help>, orderBy: {field: CREATED_AT, direction: ASC}, first: 100)`, selecting `createdAt` and `pageInfo` only. Paged from the oldest discussion; stopped at the first node at or after 2025-12-01T00:00:00Z and discarded the rest of that page. 86 pages. No node at or after 2026-06-01T00:00:00Z was seen; `totalCount` was not requested.
- **Search:** one query per month, `repo:renovatebot/renovate category:"Request Help" created:<month>` (the rerun wrote the month as a date range, `YYYY-MM-01..YYYY-MM-<last day>`), selecting `discussionCount` only.
- **Output:** fixed text and counts only; no ID, cursor or raw response was printed.

| Month | Listing | Search |
|---|---:|---:|
| 2025-01 | 193 | 2 |
| 2025-02 | 176 | 4 |
| 2025-03 | 177 | 11 |
| 2025-04 | 158 | 4 |
| 2025-05 | 161 | 3 |
| 2025-06 | 134 | 5 |
| 2025-07 | 145 | 2 |
| 2025-08 | 137 | 9 |
| 2025-09 | 140 | 3 |
| 2025-10 | 136 | 3 |
| 2025-11 | 107 | 2 |
| **Total** | **1,664** | **48** |

Search finds 48 of 1,664, or 2.9%.

**Correction.** The 2026-12-08 table gave the listing total as 1,764 (2.7%). That was an arithmetic error: its monthly figures sum to 1,664, as the rerun confirms.

## Corroboration in the development window

The completed phase-1 attempt found 20 Request Help discussions by search; exploration counted 631 by listing. Search finds 3.2%.

## The phase-1 attempts

Both used the search of ADR 0027. Their attempt-log lines are on the local branch `data/phase1-metadata`, commit `0366c2c`, and are carried into the committed attempt log, append-only, before the rerun.

| Attempt | Start | Outcome | Counts |
|---|---|---|---|
| `b29c5c61bfd040fda66b4d9c89b0405b` | 2026-12-08T20:23:18Z | aborted, `transport_error`, at 20:24:43Z: the search completed and the first discussion fetch failed (fixed by #66, ADR 0033) | `{}` (recorded before `fetched` existed) |
| `a1833d60d8894f2a93bcefbe5d46a74e` | 2026-12-08T20:53:27Z | completed at 20:56:15Z | `found` 245, `in_category` 20, `out_of_category` 225, `bots` 1 |

The second attempt's manifests (`bots.json`, `metadata-development.json`) were committed on that local branch only: never pushed or frozen, and not used as the study population or bot list; their counts were used to diagnose the discovery failure. Neither attempt collected discussion text.

## What this shows

Search passed its own completeness check (unique results equal to `discussionCount`, ADR 0027) while returning about 3% of the category. A count a source reports about itself cannot show that the source is complete; completeness has to be checked against an independent source.
