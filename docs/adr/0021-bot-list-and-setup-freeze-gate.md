# 0021. The bot list and the setup freeze gate

**Status:** Accepted (2026-12-07, Binoy)

## Context

Pre-registration section 4 excludes a question author who is a bot: actor type `Bot`, a login ending in `[bot]`, or an account on a fixed list. The list holds the `Bot`-typed development-window actors "plus any account the roster file or repository describes as automation", and is committed "before collection results are used". Codex audit F13 found that setup produced no such list, so eligibility couldn't be reproduced from the manifests, and that the evidence for automation accounts and the commit point were undefined. Owner question D3 asked which setup outputs must be frozen before each collection phase, since section 4 lets the list depend on development-window actors while section 17 groups it with setup outputs.

## Decision

Binoy decided on 2026-12-07. The protocol side is recorded in pre-registration section 16 as two entries of that date: a deviation (evidence for User-type bots) and a clarification (roles, the metadata pass, the freeze, the holdout). It amends ADR 0014: the issue #1 parser now also reads manifest-file hashes.

- **Roles.** The bot test applies only to the question author, in every window. The answer author and the chooser are covered by the roster check.
- **Evidence.** A User-type account is a bot only if `docs/usage/about-us.md` at the authoritative corpus commit names it as automation. That file names none, so the User-type additions are empty. Login patterns, current profile data and author judgement are not evidence.
- **The list.** `manifests/bots.json` holds:
  - the `Bot`-typed actors of development-window discussions, each counted only for an action dated before 2026-06-01T00:00:00Z (`createdAt`; the chooser by the time the answer was chosen);
  - the empty User-type additions with their evidence (path, corpus SHA, result).

  It is built by collector phase 1 (#12) and never from persona-pool or holdout metadata.
- **Frozen.** A setup output is frozen when it is committed under `manifests/` on main and a protocol-timestamp comment on issue #1 lists its current SHA-256.
- **Gate (#37).** Collection code refuses a phase with `setup_not_frozen` until that phase's required files are frozen:

  | Phase | Required files |
  |---|---|
  | Development metadata (phase 1) | `identities.json` |
  | Any discussion text fetch (development phase 2, persona pool) | the above, plus `bots.json`, `platforms.json`, any override file that `platforms.json` names, `embedding.json` |

  A file passes if its current SHA-256 equals the hash in the latest counted comment that lists it, so a version superseded on main doesn't pass. No override file is required when `platforms.json` names none. The phase manifest records, per file, the ID and `createdAt` of the earliest counted comment that lists that hash. The gate proves order, so no clock comparison is made. `attempts.jsonl` is never required.
- **Replaces the remote-main check.** #37's gate replaces the byte-identity check against remote main that #13 and #5 (user story 28) described. #13 keeps its reserve-gated text reader and calls #37's gate; phase 2 makes no remote fetch for the check.
- **Parser.** The issue #1 parser (ADR 0014) is extended to read the manifest-file hashes in each counted comment, with the same strict validation.
- **Holdout.** The three section 4 tests with the frozen list, and nothing else. The list is never extended from holdout data, CI reports only the bot exclusion count, and labelling never excludes a case for who wrote it.

## Consequences

- A User-type automation account is not caught in any window. This is one mechanical rule everywhere, accepted and disclosed.
- The `Bot`-typed part of the list changes no eligibility, because the type test already excludes those accounts. It documents the bots seen.
- The clean-worktree check excludes `manifests/`, so the gate relies on the hash check: a local edit to a frozen file makes no comment match.
- The platform list and the embedding record are frozen earlier than sections 6 and 10 require. Producing them (#9, #10) now blocks any text fetch.
- Changing the timestamp workflow's hash block can make the gate abort until the parser follows.
- A frozen file that changes on main must get a new protocol timestamp before the gate passes again. That always happens when the change is pushed, because the workflow watches `manifests/**`.
- #5 (user stories 27 and 28, the phase-2 bullets and the gate tests), #12, #13 and #37 were updated on 2026-12-07 to match.
