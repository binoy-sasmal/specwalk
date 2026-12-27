# 0082. v0.3: the fixes for the audit of 2026-12-27

**Status:** Proposed (2026-12-27; ticket #223). Accepted when the PR that adds it is merged. It narrows ADR 0050, ADR 0054, ADR 0057, ADR 0058, ADR 0059, ADR 0077 and ADR 0079 without editing them. No pinned model, provider, generation parameter, corpus SHA, threshold, seed, budget, limit, prompt cap, prompt template text, reason code or event type changes.

## Context

An independent session of Claude Opus 5.6, the same model that ran the build, audited `v0.1.0` to `40cc2eb` (the report is [`docs/audit/claude-audit-2026-12-27.md`](../audit/claude-audit-2026-12-27.md)). It found no blocker, four findings to fix (B01 to B04) and eight notes (B05 to B12). One change covers them all, because several change what a logged prompt or budget check means, and one renderer version marks that.

## Decision

- **B01: a rate-limited call gives its charge back.** In the fold, `model_call_aborted` with the code `provider_rate_limited` lowers the phase's `charges` by one. `aborts` still rises, so no call ID is used twice. Every other call keeps its charge. When the provider asks for a wait over the maximum, the runner prints the seconds on stderr before it aborts.
- **B02: the last scout call is offered no tool call.** When the call being built is the last the scout budget allows (calls made are the charges, less one if the call is already charged), the prompt says that no tool call is left, so it ends with `REPORT_NOTE`. All four tools are still sent. A tool call made anyway is handled as on any other call: it runs and is logged, or a search that repeats one still shown is refused. The run then stops as before.
- **B03:** a finding the accepted draft's prompt did not show reads `not shown for the accepted draft (prompt limit)`, since an earlier, refused draft may have been shown it.
- **B04:** the coverage lines read `Documents with a block returned by tools` and `Blocks returned by tools`. A result the tools returned need not have been in a prompt. The payload and field names stay.
- **B06: a question is one line in every prompt.** Each run of whitespace in a question becomes one space, in the one function that builds prompts, for the interviewer, the scout and the generator. The log, `spec.md` and `stopped.md` keep the question as asked, and the console wraps it (B10). No reply is refused for it.
- **B07:** tests for three things no test held: the order of `hit_ids`, the tool replay of an interrupted scout's last call, and `reads` in the data coverage.
- **B08:** a recorded fingerprint field that this code does not know aborts `event_malformed:unknown_field`, after the known fields are compared, so an older log still reports its mismatch.
- **B10:** the console wraps a question itself, to the terminal's width (20 columns at least), and every line after the first starts with two spaces. Half the width is used for text that is not ASCII, since a character can take two columns. In `spec.md` and `stopped.md` a format character (Unicode category `Cf`) in untrusted text is written as visible `\uXXXX` text, or `\UXXXXXXXX`, as the console does.
- **B11:** the version is `0.3.0.dev0`, and the README says what came after `v0.2.0`.
- **B12:** bytes in a damaged log that are not UTF-8, raised by SQLite as `UnicodeDecodeError` while the log is opened, are `event_log_unreadable`.
- **B05 and B09** are README text only.

The documents are now `spec-md-v9`.

## What it narrows

- **ADR 0050** ("The uncounted call"): an aborted call is no longer always charged again, and neither the budget nor any other count bounds every resume loop ("Resume loops are bounded only by counts").
- **ADR 0057** ("Rate limits"): a `provider_rate_limited` abort no longer uses a unit of the role's budget.
- **ADR 0059** ("Cost"): the call budgets no longer bound a log, since each rate-limited call adds two events that keep no charge. The prefix folds stay quadratic. `fingerprint.check` no longer "only compares fields": it also refuses one it does not know (B08).
- **ADR 0054** (known limit): a scout that spends its spare calls on rejections is now asked for the report on its last call.
- **ADR 0079:** `REPORT_NOTE` also ends the prompt of the last scout call, when a tool call is left.
- **ADR 0058** (decision 7): a question's later console lines are now prefixed.
- **ADR 0077:** the wording of the status of a hidden finding.

## Consequences

- **Older logs no longer resume or verify** with a build that has this change, finished, open and stopped ones alike: the fingerprint differs (`templates`, in its `spec_md` hash). The build that wrote a log can still check it.
- **Resuming too early no longer uses up the budget.** It can still end the run: four failed attempts in a row, none of which asks for a wait of over 90 s, stop it as `no_output`, which is final. That rule is older than this ADR (ADR 0057). The budgets bound the calls that were not rate-limited. They no longer bound how often the owner may resume while limited, or the requests sent to the provider. This rests on a person typing each resume: an MCP `resume` needs a bound of its own.
- **A logged abort code now changes the budget.** A rebuilt log can relabel an abort as rate-limited, or the reverse. Only a head receipt catches it.
- **The last scout prompt can be up to 228 characters longer** than before, on a run that had a tool call left there. Near the cap it can show one result fewer in full, or stop `prompt_too_large`, which is terminal.
- **The scout can stop `prompt_too_large` well below the maximum inputs** (B05, unchanged in kind). Measured through the engine after eight searches, on this change: it starts at 8,213 of the 10,000 characters of request, questions and answers with queries of 200 characters, 8,613 with 150 and 9,333 with 60. A long locator in a `read_block` header lowers it further.
- A format character in the owner's text, among them the zero-width joiner of a joined emoji and the soft hyphen, shows as an escape. A terminal resized after a question is printed can still re-wrap a line.
- Still open: the request and the answers are not escaped in prompts (the owner writes both), and a scout claim can hold line breaks inside its `<doc>` block.
- Pre-registration section 16: no row (this is not an evaluation run).

## Independent source (decision rule 11)

Nothing here reports how complete it is. Each code fix has a test that failed before it, or, for the three tests of B07, one that fails under the mutant it is there to catch.

## Errata

Erratum 2026-12-27 (#227, re-audit B13): 'Resuming too early is no longer fatal' corrected to 'Resuming too early no longer uses up the budget. It can still end the run: four failed attempts in a row, none of which asks for a wait of over 90 s, stop it as `no_output`, which is final. That rule is older than this ADR (ADR 0057).'; decision unchanged.
