# 0033. Node-fetch diagnostics and hardening: server errors, extensions codes, lighter query, bounded retry, `fetched` on abort

**Status:** Accepted (2026-12-08, Binoy)

## Context

The first real phase-1 run (#57) aborted with `transport_error`. The search completed. The failing call was the first page of a discussion fetch (`collect:fetch_discussion` → `discussion_page` → `github:graphql/_call`). Its error record held `category=other` and no GraphQL error types.

That leaves three causes open: a gateway error, a query-cost limit and a schema error. The cause of the #57 failure is still unknown. The discussion query asked for up to 100 comments × 100 replies on its first page, about 10,100 nodes. With the sizes below it is about 1,050. The attempt log recorded `{}` for the aborted run, so it didn't show how far the run got. Ticket #66.

## Decision

Binoy decided on 2026-12-08 (ticket #66). This amends ADR 0019, ADR 0027 and ADR 0028.

- **Server errors (amends ADR 0019).**
  - A new fixed category, `server_error`, joins the closed set.
  - It applies on a nonzero exit when stderr holds an HTTP 5xx status (`HTTP 5nn`). That check runs before the other stderr needles.
  - Otherwise, when no stderr needle matched and the response body holds `502 bad gateway` or `504 gateway time`, the category is also `server_error`.
  - The body is read only on a nonzero exit, and only if it isn't JSON. A JSON body's data could quote those words; a proxy error page is not JSON. Only the category name is kept.
  - The order is now: HTTP 5xx in stderr, the ADR 0019 stderr needles, gateway bodies, GraphQL types, then `other`.
- **Extensions codes (amends ADR 0019).**
  - A GraphQL error that carries no `type` contributes its `extensions.code`, if that code is on the list `undefinedField`, `argumentLiteralsIncompatible`, `MAX_NODE_LIMIT_EXCEEDED`. Any other code, or none, gives `unknown`.
  - An error that has a `type` is read as before: the type decides, and an unknown type is `unknown` whatever its code.
  - Codes go into the same `graphql_errors` tuple, so the error record shows them with no change. `TransportError` rejects any value outside the two lists.
- **Exit status and failure kind (amends ADR 0019).** `TransportError` and the error record also carry two fixed values:
  - `exit_status`: gh's integer exit code, or null when gh never ran or never exited (a timeout).
  - `failure_kind`, from the closed set:
    - `nonzero_exit`: gh exited nonzero.
    - `invalid_utf8`: exit 0, but the output isn't UTF-8.
    - `invalid_json`: exit 0, but the output doesn't parse into the expected shape. This includes JSON that isn't an object, and `gh --version` output that can't be read.
    - `graphql_errors`: exit 0, and the body has an `errors` key, even an empty list or one beside partial data.
    - `timeout`.
  - When gh can't be run at all, `failure_kind` is null.
  - The record line reads `category=… graphql_errors=… exit_status=… failure_kind=…`, with `null` for a missing value. So a repeat `category=other` with no error types now shows which of these happened.
- **Lighter node query (amends ADR 0028).**
  - The discussion query asks for `comments(first: 50)`, and for `replies(first: 20)` on each comment.
  - The follow-up replies query still pages 100 at a time.
  - Paging, `totalCount` checks and `MAX_PAGES` (100 per connection) are unchanged. The cap is therefore 5,000 comments per discussion, and 9,920 replies per comment: the first page of 20, then 99 follow-up pages of 100.
- **Bounded retry (amends ADR 0027's "retries belong to stage B").**
  - Each gh call is retried only on `server_error` or a timeout. There are at most 3 attempts, with a 2 s and then a 4 s wait before the second and third.
  - A retried response goes through the same parse, error classification and downstream checks as a first response.
  - After the third failure, the last error is raised: three 502s abort as `transport_error` with category `server_error`, and three timeouts as `transport_timeout`.
  - The retry sits in the transport, so stage A commands get it too.
  - ADR 0027's rule stands for whole runs: a rerun starts over, and resume belongs to stage B.
- **`fetched` on abort (amends ADR 0019's attempt-log rule and ADR 0028).**
  - `fetched` is added to collect-metadata's permitted count keys.
  - Once the search has finished, the run counts each discussion fetched in full, in or out of the category.
  - An aborted outcome records the counts set so far, and only if every key is allowed and every value is an integer; otherwise it records `{}`.
  - A refusal still records `{}`.
  - A completed run records the four ADR 0028 counts only, so `fetched` never reaches the manifests.
  - Publishing (ADR 0019): `fetched` is a development-window count like `found`. It is committed with the attempt log, like the other four.

## Consequences

- An aborted phase-1 attempt shows how many discussions completed before it stopped. If the abort comes after the final counts are set (while writing files), it shows those four counts.
- A 5xx or a timeout can cost up to 3 × 120 s plus 6 s of waiting per call before the run aborts.
- These changes don't add a per-discussion cost or depth diagnosis. If the rerun fails with `MAX_NODE_LIMIT_EXCEEDED` or a new code, that needs its own ticket.
- The pre-registration is unchanged. It sets no stage A transport policy; section 9.4's "retries and resume" demonstration remains a stage B item.
