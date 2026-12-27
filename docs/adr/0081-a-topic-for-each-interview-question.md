# 0081. v0.3: a topic for each interview question, and the named topics with none

**Status:** Proposed (2026-12-26; ticket #190). Accepted when the PR that adds it is merged. It narrows ADR 0052, ADR 0058, ADR 0059, ADR 0069 and ADR 0080 without editing them. No pinned model, provider, generation parameter, corpus SHA, threshold, seed, budget, prompt cap, stop rule, reason code or event type changes.

## Context

Nothing made the interview cover what matters, and nothing showed what it missed. Plan section 4 asks for the current workflow and its baseline, the costly error, the build decision and the evidence that would change it. The interviewer's prompt named none of these, and `question_asked` recorded a question's text but not what it was for. On 2026-12-26 the owner chose to record a topic for each question and list the topics with none, enforcing nothing (option A of #190), and confirmed the six topics.

## Decision

- **The closed list**, defined once in `agents/errors.py`, which the prompt and the report both read:

  | Topic | Meaning |
  |---|---|
  | `workflow` | how the work is done today |
  | `baseline` | how long, how often or how well it is done today |
  | `costly_error` | the mistake that would do the most harm |
  | `decision` | the build decision being considered |
  | `evidence` | what would change the build decision |
  | `other` | anything else |

- **The proposal.** The interviewer's proposal gains `topic`, after `question`, so the model labels a question it has already written. `ask` requires a listed topic and `done` takes none. Anything else is `proposal_malformed:invalid_value`, charged and counted as any rejection is. An unknown topic is not turned into `other`, which would hide a bad reply.
- **The prompt** names the topics and their meanings, asks first where the answer could change what is built, tells the model never to suggest an answer, and shows `done` with its two null fields, as strict mode sends it. The interviewer is not shown its earlier labels.
- **The log and the fold.** `question_asked` gains a required `topic`. The fold keeps the topics apart from the transcript, which three prompts read (the interviewer's, the scout's and the generator's), so a topic reaches no prompt.
- **The report** (`spec-md-v8`, both `spec.md` and `stopped.md`). Each question shows its topic, labelled as the interviewer model's. Code then lists the named topics no question was filed under, in the list's order, or `None.` `other` is shown on its question and never listed. A note says that the label is not checked, that filing a question under a topic does not show the topic was covered or answered well, and that a topic with none filed under it may still be covered elsewhere. Topics that don't match the answers in number abort `event_malformed:invalid_value`.
- **Nothing is enforced.** `done` is accepted with no question asked, and no topic steers a budget or a stop.

## Prompt sizes

Characters against the interviewer's cap of 12,000, measured; the last two are pinned by a test.

| | Before | After |
|---|---|---|
| System text | 662 | 1,122 |
| 7 answers at maximum inputs, with the retry note: the largest prompt sent | 9,891 | 10,351 |
| 8 answers at maximum inputs: never sent | 10,901 | 11,361 |

The scout's and the generator's pinned sizes do not move.

## What it narrows

- **ADR 0052:** the shape of the `ask` proposal, which now holds a topic.
- **ADR 0058:** the interviewer's "about 10.9k" at maximum inputs, now 10,351 for the largest prompt sent and 11,361 with 8 answers.
- **ADR 0059:** what the proposal's validator checks.
- **ADR 0069:** "all four schemas have been accepted live" no longer covers the interviewer's; see "Checked live" below.
- **ADR 0080:** `spec.md` and `stopped.md` are now `spec-md-v8`, and their Interview section changes.

## Checked live, and what was not

The topic goes out as a nullable enum, `anyOf` of a string enum and `null`, which no role had sent live. On 2026-12-26 this prompt and schema were sent to Groq in 7 requests with invented text, approved by the owner, with no retries.

- **Accepted:** all 7 replies came back HTTP 200 and passed the parser. Each was a question with a listed topic (`workflow` 3, `evidence` 3, `decision` 1).
- **Never seen: `done`.** The model asked another question every time, also in the 3 requests whose last answer said there was nothing to add. **So whether it leaves `topic` null on `done` is not known.** If it fills the topic in, the reply is `proposal_malformed:invalid_value`, charged, and three in a row stop the run `malformed_limit`.
- **`done` was rare before this change too:** the six live interviews on the owner's machine that finished, all from before it, used all 8 questions, and code ended each one (`questions_exhausted`).

If Groq refuses a reply under the schema, that is `proposal_malformed:refused_output`, as today. Whether the labels are right was not judged.

## Consequences

- **Older logs no longer resume or verify** with a build that has this change, finished, open and stopped ones alike: the fingerprint differs (`templates`, in its `interviewer` and `spec_md` hashes). A build from before it can still check them.
- The label is the model's own. Code cannot tell whether it is right, and a question that touches two subjects is filed under one.
- The fold checks that a logged topic is listed, not that the model chose it: only the reply's hash is logged, so a rebuilt log with another listed topic folds. `--verify` does bind `spec.md` and `stopped.md` to the logged topic, and a head receipt taken after the question catches the rebuild.
- The prompt now puts first the questions whose answer could change what is built. The effect on the interview's quality is unmeasured.
- If the single-agent baseline (#121) is built, it must get the same topics.
- Pre-registration section 16: no row (this is not an evaluation run).

## Independent source (decision rule 11)

The list of topics is the closed list in code, and the report is derived from the log. Nothing independent says whether a question was filed under the right topic.

## Errata

Erratum 2026-12-27 (#223): '`done` was rare before this change too' corrected to 'No `done` was seen before this change either: the six logs contain none, and they used the old prompt. By the plan's own rule the live test was inconclusive on `done`.'; decision unchanged.
