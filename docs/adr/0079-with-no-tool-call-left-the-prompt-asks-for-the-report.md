# 0079. With no tool call left, the scout's prompt always asks for the report

**Status:** Proposed (2026-12-26; ticket #218). Accepted when the PR that adds it is merged. It replaces the note for a spent tool budget and narrows ADR 0075, which gave that note only after a refused repeat or a refused tool call. No pinned model, provider, generation parameter, threshold, seed, budget, limit or prompt cap changes.

## Context

A live run on `d5f4582` used all 8 tool calls, and then Groq refused three replies in a row (`proposal_malformed:refused_output`). Three is the limit, so the run stopped `malformed_limit` with no findings and no spec.

- The two rejected prompts were sent again with the owner's approval, three times each, and Groq's errors were read outside the product. Two of the six replies were refused with "Tool choice is required, but model did not call a tool". One was the report written as plain text, and the other was empty. With the run's three, 4 of 9 replies called a tool, and the engine would have accepted 3.
- Those prompts end "Tool calls left: 0" and say nothing about the report, which is itself a tool. After a refusal, they ask for "one of the four tools".
- Groq's documentation says that a request with `tool_choice: required` fails if the model calls no tool. It doesn't say that the model is made to call one.

## Decision

- **With no tool call left, the prompt ends with one note, `REPORT_NOTE`, whatever the last outcome was.** It says that the report tool is still allowed and is not counted, that the findings go in its arguments and never in plain text, and what each kind of finding cites.
- It replaces `TOOLS_NOTE` and the special case of ADR 0075 for a repeat. The notes for a bad reply and for an unseen citation are not shown at that point: this note covers both.
- The note is in the scout's template hash, as the others are. It is part of the prompt that a resume and a verify rebuild, so the "still shown" rule of ADR 0075 counts it.

**Not chosen**
- Offering only `report`, or naming it in `tool_choice`: Groq documents the same check after the reply, and ADR 0070 saw one forced tool fail twice in two requests.
- A strict schema for the report: ADR 0070 saw it fail three times in three with a prompt that describes tools. It would need its own prompt.
- Reading a report from plain text, a higher limit or a larger budget: each hides the fault or changes a rule.

## Evidence

The same prompts with this note, word for word, were sent six times: six `report` calls, of which the engine would have accepted five. The sixth shortened its locators, which is refused `provenance_unseen` as before and doesn't count towards the limit. Before the change, 3 of 9 would have been accepted.

This is a small sample on one interview, and the cause is inferred from the change in the replies. It lowers the chance of such a stop and does not rule it out.

## Consequences

- At the largest inputs the prompt with this note is 11,879 of 12,000 characters. A test pins it.
- The note is longer than the one it replaces, so near the cap one result fewer may show in full when the report is due.
- Logs from before this change no longer resume or verify: `engagement_fingerprint_mismatch:templates`.
