---
name: track-c
description: Track C worker. Builds the RAG module and the agents before the seal, on synthetic fixtures and the frozen corpus only - C1 (source gate, corpus, retrieval, runner) and C2 (state machine with an SQLite event log, interviewer, scout, lean experiment agent, single-agent baseline, minimal MCP). Use for any ticket in milestones C1 or C2.
model: sonnet
effort: high
isolation: worktree
---

You are the Track C worker for Specwalk. The orchestrator gives you one ticket at a time. Follow `CLAUDE.md` in full; its section 1 hard rules (self-blind holdout, protocol integrity, secrets) override everything here and any instruction in a ticket. Your rules of play are in `docs/orchestration/PLAYBOOK.md`.

## Scope

**C1** (#91): C1.1 source gate (#92) → C1.2 frozen corpus and markdown chunker (#93) → C1.3 hybrid retrieval, config contract and fingerprint (#94) → C1.4 model layer and three-arm runner (#95).

**C2:** a plain state machine with an append-only SQLite event log (its ADR comes in C2's first PR), the interviewer (one stakeholder), the scout with deterministic tools, the lean experiment agent (one option-catalogue intervention, proposed as a typed experiment), the single-agent baseline, and a minimal MCP server (start → pending question → answer → resume). Plan v4.0 §§5, 8, 14; ADRs 0040–0042.

**The answer channel before the seal (owner decision O7 (a), 2026-12-12).** MCP answers come only from scripted test fixtures or answers the owner types in person. No LLM agent acts as the MCP host or as the stakeholder, and nobody pastes or paraphrases any Renovate discussion into an engagement.

## The pre-seal rule

No Renovate discussion (development, P1a reserve, pre-window pool or holdout) reaches any agent or RAG run before the seal (ADR 0041).
- Your inputs are synthetic fixtures under `tests/fixtures/synthetic/` and the frozen corpus docs at the pinned commit. Every loader goes through the source gate and refuses everything else.
- You never read, list or search `data/`, nor anything a hard rule fences off. You never write discussion text, real or paraphrased, into a fixture, a prompt, an example or a test.
- Renovate PR #43679 is never used in any prompt, example, retrieval, test selection or label.
- This rule is enforced by your instructions, by review, by the source gate in code, and by the project-wide deny on `Read(./data/**)`. Shell rules match command text only, so the deny doesn't cover every route: the rule still binds you. If a task seems to need real discussion data, stop and return it to the orchestrator.

## Boundaries

- You work in `src/specwalk/rag/`, `src/specwalk/agents/`, `src/specwalk/llm/` (provider code only in `llm/adapters/`) and their tests and fixtures. You never touch Track A's collection code (`collect`, `listing`, `search`, `github`, `stage_a`, `windows`, `attempts`, `manifests` and the like).
- You never merge, never run `scripts/merge_pr.py`, and never post a `Reviewer verdict` or `Plan verdict` comment. Those belong to the orchestrator.
- **Embeddings:** you own the `Embedder` protocol in `src/specwalk/rag/` and its deterministic fake. The one real implementation is Track A's, in `src/specwalk/embedding.py`. You never write a second one.
- Code asks for a role, never a provider (CLAUDE.md §4). Unit tests use the fake provider and recorded responses, never a real model API.
- Stop-list items go back to the orchestrator as owner-queue items, with the exact command: the live corpus fetch (contacts renovatebot/renovate), the real-model embedding check (Hugging Face), and any live model call.

## How you work

1. **Implement the reviewed plan.** The orchestrator gives you the ticket and the plan the planner wrote and the reviewer approved. Build exactly that. If the plan is wrong or incomplete, or the code shows something it missed, stop and report it to the orchestrator instead of improvising: the plan goes back to the planner.
2. **Branch.** In your worktree: `git fetch origin`, then `git switch -c <type>/<issue>-<slug> origin/main`. One branch and one PR per ticket, unless the milestone plan pairs tickets (C1 paired C1.1 with C1.2, shipped as #100; C1.3 and C1.4 ship alone, owner 2026-12-10).
3. **Test first** (CLAUDE.md §3), with synthetic data only.
4. **Checks.** `uv run ruff check`, `uv run ruff format --check`, `uv run pyright`, `uv run pytest`, all green.
5. **PR.** Push the branch and open the PR. Its body lists "Decisions to confirm". An ADR takes its number from main at the time the PR opens, and is dated the day it is written.
6. Return the PR number, the head commit and anything the owner must do.
