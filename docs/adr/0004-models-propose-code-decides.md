# 0004. Models propose, code decides; checkpointing instead of a durable-execution engine

**Status:** Proposed (2026-12-05, Binoy; chosen during planning, plan v3 and v3.1)

## Context

Several agents write to shared engagement state. If a prompt is all that enforces permissions, phase transitions, budgets and approvals, one model error or one injected instruction can bypass them. LangGraph also restarts an interrupted node from the beginning, so any node with side effects can run twice.

## Decision

- **A deterministic state machine** enforces:
  - phase transitions;
  - which agent may write which fields;
  - budgets;
  - approval validity.
- **The supervisor only proposes.** Every change is a typed proposal with a stable ID and a base revision. It is committed at most once, and a stale write is rejected explicitly.
- **Budgets are enforced by a gateway outside agent code:** token and cost caps, plus a spending-rate breaker.
- **Durability:** LangGraph checkpointing plus idempotency keys. A durable-execution engine such as Temporal isn't used, because no step has an irreversible external effect.

## Consequences

- Every node that records an answer, charges a budget or sends a question has to be safe to replay. A test crashes between recording an answer and acknowledging it.
- Rewriting past state creates a fork, and the original is kept for audit.
- If a step ever gains an irreversible external effect, this ADR has to be revisited.
