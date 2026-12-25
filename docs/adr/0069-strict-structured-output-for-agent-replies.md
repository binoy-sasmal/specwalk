# 0069. Agent replies use the provider's strict structured output

**Status:** Proposed (2026-12-25; ticket #202). Accepted when the PR that adds it is merged. It extends ADR 0048 (the adapter call takes an output schema) and ADR 0052 (the fingerprint's `templates` cover it). No pinned model, provider, generation parameter, threshold, seed or budget changes.

## Context

The first live `discover` run (2026-12-25) stopped in the scout phase with `malformed_limit`. All three scout replies were empty: their logged hash is the SHA-256 of the empty string.

The same prompt, rebuilt from the log, was sent to Groq six times with the owner's approval. As v0.1 sends it, two replies were empty with finish reason `stop` and one request failed with HTTP 400 `tool_use_failed`. With a strict JSON schema, all three replies were valid proposals. The scout prompt describes tools in plain text, and the model tries to call them as native tools. `tool_use_failed` shows this for one reply; for the empty ones it is inferred.

Groq documents strict mode for `openai/gpt-oss-120b`. It requires every field to be `required` and `additionalProperties: false`.

The other three schemas were then checked live with invented text. The interviewer's and the generator's were accepted. The experiment's was refused with HTTP 400 `integer_number_overlap`, because its `value` went out as a union of `integer` and `number`. As one `number` it was accepted, for a whole number and for a decimal.

## Decision

- **Every agent call sends its output schema.** The gateway passes the proposal model's JSON schema through `call_with_retries` to the adapter. One path serves all four roles, so a later prompt can't bring the fault back in one of them.
- **The adapter writes the provider's form.** `openai_compat._strict` makes every field required, allows no other field, writes references out and sends only `type`, `enum`, `anyOf`, `items` and `properties`. Lengths and patterns are dropped, because Groq's page does not say that strict mode accepts them. A union of `integer` and `number` goes out as `number`; the proposal model still refuses a `larger_top_k` that isn't a whole number.
- **Code still decides.** The gateway parses and validates every reply as before. Strict mode only makes a valid one likelier.
- **Section 11 runs are unchanged.** `run_arms` passes no schema, and a request without one has the same bytes as before.
- **The schema is fingerprinted** with each role's template, in its field order, because that order is sent.

## Consequences

- An engagement logged before this change can't resume: `engagement_fingerprint_mismatch:templates`.
- All four schemas have been accepted live, each in one to three requests, not in a whole engagement. A schema Groq refuses later aborts `provider_request_rejected`, which doesn't say why: the adapter never reads an error body. Whether Groq also answers 400 when a reply fails under strict mode is unverified; it would abort the same way. A changed proposal model needs a new live check.
- `_strict` itself is not fingerprinted, like the rest of the adapter.
- A provider without strict mode needs its own adapter form before it can serve an agent role.
