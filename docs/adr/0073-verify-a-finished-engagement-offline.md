# 0073. v0.2: `discover --verify` checks an engagement offline

**Status:** Proposed (2026-12-26; ticket #184). Accepted when the PR that adds it is merged. It adds a check beside ADR 0061 and changes nothing about a resume. It narrows ADR 0052 and ADR 0057 (the terminal check) for this one mode, and extends ADR 0050's two pinned read sites to three. No pinned model, provider, corpus SHA, threshold or seed changes.

## Context

A finished engagement could not be checked. A resume of a closed one is refused `engagement_closed` before the re-measure (ADR 0061, on purpose), and nothing compared `spec.md` with the hash the log records. So a false number in a closed log, or an edited spec, went unseen.

## Decision

- **The command.** `specwalk discover --verify <id>`, exclusive with a request and `--resume`. `engine.verify` opens the log once, `ro`, and checks it in any phase. It takes no step, calls no model and writes nothing under `runs/`.
- **Order.** Verify on open; then the checks a resume runs, shared in `_check_log` (fingerprint, fold, tool replay, prompt decisions); then, if the log records a spec, `_check_spec`; then every logged measurement. No closed refusal: `verify` never raises `engagement_closed`. The spec comes before the re-measure so that an edited file fails without waiting for the corpus to be embedded.
- **The spec, twice.** Code renders the spec again from the log, and its SHA-256 and size must be the logged ones (`event_malformed:invalid_value`). Then `spec.md` on disk must hash to the logged value, else `spec_file_unbound:missing` (absent or unreadable) or `:differs`. A log that records no spec is not compared with any file.
- **A third read site.** `LogReader.spec_sha256` reads `spec.md` only to hash it. It joins `open_log` and `Gateway.from_registry` in the architecture test's pinned sites.
- **No terminal check.** `--verify` has no stakeholder: it asks nothing, records no answer, calls no model and prints only fixed text, the phase name, counts, hashes and the validated handle. So the tripwire of ADR 0052 and ADR 0057 has nothing to guard.
- **Exit code 0** means every check passed, whatever the phase. A stopped or open engagement verifies, and an open one can still be resumed.
- **Reason codes.** New, aborted: `spec_file_unbound:missing|differs`. `event_malformed:invalid_value` also covers a spec record that the re-render does not reproduce.

## Independent sources (decision rule 11)

The corpus index (tool replay), the bench measured again (the corpus, the owner's committed question file and the embedder) and `spec.md` on disk. None is read from the log. The renderer is not one: its input is the log, so a re-render shows only that the log agrees with itself.

## Consequences

- **A pass does not prove** that no events were cut off the end (#185), that nobody rebuilt the whole chain with altered but consistent records, including the owner's text and a model's text or choices, or that any model text is true.
- **The same setup is needed.** The fingerprint refuses another. A fold or renderer change without a version bump also shows as `event_malformed:invalid_value`, and so can an honest log on other hardware, where a near-tie flips (ADR 0061). The code does not tell these from a forged log.
- **Cost.** One embedding pass over the corpus for a log with a measurement.
- **Known limit, from SQLite's documented behaviour and not tested here:** a rollback journal left by a crash cannot be replayed in `ro` mode, so it should show as `event_log_unreadable`.
- Pre-registration section 16: no row (v0.1 and v0.2 are not evaluation runs).
