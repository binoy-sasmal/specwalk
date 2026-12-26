# 0079. With no tool call left, the scout's prompt always asks for the report

**Status:** Proposed (2026-12-26; ticket #218). Accepted when the PR that adds it is merged. It replaces the note for a spent tool budget and narrows ADR 0075, which gave that note only after a refused repeat or a refused tool call. No pinned model, provider, generation parameter, threshold, seed, budget, limit or prompt cap changes.

## Context

A live run on `d5f4582` used all 8 tool calls, and then Groq refused three replies in a row (`proposal_malformed:refused_output`). Three is the limit, so the run stopped `malformed_limit` with no findings and no spec.

- The two rejected prompts were sent again with the owner's approval, three times each, and Groq's errors were read outside the product. Two of the six replies were refused with "Tool choice is required, but model did not call a tool". One was the report written as plain text, and the other was empty. The other four called `report`, and the engine would have accepted three. The run's own three replies were not kept, so why those were refused is not known.
- The system text says to report when no tool calls are left, but those prompts end "Tool calls left: 0" and don't ask for the report there, although it is itself a tool. After a refusal, they ask for "one of the four tools".
- Groq's documentation says that a request with `tool_choice: required` fails if the model calls no tool. It doesn't say that the model is made to call one.

## Decision

- **With no tool call left, the prompt ends with one note, `REPORT_NOTE`, whatever the last outcome was.** It says that the report tool is still allowed and is not counted, that the findings go in its arguments and never in plain text, and what each kind of finding cites.
- It replaces `TOOLS_NOTE` and the special case of ADR 0075 for a repeat. The notes for a bad reply and for an unseen citation are not shown at that point: this note repeats their instructions, but doesn't say that a reply was refused.
- The note is in the scout's template hash, as the others are. It is part of the prompt that a resume and a verify rebuild.

**Not chosen**
- Offering only `report`, or naming it in `tool_choice`: Groq documents the same check after the reply, and ADR 0070 saw one forced tool fail twice in two requests.
- A strict schema for the report: ADR 0070 saw it fail three times in three with a prompt that describes tools. It would need its own prompt.
- Reading a report from plain text, a higher limit or a larger budget: each hides the fault or changes a rule.

## Evidence

With this note, word for word, the two prompts become the same one, because they differed only in their note. It was sent six times.

| The re-sent prompts | Called `report` | The engine would have accepted |
|---|---|---|
| Before (two prompts, three times each) | 4 of 6 | 3 of 6 |
| With the note (one prompt, six times) | 6 of 6 | 5 of 6 |

In each row, one `report` call shortened its locators. That is refused `provenance_unseen` as before and doesn't count towards the malformed limit, but it uses a scout call.

This is a small sample on one interview, and the cause is inferred. The note is expected to lower the chance of such a stop; it doesn't rule one out.

## Consequences

- **A refused report is not explained.** With no call left, the next prompt is the same as the last one, so the model isn't told that its report was refused or why. At most four scout calls remain after eight tool calls.
- **The prompt is 228 characters longer when the report is due.** Near the cap, one result fewer may show in full, or a run that fitted before may stop `prompt_too_large`, which is terminal. With the largest request and answers and no tool result, it is 11,879 of 12,000 characters, which a test pins. With the headers of eight results it was already over the cap: 12,008 for the shortest headers before this change, 12,236 with it.
- Logs from before this change no longer resume or verify: `engagement_fingerprint_mismatch:templates`.
