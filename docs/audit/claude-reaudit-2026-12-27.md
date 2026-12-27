**GO** for the next full live `specwalk discover` run at `325821a`: eleven of the twelve findings are closed, B01 is closed except for a narrow case (B13), and I found no new defect that makes a run publish something false, lose an event or fail its own `--verify`.

# Re-audit, round 1: the fixes for B01 to B12 (2026-12-27)

**Who audited.** Claude Opus 5.6, the same model that ran the build, in the session that wrote the first audit. This is less independent than an audit by another vendor, and less than a fresh session: I judged fixes to my own findings, partly with my own scripts.

**What I had already seen.** Besides the repository: the coordinator's brief, a few of the owner's messages quoted to me, commit titles, and the index lines of the owner's memory folder that the session loads by itself. I opened no plan, review, ticket or memory file.

## Before the run

1. After `provider_rate_limited`, wait the printed number of seconds before you resume. Coming back too early no longer spends the budget, but it can still end the run as `no_output` (B13).
2. Copy the `engagement:` and `head:` lines somewhere outside `runs/`.
3. Still untested live, and now in the README: an interviewer that says `done` and also fills in a topic, three times in a row, stops the run.

## What I ran

All work was offline, on synthetic inputs and on copies under the work folder. Scripts are in `probes/` and `mutate.py` beside this report.

| Check | Result |
|---|---|
| Full test suite, in four groups | 4,152 collected: 4,150 passed, 2 skipped |
| The changed test files against the old source | 24 failures. Every code fix (B01, B02, B03, B04, B06, B08, B10, B12) has at least one test that fails without it |
| Random scripted runs, each then verified (`test_a_honest.py`) | 250 of 250 passed |
| Crash sweep of the first audit (`test_b_crash.py`) | 409 single and 100 double interrupts over 5 flows, all equal to the control and verified |
| Crash sweep over the new code (`test_m_crash2.py`): rate limits in every phase, a report on the last scout call, a search on it | 301 single and 60 double interrupts over 3 flows, all equal to the control and verified |
| 1, 3 or 15 rate limits before each of 12 replies, with and without an interrupt (`test_n_new.py`) | 72 cases: same prompts, events and outcome as without them; no call ID used twice |
| Random scouts with refusals, limits, interrupts and long inputs (`test_n_new.py`) | 300 runs, 249 last calls: each was asked for the report, no earlier call showed fewer tool calls than were left, and every log verified |
| The last scout call near the prompt cap (`test_r_cap.py`) | 72 runs: 40 done, 32 stopped `prompt_too_large`, all verified |
| Forged logs, rebuilt to match (`test_c_forge.py`) | 32 changes: 16 caught without a receipt (one more than before, B08), all 32 with one |
| One random bit flipped in every byte of a finished log (`test_o_dense.py`) | 28,672 flips: 11,178 gave a coded abort, 17,494 left the events identical, none escaped uncoded |
| Hostile text parsed as Markdown (`test_g_md.py`) | 422 documents, no structure changed |
| Random questions on the console (`test_n_new.py`) | 4,000: no unprefixed line, no text lost, and no line wider than the terminal, except below 40 columns, as the README says. Lone surrogates were left out: a question with one is refused as `proposal_malformed` and never shown (`test_t_surrogate.py`) |
| Mutations (`mutate.py`) | 162 mutants (123 old, 39 on the new code): 152 killed, 10 survived (B14) |

## The twelve findings

| ID | Status | Evidence at this commit |
|---|---|---|
| B01 | PARTIAL | The reported path is closed. 15 rate limits in a row at any call leave the budget and the outcome unchanged, also when the call was open after a crash. The wait is printed. All other abort codes I could raise keep their charge. An early resume can still end the run another way: see B13 |
| B02 | CLOSED | The 12th call's prompt now says `Tool calls left: 0` and asks for the report: live, on a replay and in the resume check. The case that used to fail with four rate limits now ends `done`. A model that searches anyway still stops the run, as the README says |
| B03 | CLOSED | `test_i_default_caps.py`: the finding shown only to the refused draft now reads `not shown for the accepted draft (prompt limit)`, which is true. README and ADR match |
| B04 | CLOSED | The lines now say `returned by tools`, and in my case that is true: 8 of 8 returned, though only 7 were ever in a prompt. The suite now holds that a run that only listed the documents counts none |
| B05 | CLOSED | README limitation 4 gives the figures. My own calculation of the prompt's fixed part gives the same thresholds: 8,213, 8,613 and 9,333 (`test_e_more.py`) |
| B06 | CLOSED | A question holding every line separator Python knows is one line in all four later prompts. The log and `spec.md` keep it as asked |
| B07 | CLOSED | The three mutants are now killed, each by the new test meant for it |
| B08 | CLOSED | The extra fingerprint field aborts `event_malformed:unknown_field`. The README names the limits, the times and the abort reason as things a pass does not prove |
| B09 | CLOSED | Both README lines are true. `--resume` rolled back a leftover journal, and `--verify` then passed. A finished run's lost `spec.md` stays lost, and the README says so |
| B10 | CLOSED | The padded question can't start a screen line with the CLI's words. No format character of all Unicode reaches either document raw |
| B11 | CLOSED | The status, the version `0.3.0.dev0` and the ADR list match the repository |
| B12 | CLOSED | None of the 28,672 flips escaped uncoded, and `--verify` and `--resume` both print `event_log_unreadable` |

## New findings

No BLOCKER and no SHOULD FIX.

| ID | Severity | Where | Evidence | Fix | Confidence |
|---|---|---|---|---|---|
| B13 | NOTE | `docs/adr/0082-the-fixes-for-the-audit-of-2026-12-27.md:38`, `README.md:109` | **"Resuming too early is no longer fatal" is not always true.** Only a 429 that asks for more than 90 s gives the charge back and stays resumable. If the early resume meets four 429s in a row that ask for 90 s or less, or name no wait, the run ends `stopped (no_output)`, which is final. I reproduced it with 60 s, with 90 s and with no hint. The rule is older than these fixes, and README limitations 3 and 6 state it. The Resume section, where the owner looks, says only that an early resume doesn't use up the budget. `probes/test_p_claims.py`. | An erratum to ADR 0082, and one sentence in the README's resume bullet. | High for the behaviour. How often Groq answers like this is unknown |
| B14 | NOTE | `src/specwalk/agents/state.py:669`, `src/specwalk/agents/engine.py:387` | **Four rules of the new code have no test that holds them.** These mutants pass every agent and CLI test: (1) `provider_response_malformed` also gives its charge back; (2) the last scout call is found by counting outcomes, which ignores a charged abort; (3) aborts are added to the count, so a rate limit just before the last call asks for the report too early; (4) a tool call made on the replay of an interrupted last call is refused, though ADR 0082 says it runs. The code is right in all four: `probes/test_s_gaps.py` shows it for the first three, and also shows each mutant; the crash sweep covers the fourth. | Run the refund test over every abort code, and add three cases to the last-call tests. | High, reproduced |

The other six survivors are not gaps that matter to a CLI run:

- Three are the ones the first audit explained: two change nothing observable, and one is artificial.
- One reads the default budget instead of the log's. The CLI always writes the default, so only a rebuilt log differs.
- One also puts answers on one line in prompts. An answer typed in a terminal is one line already.
- One leaves the render version at `spec-md-v8`. No test forces a version bump when the renderer changes, and the README says how such a change shows.

## Checks that held

- **The refund and the budget.** The fold, the engine's budget check and the stop check read one count and agree. A log with relabelled aborts no longer fits its `budget_exhausted` stop and is refused. If the stop is cut off too, it passes without a receipt, as the ADR and README disclose.
- **Cost of many early resumes.** A verify of a log with 400 rate-limited calls took 0.9 s here. That excludes the real embedding pass.
- **The last scout call near the cap.** Runs near the cap ended either way, and every log verified. That the longer note can itself cause a stop, as ADR 0082 says, I only read.
- **Documents.** I found no false claim in the README or ADR 0082 apart from B13. The erratum to ADR 0080 follows from the fingerprint rule. One GLOSSARY line keeps the wording that B04 corrected elsewhere: "Result digest" says it binds a call to "the text the model was shown". It binds the text the tool gave, which a prompt need not have shown. That is wording only, and older than these fixes.
- **The A-series.** These fixes reopened none. A12 stays PARTIAL and is a little wider: the budgets no longer bound the requests of a run that is resumed while limited, which ADR 0082 discloses. A13 is still open (#150).

## What I did not check

- Anything live: Groq's wait hints, whether the scout obeys the last-call note, and whether specs get better.
- The real corpus, embedder and event logs.
- The erratum to ADR 0081. It rests on six logs under `runs/` and on the builders' plan, both off limits.
- How real terminals wrap. I checked widths by calculation, not on a screen.
- Power loss, and two resumes of one engagement at the same time.
- Collection, tuning and holdout code, beyond running its tests.
- Mutations were hand-picked, not exhaustive.

No permission check blocked anything this time. I changed nothing in the checkout. One of my shell commands used a pattern that was too wide and listed the names of other sessions' task folders in the temp directory; it opened none of their files.
