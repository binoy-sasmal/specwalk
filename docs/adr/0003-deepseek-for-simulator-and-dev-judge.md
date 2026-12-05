# 0003. DeepSeek for the stakeholder simulator and the development judge

**Status:** Accepted (2026-12-05, Binoy; chosen during planning, plan v3.6)

## Context

The simulator plays stakeholders for the interviewer, and the judge grades development runs. If either comes from the same model family as the agents, it can share their blind spots: the simulator would answer the way the interviewer expects, and the judge would excuse the same mistakes.

## Decision

Use DeepSeek, pinned by name, for the `simulator` and `judge` roles. It is a different family from `gpt-oss-120b`. It is not used as the generator, because its training cutoff is unconfirmed and its model names change.

## Consequences

- **Residual leak risk, accepted and disclosed:** DeepSeek may have trained on Renovate discussions posted after the cutoff, and that knowledge could reach the build through interviews. Mitigation: personas are grounded only on supplied pre-cutoff thread text and told not to add knowledge (pre-registration section 10).
- The judge never sees holdout data and is excluded from acceptance labelling and scoring.
- Changing the simulator model changes the test, so the model stays pinned.
- If a model from another family with a documented training cutoff becomes available, it replaces DeepSeek.
