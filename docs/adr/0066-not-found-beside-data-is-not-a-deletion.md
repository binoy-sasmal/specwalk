# 0066. NOT_FOUND beside a returned node is not a deletion

**Status:** Proposed (2026-12-25). Accepted when the PR that adds it is merged. Amends ADR 0045.

## Context

Phase 2 reads `NOT_FOUND` from the text query as "deleted since metadata": the case is excluded, or the reply is dropped. `text._read_text` looked only at the error types and the category, not at what `data` held, so a response with a returned node and a `NOT_FOUND` error also counted as a deletion. That is a partial response, which should abort (CLAUDE.md decision rule 3; pre-registration section 9, step 4). Found while planning #176; it is unlikely, because the query asks for scalar fields only (#177).

## Decision

Orchestrator plan of #177 as amended, 2026-12-25.

- A deletion is exactly one shape: the error types are `NOT_FOUND` only, the category is `not_found`, and `data` equals `{"node": null}`.
- `TransportError` carries this as one fixed boolean, `null_node`, default `False`. `_failure` sets it from the parsed body; nothing from the body is kept.
- Every other shape aborts as a transport error: a returned node, `{"node": {}}`, another or an extra key, `{}`, `data` null or missing, a body that is not a JSON object, or one with a duplicate key.

## Consequences

- The real not-found body has not been recorded. `{"node": null}` follows from the schema (`node` is nullable). If GitHub sends any other shape for a deleted node, a run aborts loudly with no text written, and reading that shape as a deletion needs a new decision.
