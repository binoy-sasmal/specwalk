# 0019. Diagnostics hygiene: fixed values only

**Status:** Accepted (2026-12-07, Binoy)

## Context

Collection will reuse the gh transport, the GraphQL warning printer and the attempt log. An independent audit on 2026-12-06 (issue #27, findings F01, F02 and F10) found that each of them can persist or print text taken from the data:

- **F01.** A failed gh call wrote its raw stdout and stderr to `data/raw/gh-errors/`. The command line wrote full tracebacks, messages included, to `data/raw/errors/`. A partial GraphQL response or an exception message can carry case text. Gitignore keeps these files out of commits, but they stay readable in the workspace.
- **F02.** Warning values that matched a loose pattern were printed, so a single word or a token-shaped value could reach stderr and CI logs. ADR 0015 promised that free text is never printed.
- **F10.** The attempt log checked its codes only by their spelling. A future caller could therefore record data-derived text in a committed file.

ADRs 0017 and 0018 also left one check to this issue: whether each detail belongs to its reason.

## Decision

Binoy decided each point on 2026-12-07. Three points came out of the code review and he confirmed them the same day:
- stderr is not read on exit 0;
- `TransportError` rejects values outside its sets;
- the record write catches everything, Ctrl-C included.

He also decided after the review how next-format IDs are checked and how tests are isolated.

- **Failed GitHub calls keep fixed values only.** No raw output is written anywhere. A `TransportError` carries:
  - the exit status;
  - a `category` from a closed set: `auth`, `rate_limit`, `network`, `not_found`, `timeout`, `other`;
  - `graphql_errors`: the sorted, distinct `errors[].type` values of a GraphQL body. Each is kept if it is on the list `NOT_FOUND`, `FORBIDDEN`, `RATE_LIMITED`, `INTERNAL`, `MAX_NODE_LIMIT_EXCEEDED`, `UNPROCESSABLE`, and becomes `unknown` otherwise.
- **The category is assigned by code.**
  - A timeout is `timeout`. When gh can't be run, or its output isn't valid JSON or UTF-8, the category is `other`.
  - On a nonzero exit, stderr is matched without regard to case, in this order: rate limit, auth, not found, network. Only the category name is kept, never the matched text. On exit 0, stderr is not read.
  - If stderr gives `other`, the GraphQL types decide, in this order: `RATE_LIMITED` → `rate_limit`, `FORBIDDEN` → `auth`, `NOT_FOUND` → `not_found`.
  - `TransportError` rejects any category or error type outside these sets.
- **Error record.** When a run aborts, the command line writes one file to `data/raw/errors/`. For each exception along the cause and context chain, the file holds:
  - its type, as `module.QualName`;
  - for a `TransportError`, its category and GraphQL error types;
  - its frames, as `module:function:line`.

  It never holds a message, source text, a file path or local values. If writing the record fails for any reason, including a Ctrl-C, the console prints `aborted: <reason> (error record: unavailable)` and nothing escapes to Python's default error output.
- **GraphQL warnings.** This amends ADR 0015.
  - Only allow-listed types are printed. Today the list is `DEPRECATION`, with data keys `legacy_global_id` and `next_global_id`.
  - A next-format ID must have three parts: a type prefix of 1 to 8 capital letters, then `_`, then a payload.
    - The payload must decode as strict base64url, with its padding restored.
    - Its first byte must be 0x90 to 0x9F, a MessagePack fixarray.
    - So `R_kgDOAAAAAA` passes, and a word shaped like `ABC_word` prints `(unreadable data)`.
  - A legacy ID must decode, as strict base64, to the form `0<digits>:TypeName<digits>`, for example `010:Repository1`.
  - A known type whose data has an unknown key, a bad value or the wrong shape prints `graphql warning: DEPRECATION (unreadable data)`.
  - An unknown type, a malformed warning or a malformed `warnings` list prints `graphql warning: unreadable`. A value that failed its check is never printed.
- **Attempt log values are enumerated.**
  - The command is a `Command`. Each command has a fixed set of permitted phases, windows and count keys.
  - `stage-a-setup` permits none of them.
  - An unknown command, phase, window or count key is rejected with a fixed message, never one that repeats the value.
- **Details belong to reasons.** A detail is accepted only with its own reason:

  | Reason | Details |
  |---|---|
  | `corpus_history_incomplete` | `head_missing`, `parent_missing`, `parents_truncated`, `duplicate_conflict`, `unreachable_commit`, `bad_pager` |
  | `pager_invalid` | `bad_has_next_page`, `bad_cursor`, `connection_changed` |
  | `timestamp_history_mismatch` | `missing_row`, `extra_row`, `digest_mismatch`, `commit_outside_run`, `out_of_order` |
  | `local_history_incomplete` | `shallow_repository`, `stage_a_not_on_first_parent`, `prereg_missing`, `partial_clone` |

  No other reason takes a detail. This closes the open item that ADRs 0017 and 0018 recorded.
- **Tests never touch the repo's data folders.**
  - An autouse fixture points `RAW_DIR`, `ERRORS_DIR`, `MODELS_DIR` and `MANIFESTS_DIR` in `specwalk.paths` at each test's own temporary folder. Code reads `specwalk.paths` when it is called, not when it is imported, so the redirect reaches it.
  - A session check fails the run if anything in the repo's `data/` or `manifests/` was created, changed or removed.

## Consequences

- A failed call can no longer be debugged from its raw output. The category and error types narrow it down; anything more needs a manual rerun outside Specwalk.
- A new GitHub warning type, or a new data key, prints as unreadable until it is added to the list here.
- Adding a collection command means adding its phases, windows and count keys to the attempt-log table, through its own ADR. The rules on publishing counts are decided then.
- Tests check for a synthetic sentinel in every file written, both console streams, the log records and every exception text, including when writing the diagnostics fails.
