# 0004. Models propose, code decides; checkpointing instead of a durable-execution engine

**Status:** Accepted (2026-12-05, Binoy; chosen during planning, plan v3 and v3.1)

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

## Notes

Note 2026-12-12 (ADR 0050): for the first release, the durability bullet is met by a plain state machine over an append-only SQLite event log instead of LangGraph checkpointing, and the budget bullet is narrowed to counts of model calls, tool calls and stakeholder questions, enforced by code outside agent code; token and cost caps and the spending-rate breaker are deferred. The rest of this ADR is unchanged.
