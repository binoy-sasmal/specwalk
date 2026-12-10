# 0041. Parallel build before the seal

**Status:** Accepted (2026-12-10, Binoy)

## Context

Plan v3.9 made all building wait until the holdout was sealed (P0, step 4). Most of the agent and RAG code needs no Renovate discussion to be written and tested, so waiting serialises work that could run alongside stage A and stage B. The pre-registration limits tracing before the seal (section 8). It has no rule against writing code before the seal.

## Decision

Binoy decided on 2026-12-10:

- Agent and RAG code may be built and tested before the holdout is sealed, using **synthetic data and the frozen corpus docs only**.
- **No Renovate discussion** is used by any agent or RAG run until the seal. That covers the development pool, the P1a reserve, the pre-window pool and the holdout.
- Stage A tooling is not an agent or RAG run. Collection, the P1a reserve, duplicate detection with the pinned embedding model and the judgeability sample run as pre-registration sections 7–9 define them.
- The pre-seal tracing limit (pre-registration section 8) is unchanged. Candidate selection still waits for the seal.
- **Build in parallel, gate in order.** The P0.5 and P1a gates are checked after the seal, on development data. The reranker is pinned at the P0.5 gate, so its choice never rests on synthetic data alone.

## Consequences

- The isolation sentinel tests (pre-registration section 9.6) must cover the RAG module's index and caches, since that code exists before holdout collection.
- Tests and runs before the seal need synthetic fixtures. A fixture built from a real discussion breaks the rule.
- The pre-registration is unchanged and needs no section 16 row.
