**NO-GO for merging #73–#75 at `5655333`. NO-GO for the live rerun.** The development listing now passes the original exposure counterexample. Two merge blockers remain. Search can silently accept a crossing of the pre-window end, and timestamp truncation can make different creation instants compare equal. Both reproduced offline with synthetic responses.

## A. Previous findings

Paths below are relative to `src/specwalk/` for code and `tests/` for tests.

| ID | Status | Fix and proving test | Original counterexample against revised code |
|---|---|---|---|
| K01 | **CLOSED** | `listing.py:145,163` · `test_listing.py:123,223` | I rebuilt the full page ending **61 days** before cutoff followed by 100 late discussions. The next request was a time-only probe and discovery stopped. Moving the gap to **121 days** produced two requests of 10 and an abort with `{"crossed":10}`. |
| K02 | **CLOSED** | `github.py:287,307`, `listing.py:148,165`, `search.py:175` · `test_github.py:607,616,623`, `test_search.py:782` | A 502 carrying partial late data invokes the boundary-sensitive runner once. The ordinary-call control invokes it three times. A timeout also stops after one invocation. Failed bodies produce a transport abort without `crossed`. |
| K03 | **CLOSED** | `listing.py:103,150,172` · `test_listing.py:286,328,338,349`, `test_collect.py:1159` | An advertised continuation followed by an empty probe aborts even when search misses the omitted items. An empty first page advertising more also aborts. An oversized page aborts, with crossing detection taking precedence. One detail-code discrepancy remains below. |
| K04 | **CLOSED** for the owner's decision | `collect.py:342`, §16 at `docs/pre-registration.md:256`, ADR 0034:66 · `test_collect.py:1134,1141` | If both sources omit one of 631 discussions, 630 can pass. If they omit 16, 615 is refused. The owner accepted this residual gap and specified the tolerance. The ADR still overstates what a live run can verify. |
| K05 | **CLOSED** | `collect.py:350–356` · `test_collect.py:1096` | One full fetch followed by a discussion that moved category aborts with `{"fetched":1}`. The partially fetched discussion contributes zero. |
| K06 | **PARTIAL** | `listing.py:66,184,207`, `collect.py:353` · `test_listing.py:441,633,640`, `test_collect.py:1117` | Whole-second conflicts now abort and equivalent offsets pass. A probe still cannot distinguish IDs tied at one instant, as ADR 0034:22 acknowledges. For fractional seconds, the original same-ID/different-instant counterexample still passes in one direction. See L02. |
| K07 | **CLOSED** | `conftest.py:161,229` · `test_listing.py:235,362,370,379,386,419`, `test_github.py:623` | I supplied exactly **one** ID-bearing late listing node to the normal guard. It reported a violation. Separate controls exercise the page size, probe fields, crossing cursor and partial-response retry. |
| K08 | **OPEN** | No carry-forward fix or proving test. Requirement at `docs/pre-registration.md:256`. | Direct comparison of committed Git objects found the two start/outcome pairs at `0366c2c:manifests/attempts.jsonl:9–12`. **Zero of those four lines** are in `HEAD:manifests/attempts.jsonl`. |

## B. New findings

| ID | Severity | File:line | Evidence | Fix | Confidence |
|---|---|---|---|---|---|
| L01 | **BLOCKER before merge** | `search.py:78,146,190,218` | Search checks the global June cutoff. I returned a March 2026 node to each monthly search of the pool ending **December 1, 2025**. All six pages completed, each recorded `out_of_window`, and attempt counts stayed `{}`. §16 specifies a post-**window** count and abort. The development command is unaffected because its end equals the cutoff. | Pass the validated outer window end into both search boundary passes. Test equality at the pre-window end on first and later pages. Preserve the existing drop for hits outside a monthly slice but inside the outer window. | High |
| L02 | **BLOCKER before merge** | `listing.py:184,207`, `clock.py:17`, `collect.py:353` | Listing accepts `.500Z` and stores it as whole-second `Z`. I verified that the **identical** `.500Z` then fails comparison and the **different** `.000Z` passes. This affects both search and metadata comparisons. | Preserve the full parsed instant in the listing map. Test both outcomes through search and full fetch. | High |
| L03 | **SHOULD FIX** | `CLAUDE.md:12`, `GLOSSARY.md:261,265`, ADR 0034:28,62–66 | CLAUDE omits exhaustion with zero late values and the server-size and partial-response qualifications. The glossary omits the crossing cursor, search bound, retry and incident rules. ADR 0034 still calls exhaustive membership an assumption “checked by the first real run,” despite correctly explaining the blind spot four lines later. | Align these passages with §16, scope the field guarantee to discovery, and describe exhaustive membership as unverified. | High |
| L04 | **SHOULD FIX** | `listing.py:168,172`, ADR 0034:24, `test_listing.py:454` | An empty fetch after a successful probe reports `probe_mismatch`. The ADR assigns an empty advertised page to `premature_end`. The test explicitly expects the former. Both paths abort safely. | Give emptiness one documented detail and reserve `probe_mismatch` for a returned node at a different instant. | High |
| L05 | **SHOULD FIX** | `search.py:73,175`, `attempts.py:236` | A synthetic `{"data":{"search":null}}` aborted as `unexpected_error`. A missing `data` or `search` key also bypasses `search_response_invalid`. | Validate the search connection before indexing it or calling `.get()`. Add null and missing-envelope tests. | High |

## C. Exposure, reconciliation and budget

**The bound holds per conforming development discovery response.** A listing or search page requests at most ten ID/time pairs and one `endCursor`. Both also select `hasNextPage`, and search selects `discussionCount`. A probe selects one `createdAt` alone. Normal exhaustion can yield zero late values. A terminal probe followed by a faulty search can yield one late time **plus** a separate ten-node crossing in the same run. Each boundary-sensitive call gets one transport attempt. A parsed development crossing contributes only `crossed` to attempt counts. [Listing](D:/Projects/specwalk/src/specwalk/listing.py:145) · [Search](D:/Projects/specwalk/src/specwalk/search.py:67) · [Transport](D:/Projects/specwalk/src/specwalk/github.py:287)

**Receipt precedes validation.** An oversized response is already in memory when checked. Partial stdout, stderr, GraphQL errors and warning extensions are outside the selected-node field bound. A failed response can therefore carry data without yielding a crossing count. I found no standard CLI path that writes crossing IDs, times, cursors, response bodies or traceback locals. Error records contain frame locations and allow-listed diagnostics. Collection warnings suppress IDs. [Transport](D:/Projects/specwalk/src/specwalk/github.py:184) · [Warnings](D:/Projects/specwalk/src/specwalk/github.py:236) · [CLI error records](D:/Projects/specwalk/src/specwalk/cli.py:18)

Missing-hit lookups request ID/category metadata for up to 100 previously checked IDs. A wrong-ID response reaches memory before rejection. A wrong by-ID discussion fetch can likewise deliver answer metadata, 50 comments and up to 20 replies per comment before identity/window validation. These calls retain ordinary retries. On a valid development discussion, later action metadata can reach the raw file under ADR 0028. The ten-node guarantee therefore needs its **discovery-response** scope. [Category lookup](D:/Projects/specwalk/src/specwalk/listing.py:209) · [Metadata query](D:/Projects/specwalk/src/specwalk/collect.py:50) · [Validation](D:/Projects/specwalk/src/specwalk/collect.py:229) · [ADR 0028](D:/Projects/specwalk/docs/adr/0028-collector-phase-1-metadata-and-bot-list.md:64)

**Reconciliation is correctly placed.** The cited exploration row gives 631. After listing and search, before any discussion metadata fetch, **616–646 inclusive** passes. Outside that range the outcome is `refused`, reason `listing_reconciliation`, null detail, counts exactly `{"listed":n}`. No raw metadata is written. Malformation, crossings and instability abort. The six `listing_unstable` details are allow-listed. Success records `listed` and `bots`; a fetch-stage abort records validated full fetches as `fetched`. [Exploration](D:/Projects/specwalk/docs/exploration/2026-12-05-reference-project-selection.md:79) · [Gate and counts](D:/Projects/specwalk/src/specwalk/collect.py:341) · [Detail map](D:/Projects/specwalk/src/specwalk/attempts.py:179)

**Budget:** about `880 + 840 + 1 = 1,721` listing calls against 3,000, including traversal from the oldest category item. For 245 historical search hits across six monthly slices, roughly 25–30 full or terminal pages are expected without splits or duplicates. The raised 182-day development ceiling is `6 × 182 × 100 = 109,200` search calls. Category lookups and metadata fetches are separate. [Diagnostic](D:/Projects/specwalk/docs/audit/2026-12-09-discovery-diagnostic.md:30) · [ADR estimate](D:/Projects/specwalk/docs/adr/0034-discovery-by-category-listing.md:67) · [Search ceiling](D:/Projects/specwalk/src/specwalk/search.py:87)

## D. Verification

| Offline check | Result |
|---|---|
| `uv run pytest -p no:cacheprovider`, bytecode disabled | **953 passed in 24.72 s** |
| `uv run ruff check`, cache disabled and protected paths excluded | **All checks passed** |
| `uv run pyright` | **0 errors, 0 warnings, 0 informations** |

Audit revision `5655333bbd24e8977285ae392af052d7268e08b7`. No repository edits or live calls.

## E. Decisions

- **Merge #73–#75 — NO-GO.** Correct L01 and L02 and pass the synthetic counterexamples above.
- **Live development rerun — NO-GO.** Also append and verify the four K08 lines unchanged, including their historical count keys. Use the corrected clean revision and its frozen-identity gate. A passing reconciliation supplies the partial corroboration the owner approved.