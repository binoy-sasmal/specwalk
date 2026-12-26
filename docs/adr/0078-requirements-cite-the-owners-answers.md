# 0078. v0.2: a requirement says where the stakeholder stated it

**Status:** Proposed (2026-12-26; ticket #188). Accepted when the PR that adds it is merged. It extends ADR 0056 (what a requirement cites) and ADR 0075 (the generator's prompt), without editing them. No pinned model, provider, generation parameter, corpus SHA, threshold, seed, call or tool budget, or prompt cap changes.

## Context

A requirement could cite only findings. One that cited none was labelled `no document cited (from the interview)`, whether or not anybody had said it in the interview. Nothing showed which answer a requirement came from.

## Decision

- Each requirement carries `stated_in`: 0 to 5 distinct sources, each `request` or a question ID `q1` to `q99`. The field is required, as `findings` is, so a draft without it is `proposal_malformed:missing_field`.
- A draft citing an answer the interview does not hold is refused `answer_unknown`, with no detail: recorded as `proposal_rejected`, never raised, charged to `spec_calls`, and resetting the malformed streak, as `finding_unknown` does. When a draft breaks both rules, `finding_unknown` is reported: that check stays first.
- The fold requires the highest cited answer number to be at most the number of answers logged. The prompt never hides an answer, so the fold can check this in full.
- `spec.md` (`spec-md-v5`) prints, after a requirement's finding lines, `R1 cites the request` and `R1 cites answer 2`. A requirement with neither a finding nor a source says `no source cited: no finding, no answer and not the request`. With no question asked, the Interview section says so. The first limitation says that only the cited IDs are checked to exist.
- **The prompt** gains the `stated_in` form, names it in the digit rule and in both retry notes, adds one sentence that asks for it, and adds a note for `answer_unknown`. The questions are labelled `q1:` instead of `Q1:`, because the schema refuses `Q1`.
- Not done: refusing a requirement with no source, matching quotes, a section for exclusions, and answer citations on open questions.

## Measured sizes

Characters of 12,000, by code. The floor is the largest inputs (a 2,000-character request, 8 pairs of 500 and 500) with every finding hidden.

| | before | after |
|---|---|---|
| System text | 1,260 | 1,528 |
| Floor, no note | 11,430 | 11,698 |
| Floor, `finding_unknown` note | 11,620 | 11,902 |
| Floor, `proposal_malformed` note | 11,636 | 11,918 |
| Floor, `answer_unknown` note (new, the longest) | | 11,932 |

68 characters remain. **At maximum inputs no 300-character finding fits** (one makes the prompt 12,039 with no note), so the draft may be able to cite none; `spec.md` then marks every finding as not shown (ADR 0077). ADR 0058 said about one fits. Two findings of 100 characters still fit with no note. The case is extreme, and the planned wording was kept rather than cut (plan review of #188).

## Consequences

- **Older logs no longer resume or verify** with a build that has this change: the fingerprint differs (`templates`).
- Later wording in the generator's prompt must first win space back.
- There is one more way to be refused within the 4 spec calls.
- The model may cite an answer that does not support the requirement, or leave the list empty. Neither is checked.
- The model is shown the same data as before. The log gains only `request` and `qN` values.
- **The new output schema has not had a live check** (ADR 0069). It is a list of strings, as `findings` is. The next approved live run on `main`, before the `v0.2.0` tag, is that check; a refused schema would abort `provider_request_rejected` at the last phase.
- Pre-registration section 16: no row (v0.2 is not an evaluation run).

## Independent source (decision rule 11)

For an answer ID: the logged `answer_recorded` events, which the fold turns into the transcript. The model does not write them. It cannot show that an answer says what the requirement says.
