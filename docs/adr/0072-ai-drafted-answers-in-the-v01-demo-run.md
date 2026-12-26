# 0072. AI-drafted interview answers in the v0.1 demo run

**Status:** Proposed (2026-12-26; ticket #136). Accepted when the PR that adds it is merged. It is a one-time exception to the rule "Answers are owner-typed (O7 (a))" of ADR 0057, which otherwise stands.

## Context

ADR 0057 says that interview answers come only from the owner, and that no LLM agent acts as the stakeholder. The terminal check can't see who wrote an answer.

In the demo run of 2026-12-26 (`run-eng-f1118023c558412dbc7b4dcd0a`), the owner asked an AI assistant (Claude, in a Claude Code session) to draft the answers. It drafted all eight, and the owner entered them at the terminal. The spec's fixed text says "typed by the owner", so a reader would take them for the owner's own words.

## Decision

- **The run is published, with the drafting disclosed** beside it, in `docs/demo-run/2026-12-26/README.md` and at the top of the transcript. The main README says so where it links to the run.
- **It is never described as a real stakeholder interview,** and it is not evidence about how well the interviewer works.
- **`spec.md` is not edited.** Its hash is in the event log.
- **The exception covers this run only.** Any other run follows ADR 0057.

## Consequences

- The run shows that the whole path works on live models. It says nothing about discovery with a real person.
- No Renovate discussion was used for the answers, so the source rule of ADR 0057 was kept.
- The exception shows that the terminal check is a tripwire, as ADR 0057 says, and not a proof of who wrote an answer.
- No code changes.
