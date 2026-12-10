# 0043. Orchestrated tracks and gated merges

**Status:** Proposed (2026-12-10). Accepted when Binoy merges the PR that adds it.

## Context

Plan v4.0 (ADR 0041) lets the data pipeline (Track A) and the RAG module and agents (Track C) be built in parallel before the seal. Running both through one session, with Binoy merging every PR, makes him the bottleneck for code-only changes the review has already passed. One slip has already happened without orchestration: three Track C commits were made on the Track A branch `feat/a1-text-collector`.

## Decision

Binoy asked for this setup on 2026-12-10.

- **Roles.** An orchestrator session runs a read-only planner (`.claude/agents/planner.md`), two worker subagents, each in its own git worktree (`track-a.md`, `track-c.md`), and a read-only reviewer (`reviewer.md`). The planner writes each ticket's plan, the reviewer reviews it, and a worker implements the reviewed plan. The rules are in `docs/orchestration/PLAYBOOK.md`.
- **Models.** The orchestrator, the planner and the reviewer run on Opus; the workers run on Sonnet. Each subagent's model is fixed in its agent file, and the orchestrator never overrides it when starting one.
- **Checkouts.** The orchestrator's checkout stays on `main` and is pulled (`--ff-only`) before every merge. Workers work only in their worktrees.
- **Merges.** The orchestrator may merge only through `scripts/merge_pr.py`. Raw `gh pr merge` and any `gh api` call containing `merge` are denied for Bash and PowerShell. The script merges only an open, non-draft PR into `main` whose required checks (read from the `main` ruleset) all passed, whose latest reviewer verdict approves the current head commit, and which changes no protected path. It pins the merge to the checked head (`--match-head-commit`) and never deletes the branch.
- **Protected paths:** `docs/pre-registration.md`, `docs/plan.md`, `scripts/merge_pr.py` and `tests/test_merge_pr.py` (so no merge can loosen the gates), any `CLAUDE.md` or `.gitignore` at any depth (a nested `.gitignore` can re-include ignored data), and everything under `manifests/`, `.claude/`, `.github/`, `docs/orchestration/` and `docs/audit/`. Matching is case-insensitive and covers a renamed file's old path.
- **Approval signal.** Binoy's account opens the PRs, and GitHub doesn't let the author approve their own PR. So the reviewer's approval is a PR comment whose first line is `Reviewer verdict: APPROVE for <40-hex head commit>`. The orchestrator posts it word for word from the reviewer's output. Only comments by the owner's account count, since anyone can comment on a public repository. The latest such verdict counts, and a verdict for an earlier commit is stale.
- **Outcomes.** Exit 0: merged. Exit 1: refused (complete data, and a gate said no). Exit 2: aborted (gh failed, or its data was missing, malformed or incomplete, including a file list whose length differs from the PR's `changedFiles`). Each prints one reason code.
- **Data.** `Read(./data/**)` is denied project-wide, for the orchestrator and every subagent.
- **Everything else** still waits for Binoy, through the pinned "Owner queue" issue (#98).

## Consequences

- Code-only PRs can merge without Binoy. Protocol, data, agent-configuration and workflow changes still cannot.
- **Accepted limit:** every agent acts as the same GitHub user. So the verdict comment shows only that the orchestrator followed the playbook, not that an independent person approved. Workers are told never to post verdicts, but a worker that did would get past the approval gate. The other gates, the review record in the PR and Binoy's audit of merged PRs remain.
- **Accepted limit:** shell deny rules match command text, not intent (ADR 0039). The `gh pr merge` and `gh api*merge*` denies and the `data/` deny stop the obvious routes, not every route: a shell command can still read `data/`, and `gh api` with the merge path assembled at run time would get past the deny. The instructions, the review and Track C's source gate cover the rest.
- Required checks are read from the repository ruleset only. If they move to classic branch protection, the script finds an empty list and aborts.
- Track C's unpushed ADR on `feat/a1-text-collector` also uses number 0043. Per the playbook, it renumbers when its PR opens.
