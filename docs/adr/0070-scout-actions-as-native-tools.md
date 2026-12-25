# 0070. The scout's actions are native tools, and an invalid model output is a rejected proposal

**Status:** Proposed (2026-12-25; ticket #205). Accepted when the PR that adds it is merged. It supersedes ADR 0069's output form for the scout only; the other three roles keep strict structured output. For all four roles it narrows ADR 0048's rule that any other HTTP status aborts the run (owner item 9.4), and ADR 0069's statement that the adapter never reads an error body. No pinned model, provider, generation parameter, threshold, seed or budget changes.

## Context

With ADR 0069 merged, the second live `discover` run passed the scout's first call and aborted `provider_request_rejected` on the second. The refused prompt was sent again with the owner's approval:

- With the strict schema, three of three requests failed with HTTP 400: `json_validate_failed` twice and `tool_use_failed` once.
- With one forced tool named `reply`, two of two failed: the model called `search`, which was not offered.
- With the scout's four actions offered as native tools, the one request sent gave a valid `search` proposal.

The model calls the tools the prompt describes, whatever format the request asks for. ADR 0069's three live successes were all on the first call, before any tool result was in the prompt.

## Decision

- **The scout is offered four native tools:** `list_documents`, `search`, `read_block` and `report` (`scout.TOOLS`), with `tool_choice: required` and no parallel calls. Each argument's schema comes from `scout.Proposal`; ADR 0071 shapes the findings. Groq does not combine tools with structured output, so no `response_format` goes out with them.
- **A tool call is still only a proposal.** The adapter turns it into `{"action": <tool>, ...arguments}`, and the gateway checks it against `scout.Proposal` as before. The model runs nothing: code runs the three corpus tools. Two calls, a tool that was not offered, or arguments that aren't an object (an empty text counts as no arguments) become text that is not JSON, so the proposal is rejected. A reply whose tool calls have another shape aborts `provider_response_malformed`. A plain JSON reply without a call is still read and checked.
- **A 400 that blames the model's output is a rejected proposal.** For a request with a schema or tools, the codes `tool_use_failed` and `json_validate_failed` give an empty reply with finish reason `invalid_output`, which the gateway records as `proposal_malformed:refused_output`, a detail of its own. It is charged, the model is told, and three in a row stop the run. Any other 400 still aborts `provider_request_rejected`.
- **Only the code is read** from a 400's body, against that closed set. The message and the failed output are never kept, logged or shown.
- **Section 11 runs are unchanged.** `run_arms` sends no schema and no tools, and any 400 there still aborts.
- **The tools are fingerprinted** in the scout's template hash, in place of its schema.

## Consequences

- An engagement logged before this change can't resume: `engagement_fingerprint_mismatch:tools` (ADR 0071 changes the tool contract, and that field is compared first). The second demo run's interview has to be done again.
- The reworded prompt was rehearsed live twice, with the interview replayed and a fake embedder. Groq accepted all 12 calls of the first, but its reports were refused for the two faults ADR 0071 fixes. The second, with those fixes, ended `done` with no rejection.
- A provider without native tools needs its own adapter form before it can serve the scout.
