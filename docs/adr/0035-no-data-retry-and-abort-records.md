# 0035. Boundary-sensitive calls retry only failures that carried no data; richer transport and listing-abort records

**Status:** Accepted (2026-12-09, Binoy)

## Context

The phase-1 rerun of 2026-12-09 aborted with `transport_error`, about 9.5 minutes in, in `listing.list_discussions`, in probe mode. Its error record held `category=other`, exit status 1, `nonzero_exit` and no GraphQL error types. An approved one-off diagnostic sent the production first page, probe and probe-mode fetch far from any boundary, and all three succeeded. So the failure depended on position or was a passing GitHub error. The likeliest is GitHub's generic "Something went wrong while executing your query", which is often a timeout on its side.

Under ADR 0034, every listing page, probe and search page is a single attempt, so one such error ends a run of about 1,720 requests. The record also couldn't tell why no GraphQL error types were found, or how far the listing had got. Ticket #77.

## Decision

Binoy decided on 2026-12-09 (#77). This amends ADR 0033 (retry) and ADR 0034 (single attempt, counts).

- **Retry only failures that carried no data (amends ADR 0034's single attempt).**
  - A boundary-sensitive call (a listing page, probe or search page, still marked `single_attempt=True`) gets up to 2 retries, with ADR 0033's delays of 2 and 4 seconds. Both conditions must hold:
    1. The failure is a `server_error` or `timeout`.
    2. The failed response provably carried no data: stdout is empty, or it is a JSON object whose `data` is null or missing. JSON here means strict UTF-8 with no duplicate keys, since a later key could hide an earlier `data`. Anything else counts as not JSON.
  - Anything else aborts on first receipt: a body with data (a partial page), a proxy error page that isn't JSON, or any other output.
  - Three no-data failures in a row abort with the last error.
  - Other calls keep ADR 0033's retry unchanged.
- **Exposure is unchanged.** Each response is still received at most once, and the per-response bound of ADR 0034 is unchanged.
  - A request is retried only when its failed response carried no discussion data. The retry's response is therefore the first data received for that request, and it gets every check.
  - The timeout case is the same. A timed-out call is retried only if gh had written nothing before it was stopped; a page the server may have produced was never received. A timeout after partial output is not retried, nor is one whose output has an unknown shape: only the output's kind is kept, and the output itself is discarded.
- **What stdout was (`stdout_kind`).** Every transport error records one value from a closed set:
  - `empty`;
  - `json`: a JSON object with an `errors` key;
  - `json_without_errors`: any other JSON;
  - `other`: not JSON, not UTF-8, or JSON with duplicate keys;
  - none when gh never ran.
  
  GraphQL error types and `extensions.code` were already read from stdout on a nonzero exit (ADR 0033), and still are. `stdout_kind` shows why none were found. The CLI error record adds `stdout_kind=…`.
- **GitHub's generic error.** "Something went wrong while executing your query", in gh's stderr or in any `errors[].message`, is classified as `server_error`, case-insensitively, but only when no more specific category matched (rate limit, auth, not found, network). Only the category is kept, never the text. Stdout is parsed once per failure.
- **How far a listing got (amends ADR 0034's counts).**
  - Any abort inside `list_discussions` records `listed_so_far` (in-window discussions kept so far) and `probe_mode` (1 if the listing was in probe mode, else 0). This covers transport errors, malformed or unstable responses, the work limit and unexpected errors.
  - A crossing still records only `crossed`, as pre-registration §16 states.
  - A refusal records nothing, as before.
  - The permitted counts of `collect-metadata` become `listed`, `bots`, `fetched`, `crossed`, `listed_so_far` and `probe_mode`.

## Consequences

- A passing generic error or an empty-bodied 5xx no longer ends a run. One that recurs three times at the same position still does, and the attempt log then shows how far the listing got and in which mode.
- Ordinary calls now retry the generic error too, since it is a `server_error`.
- A proxy error page on a boundary-sensitive call still aborts, because it isn't provably free of data.
- The `single_attempt` keyword keeps its name, to avoid churn across the transport, the fakes and the test guard. Its meaning is now "boundary-sensitive: retry only no-data failures".
- **Pre-registration.** A new section 16 row of 2026-12-09 records the change (own PR). The earlier 2026-12-09 row stays as written.
- **Tests** use synthetic gh results:
  - Retried: an empty stdout, `data: null` and a missing `data`, each followed by success; and a timeout with no output.
  - Not retried: a 502 with partial data, the generic error with data, a proxy page, a body with a duplicate `data` key, a timeout after partial output, and a timeout whose output isn't bytes.
  - Classified `other` and not retried: an unrecognised stderr.
  - Three no-data failures in a row abort after three attempts.
  - The generic error is classified from stderr, from a message on exit 0, and in any case; its text is never kept. Rate-limit, auth and not-found errors keep their own category even when the generic message appears too.
  - `stdout_kind` is checked for each kind, including UTF-16 and BOM-prefixed JSON as `other`.
  - Listing aborts in page mode and probe mode record `listed_so_far` and `probe_mode`, end to end into the attempt log. A crossing still records only `crossed`, and a refusal records nothing.
