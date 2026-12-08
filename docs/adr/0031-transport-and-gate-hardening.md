# 0031. Transport and gate hardening: type-only warnings, the issue #1 pager, both gate comments

**Status:** Accepted (2026-12-08, Binoy)

## Context

The Codex pre-collection audit of 2026-12-08 found two problems that must be closed before the first real phase-1 run (ticket #52):
- **G01.** The transport prints a GraphQL warning's IDs before the collector has checked the node they belong to. A warning on a search page could print the ID of a discussion that the collector then drops at the cutoff.
- **G08, in part.**
  - The issue #1 comments pager has no count check and no work ceiling.
  - A timestamp comment with a repeated header field is read as if the field appeared once: the first match wins.
  - The gate record keeps only the earliest comment for each file. It doesn't keep the comment that admitted the file at run time.

## Decision

Binoy decided on 2026-12-08 (ticket #52). This amends ADR 0015 and ADR 0019 (warning output) and ADR 0024 (the pager, the parser and the record).

- **Warnings print only their type, by default.**
  - `GhTransport()` prints a known warning type as `graphql warning: DEPRECATION`, and an unknown or malformed warning as `graphql warning: unreadable`. It never prints a data value.
  - Only the stage A commands (`stage-a setup`, `platforms` and `embedding`) build the transport with `warning_ids=True`. They keep ADR 0019's output, with checked IDs.
  - Collection, and any new command, gets the type-only default.
- **The issue #1 pager.**
  - The comments query reads `totalCount`.
  - A later page whose `totalCount` differs from the first page's aborts with `pager_invalid` / `count_changed`, before that page's nodes are kept.
  - At the end, the comments must be exactly `totalCount` distinct node IDs. A repeated ID, a node without a string ID, a non-integer count, or any other count aborts with a new reason, `timestamps_incomplete`.
  - The pager reads at most 10 pages, which is 1,000 comments. If it would need an 11th page, it aborts with a new reason, `timestamps_work_limit`.
  - Neither new reason takes a detail.
- **One line per header field.**
  - Each header field (`- Commit:`, `- Workflow run:`, `- Run started (UTC):`) must appear on exactly one line that starts with its label, and that line must match the field's pattern in full.
  - A missing, malformed or repeated field makes the comment malformed, so the run aborts (ADR 0014, ADR 0024).
- **Both comments in the record.**
  - For each frozen file, `require_frozen` returns `{"admitting": {"comment_id", "created_at"}, "attesting": {"comment_id", "created_at"}}`.
  - The **admitting comment** is the newest counted comment. It listed the file's current SHA-256, and it lets the gate pass.
  - The **attesting comment** is the earliest counted comment that lists the same path with the same SHA-256. It is the one ADR 0024 recorded.
  - Both comment IDs must have the next-format `IC_` prefix; otherwise the gate refuses with `legacy_node_id`.

## Consequences

- **Not in scope.** As ticket #52 states, the attested artifact is not checked against a stated mainline reference ("current on main").
- A new GitHub warning type still prints as unreadable until it is added to ADR 0019's list. During collection, even a known type never shows its IDs, so reading a legacy-ID warning there needs a manual query.
- Stage A setup also uses the issue #1 pager and the parser, so it gains the count check, the ceiling and the single-field rule.
- The admitting comment is the same comment for every file in one gate. In a phase manifest written before this change the record had a different shape, but no such manifest exists yet.
- The changed comments query has passed the schema fixture test (ADR 0023) but has not yet run against GitHub. The first real run is its first live check.
