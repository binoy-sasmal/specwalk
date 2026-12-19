# 0059. v0.1 re-audit fixes C: resume verifies the prompt decisions and the shown findings, compatibility first, finite JSON

**Status:** Proposed (2026-12-19; ticket #155, from the Codex re-audit of v0.1 at `a01a92a`: A14, A16, A17 and A20). Accepted when the PR that adds it is merged. It narrows ADR 0058 ("a replayed open call ... passed when it was charged"), departs from ADR 0050 and ADR 0052 (the closed refusal comes first) and from ADR 0056 (`finding_unknown`), without editing them. No pinned model, provider, threshold, seed or attempt count changes. No fingerprint field, template or cap changes.

## Context

The re-audit found four things.
- **A14.** `fold` accepted a `prompt_too_large` stop for a prompt of 742 of 12 000 characters, and the same predicate had no check for a logged charge whose prompt was over the cap. A one-space question folded to `awaiting_answer` while the interviewer's schema refused it, so the plants had no runtime-legal controls.
- **A16.** The generator's prompt hides findings from the tail to fit its cap. A draft citing a hidden finding was still recorded and printed in `spec.md`.
- **A17.** `run` folded the whole log before it compared the fingerprint. A log from older code failed `event_malformed:missing_field` where it should say what changed, and a foldable closed log reached `engagement_closed` first.
- **A20.** The adapter's envelope parser accepted `NaN` in ignored provider metadata.

A plan, one plan review and the orchestrator's binding amendment settled the design.

## Decision

- **The engine verifies every logged prompt decision on resume.** `engine._prompt(state, tools)` is the one builder of the next call: its actor, its messages and the finding IDs they show. The live step and the resume check both call it, so they cannot drift (the same rule as `_view`). `engine._check_decisions(events, tools)` takes each event that depends on a prompt, folds the prefix before it, rebuilds the prompt and requires: a `model_call_charged` only if `gateway.fits(role, messages)`; an `engagement_stopped{prompt_too_large}` only if it does not fit; a `spec_drafted` only if the finding IDs it cites are among those the prompt showed. Any failure is `event_malformed:invalid_value`. This narrows ADR 0058: a replayed open call is still not size-checked by the gateway, because the engine has already verified, on this resume, that its charge fitted.
- **The fold stays size-blind and pure.** It does not judge the size of a prompt or what a prompt showed. No size or shown count is logged: a logged field would be self-reported, and the engine would have to re-derive it anyway. The fold's tests keep their size-blind rows and say so; the engine tests (charge, stop, scout, experiment, generator) judge the size. In `src` only the engine calls `fold`; any other reader of a log (a `ro` partner) gets no size check.
- **One nonblank-question rule.** `errors.Question` (1 to 500 characters, not blank) is the type of `interviewer.Proposal.question` and `state.QuestionAsked.question`. `errors.py` is the one module a proposer and `state.py` may both import (the architecture test), so it also holds shared payload types. The proposal's validator keeps only "ask needs a question" and "done takes none".
- **A draft cites only what its prompt showed.** `spec_writer.shown(view, cap)` is the count of findings, from the head of the report, the prompt shows; `messages(view, cap)` is `_messages(view, shown(view, cap))`, unchanged in output. `_specify` refuses a draft whose cited IDs are not within the shown IDs as `finding_unknown`; the same rule holds on replay (above). `finding_unknown` now means "cites a finding ID its prompt did not show"; an ID the report lacks is a subset. It is still a refusal recorded as `proposal_rejected` and never raised. The fold's own citation check (an ID within the report) and `spec.md` still use the whole report: a hidden finding is still listed by code.
- **The new order of `run`.** `open_log`, the events, the scout tools, `fingerprint.current`, then `fingerprint.check` on the start envelope, then `fold`, then the replay of every logged tool call, then `_check_decisions`, and only then the `engagement_closed` refusal, then the loop. The closed refusal must come last: a `prompt_too_large` stop is always terminal (`ALLOWED["stopped"]` is empty), so if the refusal ran first the check "a stop means the prompt did not fit" could never run. This departs from ADR 0050 and ADR 0052. **Consequence:** a closed engagement under changed code now reports `engagement_fingerprint_mismatch:<field>`, and a forged or old closed log reports `event_malformed`, where both said `engagement_closed`. A resume of a closed engagement builds the scout tools first (the CLI already builds the bench and the embedder before `run`).
- **The start envelope.** A17 reads, before any payload model, from the first event of the chain-verified log: `actor == "engine"`, `kind == "engagement_started"`, `event_id == "engagement:started"` and `payload["fingerprint"]` is a `dict`. These four have been the same since ADR 0050. Anything else wrong with the start, or an empty log, is `event_malformed:invalid_value`; nothing else is read before the fold. `fingerprint.check` only compares fields, so any dict is safe once it is known to be one.
- **Finite JSON in the adapter.** `openai_compat._parse` decodes with `parse_constant` set to a helper that raises `ValueError`, so `NaN`, `Infinity` and `-Infinity` anywhere in the envelope are `provider_response_malformed` through the existing `except`. The raise sits in a helper, outside any `except`. `1e999` is valid JSON and is out of scope.
- **Why `gateway.parse` needs no `parse_constant`.** A `NaN` in a model's output is already refused: STRICT has `allow_inf_nan=False`, and no proposal schema has a dict field, so no constant can hide off the path the schema reads. It is `invalid_value`, not `not_json`.
- **Cost.** `_check_decisions` folds a prefix per checked event, so it is quadratic in the log. The call budgets bound a log to about 150 events and the checked events (charges, a stop, a draft) to about 40. `shortcut:` in the code: switch to a `states()` generator if budgets grow.

## Consequences

- Engagements logged under ADR 0058 stay resumable, unless they hold a blank `question_asked` or a draft citing a finding its prompt hid. No fingerprint or template changed.
- The error a closed engagement gives under changed or forged conditions changes (see the order above); `engagement_closed` is still the answer for an intact one.
- No new reason enum member or detail. Reason comments widen: `event_malformed` also covers "a logged decision contradicts the engine's rebuild"; `finding_unknown` has the narrower meaning above.
- A new route to a generator stop: a draft citing a hidden finding is refused, and the retry's prompt carries `FINDING_NOTE`, so near the cap even the prompt with no finding shown can be over it and the engagement stops `prompt_too_large` (a test found this on a synthetic two-finding log with the cap one character under the full prompt). At the owner's gates and the default budget it cannot happen: at the maximum request (2 000), 8 question and answer pairs of 500 and 500 and 20 findings reported, the prompt with every finding hidden (`OMITTED_NOTE` in place of `(none)`) is 11 407 characters under the `finding_unknown` note and 11 423 under `INVALID_NOTE`, the longest note, both under 12 000 (a test measures both). A custom `stakeholder_questions` of 9 or more at maximum sizes can exceed the cap; that was already so before this ADR.
- Out of scope, filed separately (#158): a parity test for the blank rule across `scout.Claim` and `state.Finding`, and `spec_writer.Draft` and `Requirement` and their `state` twins (they agree today). The scout may still cite locators from older results: ADR 0058 allows that by design.
- Pre-registration section 16: no row (v0.1 is not an evaluation run).

## Decisions to confirm

1. A14 and A16 are checked in the engine on resume; the fold stays a pure function of the log.
2. A16 uses an engine-only check (the shown IDs from the one prompt builder), not a payload field.
3. `run`'s order: envelope fingerprint, fold, replay, decision check, then the closed refusal.
4. The checks use prefix folds, with a `shortcut:` comment, not a `states()` generator.
5. `Question` lives in `errors.py`.
6. The envelope reads only actor, kind, event ID and `fingerprint`.
7. No fingerprint or template change.
8. The non-finite check is in the adapter only.

## Independent source (decision rule 11)

For the decision check, the independent source is the corpus index together with the fingerprinted templates and cap: the prompt is rebuilt from them, never taken from the log, and every log the engine writes passes the check (the end-to-end tests and the resume of each finished log, which must reach `engagement_closed`). Each plant differs from its control by the cap plus or minus one on the same prompt. For A17 none is needed: it compares fields that are already in the file. For A20 it is the `json` module's constant hook.
