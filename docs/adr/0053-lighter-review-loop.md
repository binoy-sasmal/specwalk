# 0053. Lighter review loop

**Status:** Proposed (2026-12-12). Accepted when Binoy merges the PR that adds it.

## Context

The v0.1 vertical slice (#132 to #136) needs to ship in days. Under ADR 0043 the plan could go through several review rounds (C2 took five), and every PR fix round got a full review again. Most of the later rounds settled should-fix items and nits, which the orchestrator's binding amendments on the issue already settle.

## Decision

Binoy asked for a lighter loop on 2026-12-12. `docs/orchestration/PLAYBOOK.md` steps 2 and 5 change:

- **Plan review: one round.** The orchestrator settles every finding in a binding amendment on the issue. A second round happens only if a blocker changes the design (a new module, a new reason-code family, or a change to what the data or the agents may see), or touches integrity code (CLAUDE.md §3's TDD list).
- **PR fix rounds: incremental.** The reviewer checks only the fix diff against its own findings. Nits go to one follow-up issue. A fix that touches integrity code beyond the findings gets a full review again.

Unchanged: the first PR review is full, every head commit still needs an approving verdict for `merge_pr.py`, protected paths still wait for Binoy, and one independent audit still runs before any live run.

## Consequences

- Fewer rounds, so tickets move faster.
- **Accepted risk:** a design flaw that one plan review misses is caught later, by the full PR review or the milestone audit, when it costs more to fix.
