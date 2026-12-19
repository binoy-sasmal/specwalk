# 0061. v0.1 re-audit 2 fixes E: a resume measures again, the fingerprint compares JSON, the demo gate refuses a partial clone

**Status:** Proposed (2026-12-19; ticket #162, from the Codex re-audit 2 of 2026-12-19 at `7c6bb70`: A21, A22 and A23). Accepted when the PR that adds it is merged. It narrows ADR 0057's claim that the demo check never fetches, and ADR 0055's resume behaviour (no re-measurement). It narrows ADR 0059's rule that every resume check runs before the closed refusal, for one check, on purpose. It supersedes, without rewriting, the bullet of ADR 0060 that says exactly `ls-tree` and `cat-file` run. No pinned model, provider, threshold, seed or attempt count changes.

## Context

The re-audit reproduced three gaps, each offline with synthetic data.

- **A21 (blocker before the run).** A resumed engagement could publish a false experiment result. The fold checks a recorded hit count's bounds, its configuration, its total and its verdict arithmetic, but never that the count was measured. A chain-valid baseline event of 0/3 where the bench measures 3/3 turned an `unchanged` result into a written `improved`, and the experiment model was shown the false baseline. It needs an inconsistent stored history, not an ordinary run.
- **A22.** `fingerprint.check` used Python `==`. A recorded `dev_questions.count` of `3.0` equals `3`, passed the check and the fold, spent every call of the engagement, and was refused only when the spec was rendered.
- **A23.** The installed git is 2.44.0 for Windows, which ignores `GIT_NO_LAZY_FETCH`. In a partial clone with the demo blob missing locally, `cat-file blob` fetched it from the promisor remote, so the demo gate was not the pure local object-store read ADR 0060 claimed.

A plan, a plan review and the orchestrator's binding amendment settled the design.

## Decision

- **A21, a resume measures again.** `engine.run` calls `_check_measurements(state, bench)` after the closed refusal and before its first step. It measures the baseline with `diagnostics.measure(bench, bench.baseline)`, as the live step does, and, if the log holds a measured candidate, the candidate with the config `diagnostics.typed_change(base.config, proposed.intervention, proposed.value)` builds, again as the live step does and not from the recorded config. It compares `(hits, total, fingerprint)` exactly. The retrieval fingerprint binds the config, so a recorded config that differs from the one rebuilt fails on the fingerprint. Any difference, or a recorded change the rule refuses, aborts `event_malformed:invalid_value` before any provider call or spec write. The resume order is: envelope fingerprint, fold, tool replay, prompt-decision check, closed refusal, **re-measure**.
- **Closed engagements are not re-measured.** This narrows ADR 0059's "every check before the refusal" on purpose. ADR 0059 put the refusal last because a terminal `prompt_too_large` stop could never reach its check otherwise. That reason does not apply to a step that will never run: a closed log has no next step and its `spec.md` is already written, so a forged number there changes only which error is printed. Re-measuring would cost a full corpus pass to say `closed`, and could report an honest finished engagement as `event_malformed` after a near-tie flip on other hardware. A test pins this: a closed log with a false baseline fingerprint is still refused `engagement_closed`, and the embedder is never called.
- **Cost.** A resume after the baseline embeds the corpus once and builds two indexes (the baseline's, then the candidate's, re-measured or measured live after an interrupt). Both configs share `max_chars`, and the bench carries one memo per process, so the corpus is embedded once per resume. This holds while no `RUNNABLE` row changes `max_chars`; today `RUNNABLE` has only `retrieval_top_k` and `bm25_weight`. With the real ONNX embedder at batch size 1 on one thread this is minutes, unmeasured. The `_Memo` `shortcut:` now says so and says not to persist the memo without a new ADR: persisting it would make the re-measure trust stored vectors.
- **The determinism assumption.** Hits must replay exactly. Ranking is deterministic on the same machine, ONNX version and thread count, which is the assumption the scout's search replay already makes (ADR 0058). A resume on other hardware, or with other threading, can flip a tie or near-tie and abort. A forged log and honest hardware drift give the same `event_malformed:invalid_value`, and the remedy for both is a new engagement.
- **No `total` plant.** The fold already pins `total` to the recorded dev-question count, and `_candidate_fits` pins the candidate to the baseline plus one field, so the tests plant `hits` and `fingerprint` only. The check compares `total` as well.
- **A22, canonical JSON.** `fingerprint.check` compares each field as `canonical_json(recorded[field]) != canonical_json(current[field])`, in `FIELDS` order, and a field missing from `recorded` still differs. `3.0` and `3`, `True` and `1`, and `{"count": 3.0}` and `{"count": 3}` now differ; key order does not. `open_log` admits only canonical JSON, so a recorded `NaN` or an unencodable value cannot reach `check`. `canonical_json(current[...])` could raise only through a code bug (a future field that is not JSON-encodable), so there is no handler.
- **A23, a partial-clone check.** `_committed_text` runs `config -z --get-regexp "^remote\..*\.promisor$|^extensions\.partialclone$"` through `git_offline` after the link walk and before `ls-tree`, over every scope git reads (no `--local`). Exit 1 (no such key) passes; any code but 0 and 1 aborts `demo_git_failed`. At exit 0 the output is parsed as bytes: `extensions.partialclone` is refused whatever its value, and a `remote.*.promisor` entry is refused unless its value, stripped and lower-cased, is one of git's false spellings (`false`, `no`, `off`, `0`). A bare key, which git reads as true, and an empty value are refused too, which fails closed. The abort is the new reason `demo_partial_clone` (aborted). Stdout is never shown, and the code is raised outside any handler. The regex is duplicated from `worktree.py`; importing it would pull `attempts` into `rag/`.
- **A new reason, `demo_partial_clone`, not a widened `demo_git_failed`.** Decision rule 2 gives a reason code one meaning. A partial clone is not a git fault: git answers correctly that the object store is incomplete, so the owner must not go looking for one. The class is aborted under decision rule 1, because the object store cannot vouch for HEAD offline and no rule judged complete data. `demo_not_committed` is about the file, not the repository. `demo_git_failed` now covers `config`, `ls-tree` and `cat-file` failures.
- **Why a check and not a version gate.** The owner's git is 2.44.0 for Windows (ADR 0060), so a 2.45 gate would refuse the owner's own demo reads. Git lazy-fetches only when the repository's own configuration names a promisor remote or sets `extensions.partialClone`. Alternates do not make a repository a promisor: promisor status comes from the repository's own config, so an object reached only through alternates and missing there is a plain error, not a fetch. So the config check is enough on any version, and `GIT_NO_LAZY_FETCH` stays as a second layer on 2.45 and later.
- **The whitelist is three commands.** `config`, `ls-tree`, `cat-file`. `git config --get-regexp` only reads configuration files: `include.path` and `includeIf` name files, and no key in that scan runs a command. The four marker plants of ADR 0060 (clean, process, textconv, `core.fsmonitor`) now run through the `config` call too, which is the proof.
- **Known limit.** The configuration could change between the `config` call and `cat-file`. That needs a second writer to the owner's own repository and is outside the threat model. It is a `shortcut:` comment in `sources.py`.

## Consequences

- A resume can abort `event_malformed:invalid_value` for a measurement the bench disagrees with. The CLI prints `embedding: n/m` progress on a resume after the baseline, because the corpus is embedded again.
- Fingerprint comparisons are stricter: a log recorded with a float or a boolean where the code now has an integer no longer resumes. Nothing that the engine itself wrote differs.
- The demo reader refuses a partial clone, or a repository with a promisor remote, before any object is read, on every git version.
- Reason codes: `demo_partial_clone` (aborted) is new; no detail map changes. `event_malformed` also means "a recorded measurement differs from the bench's measure of it". `engagement_fingerprint_mismatch:<field>` is unchanged in meaning. `demo_git_failed` still means a git step failed, with `config` added to the steps.
- Pre-registration section 16: no row (v0.1 is not an evaluation run).

## Decisions to confirm

1. Closed engagements are not re-measured (a deliberate narrowing of ADR 0059).
2. An honest resume on other hardware can abort; the remedy is a new engagement.
3. The candidate's config comes from `typed_change`, not from the log.
4. `fingerprint.check` has no exception handler.
5. A23 is a config check, not a git version gate.
6. The partial-clone abort has its own reason, `demo_partial_clone`.
7. `remote.*.promisor` honours git's false spellings; `extensions.partialClone` refuses whatever its value; a bare key refuses. The regex is duplicated from `worktree.py`.
8. The settings-change race is a `shortcut:`, not a fix.
9. Tests of the existing `test_ctrl_c_during_the_measurement_resumes_without_a_model_call` and `test_a_crash_after_the_baseline_resumes_with_a_call_not_a_second_baseline` are unedited: neither counts `measure` calls. The new test of the interrupted candidate pins the re-measure.

## Independent source (decision rule 11)

- **A21:** the bench (the corpus, the owner's committed question file and the embedder), measured again and never read from the log.
- **A22:** the JSON encoding itself: two values are the same field only if they encode to the same bytes.
- **A23:** git's own configuration files, read by `git config`, plus a live partial-clone fixture over file transport only, whose missing-object count (`rev-list --objects --missing=print`) is read before and after, and whose liveness control, a raw `cat-file` without the guard, fetches the blob and lowers the count by one. Without the new check the fixture test fails on git 2.44.0 for Windows: the read succeeds and the blob is fetched.
