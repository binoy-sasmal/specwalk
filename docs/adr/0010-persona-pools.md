# 0010. Persona pools: development pool for development, pre-window pool for evaluation

**Status:** Accepted (2026-12-05, Binoy)

## Context

Stakeholder simulators are grounded on real discussion threads. The plan asks for evaluation on "fresh" pre-cutoff threads, but names no source. Every source that was considered has a cost:
- **Non-reserved development pool:** overlaps the development set, so a persona could hand over a pool case's answer.
- **P1a reserve:** using it spends the unseen variation that P1a needs.
- **Anything on or after 2026-06-01:** holdout material, which is forbidden.

## Decision

- **Development personas** come from the non-reserved development pool.
- **Evaluation personas** come from the **pre-window pool**: discussions created in [2025-06-01T00:00:00Z, 2025-12-01T00:00:00Z), collected by the same date-safe method and rules as the development pool. This pool is used only for evaluation personas and never touches the holdout. It is disclosed in the pre-registration deviation log (entry of 2026-12-05).
- **A persona holds only asker-known facts**, never the maintainer's answer. A follow-up the thread doesn't support gets "unknown".

## Consequences

- A second date-bounded collection is needed. It uses the same date-safe method with that window. It must never query on or after 2026-06-01.
- Evaluation personas share no thread with the development set, the P1a reserve or the holdout.
- Personas built from the development pool are fine for development and regression only. They can't support an evaluation claim.
