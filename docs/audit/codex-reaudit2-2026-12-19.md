# Codex re-audit 2 of v0.1 at 7c6bb70 (2026-12-19)

The owner ran this second re-audit with Codex after PRs #159 (#155, ADR 0059) and #160 (#156, ADR 0060). The earlier reports are `codex-audit-2026-12-14.md` and `codex-reaudit-2026-12-19.md`. The report below is as Codex wrote it.

---

**NO-GO for the owner’s first live `discover` demo at `7c6bb70` — the previous blockers are fixed, but resume can still accept a false experiment measurement and publish a false improvement.**

## A01–A20 re-audit

Verified `main` at `7c6bb7097e5e38bef4868f6b0ecdb626ff516afb`. The targeted offline suite produced **1,376 passed, 2 skipped**. I also ran independent synthetic replay and Git probes.

File references below are relative to `src/specwalk/`. Test references are relative to `tests/`.

| ID | Status | Evidence and regression test | Confidence |
|---|---|---|---|
| A01 | **CLOSED** | `agents/state.py:538–561,564–579,602–625,703–731` enforces charge eligibility, budgets, sequence, respondent, malformed streaks and stop preconditions. `agents/engine.py:166–192` supplies the prompt-size check. `test_agents_engine.py:628,635,645,1082,1097`. Separate measurement defect in A21. | High |
| A02 | **CLOSED** | `agents/engine.py:128–131,338–351` replays every recorded tool call and compares ordered locators and result digests before continuing. `test_agents_scouting.py:806,820,911`. | High |
| A03 | **CLOSED** | `agents/gateway.py:111–129`, `agents/fingerprint.py:62,80–85` bind endpoint, adapter, credential variable name, model, parameters and cutoff. `test_agents_engine.py:799,811`. | High |
| A04 | **CLOSED** | `llm/adapters/openai_compat.py:96–135`, `agents/gateway.py:60–86,171–173` reject duplicate keys, invalid envelopes and unfinished proposals. `test_llm_openai_compat.py:270`, `test_agents_interviewer.py:96`, `test_agents_engine.py:900,921`. | High |
| A05 | **PARTLY CLOSED** | `rag/sources.py:184–254,265–272,320–329` binds both demo inputs to committed bytes. `cli.py:83–98,125–126` requires a terminal. `test_cli_discover.py:194,670,681`. The owner still supplies the provenance of committed demo text and typed answers. | High |
| A06 | **CLOSED for `discover`** | `embedding.py:146–155,180–191,198–205,235–242,425–429` raises outside handlers. `test_embedder.py:834,850`, `test_raise_outside_except.py:59,140`. Collection-only sites remain under #150. | High |
| A07 | **CLOSED** | `rag/sources.py:282–308,391–419`, `agents/state.py:100–142` distinguish malformed input from refusal, detect duplicate listing paths and constrain abort codes. `test_rag_sources.py:577,613`, `test_rag_corpus.py:563`, `test_agents_engine.py:753,762`. | High |
| A08 | **CLOSED** | `cli.py:83–88` renders LF and tab visibly in interviewer questions. `test_cli_discover.py:253` checks forged console lines. | High |
| A09 | **CLOSED** | `agents/spec_md.py:134–150` escapes leading indentation and Markdown controls. `test_agents_spec_md.py:223,233,433` checks parsed document structure. The disclosed viewer-specific autolink limitation remains. | High for CommonMark |
| A10 | **CLOSED** | `agents/spec_md.py:44,53,209,236–237` scopes the numerical guarantee and labels model claims. `test_agents_spec_md.py:132,168,175`. A21 concerns whether the underlying measurement record is true. | High |
| A11 | **PARTLY CLOSED** | `tests/conftest.py:74–137` guards protected names and outbound Python socket events. `test_agents_architecture.py:654,683`, `test_harness.py:226,300,395`, `test_raise_outside_except.py:229` exercise the guards. Native I/O, subprocesses and lexical-path limitations remain. | High |
| A12 | **PARTLY CLOSED** | `agents/gateway.py:43–53,150–155`, `agents/scout.py:188–195`, `agents/spec_writer.py:159–171`, `rag/runner.py:95–114` enforce character caps, degradation and bounded retry waits. `test_agents_scouting.py:939,978,1011`, `test_agents_spec_writer.py:186,235`, `test_rag_runner.py:429,461`. Actual token throughput remains unbounded. | High for enforcement, moderate for live fit |
| A13 | **OPEN** | `embedding.py:262–273,295–305,322–324`, `cli.py:170–171`. Native session construction and inference can still reach `unexpected_error`. `test_embedder.py:622,638` covers return shapes and configuration, without establishing native failure routing. Tracked in #150. | High |
| A14 | **CLOSED** | `agents/engine.py:166–246,283,370,512,564` shares the prompt builder across all four roles. `agents/errors.py:28–35`, `agents/state.py:148` share the question rule. `test_agents_engine.py:1054–1137`, `test_agents_scouting.py:1058,1082`, `test_agents_specifying.py:694`. Independent boundary probes also passed. | High |
| A15 | **CLOSED** | `rag/sources.py:170–175,216–245` uses `ls-tree` and raw `cat-file blob`. The byte-equivalence predicate matches ADR 0060 exactly. `test_rag_sources.py:770,782,811,911,1032`. A23 identifies a separate lazy-fetch limitation. | High |
| A16 | **CLOSED** | `agents/spec_writer.py:135–171`, `agents/engine.py:185–192,244–246,564–585` restrict citations to the visible finding prefix, live and on resume. `test_agents_specifying.py:655,677,694`. | High |
| A17 | **CLOSED** | `agents/log.py:141–171`, `agents/engine.py:121–134,151–163` verify the chain and start envelope before normal folding. `test_agents_engine.py:1198,1218,1242`. A22 identifies a separate nested fingerprint type issue. | High |
| A18 | **CLOSED** | `rag/sources.py:178–181,200–217,233,272,328` uses the lexical repository path, checks components below the root and aborts on failed `lstat`. `test_rag_sources.py:1124,1134,1142,1162,1169`. The Windows file-symlink integration test at `:1189` was skipped. | High for implemented checks |
| A19 | **CLOSED** | `tests/conftest.py:74–130` covers `.env*`, datagram sends and reverse lookups. `test_rag_sources.py:499,503,677` and `test_raise_outside_except.py:206,229` cover imported aliases. `test_harness.py:226,300,351` exercises the runtime guards. `sendmsg` is unavailable on Windows. | High for tested platforms |
| A20 | **CLOSED** | `llm/adapters/openai_compat.py:103–135` rejects `NaN`, `Infinity` and `-Infinity` through `parse_constant`. `test_llm_openai_compat.py:282` covers constants in ignored metadata as well. | High |

## New findings

### A21 — BLOCKER before the run — Resume can publish a false experiment improvement

**Location:** `agents/state.py:297–312,670–690,749–762`, `agents/engine.py:127–131,489–507`, `rag/diagnostics.py:257–273`, `agents/spec_md.py:236–237`.

**Evidence — reproduced offline.**

I interrupted a synthetic engagement immediately before its baseline measurement. The real synthetic bench measured **3/3**. I appended a correctly chained, schema-valid baseline event containing the correct configuration and total, but reporting **0/3**.

I then resumed through the production engine with the fake provider.

| Measurement | Actual control | Planted history |
|---|---:|---:|
| Baseline hits | 3/3 | 0/3 |
| Candidate hits | 3/3 | 3/3 |
| Verdict | `unchanged` | `improved` |
| Final phase | `done` | `done` |
| Spec written | Yes | Yes |

The first plant used an all-zero measurement fingerprint. That fingerprint appeared in the finished spec. I repeated the probe with the **correct baseline measurement fingerprint** and the false hit count still survived.

The fold checks configuration, total, hit bounds, the proposed change and verdict arithmetic. It does not establish that the recorded hit count was actually measured. The fingerprint identifies the retrieval configuration, independently of the result.

The new replay checks reconstruct the experiment prompt from those unverified numbers. Consequently, the experiment model can receive a false baseline, and the owner can receive a false improvement.

This requires an inconsistent stored history. I found no ordinary uninterrupted execution that produces the false baseline. I classify it as a blocker under the same valid-chain replay standard applied to A01, A14 and A16. It directly affects the demo's measured downstream consequence.

**Fix:** Before continuing a resumed experiment, independently verify completed measurements against the bench. Recompute the baseline and any recorded candidate, compare hits, totals and retrieval fingerprints, and abort on disagreement before another provider call or spec write.

At minimum, add regression tests for:

- Incorrect baseline hits with a correct fingerprint.
- Incorrect candidate hits with a self-consistent verdict.
- Incorrect retrieval fingerprints with correct hits.
- The unchanged control, including an interrupted candidate measurement.

This would change the current no-remeasurement behavior pinned by `test_agents_experimenting.py:245`. Document the additional ONNX work on resume.

**Confidence:** High, reproduced twice.

### A22 — SHOULD FIX — Fingerprint equality accepts incompatible JSON types

**Location:** `agents/fingerprint.py:80–85`, `agents/state.py:75–89`, `agents/spec_md.py:164–172,187–189`.

**Evidence — reproduced offline.**

`fingerprint.check` uses ordinary Python equality. Nested numeric values can compare equal despite having different JSON types.

I created a chain-valid start event in which the recorded `dev_questions.count` was `3.0` instead of integer `3`, leaving every other field unchanged.

| Start fingerprint | Provider calls | Outcome |
|---|---:|---|
| Integer `3` | 4 | `done` |
| Float `3.0` | 4 | `event_malformed:invalid_value` |

The malformed history reached `spec_drafted`. The strict question-count model finally rejected it during rendering.

The new start-envelope check itself is safe against missing or non-object fingerprints. The remaining problem is that a malformed nested fingerprint can pass compatibility checking and consume the entire engagement's provider work.

**Fix:** Compare canonical JSON representations of each fingerprint field, or validate recorded fields with strict versioned models before comparing. Keep the existing first-differing-field reporting order. Add numeric-type controls asserting zero calls and zero appended events.

**Confidence:** High, reproduced.

### A23 — SHOULD FIX — The demo gate can trigger a lazy Git fetch on the installed Git version

**Location:** `rag/sources.py:216–235,332–350,373–374`.

**Evidence — reproduced offline using two temporary synthetic repositories and local file transport only.**

The installed Git is `2.44.0.windows.1`. The source already documents that versions before 2.45 ignore `GIT_NO_LAZY_FETCH`.

I constructed a partial clone with a committed demo blob missing from its local object database. The worktree contained matching synthetic bytes. I disabled non-file transports in the temporary repository.

| Check | Result |
|---|---:|
| Missing objects before `read_demo_text` | 1 |
| Demo gate accepted the input | Yes |
| Missing objects afterward | 0 |

The `cat-file` lookup materialized the missing object from the local promisor remote.

The two configured gate commands are correct, and the clean/process/textconv/fsmonitor regression tests passed. However, the assertion that these commands are always local object-store reads is too strong on this Git version.

I found no partial-clone or promisor configuration in the actual Specwalk checkout, so this is not a demonstrated blocker for the specified checkout.

**Fix:** Enforce a Git version that honors lazy-fetch suppression, or refuse a promisor-backed demo repository when that guarantee is unavailable. Add the local partial-clone fixture as a regression test and assert that the missing-object count stays unchanged.

**Confidence:** High, reproduced.

## Detailed checks on PRs #159 and #160

### Prompt replay

The engine now has one shared `_prompt()` function. All four live steps use it, as does `_check_decisions()`.

I supplemented the committed tests where they did not exercise both directions of the boundary.

| Phase | Fitting prompt with forged size stop | Oversized prompt with forged charge | Boundary controls |
|---|---|---|---|
| Interviewer | Rejected | Rejected | Passed |
| Scout, degraded history | Rejected | Rejected | Passed |
| Experiment | Rejected | Rejected | Passed |
| Generator | Rejected | Rejected | Passed |

At exactly the cap, a charge is legal. One character below the required prompt size, a genuine size stop passes validation and reaches `engagement_closed`. The corresponding impossible histories return `event_malformed:invalid_value`.

The fold remains deliberately size-blind. This is acceptable because `engine.run()` now performs the additional check before acting on the history or refusing a closed engagement.

Blank questions are rejected by both schemas through the shared `Question` annotation.

### Findings visibility

`spec_writer.shown()` correctly computes the longest leading prefix that fits, including the omission note whenever findings are hidden.

The generator's live and replay checks use the same visible-ID calculation. A hidden `f2` is refused even when the complete report contains it. The code-written Findings section retains the complete report, as intended.

There is some redundant prompt construction because `shown()` runs twice in `_prompt()`. It is deterministic and bounded by twenty findings. I found no correctness defect there.

### Git and link checks

The `_unedited()` implementation is exact for ADR 0060's stated rule.

| Working-tree difference | Accepted |
|---|---|
| Byte-identical | Yes |
| CRLF save of an LF blob | Yes |
| Mixed LF and CRLF save of an LF blob | Yes |
| Lone CR or CR before CRLF | No |
| BOM or changed final newline | No |
| LF conversion of a blob already containing CR | No |

The gate returns the verified HEAD blob. Working-tree bytes only decide whether the file qualifies.

The configured-command tests use positive controls for clean filters, process filters, textconv and fsmonitor. All passed, including drivers named `unspecified` and `unset`.

The link check rejects symlinks by mode and Windows name-surrogate reparse points by tag, including junctions. Failed component inspection aborts. The Windows-specific limitation is the skipped real file-symlink fixture. The junction and synthetic reparse-tag tests provide coverage for that platform.

### Start-envelope ordering and exception hygiene

The new order is sound for the earlier A17 examples:

1. Verify the SQLite log and hash chain.
2. Build the scout tools and current fingerprint.
3. Check the recorded start envelope and compatibility.
4. Fold current event schemas.
5. Replay tool results and prompt decisions.
6. Refuse an intact closed engagement.
7. Continue an open engagement.

The old tool payload lacking `result_sha256` now reports `engagement_fingerprint_mismatch:roles` when its old fingerprint is present. With a matching current fingerprint, that same malformed payload still fails schema validation.

The five changed embedding raise sites no longer retain the caught decoding, I/O or tokenizer exception through `__context__`. The sentinel tests cover the reachable path. Native session and inference failures remain A13.

## What could happen on the live demo

### 1. Groq adapter

`llm/adapters/openai_compat.py:42–93,107–167` implements verified HTTPS, disables proxies and redirects, reads the key at call time, caps response size at 1 MB and discards HTTP error bodies.

The registry uses `openai/gpt-oss-120b` with `reasoning_effort: low`. It supplies no explicit output-token cap.

| Live failure | How it surfaces |
|---|---|
| Missing or malformed credential | `provider_key_missing` or `provider_key_malformed` |
| Certificate verification failure | `provider_transport_failed` |
| Rejected request, including an incompatible parameter | `provider_request_rejected` |
| Unexpected response envelope or finish reason | `provider_response_malformed` |
| Response exceeding 1 MB | `provider_response_too_large` |
| Recognized unfinished completion | Charged `unfinished` proposal rejection |
| Three consecutive malformed proposals | Terminal `malformed_limit` |
| Four exhausted retryable attempts | Terminal `no_output` |
| Supported 429 wait above 90 seconds | Resumable `provider_rate_limited` |

The timeout is 120 seconds per socket operation. It does not impose a total wall-clock deadline.

A live provider returning a valid completion in an unexpected format remains an integration risk. The recorded-envelope tests cannot establish the exact current Groq response behavior under the offline restriction.

### 2. Real ONNX embedder and whole-corpus execution

`cli.py:134–149`, `embedding.py:262–324` and `rag/diagnostics.py:90–115,257–273` establish the following execution path:

- The CLI verifies embedding files and constructs the CPU session before the first interview call.
- The scout uses its own `FakeEmbedder` index, as specified by `agents/scout_tools.py:53–54`.
- The retrieval experiment uses the real local ONNX embedder.
- Each distinct text is memoized within the process.
- Progress is reported in groups of 64 texts, but inference still processes one text at a time.
- The baseline and candidate reuse the memo when measured in the same process.

The highest-risk runtime period is the first baseline index build, after the interview and scouting work has already completed.

A native construction or inference exception can produce `aborted: unexpected_error` with an error-record reference. A process restart loses the embedding memo and may repeat substantial CPU work.

The real model's elapsed time, memory use and native runtime compatibility remain unverified.

### 3. Frozen-corpus locator lengths

`agents/scout_tools.py:28–42` checks both the raw locator and its escaped representation against the 1,000-character limit.

An oversized locator aborts with:

```text
aborted: scout_index_invalid:locator_too_long
```

A collision produces `scout_index_invalid:locator_not_unique`.

The checks occur before the first provider call. The same applies to incorrect expected-section mappings, which produce `expected_unmapped` with a closed detail and validated question ID.

ADR 0055 records a successful mapping check across 73 documents and 15 questions. That establishes previous mapping success. It supplies neither the maximum raw locator length nor the maximum escaped length.

I did not inspect the real corpus or question contents. The actual maxima remain unknown.

### 4. Free-tier quota fit

The owner's supplied limits and current defaults give the following estimate.

| Resource | Free tier | Engine exposure |
|---|---:|---:|
| Requests/minute | 10 | No proactive pacing |
| Requests/day | 100 | 31 logical charges, up to 124 physical attempts before interrupted-call replays |
| Tokens/minute | 8,000 | Two cap-sized inputs approximately consume the allowance before output |
| Tokens/day | 200,000 | Approximately 161,000 under ADR 0058's assumptions |

The 31 charges comprise 12 interviews, 12 scout calls, 3 experiment calls and 4 generator calls.

The 161,000-token estimate assumes three characters per input token, 1,000 output tokens per ordinary call, 2,500 per draft and one physical attempt per charge. None of those token assumptions is enforced by the gateway.

I also extended the earlier realistic scout fixture to eight tool results, using a synthetic 252-character request, eight 150-character questions, eight 300-character answers, one search and seven reads.

| Synthetic locator length | Two full results | Prompt actually selected |
|---:|---:|---:|
| 60 | 10,446 characters | 10,446 |
| 150 | 11,256 characters | 11,256 |
| 300 | 12,606 characters | 10,307, one full result |

The degradation mechanism works with all six older headers present. Actual token consumption remains unknown.

`rag/runner.py:95–114` retries with 2/4/8-second backoff. A supported integer `Retry-After` increases the wait up to 90 seconds. Missing, fractional, date-formatted or otherwise unsupported hints fall back to ordinary backoff.

**The minute-level token limit is the most plausible operational interruption.** A sequence of large scout prompts can exhaust it well before the daily allowance. A long rate-limit abort permits resume, but it consumes a charge. A resume at the exhausted role budget can immediately terminate.

## Sign-off

PRs #159 and #160 close their targeted blockers. The remaining sign-off issue is **A21**, because the discovery experiment can report an improvement that independent measurement disproves.

I would clear the first live run once A21 has a passing negative control and a valid-resume control. A22 and A23 should be fixed alongside it if practical. A13 and the remaining collection exception work can stay under #150.

This verdict applies to the v0.1 demo only. It makes no claim about readiness for the pre-registered §11 evaluation.

No repository source files were changed, no live provider was called, and no protected inputs were opened.
