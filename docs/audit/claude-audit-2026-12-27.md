**GO** for the next full live `specwalk discover` run at `40cc2eb`: I found no way for an honest run to publish a false retrieval score, lose a logged event or be charged twice, but resuming too early after a rate limit can end a run for good (B01), and two labels in the output can mislead (B03, B04).

# Audit of `v0.1.0..40cc2eb` (2026-12-27)

**Who audited.** Claude Opus 5.6, the same model that ran the build, in a fresh session without the build's conversation. This is less independent than an audit by another vendor: the same model can share the builders' blind spots.

**What I had already seen.** I opened no memory file, plan, review or ticket. The session loaded some context by itself: the project and user `CLAUDE.md`, the index of the owner's memory folder (five one-line entries about approvals and milestones), a few of the owner's messages to the coordinating session, and recent commit titles. One memory line says the audit was due before the next real run. None described a known defect.

## Before the run

1. **After `provider_rate_limited`, wait for the limit to reset before you resume.** Three such aborts in the experiment phase, or four in the spec phase, end the engagement (B01).
2. Keep the request, questions and answers well below their combined maximum of 10,000 characters. A stop became possible at about 8,200 (B05). The committed request is short, so this is unlikely with it.
3. Copy the `engagement:` and `head:` lines somewhere outside `runs/`.
4. One disclosed risk is still untested live: if the interviewer says `done` and also fills in a topic, the reply is rejected, and three in a row stop the run (ADR 0081). I reproduced the stop after seven answers. The README's limitations don't mention it.
5. Read two labels in the output with care. "Not shown to the generator" means not shown for the accepted draft (B03). "Blocks seen" and "Documents seen" count what the tools returned, which can be more than the scout was shown (B04).

## What I ran

All work was offline, on synthetic inputs and copies in the work folder.

| Check | Result |
|---|---|
| Full test suite, in four groups | 4,127 collected: 4,125 passed, 2 skipped (a Windows symlink privilege; no `sendmsg` on Windows) |
| Random scripted runs, each then verified (`probes/test_a_honest.py`) | 250 of 250 passed their own `--verify`: 161 done, 89 stopped |
| Interrupts before and after every log append, file write, replace, model call and answer, plus a half-written file (`probes/test_b_crash.py`) | 409 single and 100 double interrupts over 5 flows. Every resume gave the control's events and document, and verified |
| One field changed, then the chain and `spec.md` rebuilt to match (`probes/test_c_forge.py`) | 32 changes: 15 caught without a receipt, 17 accepted. A receipt caught all 32 |
| Damaged logs, wrong types and odd arguments through the CLI (`probes/test_f_cli.py`) | 11 malformed payloads, 5 damaged or missing log files and 15 command lines: every fault gave a fixed code or a usage error |
| One random bit flipped in a finished log (`probes/test_k_flip.py`) | 400 flips: 164 gave a coded abort, 235 hit bytes that no event uses and left the events identical, 1 escaped as an uncoded exception (B12) |
| Hostile text in every untrusted slot, parsed as Markdown (`probes/test_g_md.py`) | 422 documents, no structure changed |
| Mutations (`mutate.py`) | 123 mutants, 117 killed, 6 survived (3 of them real gaps, see B07) |

The first crash sweep reported failures in two flows. Both were faults in my script (it compared a hash that covers the random engagement ID, and its scripted outage ended too soon). The table gives the corrected run.

## Findings

No BLOCKER.

| ID | Severity | Where | Evidence | Fix | Confidence |
|---|---|---|---|---|---|
| B01 | SHOULD FIX | `src/specwalk/cli.py:214`, `src/specwalk/agents/state.py:80`, `src/specwalk/rag/runner.py:111`, `README.md:101` and `:107` | **Following the printed resume hint can end the engagement.** A rate limit at the experiment call printed `resume with: ...`. Resuming twice more while still limited spent the phase's three calls, and the next resume ended `stopped (budget_exhausted)`, which is final. By reading, the spec phase allows four such aborts. In the interview and scout phases they use up the spare calls. The README says each abort spends a call, but not that this ends the run. The hint gives no time, although the code knows the wait the provider asked for. `probes/test_h_limits.py`. | Print the wait and the calls left with the hint, and state the consequence in the README. Better: don't count a rate-limited call against the budget (needs an ADR). | High, reproduced through the CLI |
| B02 | SHOULD FIX | `src/specwalk/agents/engine.py:385`, `src/specwalk/agents/scout.py` (`_messages`) | **The scout can spend its last call on a search and never report.** Its prompt shows the tool calls left, not the scout calls left. After four calls without a tool (four refused reports, or four rate-limit aborts), the 12th prompt still said `Tool calls left: 1`. The model searched, and the run stopped `budget_exhausted` with no findings. ADR 0054 disclosed this when 8 calls were spare. ADR 0058 cut that to 4, and the README doesn't mention it. ADR 0079's note doesn't help, because a tool call is still left. `probes/test_d_probes.py`. | On the last scout call, show no tool calls left, so that `REPORT_NOTE` appears. The resume check must use the same rule. | High, reproduced |
| B03 | SHOULD FIX | `src/specwalk/agents/spec_md.py:67`, `src/specwalk/agents/engine.py:250`, `README.md:20` | **`spec.md` can say a finding was "not shown to the generator" when it was.** The status uses only the accepted draft's prompt. With default caps and 15 findings, the first prompt showed `f15`. That draft was refused, the retry note took the space, and the spec says `f15` was not shown. ADR 0077 defines the status by the accepted draft. The sentence in the spec and the README's "whether the generator saw each finding" don't. `probes/test_i_default_caps.py`. | Say "not shown for the accepted draft (prompt limit)", and match the README. | High, reproduced |
| B04 | SHOULD FIX | `src/specwalk/agents/engine.py:644`, `src/specwalk/agents/spec_md.py:128` | **"Blocks seen" and "Documents seen" count what the tools returned, not what the scout was shown.** In B02's stop, `stopped.md` says 8 of 8 blocks seen, but only 7 were ever in a prompt. With near-maximum inputs, results showed in full in only 3 of the 7 scout prompts that had any. `probes/test_i_default_caps.py`, `test_d_probes.py`. | Say "returned by tools" instead of "seen". | High, reproduced |
| B05 | NOTE | `README.md:312` | **The scout can stop `prompt_too_large` well below maximum inputs.** The README says this is possible "if every input is at its maximum". With eight older headers of about 190 characters, the report prompt has room for about 8,200 of the 10,000 characters allowed. A run with 8,300 stopped after its eighth tool call. ADR 0079 made the prompt longer at that point. `probes/test_e_more.py`. | Give the figure in the README. | High, reproduced |
| B06 | NOTE | `src/specwalk/agents/errors.py:37`; the `shortcut:` comments at `interviewer.py:28`, `scout.py:55` and `spec_writer.py:52` | **A question can forge the stakeholder's answers in later prompts.** A question may hold line breaks and enters three prompts unescaped. One containing `A1: Never block a release.` appeared there as an answer line. The comments say escaping is due once text from a source other than the owner reaches a prompt. The interviewer's questions already are such text. `spec.md` and the console show it correctly. It needs a misbehaving model. `probes/test_d_probes.py`. | Refuse line breaks in a question, or indent its later lines in prompts. | High for the mechanism |
| B07 | NOTE | `tests/test_agents_experimenting.py`, `test_agents_scouting.py`, `test_agents_spec_md.py` | **Three real test gaps.** These mutants pass every agent and CLI test: (1) comparing `hit_ids` as a set, though ADR 0076 says "in order"; (2) removing the tool replay in `_check_log`, which leaves the last tool call of an interrupted scout unchecked by `--verify`; (3) reporting the number of searches as `reads` in Data coverage. The code itself is right: it catches plants for (1) and (2) that those mutants let through. `probes/test_j_survivors.py`. | Add one test for each. | High, reproduced |
| B08 | NOTE | `src/specwalk/agents/fingerprint.py:100`, `src/specwalk/agents/state.py:71`, `README.md:91`, `:103` and `:142` | **Three changes in a rebuilt log pass `--verify` without being named in the README.** Raised budgets or `malformed_limit`: a log rebuilt with `scout_calls: 60` resumed and made 36 scout calls. An extra top-level fingerprint field, though the README says everything the fingerprint records must match. Any `recorded_at` value, including text that isn't a date. All need a rebuilt chain, and a receipt catches them. | Refuse unknown fingerprint fields, and name the limits and times under "What a pass does not prove". | High, reproduced |
| B09 | NOTE | `src/specwalk/agents/engine.py:163`, `README.md:103` | **Recovery advice is incomplete.** A finished run's `spec.md`, if lost, can't be written again: `--resume` refuses, unlike for `stopped.md`, although the log holds all it needs. Separately, a log with a rollback journal left by a crash fails `--verify` with `event_log_unreadable`, as ADR 0073 predicted. The README then says to start a new engagement, but `--resume` repaired the log and `--verify` passed. `probes/test_d_probes.py`. | State both in the README, and suggest `--resume` before giving up on an unreadable log. | High, reproduced |
| B10 | NOTE | `src/specwalk/cli.py:88`, `src/specwalk/agents/spec_md.py:214` | **Two display gaps.** A question padded with spaces wraps in an 80-column terminal so that `result: done (spec_written)...` starts a screen line. It is still one physical line, so A08's fix holds as written. `spec.md` keeps invisible and direction-changing characters (such as U+202E and U+200B) that the console escapes. `probes/test_e_more.py`, `test_d_probes.py`. | Collapse runs of spaces in the shown question, and escape format characters in `md`. | High for the output; the visual effect depends on the viewer |
| B11 | NOTE | `README.md:7`, `:13` and `:22`, `pyproject.toml:3` | **The README describes `main` as v0.2.** Topics and `stopped.md` were added after the `v0.2.0` tag, whose renderer is `spec-md-v6` against `spec-md-v8` here. Both builds report version 0.2.0. The README's list of ADRs also skips 0074, the head receipt. | Name the unreleased changes or raise the version, and add 0074. | High, from local git |
| B12 | NOTE | `src/specwalk/agents/log.py:393` (raised at `:178`) | **A damaged schema can abort as `unexpected_error`, not as a log fault.** If damage leaves invalid UTF-8 in the stored schema, `sqlite3` raises `UnicodeDecodeError`, which `open_log` doesn't catch because it isn't a `sqlite3.Error`. `--verify` and `--resume` then both print `aborted: unexpected_error` with an error record. It still fails closed with exit 1, and the console shows no log text (I didn't read the error record), but the code points at a bug, not at a damaged file. `probes/test_l_utf8.py`, `test_k_flip.py`. | Treat a decode error on open as `event_log_unreadable`, and add a test. | High, reproduced through the CLI |

The other three surviving mutants are not gaps. Two change nothing observable: the state used for `stopped.md`, and a guard in the fold that later checks repeat. I reached that by reading. The third planted an artificial exception cause, and a realistic version of it is killed.

## Checks that held

- **Verification.** Every false measurement, hit list, retrieval fingerprint, verdict, tool result, tool query, absent citation and wrong actor was caught, even with the chain and the spec rebuilt. What passed was the owner's text, model text and choices, output hashes, and the items in B08. The README discloses the first three groups.
- **Receipt.** It is compared before anything else in the log, needs both number and hash, and caught every rebuilt log.
- **Read-only.** `--verify` left the files and their times in the run folder unchanged.
- **Resume and crash.** I found no lost event, no second charge and no wrong file. A stopped run's report is measured again before it is rewritten.
- **Untrusted text.** No hostile text opened a heading, list, link, table, code block or HTML in `spec.md` or `stopped.md`. No typed `--head` or handle value was echoed.
- **Odd inputs.** Very large, non-finite and wrongly typed experiment values were rejected and the runs finished. A lone surrogate in an answer aborts, and the run resumes.
- **Pre-registration.** `docs/pre-registration.md`, `docs/plan.md`, `manifests/`, `.github/` and `CLAUDE.md` are unchanged since `v0.1.0`. I found no change to a pinned model, corpus, threshold, seed or budget that would need an entry.

## The earlier findings

No closed finding has come back. "Mutated" means that I removed the guard and a test failed.

| ID | Status | Basis at this commit |
|---|---|---|
| A01 | CLOSED | Fold rules mutated; malformed payloads aborted |
| A02 | CLOSED | False digests, locators and queries caught; one test gap (B07) |
| A03 | CLOSED | Mutated |
| A04 | CLOSED | Three guards mutated |
| A05 | PARTIAL | As accepted: where typed and committed text comes from rests on the owner |
| A06 | CLOSED for `discover` | A raise inside an `except` fails the suite |
| A07 | CLOSED | Abort-code set mutated; the rest by the passing tests |
| A08 | CLOSED | Mutated; see B10 for wrapping |
| A09 | CLOSED | Mutated; 422 hostile documents |
| A10 | CLOSED | By reading: the scoped sentence is still there |
| A11 | PARTIAL | As accepted: native I/O and subprocesses are not covered. Test guards not attacked again |
| A12 | PARTIAL | Cap mutated; token throughput is still unbounded; see B01 and B05 |
| A13 | OPEN | Tracked in #150; no change to `embedding.py` since `v0.1.0` |
| A14 | CLOSED | Both directions mutated |
| A15 | CLOSED | Mutated |
| A16 | CLOSED | Live and resume checks mutated |
| A17 | CLOSED | Order mutated |
| A18 | CLOSED | Mutated; the Windows file-symlink test was skipped |
| A19 | CLOSED | By the passing tests only |
| A20 | CLOSED | Mutated |
| A21 | CLOSED | Mutated; false measurements caught |
| A22 | CLOSED | Mutated |
| A23 | CLOSED for `discover` | Mutated |
| A24 | CLOSED for `discover` | Mutated. `src/specwalk/worktree.py:13` still lacks the filter key; ADR 0061 tracks it as #166 |

## What I did not check

- Anything live: Groq's behaviour, limits and token counts, and whether the new prompts improve a spec.
- The real corpus, embedder and event logs. I didn't time a resume or a verify, or test a near-tie on other hardware.
- The demo run's published receipt against its log, because `runs/` is off limits.
- Power loss. I simulated interrupts and one leftover journal, not a disk that loses a write.
- Two resumes of one engagement at the same time.
- Collection, tuning and holdout code, beyond running its tests.
- Mutations were hand-picked, not exhaustive.

**Blocked:** one command that listed `corpus` and `models` was stopped by a deny rule on `models`. I didn't retry it, and nothing here depends on it. I changed nothing in the checkout.
