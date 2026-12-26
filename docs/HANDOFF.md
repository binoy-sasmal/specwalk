# Handoff: from planning to development

*Written 2026-12-05, at the end of the planning phase. Read with `docs/plan.md` (v3.8) and `docs/pre-registration.md` (v3).*

*Update 2026-12-10: plan v4.0 replaces evalgate-rag with Specwalk's own RAG module (ADR 0040), allows agent and RAG code to be built before the seal on synthetic data only (ADR 0041), and cuts the first release to P0 → P0.5 → P1a → P3 (ADR 0042). Where this handoff differs from the plan, the plan wins.*

*Update 2026-12-19: the v0.1 vertical slice (`specwalk discover`) is built under ADRs 0050, 0052 and 0054–0061; the README says how to run it and what it does not claim.*

*Update 2026-12-25: "Current state" and "Next steps" are rewritten for the A2 milestone. The decisions table below is from the planning phase; where an ADR or the plan differs, that wins.*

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

## Current state (2026-12-25)

Work is paused at the owner's request. No agent is running. `main` is at `2217c6d`.

**Releases**

| Release | State |
|---|---|
| v0.1, `specwalk discover` (#136) | Code built and audited. Needs the owner's demo run, then the `v0.1.0` tag. |
| v0.2, results that are easier to check (#183: #184–#190) | Tickets written, none started. Starts only after the `v0.1.0` tag. |
| First full release (P0 → P0.5 → P1a → P3, plan §14) | Needs the sealed holdout (track A) and the rest of C2 (track C). |

**Milestones**

| Milestone | Built | Left |
|---|---|---|
| C1, RAG module (#91) | Source gate, corpus and chunker, hybrid retrieval, model layer, three-arm runner | Full corpus (#96); a reranker, pinned at P0.5 |
| C2, agents (#121) | State machine and event log, interviewer, scout, experiment agent, spec writer (the v0.1 slice) | Supervisor, single-agent baseline, MCP server, approval and decision brief |
| A1, development data | Setup, collector phases 1 and 2, reserve, pair scoring, labelling tool | Pre-window command (#102) |
| A2, up to the seal (#171) | Parser (#172), grouping (#173), gate rules (#174 PR 1), not-found fix (#177), workflow raw-data check (#15 part 1) | See "Next steps" |

**Live data.** Only stage A setup (2026-12-08) and development metadata (2026-12-09) have run. No reserve is frozen and no discussion text has been fetched.

**Open pull requests**

- **#198 (#150, exception context and ONNX codes).** Finished at `3255478a81207526b711ee173db6c866e4e1fb9b`, merged with main, CI green on both systems. **Not reviewed.** The builder's follow-ups are in #197.
- **#200 (§16 row: judgeability sample and counts of a failed holdout gate).** **Do not merge at `71f4542`.** Its review asked for changes. The revised wording is under "Proposed row for #200" below and waits for the owner's approval.

## Next steps

**For the next session, in order** (by `docs/orchestration/PLAYBOOK.md`)

1. #198: independent review, then `merge_pr.py`.
2. #200, once the owner approves the wording: replace the row, change the title and body from "clarification" to "clarification and one deviation", re-review the diff. The owner merges.
3. #176 PR 1 (collector demonstrations and leak tests): the plan and binding amendment are on the ticket. Build after #198 merges.
4. #195 (duplicate thresholds) and #196 (version inputs): each needs a plan and a plan review. #195 changes `tuning.py`, so it follows #198.
5. #174 PR 2 (`specwalk tune group`): plan and amendment on the ticket. Waits for #198 and #195.
6. #175 (tracing tool), #176 PR 2 and the holdout workflow (#15; roadmap and open decisions on the ticket).
7. Small follow-ups: #182, #197.
8. An independent audit before the first live `collect text`.

**For the owner**

1. Decide on the #200 wording. The row must be merged before any discussion text is fetched.
2. `uv run specwalk collect reserve`, then merge its manifest PR. This can run now. If fewer than 40 cases are not reserved, the development minimum cannot be met.
3. The v0.1 demo run: set `GROQ_API_KEY`, run `uv run specwalk discover demo/request.md`, and keep the whole `runs/<id>/` folder (gitignored; #184 needs it). Then the outputs PR and the tag. No agent may do this run (ADRs 0052 and 0057).
4. After #198 merges and before any live `tune draw`: `uv run specwalk stage-a embedding-check`, and confirm that the identity line is unchanged. The new ONNX session options have not run on the real model yet.
5. Do not run `specwalk collect text` until #198 and #200 are merged, the reserve is frozen, the version inputs are recorded (#196) and the audit is done.
6. Two older questions on #98: may a stopped collection run start again from scratch (recommended: yes), and one probe of GitHub's real not-found response on a private scratch repository (recommended; a live call).

**ADR numbers.** 0067 is used by #198 and 0068 is on main. The next free number is 0069.

## Proposed row for #200 (not approved)

The review found that part (3) of the row in #200 departs from section 9, left "the other counts" undefined, allowed the holdout to be used after a failed gate, and could hide existing scores. This version fixes that and defines "judgeable". It is a proposal, not protocol: `docs/pre-registration.md` is unchanged until the owner approves and merges it.

```
| <date written> | **Clarification and one deviation, made before any discussion text is fetched: the judgeability sample and the counts of a failed holdout gate (sections 8 and 9).** (1) *Which groups.* The 20 groups of the judgeability gate are drawn from all non-reserved development groups left after quarantine (section 7.8), whether or not their representative is primary. A drawn group is judgeable if its representative's label state (section 12; 2026-12-05 row) is anything but undeterminable. (2) *Draw.* It is made once, after the development minimum has passed. The groups are ordered by the lowercase hexadecimal SHA-256 of the UTF-8 string made of the section 7.1 seed, one vertical bar (U+007C), `judge`, one vertical bar (U+007C) and the node ID of the group's representative, ascending, and the first 20 are drawn. No drawn group is replaced. (3) *Counts of a failed holdout gate (a deviation from section 9 and from item (4) of the 2026-12-25 row on the parser, which hold these counts until labels are locked).* If fewer than 25 primary groups survive, whether at collection or later under the incident rule of section 9, the failure closes the Renovate holdout, and the author records this by a dated entry in this log on the same day. From that moment the holdout is not used for any prediction, label or score, and no further prediction is revealed. Before the entry, only what section 9 allows is published: that the gate failed, the total eligible count as recorded at collection and the manifest hashes. This does not delay the log entries or the published reason that the incident rule requires. Within 7 days after the entry, these are published together with the outcome "insufficient sample": the number of surviving primary groups, the per-stratum counts with the version-by-platform table, and the exclusion and removal counts. The outcome is not published without them. Any holdout score that already exists is published with them, marked as supporting no claim. Discussion IDs and URLs are not published. | Section 8 gives no formula for the 20 groups and does not say whether non-primary groups count, and choosing either after seeing the cases would choose the sample. Section 8 requires a failed gate to be reported with its counts, while section 9 holds composition back until labels are locked, which never happens if the gate fails at collection. Approved by the author on <date of approval>. | before B |
```

## Open items (by design, filled later)

- Duplicate thresholds: stage B, after tuning on development data (#195).
- How the development side of the holdout comparison reaches the CI run: before the stage B commit (#15).
- Frozen-run provider and generator settings: before P3.
- Reserve `specwalk` on PyPI with a placeholder release before announcing.
