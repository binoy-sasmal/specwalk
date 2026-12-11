# 0047. P1a reserve manifest and the reserve gate

**Status:** Proposed (2026-12-11; ticket #104). Accepted when the PR that adds it is merged.

## Context

ADR 0045 left phase 2's reader refusing with `reserve_missing`, because no P1a reserve manifest was defined. The reserve (pre-registration §7.2) depends only on the seed and a node ID, so it can be fixed from phase 1's metadata before any text exists. The point is order: the reserve is fixed and frozen before a text request, and phase 2 can't pick a different one.

## Decision

- **A separate step, `specwalk collect reserve`** (owner, 2026-12-11: command name). It reads phase 1's raw metadata, applies the §5 eligibility of `eligibility.py` and `text.py`, computes membership with `reserve.py`, and writes `manifests/reserve-development.json`: the seed, four counts (`discussions`, `metadata_eligible`, `reserved`, `not_reserved`) and the SHA-256 of the sorted reserved and non-reserved ID lists. Never the IDs. It lives in `text.py` beside phase 2 and shares its helpers (`_phase_1_input`, `_screen`); in `reserve.py` it would form an import cycle.
- **List hash.** IDs sorted by code point, each followed by one LF, UTF-8, SHA-256; an empty list hashes the empty string (`reserve.list_sha256`).
- **Gate** (amends ADR 0021, 0024). New `Phase.RESERVE` requires `identities.json` and `bots.json` only, the inputs eligibility uses. `Phase.TEXT` also requires `reserve-development.json`, so `_override_name` rejects it as an override. By the owner's decision of 2026-12-11 the persona pool's text fetch also waits for it: stricter, not looser; a split can come with that ticket.
- **Phase 2 verifies before the first text request** (amends ADR 0045). `_reserve_ready` and the reader's refusal are gone. `collect_text` parses the gate-verified manifest (shape, then seed and corpus SHA, then inputs: attempt, raw file and SHA-256, window), then `select_and_fetch` recomputes membership and compares counts, then list hashes. A new aborted reason `reserve_unbound` carries five closed details: `reserve_malformed`, `seed_differs`, `reserve_input_differs`, `reserve_counts_differ`, `reserve_ids_differ`. Any well-formed `corpus_sha` other than the frozen one is `seed_differs`; a malformed `window` is `reserve_input_differs`.
- **`reserve_missing` is retired** (owner, 2026-12-11), as ADR 0039 requires an owner decision for a classification. No committed log line carries it.
- **Counts.** `metadata_eligible` is taken before the text-time exclusions, so the text manifest's `reserved` count can be lower than the reserve manifest's: text-time drops apply by ID on both sides.
- **The core has no guard of its own.** `select_and_fetch(frozen_reserve=None)` means "no reserve" (the pre-window pool, O11). For the development window only its caller `collect_text` guarantees that the gate-verified manifest is passed. A window-based assertion was rejected: it would mean reworking the many core tests that run on the development window without a reserve.
- **Rerunning** the step overwrites the local manifest. Phase 2's gate then refuses until the file is restored or re-frozen, and git shows the change.

## Evidence that the reserve came before the text

- (a) The code gate: phase 2 refuses until the reserve manifest is frozen, and aborts before any text request if recomputed membership differs. This is what establishes that the freeze came before the fetch.
- (b) GitHub server times: the `createdAt` of the protocol-timestamp comment that first lists the reserve manifest's hash (`IC_reserve`, recorded in `text-development.json` as the file's attesting comment) precedes the comment that later stamps `text-development.json`. This shows only that the freeze came before the text manifest was committed. It doesn't show that the freeze came before the fetch; that rests on (a).
- (c) Membership is a deterministic function of the seed and the IDs, so anyone can recompute it against the list hashes once the IDs are published (§15).
- `extracted_at` is the local clock and is not evidence.

## Consequences

- **Exposure.** The reserve step's only network request is the issue #1 comments query; its only other call is a local `gh --version`. It contacts nothing in renovatebot/renovate and receives no discussion data from the network. It reads the local phase 1 raw file (metadata only) and writes and prints counts, the seed, hashes, `IC_` IDs, times and fixed names: no `D_` or `DC_` ID and no login. Phase 2's ADR 0045 bound is unchanged; the reserve check only adds an earlier abort.
- **Rule 11.** The reserve makes no new completeness claim. The eligible set's completeness rests on phase 1's listing, checked against search (ADR 0034, 0037). Phase 2's recomputation is a consistency check, not an independent source.
- **Live sequence** (owner, stop list): phase 1 run (#57), a PR with `bots.json` and the phase 1 manifest, `specwalk collect reserve`, a PR with `manifests/reserve-development.json` and its attempt-log lines, then `specwalk collect text`.
- A §16 clarification row adding the reserve manifest to the outputs required before any text is fetched is pending, in its own PR; it must be on main before phase 2's live run.
