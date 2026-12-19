# Handoff: from planning to development

*Written 2026-12-05, at the end of the planning phase. Read with `docs/plan.md` (v3.8) and `docs/pre-registration.md` (v3).*

*Update 2026-12-10: plan v4.0 replaces evalgate-rag with Specwalk's own RAG module (ADR 0040), allows agent and RAG code to be built before the seal on synthetic data only (ADR 0041), and cuts the first release to P0 → P0.5 → P1a → P3 (ADR 0042). Where this handoff differs from the plan, the plan wins.*

*Update 2026-12-19: the v0.1 vertical slice (`specwalk discover`) is built under ADRs 0050, 0052 and 0054–0061; the README says how to run it and what it does not claim.*

## What Specwalk is

A multi-agent discovery system for the phase before an AI system is built: it interviews stakeholders, checks their claims against the real data, and produces a spec, a golden eval set (development + sealed acceptance) and architecture decisions written as falsifiable predictions. A downstream RAG build, Specwalk's own RAG module, tests those decisions. Goal: an FDE / applied-AI-engineer portfolio project that is also usable by others through an Agent Skill backed by an MCP server.

## How the plan got here

- Started as "a modular RAG framework"; rejected as a crowded space. Became an AI-specific discovery agent, then this.
- Planning was audited six times by independent sessions (plan v1–v3, a consistency check, the solo setup, and two rounds on the pre-registration). The last audit found no blockers for stage A once the author inputs were filled.
- Reviewed against the AI System Design Guide (retrieval, agentic systems, memory, document processing, security, reliability, evaluation chapters).

## Key decisions

| Area | Decision |
|---|---|
| Name | **Specwalk**: repo `specwalk`, package and CLI `specwalk`, benchmark `specwalk-bench`, Agent Skill `specwalk` |
| Agents (5) | Supervisor (proposes; a deterministic state machine decides), interviewer, data scout, experiment agent (runs falsifiable experiments on Specwalk's RAG module through an authorised runner), eval designer (development set only). Critic replaced by deterministic validators plus an optional semantic checker. |
| Core multi-agent story | The scout finds evidence contradicting a stakeholder; the system decides whether the conflict is worth a stakeholder's question. |
| Main comparison | Interviewer + scout vs. a single agent with the same tools, routing, evidence access and budget. Other ablations are lighter checks. |
| Reference case | Public: `renovatebot/renovate` "Request Help" Discussions + versioned docs. Solo setup: a time-based holdout replaces a custodian; a coding agent from a different vendor does the handover test; simulators are grounded in real threads; Hyper-τ-bench is the external evaluation. |
| Cutoff | 2026-06-01T00:00:00Z. Development window from 2025-12-01; holdout until 2026-12-05 (exclusive). |
| Generator | `gpt-oss-120b`, pinned, reasoning effort low (training cutoff June 2024). A generator with a later training cutoff needs a fresh holdout. |
| Other models | Agents on `gpt-oss-120b` during development; DeepSeek (pinned) for the stakeholder simulator and the development judge (its training cutoff is unconfirmed: disclosed residual risk). |
| Embeddings | `BAAI/bge-base-en-v1.5`, local; revision and digests recorded on first download, before any tuning. |
| Decision thresholds | A question type enters the promise at ≥ 70% success and ≤ 5% costly errors (in practice zero per type on the holdout). |
| Development stack | Fake provider for unit tests → local or Groq `gpt-oss-20b` for plumbing → Groq free tier `gpt-oss-120b` for agent work → one pinned paid provider for frozen runs (well under $1). |
| Infrastructure | Docker Compose (Postgres + pgvector). No AWS emulator for now. |
| Model layer | Role-based registry; `openai_compat` adapter first (Groq, DeepSeek, OpenAI, Cerebras, local), then Anthropic, then Bedrock. Capability profiles include training cutoff and data location; the harness blocks contaminated acceptance runs. |
| MCP | Stateless 2026-07-28 spec: pending questions via `input_required` and retry, with engagement handles created by the engine; a fallback for clients without elicitation. |
| Tooling | Claude Code with Karpathy guidelines (baseline), Matt Pocock's skills (workflow), Ponytail lite (code size). TDD mandatory for integrity-critical code. Pin skill versions; avoid silent auto-updates. |
| Licence | Code: Apache-2.0. Renovate docs are AGPL-3.0: never vendor them into this repo; fetch at build time from the pinned commit. Discussion text is never republished. |

## Current state

- Plan v3.7 and pre-registration v3 complete; author inputs filled (attestation and owner decision dated 2026-12-05).
- Steps 1–3 below are done: the repo is public, issue #1 exists, and the stage A commit (`a0198ed`) is timestamped there.
- Step 4 is done: `GLOSSARY.md` and ADRs 0001–0010 (in `docs/adr/`). A pre-registration clarification (deviation log, 2026-12-05) must be merged before any development collection.

## Next steps (in order)

1. First commit: these starter files. Create the public GitHub repo and push.
2. Create GitHub issue #1 "Protocol timestamps" (the CI workflow comments there).
3. **Stage A commit** = the commit containing `docs/pre-registration.md` as it is now. Confirm the timestamp workflow commented on issue #1.
4. In Claude Code: install the skills, run `/setup-matt-pocock-skills` (GitHub Issues), then `/grill-with-docs` on the plan to produce `GLOSSARY.md` and ADRs for the decisions above.
5. Tickets for stage A setup: the setup script (repository/category/roster IDs, bot list, platform alias list, embedding model revision and digests), then the date-safe development collector (TDD).
6. Then stage A work per the pre-registration checklist: development collection, P1a reserve, duplicate tuning, gates, judgeability sample.

## Open items (by design, filled later)

- Duplicate thresholds: stage B, after tuning on development data.
- Frozen-run provider and generator settings: before P3.
- Reserve `specwalk` on PyPI with a placeholder release before announcing.
