# Codex audit prompts

*Written 2026-12-10. Used by the orchestrator (`PLAYBOOK.md`, "Codex audits"). Fill in the angle-bracket fields, then run the prompt headless (`codex exec`) in a clean checkout of `<commit>`, or give it to the owner.*

## Shared rules (paste before either prompt)

> You are auditing the Specwalk repository at commit `<commit>`. Read `CLAUDE.md`, `docs/plan.md`, `docs/pre-registration.md` (including the §16 deviation log) and the ADRs in `docs/adr/` first.
> Hard limits: do not contact GitHub, renovatebot/renovate, Hugging Face or any model API. Do not open `sealed/`, `holdout/`, `data/raw/`, `models/`, `.env*`, `*.age` or `*.key`. Work offline, with synthetic inputs only. Print no discussion text.
> For each finding, give an ID, its severity (BLOCKER before the run / SHOULD FIX / NOTE), `file:line`, the evidence (a counterexample you reproduced offline where possible), the fix and your confidence. Start with a one-line GO or NO-GO for the run named below. Re-check every open finding from the previous audit in `docs/audit/` and mark each CLOSED, PARTIAL or OPEN.

## 1. Before the first live text run

> The run under audit: phase 2 development collection of discussion text (`<exact command>`), pre-registration §§5, 7.2–7.3 and 9 (stage A), and the §16 rows up to `<latest row date>`.
> Check: (1) The collector fetches text only for development-window discussions, and never for the P1a reserve before P1a (§7.2). (2) The time rules hold for replies and edits at the cutoff, with boundary timestamps exactly at the edges. (3) The exposure bound of the CLAUDE.md listing exception holds for every request, including retries and partial responses. (4) Fail closed: count mismatches, unknown shapes and partial GraphQL errors abort, and refused and aborted keep their meanings. (5) Output hygiene: no discussion text, non-bot login or dropped ID reaches stdout, stderr, exceptions, logs, attempt records or committed files, as shown by sentinel tests. (6) The freeze gate refuses to start without the frozen outputs §16 (2026-12-07) requires. (7) Every query is a registered module-level `*_QUERY` that passes the schema and allow-list tests.

## 2. Before the seal

> The run under audit: holdout collection and sealing, stage B step 8 (`<exact command or workflow>`), pre-registration §§5, 7, 9 and 17, and the stage B commit `<commit>`.
> Check: (1) Holdout collection runs only in GitHub Actions and outputs counts and hashes only. No artifact uploads `data/raw/` (#15). (2) The deduplication implementation matches §9.5 and the recorded stage B values, including the cross-cutoff chain test (A matches B, B matches C). (3) The isolation sentinel tests cover every channel in §9.6. (4) `questions.enc` and `references.enc` use separate keys and hold exactly the fields §9.8 allows. The manifest binds everything §9.9 lists. (5) Nothing from the holdout window has reached the workspace, any agent or RAG run, any cache or index, or git history. Check Track C's fixtures and code for Renovate discussion text. (6) The §17 "Before the stage B commit" items are met, each with its evidence.
