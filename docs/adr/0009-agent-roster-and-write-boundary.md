# 0009. Agent roster, the interviewer–scout interaction and the write boundary

**Status:** Proposed (2026-12-05, Binoy; chosen during planning, plan v3 to v3.2)

## Context

"Multi-agent" is easy to claim and hard to justify. Each agent adds cost, coordination and new ways to fail, so it has to do something a deterministic tool or a single agent can't. Earlier plan versions had an orchestrator and a critic agent. These became a supervisor with a state machine (ADR-0004) and deterministic validators.

## Decision

**Five agents, each with its own reason:**

| Agent | Why it is separate |
|---|---|
| Supervisor | Adaptive routing under uncertainty; only proposes the next step (ADR-0004) |
| Interviewer | Adaptive questioning within a stakeholder time budget; one isolated context per stakeholder |
| Data scout | Adaptive, read-only investigation; keeps bulky raw data out of other agents' context |
| Experiment agent | A real act → observe → adjust loop over falsifiable experiments |
| Eval designer | Adaptive search for gaps in the development set; never writes the acceptance set |

- **Not agents:** inventory, parsing, profiling, retrieval, schema, provenance, permission and version checks, and budget accounting are deterministic tools. A semantic checker is kept only if its ablation shows it earns its place.
- **The core interaction:** the interviewer establishes what users need, while the scout independently checks what the corpus supports. When they conflict, the system decides whether the conflict is worth a stakeholder question, an escalation or a recorded open risk.
- **Write boundary:** the experiment agent proposes typed experiments, and a separately authorised runner performs index builds and evaluation runs. The agent holds no write tools and no outbound network access.
- **Main comparison:** interviewer + scout vs. a single agent with the same tools. Both arms use the same model, routing policy, downstream stages, evidence access, total budget and stakeholder facts. The rule for keeping the multi-agent design is fixed before that comparison runs.

## Consequences

- The retention rule is fixed before the main comparison runs (plan §9). If the pair doesn't meet it, the design is simplified accordingly and the negative result is published.
- The write boundary needs a typed experiment interface before P2.
- Each agent has its own tool permissions and its own identity in traces. No agent ever has more access than the person who started the engagement.
