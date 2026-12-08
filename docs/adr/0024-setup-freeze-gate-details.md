# 0024. Setup freeze gate: hash lines, the pass rule and the override file

**Status:** Accepted (2026-12-08, Binoy)

## Context

ADR 0021 set the setup freeze gate (#37). Before any phase starts, collection checks that the phase's setup outputs are listed, at their current SHA-256, in a protocol-timestamp comment on issue #1. Building the gate left four points open:
- how strictly the issue #1 parser reads a comment's hash block;
- which comment decides whether a file passes;
- how `platforms.json` names its override file, which #9 hadn't defined;
- what the gate returns for the phase manifest.

## Decision

Binoy decided on 2026-12-08 (ticket #37). This amends ADR 0014 (the parser) and ADR 0021 (the pass rule).

- **Hash block.**
  - A counted comment has exactly one fenced block.
  - Every line in it is `<64 lowercase hex>  <path>`, with two spaces, and the path uses only `A-Z a-z 0-9 . _ / -`.
  - A repeated path, a blank line, sha256sum's `\`-escaped form or any other line is malformed. So is a missing `docs/pre-registration.md` line or a missing comment ID.
  - A malformed counted comment aborts the run, as a missing field does (ADR 0014). The error message is fixed and never quotes the line.
  - Stage A setup uses the same parser, so it now aborts on a malformed block too.
- **Comment IDs.** The comments query reads each comment's node ID. The gate records an ID only if it has the next-format `IC_` prefix; otherwise it refuses with `legacy_node_id` (ADR 0015).
- **Pass rule.** A required file passes only if it exists in `manifests/` and the **newest** counted comment lists `manifests/<name>` with a hash equal to the file's current SHA-256. This tightens ADR 0021's "the latest counted comment that lists it". The workflow hashes all of `manifests/` on every run, so the newest comment is main's whole manifest state, and a file deleted on main fails.
- **Refusal.** Each file that fails is printed as `setup output not frozen: manifests/<name>`, then the gate refuses with `setup_not_frozen`. Only fixed or validated names are printed.
- **Override file.**
  - `manifests/platforms.json` has a required top-level key `override_file`. Its value is either a bare file name in `manifests/` matching `[a-z0-9][a-z0-9._-]*\.json`, or `null`.
  - The gate reads the name only once `platforms.json` is frozen, from the same bytes it hashed, so a local edit refuses rather than aborts. A named file is required for the text phase; `null` requires none.
  - In the frozen `platforms.json`, a missing key, invalid JSON, a name of another shape, or a name that is itself a required file aborts.
  - #9 may record the override file's hash under any other key; the gate doesn't read it.
- **Record.** `require_frozen(phase, comments)` returns, per required file, `{"comment_id", "created_at"}` of the earliest counted comment that lists that path with that hash. #12 and #13 write it into their phase manifests. The caller fetches the comments with `fetch_comments`; the gate makes no external call.

## Consequences

- A delayed workflow run that stamps an older commit last (the ADR 0022 incident) can make the gate refuse until a fresh run records main's current state. This fails safe.
- Any new file under `manifests/` must have a name the hash-line grammar accepts; otherwise every gate and stage A setup aborts until it is renamed or the grammar changes.
- #9 must write `override_file` into `platforms.json`; without it, the text phase aborts.
- A read-only check on 2026-12-08 parsed all 8 counted issue #1 comments with the strict parser, and every comment ID had the `IC_` prefix. The newest comment listed `manifests/attempts.jsonl`, `identities.json` and `stage-a.md`.
