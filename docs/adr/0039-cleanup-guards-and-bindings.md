# 0039. Cleanup: test guards, deny rules, reason bindings and phase-1 output

**Status:** Accepted (2026-12-10, Binoy)

Enforces statements that ADR 0025 and the attempt-log ADRs already made. It changes no protocol rule, threshold, window or frozen manifest.

## Context

Audit findings G11 and G13 (#56), a ticket comment on #56 (J01) and #85 left small gaps:
- the test write guard did not cover removing a directory, and some other path-changing calls;
- the agent's deny rules named only the root `.env`, and no shell command text;
- the Hugging Face adapter printed progress bars and library log lines;
- ADR 0025 says no option can map to the `utils` helper module, but an override could;
- the embedding check refused an incomplete download as `embedding_no_weights` before it compared the download with the Hub's inventory;
- nothing bound a reason code to one outcome, so a reason could be recorded as both a refusal and an abort;
- phase 1 validated its attempt-log counts only after it had written the raw file and both manifests (#85);
- the phase-1 completion line said "1 bots" and did not show `search_in_category` (ADR 0037).

## Decision

Binoy approved the plan, with amendments, on 2026-12-10 (#56, #85).

- **Test write guard** (`tests/conftest.py`). These calls raise and are recorded when their path is under a guarded root:
  - `open` with a write flag;
  - `os.mkdir`;
  - `os.rename`, on both endpoints, which also covers `os.replace`;
  - `os.remove` and `os.rmdir`;
  - `os.truncate` given a path (a file descriptor is not placed);
  - `os.link` and `os.symlink`, on the destination;
  - `shutil.rmtree`. It deletes through directory descriptors with relative names, which the per-file events cannot place, so its own event is used.

  The teardown check is a plain function, so a test can show that a swallowed guard error still fails teardown. Tests use a stand-in root under `tmp_path`, never the real `data/` or `manifests/`. Subprocesses remain unguarded (a `shortcut:` comment).
- **Deny rules** (`.claude/settings.json`). Rules are only added; none is removed or loosened.
  - File reads: `.env` and `.env.*` at any depth, and the root `models/` folder.
  - Shell command text, for both Bash and PowerShell: `*/.env*`, `* .env*`, `*\.env*`, `*models/*` and `*models\*`.

  The shell rules match a command's text only. Windows has no sandbox here, so they are a best-effort barrier, not an operating-system boundary. A static test checks that the settings file holds each rule; it does not test enforcement. Before they were added, `git ls-files` showed no tracked path containing `models/`, `models\` or `.env`.
- **Hub output.** `hub._hf_download` and `hub._hf_files` set Hugging Face logging to errors only and turn off its progress bars, inside their lazy imports. The library lets `HF_HUB_DISABLE_PROGRESS_BARS=0` in the environment override this, and its own `warnings.warn` messages are not logging; neither is suppressed.
- **Helper modules** (`platforms.HELPER_MODULES = {"utils"}`). Derivation still looks for exactly one listed module named in an option, over every listed module, so an option naming both `utils` and a platform stays ambiguous. A lone match to a helper counts as no mapping, and an override to a helper is refused with `platform_override_invalid`. The platform list still includes `utils`, as ADR 0025 records it, so `platforms.json` is unchanged.
- **Embedding check order.** The download is compared with the Hub's inventory first. A download missing files the Hub lists aborts with `embedding_digest_mismatch`. `embedding_no_weights` is refused only for a complete download whose inventory has no weights.
- **Reason→outcome binding** (`attempts.REFUSALS`). Each reason belongs to one outcome:
  - `Refused` accepts only reasons in `REFUSALS`;
  - `Aborted` accepts only the others;
  - a mismatch raises a fixed-message `ValueError`.

  `REFUSALS` records each reason's classification as `src/` raises it today; no reason was raised both ways. Reclassifying a reason, for example `worktree_dirty` or `model_dir_not_empty`, is a separate decision for the owner. A test pins the set, and a static scan of `src/` checks that every `Refused(Reason.X)` and `Aborted(Reason.X)` matches it.
- **Counts before writes** (#85). `attempts.require_counts(command, counts)` holds the check that the attempt log already made at the end of a run. `collect_metadata` calls it as soon as the final counts are set, before provenance and any file is written. A run whose counts the command does not permit aborts with `unexpected_error` and leaves no raw file and no manifest.
- **Completion line.** Phase 1 prints `phase 1 complete: <n> discussion(s) listed and kept, <b> bot(s), <m> search hit(s) confirmed in the listing`. Each noun is singular for 1 and plural otherwise. The line carries counts only.

## Consequences

- A new reason code must be classified as a refusal or an abort, and the pin test changes with it.
- Writing under a guarded folder through another call (for example a subprocess or `os.chmod`) is still not caught by the test guard.
- The shell deny rules can be bypassed by command text that does not contain the patterns. The file-read rules and review remain the main barriers.
- A future helper module in the platforms repository must be added to `HELPER_MODULES`.
- Item 1 of #56, the test-data guard without a recursive listing, was done in #64 and needs no change here.
