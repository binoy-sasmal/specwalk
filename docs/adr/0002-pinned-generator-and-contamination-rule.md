# 0002. Pinned generator and the contamination rule

**Status:** Proposed (2026-12-05, Binoy; chosen during planning, plan v3.6)

## Context

The holdout is built from discussions posted after 2026-06-01. Public discussions are probably in model training data, so a generator trained on data from after the cutoff could have seen the holdout answers. The generator also has to be servable by more than one provider, so a frozen run doesn't depend on a single vendor.

## Decision

The generator for every scored run is `gpt-oss-120b`, with reasoning effort low. It has open weights (Apache 2.0) and a training cutoff of June 2024, two years before the holdout. The agents use the same model during development. Pinned values and the provenance rules for the served checkpoint are in pre-registration section 10. This ADR doesn't repeat them.

## Consequences

- The harness refuses an acceptance run when the generator's training cutoff is on or after the holdout cutoff. This is the model registry's contamination guard, which must be built test-first.
- A generator with a later training cutoff needs a fresh holdout with a later cutoff and a new pre-registration.
- A generator changed after acceptance results needs fresh cases for any new claim, whatever its cutoff.
- The frozen-run provider and the remaining generator settings are chosen from development runs and frozen at P3.
- Closed book vs. RAG can't rule out memorisation; nothing in the protocol detects it.
