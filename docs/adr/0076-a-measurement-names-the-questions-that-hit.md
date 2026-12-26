# 0076. v0.2: a measurement records which questions hit, and the spec names the gained and lost ones

**Status:** Proposed (2026-12-26; ticket #186). Accepted when the PR that adds it is merged. It extends ADR 0055 (a measurement records which questions hit, not only how many) and ADR 0061 (what the re-measure compares), without editing them. No pinned model, provider, generation parameter, corpus SHA, threshold, seed, budget or prompt cap changes.

## Context

`spec.md` gave two hit counts and a verdict. Equal counts can hide a change that gains one question and loses another, so a reader could not tell what the change did.

## Decision

- `diagnostics.measure` returns `hit_ids`, the IDs of the questions that hit, in the question file's order. `hits` is their number.
- `baseline_measured` and `experiment_measured` record `hit_ids`: required, each a `demo-qNN` ID, distinct, as many as `hits`.
- The fold also refuses two measurements that name more distinct questions than the total, and a `larger_top_k` that loses a question (its list holds the smaller one).
- A resume and a verify compare the IDs, in order, with the re-measure. The fold has no question file, so it cannot check that an ID is in it, or the order: only the re-measure can.
- `spec.md` shows, under Retrieval experiment, how many questions hit in both, were gained, were lost and hit in neither, then the gained and the lost IDs (`None.` when there are none). The renderer version is `spec-md-v3`.
- The console line adds the gained and lost counts, never the IDs.
- The experiment model sees none of it: its prompt is the same for two baselines with equal totals and different IDs.
- One helper, `state.paired`, pairs the two measurements for the fold, the renderer and the console.
- No new reason code, verdict rule or significance test.

## Consequences

- **Older logs no longer resume or verify** with a build that has this change: the fingerprint differs (`templates`).
- A resume or a verify is stricter on other hardware: a near-tie that swaps two questions aborts `event_malformed:invalid_value`, where an equal total used to pass.
- The log now holds question IDs. It still holds no question, heading or block text.
- The counts describe this question set only.
- Pre-registration section 16: no row (v0.2 is not an evaluation run).

## Independent source (decision rule 11)

The bench: the committed question set, bound by its hash in the fingerprint, measured again by code. Nothing it compares against is read from the log. A closed engagement is measured again by `--verify` only.
