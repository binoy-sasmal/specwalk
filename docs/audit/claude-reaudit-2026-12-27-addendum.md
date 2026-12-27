**GO** for the next full live `specwalk discover` run at `8136e0a`: B01, B13 and B14 are closed, nothing under `src/` changed, and the full suite passes.

# Addendum to the re-audit of 2026-12-27: closing check of PR #227

**Who and what.** Claude Opus 5.6, the same model that ran the build, in the session that wrote both audit reports, so not an independent second opinion. Scope: only `git diff 325821a..8136e0a` (six files: README, GLOSSARY, ADR 0082 and three test files). The report it adds to is `work/claude-reaudit-2026-12-27.md`.

## Status

| ID | Status at `8136e0a` | Basis |
|---|---|---|
| B01 | CLOSED | Its open part was B13 |
| B02 to B12 | CLOSED | As in the re-audit; the source is unchanged and the suite passes. Not attacked again |
| B13 | CLOSED | ADR 0082 (Consequences and erratum), the README's Resume section and limitations 3 and 6 now match the code. An early resume that met four 429s asking for 60 s, for 90 s or naming no wait stopped as `no_output`; one asking for 3,600 s stayed resumable (`work/probes/test_p_claims.py`) |
| B14 | CLOSED | Each of the four mutants, applied alone, now fails exactly one test, and it is the one written for it (below) |

The GLOSSARY entry "Result digest" now says what the code does.

## What I ran

- **Full suite**, in four parts side by side: 4,155 collected, 4,153 passed, 2 skipped (the same count of skips as before). That is three tests more than at `325821a`.
- **The four mutants of B14**, each alone on its own clone, against `test_agents_engine.py` and `test_agents_scouting.py` (`work/closing_mutants.py`). The unmutated control passed all 249; each mutant gave 1 failed, 248 passed:

| Mutant | Killed by |
|---|---|
| A malformed response also gives its charge back | `test_the_fold_gives_a_rate_limited_call_its_charge_back` |
| The last scout call is found by outcomes | `test_a_charged_abort_counts_towards_the_last_scout_call` |
| Aborts are added to the count | `test_a_rate_limit_before_the_last_scout_call_does_not_ask_early` |
| A tool call on the replayed last call is refused | `test_a_search_on_the_replay_of_the_last_scout_call_runs` |

## New finding

| ID | Severity | Where | Evidence | Fix |
|---|---|---|---|---|
| B15 | NOTE | `README.md:7`, `docs/adr/0082-the-fixes-for-the-audit-of-2026-12-27.md:52` | By reading: the README still says that the ADR 0082 fixes "await" their re-audit. The new erratum cites "re-audit B13", but `docs/audit/` holds no re-audit report, so a reader can't look it up. No effect on a run | Commit the re-audit report and this addendum under `docs/audit/`, and update that README sentence |

## What I did not check

Anything live, the real corpus, embedder and logs, and everything outside this diff. I didn't rerun the crash sweeps, forged logs, bit flips or other mutants, because no source file changed. I fetched the commit from the local repository `D:/Projects/specwalk`, with no network use, and changed nothing there.
