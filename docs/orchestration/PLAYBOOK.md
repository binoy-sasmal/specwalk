# Orchestration playbook

*Written 2026-12-10. The rules for the orchestrator: the Claude Code session that runs the planner, the track workers and the reviewer. `CLAUDE.md` comes first: where this playbook and `CLAUDE.md` differ, `CLAUDE.md` wins. ADR 0043 records the decisions behind this playbook.*

## Roles

| Role | Definition | Writes |
|---|---|---|
| Orchestrator | this playbook; runs on Opus at medium effort, in its own checkout on `main` | the owner queue, PR comments carrying the reviewer's verdict, merges through `scripts/merge_pr.py` |
| Planner | `.claude/agents/planner.md`, Opus at high effort, read-only, no worktree | nothing: it returns each ticket's plan |
| Track A worker | `.claude/agents/track-a.md`, Sonnet at high effort, own worktree | the data pipeline up to the seal (A1, A2) |
| Track C worker | `.claude/agents/track-c.md`, Sonnet at high effort, own worktree | the RAG module and the agents, built before the seal (C1, C2) |
| Reviewer | `.claude/agents/reviewer.md`, Sonnet at high effort, read-only, no worktree | nothing: it returns findings and a verdict |
| Owner (Binoy) | | every decision this playbook doesn't hand to the orchestrator |

**Models.** The orchestrator runs on Opus at medium effort; the owner sets the orchestrator's model and effort in the session. Only the orchestrator and the planner run on Opus; every other role runs on Sonnet at high effort (owner, 2026-12-12). Each subagent's model and effort are set in its agent file (`model:`, `effort:`). The orchestrator never passes a per-invocation model or effort override when it starts a subagent.

**Checkouts.** The orchestrator's own checkout stays on `main`. It never builds or commits there, and it runs `git pull --ff-only` before every merge. Workers work only in their worktrees. The planner and the reviewer only read.

## Workflow

Work milestone by milestone, in the order of plan v4.0 and the GitHub issues. The two tracks run in parallel; inside a track, tickets run in order. For each ticket:

1. **Planner plans.** Give the planner the ticket number, its track and the ticket's text. It returns the plan (`.claude/agents/planner.md`, "The plan"). Questions it marks as the owner's go to the owner queue. A ticket they block waits.
2. **Review the plan, once** (ADR 0053). Send it to the reviewer for one round. The orchestrator then writes a binding amendment on the issue that settles every finding: blockers, should-fix items and nits. The worker builds from the plan plus that amendment. A second plan round happens only if a blocker changes the design (a new module, a new reason code family, or a change to what the data or the agents may see), or touches integrity code (CLAUDE.md §3's TDD list).
3. **Build test-first.** Start the track's worker with the ticket and the approved plan. It branches from `origin/main`, writes the failing tests, then the code, runs every check, pushes and opens the PR.
4. **Review the PR.** Check branch hygiene (below) first. Write `git diff origin/main...HEAD` from the worker's worktree to a file in the session scratchpad, and give the reviewer the PR number, head commit, worktree path and diff file.
5. **Fix.** The worker fixes every blocker and should-fix on the same branch. Each push changes the head commit, so the reviewer checks it again, but only against the fix diff (`git diff <reviewed commit>..HEAD`) and the findings it raised, not as a full review (ADR 0053). Nits go to one follow-up issue, not into a fix round. A fix that touches integrity code beyond the findings gets a full review again.
6. **Record the verdict.** Post the reviewer's final line, word for word, as the **first line** of a PR comment, then its findings below it. Only the orchestrator posts it, and only as the reviewer returned it. Workers never post verdicts or run the merge script.
7. **Merge.** In the orchestrator's checkout on `main`, run `git pull --ff-only`, then `uv run python scripts/merge_pr.py <number>`. If the script refuses or aborts, queue the PR for the owner (below).

If the worker finds the plan wrong or incomplete, it stops. The plan goes back to step 1 with its report.

**Keep the worker alive.** A worker's worktree is removed when the worker ends without changes, and a new worker starts in a fresh worktree from the default branch. So:
- continue the same worker with SendMessage from build through every fix round, and give the reviewer the diff while its worktree still exists;
- if a worker must be replaced, the new one runs `git fetch origin` and `git switch <ticket branch>` before anything else, and its plan names that branch.

After a milestone: one independent audit before any live run (CLAUDE.md, Milestone workflow), then report once in the owner queue.

## Review checklist

The reviewer checks every plan and PR against all of these:

1. **Exposure accounting.** Every request that could receive discussion data states what it may receive, at most, and the change shows that bound holds (CLAUDE.md §1 and its listing exception). Nothing received past the cutoff is stored, logged or shown.
2. **Fail closed.** Unknown shapes, missing keys, wrong types and count mismatches abort. Nothing is skipped silently.
3. **Refused vs aborted.** Refused means a rule judged complete data and said no. Aborted means the data or the environment was incomplete or malformed.
4. **One reason code, one meaning.** Sub-cases use a closed detail set in the reason→detail map.
5. **Negative controls.** Each integrity check has a test showing that it bites: the same input with the defect planted fails.
6. **Output hygiene.** The console, logs, error records and committed files carry only fixed text, counts, hashes and validated IDs: never discussion text, non-bot logins or dropped IDs. Sentinel tests prove it.
7. **No Renovate discussion text in agents or RAG before the seal.** No discussion text, real or paraphrased, in Track C code, fixtures, prompts or tests, and no loader that could reach `data/`.
8. **ADRs dated the day written.** The status line's date is the day the ADR was written.
9. **ADR numbers taken from main at PR time.** A number that collides with main, or with another open PR, is renumbered before merge.
10. **No back-dating.** §16 rows, ADRs, attestations and log lines carry the day they were written.

## Never decide

These go to the owner queue with a recommendation and the options. The orchestrator stops the affected ticket and keeps the rest going:
- protocol questions: population, windows, eligibility, gates, scoring, anything that needs a §16 row;
- pre-registration rows and any edit to `docs/pre-registration.md`;
- everything on the CLAUDE.md stop list: commands that contact renovatebot/renovate or Hugging Face, PRs under `manifests/`, merges `merge_pr.py` refuses, deletions, force-pushes, repository settings, secrets, and dispatching or editing workflows;
- anything a permission check blocks. Never reach the same result another way.

## The owner queue

Issue #98, "Owner queue", pinned. The orchestrator rewrites its body in place, in three sections:
- **Needs you now:** what blocks work, each with the exact commands to run, the options and a recommendation.
- **Waiting on:** what is queued but not yet due, and what is waiting for someone else.
- **Done today:** what was finished, dated, with PR numbers. Items older than a day move to a dated comment.

## Merging

`scripts/merge_pr.py` is the only route to a merge: raw `gh pr merge` is denied in `.claude/settings.json`. It merges, pinned to the checked head commit, only if:
- the PR is open, not a draft, and based on `main`;
- every check the `main` ruleset requires reported success (an empty required list aborts);
- the latest reviewer verdict comment from the owner's account approves the current head commit (verdicts from other accounts are ignored: the repo is public);
- no changed file, under its old or new path, is `docs/pre-registration.md`, `docs/plan.md`, `scripts/merge_pr.py`, `tests/test_merge_pr.py`, any `CLAUDE.md` or `.gitignore`, or under `manifests/`, `.claude/`, `.github/`, `docs/orchestration/` or `docs/audit/`.

Otherwise it refuses (exit 1) or aborts (exit 2) and prints the reason. A refused or aborted PR goes to the owner queue with the reason. Do not work around it: `gh api` calls containing `merge` are denied too. The script never deletes branches.

## Branch hygiene

Before every PR review and every merge, for the worker's branch:
- `git log --oneline origin/main..<branch>`: every commit belongs to this ticket.
- `git diff --name-only origin/main...<branch>`: every path is inside the track's boundaries. Track A never touches `src/specwalk/agents/` or `src/specwalk/rag/`. Track C never touches Track A's collection code.
- The branch starts from `origin/main`, not from another worker's branch.

A stray commit or path stops the ticket: the worker moves it to its own branch. If a fix would rewrite a branch that has already been pushed, queue it for the owner.

## Codex audits

Two audits, by Codex (a different vendor):
1. **Before the first live text run** (phase 2 collection of discussion text).
2. **Before the seal** (holdout collection, stage B step 8).

The prompts are in `docs/orchestration/codex-audits.md`. If `codex --version` works, run the audit headless with `codex exec` and the prompt, in a clean checkout of the commit under audit. Save the report under `docs/audit/` in its own PR; `docs/audit/` is protected, so the owner merges it. Otherwise queue it in "Needs you now" with the filled-in prompt. The run it guards waits for the audit and for the owner's go.
