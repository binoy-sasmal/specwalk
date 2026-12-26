# 0074. v0.2: a head receipt shows when an event log was cut short

**Status:** Proposed (2026-12-26; ticket #185). Accepted when the PR that adds it is merged. It adds a check to `discover --verify` (ADR 0073) and narrows the two cases that ADR 0050 and ADR 0073 call undetected, a cut end and a chain rebuilt with altered but consistent records, each only for events up to a receipt's sequence number. ADR 0061's resume order is unchanged. No pinned model, provider, corpus SHA, threshold or seed changes.

## Context

An event log's hash chain catches an edit, a deletion or a reordering inside the file. Nothing outside the file holds its head, so events cut off the end, or a chain rebuilt from the start with altered but consistent records, went undetected (ADR 0050, ADR 0073).

## Decision

- **The receipt** is a log's head, written `<seq>:<hash>`: an event's sequence number and its 64 lowercase hex digit hash.
- **Where it is printed.** A run or resume that ends, done or stopped, prints `head: <seq>:<hash>` after `result:`. `--verify` already prints the line, and gives it for an engagement in any phase. Ctrl-C and an abort print none.
- **The check.** `--verify <id> --head <seq>:<hash>` passes only if the log still holds that event, sequence and hash together. Otherwise it is `aborted: event_log_corrupt:head`; on an intact log that means the receipt was mistyped or belongs to another engagement. It is a membership test, not an index: an empty log is shorter than any receipt, so with one it is `head` (without one it stays `event_malformed:invalid_value`), and sequence 0 names no event.
- **Position.** `engine.verify` compares the receipt as soon as the log has passed the checks every open runs, before the fingerprint, the fold, the replay, the spec and the re-measure. So a cut log says so even under a changed fingerprint.
- **Startup first.** The corpus, the question file, the embedder and the registry still load before the log is opened, so a missing one aborts before the receipt is looked at. In exchange the log is opened once, `ro`, and the events compared are the events replayed. The embedder embeds nothing before the comparison.
- **The value.** `--head` goes with `--verify` only; anywhere else it is a usage error (exit 2), so that a resume cannot look checked. A value of any other shape is `aborted: head_malformed`: a sequence of one to nine digits with no leading zero, a colon, 64 lowercase hex digits. A value given to `--head` is never printed; the `receipt:` line prints the parsed sequence number.
- **Output.** A pass with a receipt adds `receipt: matches event <seq>, later events not covered: <n>`, also when `n` is 0.

## Independent source (decision rule 11)

The receipt, and only if it is kept where whoever can edit the log cannot also change it. A receipt read back from `runs/` proves nothing.

## Consequences

- With a receipt, a cut end and a chain rebuilt with altered but consistent records are caught for events up to the receipt's sequence number. Without `--head`, both still go undetected.
- **A receipt does not prove** anything about events after its sequence number, or about edits and cuts made before it was taken, or that the logged text is true. The receipt alone does not say which engagement it belongs to: the chain covers the event rows, not the handle in `meta`. Keep the `engagement:` line with it.
- No event, field or fingerprint change: a log written before this ADR takes a receipt.
- Pre-registration section 16: no row (v0.2 is not an evaluation run).
