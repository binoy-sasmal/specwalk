# Codex re-audit 3 of v0.1 at f7852c0 (2026-12-19)

The owner ran this third re-audit with Codex after PR #163 (#162, ADR 0061). The earlier reports are `codex-audit-2026-12-14.md`, `codex-reaudit-2026-12-19.md` and `codex-reaudit2-2026-12-19.md`. The report below is as Codex wrote it.

---

**GO for the owner’s first live v0.1 `discover` demo at `f7852c0`. A21 is closed. One non-blocking Git isolation gap remains.**

Verified `main` at `f7852c09754b165a801bf54a0e92292b22fe5d90`. The focused offline suite produced **1,473 passed, 2 skipped**. I also ran independent synthetic replay and local Git probes.

Source references are relative to `src/specwalk/`. Test references are relative to `tests/`.

## A21–A23 re-audit

| ID | Status | Evidence and regression coverage | Confidence |
|---|---|---|---|
| A21 | **CLOSED** | `agents/engine.py:123–139,198–216` re-measures recorded measurements before entering the execution loop. It compares hits, total and retrieval fingerprint. `test_agents_experimenting.py:351,366,373,383,398`. Independent false-baseline and post-draft probes passed. | High, reproduced |
| A22 | **CLOSED** | `agents/fingerprint.py:80–90`, `rag/config.py:95–98` compare canonical JSON in field order. `test_agents_engine.py:1252`, `test_agents_experimenting.py:535,544,551`. Independent float and Boolean start-event probes both aborted with zero calls. | High, reproduced |
| A23 | **PARTLY CLOSED** | `rag/sources.py:37,191–200,236–241`. The original reproduction now returns `demo_partial_clone` without fetching. `test_rag_sources.py:1079,1145,1155,1164`. A filter-only configuration still fetches on Git 2.44, detailed in A24. | High, reproduced |

### A21 — Measurement replay

The execution order is correct.

1. Verify the SQLite log and hash chain.
2. Check the start envelope and engagement fingerprint.
3. Fold the events.
4. Replay the recorded scout results.
5. Verify the recorded prompt decisions and draft citations.
6. Refuse a closed engagement.
7. Re-measure every recorded measurement.
8. Enter the execution loop.

The baseline comes from `bench.baseline`. The candidate is reconstructed through `diagnostics.typed_change`, using the validated baseline configuration and recorded proposal. The fold independently checks the configuration relationship, totals and verdict arithmetic at `agents/state.py:670–690,749–762`.

I repeated the previous reproduction using correctly chained events, correct retrieval fingerprints and a fresh synthetic bench on resume.

| Planted history | Resume outcome | Additional calls | Additional events | Spec written |
|---|---|---:|---:|---|
| Baseline 0/3, actual 3/3 | `event_malformed:invalid_value` | 0 | 0 | No |
| Baseline 2/3, actual 3/3 | `event_malformed:invalid_value` | 0 | 0 | No |
| False baseline, already drafted | `event_malformed:invalid_value` | 0 | 0 | No |
| False candidate, already drafted | `event_malformed:invalid_value` | 0 | 0 | No |
| Valid measurements, already drafted | `done` | 0 | 1 | Yes |

The committed negative control at `test_agents_experimenting.py:373` disables the new check and reproduces the false `improved` verdict. That establishes that the check itself prevents the original defect.

**The closed-engagement exception is acceptable.** ADR 0061 gives a sound reason. A closed engagement cannot make another proposal or write another spec. Re-measuring it would incur substantial embedding work without protecting a subsequent action.

The exception does mean that `engagement_closed` is not a certification of historical measurement accuracy. A separate forensic verification command would need to perform that check.

### A22 — Strict fingerprint comparison

I created chain-valid start events and resumed them through the production engine with a fake provider.

| Recorded count | Current count | Outcome | Provider calls | Final log head |
|---|---:|---|---:|---:|
| `3.0` | `3` | `engagement_fingerprint_mismatch:dev_questions` | 0 | 1 |
| `true` | `1` | `engagement_fingerprint_mismatch:dev_questions` | 0 | 1 |

The committed controls also establish that identical values with different object-key ordering compare successfully and that the first differing field retains its reporting precedence.

I found no new defect in `fingerprint.check`.

### A23 — Original partial-clone reproduction

The installed version is `2.44.0.windows.1`. I used temporary synthetic repositories with local file transport and disabled other transport protocols.

| Check | Result |
|---|---|
| Missing objects before the ordinary partial-clone read | 1 |
| Gate outcome | `demo_partial_clone` |
| Missing objects afterward | 1 |
| Original reproduction fixed | Yes |

The committed fixture additionally establishes that only `config` ran before the abort and that a raw `cat-file` control can fetch the missing blob.

The remaining limitation concerns which configuration keys identify a promisor remote.

## A01–A20 regression check

| ID | Status | Confirmation |
|---|---|---|
| A01 | CLOSED | Charge, budget, sequence, respondent, malformed-streak and stop preconditions remain enforced. |
| A02 | CLOSED | Every recorded scout result is replayed and checked before continuation. |
| A03 | CLOSED | Role fingerprints still bind the adapter, endpoint, credential variable name, model, parameters and cutoff. |
| A04 | CLOSED | Duplicate keys, malformed envelopes and unfinished completions remain rejected. |
| A05 | Known residual | Committed demo bytes and interactive terminals remain enforced. Input provenance still depends on the owner. |
| A06 | CLOSED for `discover` | Reachable decoding and embedding error paths retain the exception-context fixes. |
| A07 | CLOSED | Malformed records, duplicate corpus listing paths and unknown model-abort codes remain rejected. |
| A08 | CLOSED | Interview questions cannot introduce unprefixed console status lines through LF or tab. |
| A09 | CLOSED | CommonMark structure remains protected. The disclosed viewer-specific autolink limitation remains. |
| A10 | CLOSED | Numerical guarantees remain scoped to code-rendered sections. A21 now verifies the underlying measurements on resume. |
| A11 | Known residual | Python-level read and network guards remain in place. Native I/O, subprocess and lexical-path limitations remain. |
| A12 | Known residual | Character caps, prompt degradation and bounded retry waits remain enforced. Token throughput remains unbounded. |
| A13 | Known residual | Native ONNX failures can still reach `unexpected_error`. Whole-corpus performance remains unverified. |
| A14 | CLOSED | Prompt-size decisions are rebuilt on replay, and the shared nonblank question rule remains enforced. |
| A15 | CLOSED | Raw blob comparison, explicit CRLF equivalence and filter-free reads remain intact. A24 concerns lazy fetching separately. |
| A16 | CLOSED | Generator citations remain restricted to findings visible in the bounded prompt, live and on replay. |
| A17 | CLOSED | Start-envelope compatibility still precedes current-schema folding. A22 strengthens this check. |
| A18 | CLOSED | Lexical path binding, link-component checks and failed-`lstat` handling remain intact. The Windows file-symlink test was skipped. |
| A19 | CLOSED | Protected-name matching, outbound socket coverage and imported-alias checks remain intact. `sendmsg` is unavailable on Windows. |
| A20 | CLOSED | The adapter still rejects non-JSON numeric constants, including those in ignored metadata. |

## New findings

### A24 — SHOULD FIX — A filter-only promisor remote can still fetch a missing demo blob

**Location** — `rag/sources.py:37,191–200,236–241,262,365–379`. The duplicated configuration pattern in `worktree.py:13` has the same omission.

**Evidence — reproduced offline.**

The new configuration check searches for two keys.

```python
_PARTIAL_CLONE = r"^remote\..*\.promisor$|^extensions\.partialclone$"
```

Git 2.44 also recognizes a remote through its `remote.<name>.partialclonefilter` setting. The gate does not inspect that key.

I repeated the partial-clone reproduction four times, changing only the temporary clone's configuration. Each clone started with one missing committed blob and matching synthetic working-tree bytes.

| Remote configuration | Gate outcome | Missing before | Missing after |
|---|---|---:|---:|
| `promisor=true`, filter retained | `demo_partial_clone` | 1 | 1 |
| `promisor` unset, filter retained | **Accepted** | 1 | 0 |
| `promisor=false`, filter retained | **Accepted** | 1 | 0 |
| `promisor=false`, filter removed | `demo_git_failed` | 1 | 1 |

The second and third cases materialized the missing object from the temporary local remote. No configuration race or concurrent writer was needed.

The fourth case establishes that the remaining filter setting matters.

This also explains why `test_a_promisor_remote_set_false_reads` at `test_rag_sources.py:1155` passes without covering the defect. Its ordinary repository lacks the additional filter setting.

**Fix.** Extend the configuration query to include `partialclonefilter`.

```python
_PARTIAL_CLONE = (
    r"^remote\..*\.(promisor|partialclonefilter)$"
    r"|^extensions\.partialclone$"
)
```

In `_partial`, treat the presence of `remote.*.partialclonefilter` as sufficient to abort, independently of its value. Apply the false-value exception only to `remote.*.promisor`.

I tested this change in memory. All three additional synthetic cases, including a filter value of `0`, returned `demo_partial_clone` with the missing-object count unchanged.

Add regression fixtures for both the unset and explicitly false promisor variants. Review the duplicated check in `worktree.py` alongside the fix.

**Why this is not a blocker for the specified run.** I checked the actual Specwalk checkout's configuration for all three key patterns. None was present. The defect requires a differently configured repository. The specified checkout does not exhibit that condition.

**Confidence** — High, reproduced on the installed Git version.

## What can happen on the live demo

Only two operational changes since the last audit matter.

- **Resume cost increases.** A resume after the baseline now repeats the retrieval measurement, including after a draft has already been recorded. The per-process memo allows both configurations to share embeddings. Actual ONNX duration remains unmeasured.
- **Measurement drift can abort a resume.** A changed hit count, including a possible near-tie change across hardware or runtime environments, produces `event_malformed:invalid_value`. An honest incompatible resume may require a new engagement.

Re-measurement introduces no additional Groq calls. The previous free-tier quota assessment remains unchanged.

## Sign-off

**I would clear the owner's first live `uv run specwalk discover demo/request.md` at `f7852c0`.**

PR #163 closes the remaining measurement-integrity blocker and the fingerprint-type defect. A24 should be fixed to complete the general offline guarantee, but it does not prevent this run in the verified checkout.

The two skipped tests were the Windows file-symlink privilege fixture and the unavailable `sendmsg` fixture. I made no repository source changes, contacted no external service, and did not open the protected inputs, real corpus, demo questions or model files.

This sign-off applies exclusively to the v0.1 demonstration. It makes no claim about readiness for the pre-registered §11 evaluation.
