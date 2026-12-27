# 0080. v0.3: on a stop, code writes `stopped.md` from the log

**Status:** Proposed (2026-12-26; ticket #189). Accepted when the PR that adds it is merged. It narrows ADR 0056, ADR 0061 and ADR 0073 without editing them. No pinned model, provider, generation parameter, corpus SHA, threshold, seed, budget, prompt cap, stop rule or event type changes.

## Context

Every stop is terminal, and only a finished engagement wrote a document. If the generator failed on its last call, the interview, the findings and a measured experiment existed only inside `events.sqlite`. Plan section 5 says a system that stops returns its best partial result with the decisions still open. ADR 0056 chose no fallback spec for v0.1 and said to revisit this. On 2026-12-26 the owner chose a separate report written by code (option A of #189).

## Decision

- **When.** After `engagement_stopped` is recorded, `engine.run` renders `runs/<id>/stopped.md` and writes it through `Log.write_spec`, the one write site. It is not an event: the file is a pure function of the log. A finished or open engagement never writes it.
- **What.** `spec_md.render_stopped` renders the state before the stop, which still has its phase, and the stop's reason. The phase alone picks the sections: why it stopped, the request, the interview, the findings, the data coverage and the experiment, as far as each was reached, then the limitations and the provenance. A section with no result says `Not reached.`, or `The engagement stopped in this phase.` The title and first line say that it is not a specification. No model call is made, and no model text is in it that the log does not hold. A refused reply is logged only as its hash, so it cannot appear.
- **The two renderers share their sections.** `render` keeps its signature and its abort on a missing record, so no missing record can select the stopped form. `render_stopped` aborts `event_malformed:invalid_value` on a draft, or on records its phase cannot hold or lacks.
- **Repair.** A resume of a stopped engagement compares the file with the re-render. If it is missing or differs, the resume measures the logged numbers again and writes the file, over whatever is there. It then refuses `engagement_closed`, as before. A measurement that differs aborts `event_malformed:invalid_value` and leaves the file as it was.
- **This narrows ADR 0061** for that one case: a closed log was not measured again because nothing was left to publish, and here a file is. The cost is one corpus pass for each repair of a stop after the baseline, and an honest near-tie flip on other hardware can abort it. An intact file, or a stop before the baseline, embeds nothing.
- **Verify** (narrows ADR 0073). For a stopped engagement, `stopped.md` must be what the log renders: `stopped_file_unbound:missing` (absent or unreadable) or `:differs`. No hash of it is logged. The check comes before the re-measure. A `stopped.md` beside a finished or open log is ignored.
- **Two new reason codes,** both aborted: `stopped_file_unbound` and `stopped_write_failed` (the file cannot be written; the stop is already logged, so a resume writes it). The `spec_*` codes keep their one meaning.
- `spec.md` is rendered with `spec-md-v7`. Apart from its version line, its text is unchanged.

This also narrows ADR 0056's "`write_spec` writes `spec.md`" and its "v0.1 writes no spec for a stopped engagement and has no code-only fallback spec": there is still no spec, but there is a report. ADR 0056 gave the `specifying` phase its own phase partly because a closed engagement cannot make up a missed write; for `stopped.md` a resume now does.

## Consequences

- **Older logs no longer resume or verify** with a build that has this change, finished and open ones included: the fingerprint differs (`templates`). The `v0.2.0` tag can still check them.
- A stopped run prints the file's path and hash and still exits 1.
- A resume overwrites an edited `stopped.md`, and a missing file fails `--verify` even after an honest crash. `--resume` repairs both.
- `stopped.md` holds your words and model text, as `spec.md` does, so review it before you share it.
- A pass of `--verify` shows that the file is what this build renders from this log. It does not show that the log and the file were not changed together, or that any model text is true. A log whose stop event was cut off reads as open, and only a head receipt catches that.
- Pre-registration section 16: no row (this is not an evaluation run).

## Independent source (decision rule 11)

The report has none of its own: it is derived from the log. The log's own sources are the corpus index (tool replay), the bench measured again and a head receipt kept elsewhere.

## Errata

Erratum 2026-12-27 (#223): 'The `v0.2.0` tag can still check them.' corrected to 'The `v0.2.0` tag can check only the logs its own build wrote.'; decision unchanged.
