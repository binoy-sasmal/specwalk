# 0017. Roster item form, section boundaries and strict category paging

**Status:** Accepted (2026-12-07, Binoy)

## Context

An independent audit (2026-12-06, findings F05 and F07, issue #25) found gaps in stage A setup.

- **The roster parser accepted list items that ADR 0014 says it must refuse.**
  - It matched only a prefix, so text after an item was accepted.
  - The `@` was optional.
  - An indented heading did not end the `### Maintainers` section, so a member listed after it was still counted. That section decides who is eligible to answer.
- **The category pager had the same weaknesses that ADR 0016 fixed in the corpus pager.**
  - It treated any falsy `hasNextPage` as the end.
  - It reused `endCursor` without checking it.
  - It took the repository ID from the last page.

## Decision

This amends the roster parsing rules of ADR 0014 and extends ADR 0016's detail rule. Binoy decided each point on 2026-12-07.

- **Item form.**
  - A roster item must fully match `- [@<login>](https://github.com/<login>)`.
  - Trailing whitespace is stripped before the match.
  - The display login must equal the URL login, ignoring case.
  - Any other line in the section that starts like a list item refuses with `roster_unparseable`. That is any indent, then `-`, `*`, `+`, `N.` or `N)`, then whitespace or the end of the line.
  - Blank lines and prose are still ignored.
- **Headings.** A heading is up to 3 spaces of indent, then 1 to 6 `#`, then a space, a tab or the end of the line. A line indented 4 or more spaces is a code block in CommonMark, not a heading.
  - The section starts at the one heading that reads `### Maintainers`, indented or not. An indented second one counts toward the exactly-one rule.
  - A level 1 to 3 heading ends the section.
  - A level 4 to 6 heading inside the section refuses with `roster_unparseable`. A sub-section can't be placed, and ending the section there would silently drop the members after it.
- **Break lines.** A line inside the section of up to 3 spaces of indent, then 3 or more characters from `-`, `=`, `_` and `*`, refuses with `roster_unparseable`. This covers setext heading underlines and thematic breaks, which could otherwise hide a section boundary.
- **Shared strict pager.** `specwalk.paging.next_cursor` holds ADR 0016's paging rule for every GraphQL connection:
  - `pageInfo` must be an object.
  - `hasNextPage` must be `true` or `false`.
  - When it is `true`, `endCursor` must be a non-empty string that no earlier page used.
  - Anything else aborts with a new reason, `pager_invalid`.
  - The corpus fetch uses the same helper and still reports `corpus_history_incomplete` with detail `bad_pager`.
- **Category paging.**
  - The category pager uses the shared pager.
  - It also aborts with `pager_invalid` if the repository ID differs between pages. A changed connection is a fetch failure, not a rule firing.
  - It returns the ID that every page agreed on.
- **Detail.**
  - `pager_invalid` records which check failed, from a closed set: `bad_has_next_page`, `bad_cursor`, `connection_changed`.
  - `detail` is non-null only for `corpus_history_incomplete` and `pager_invalid`, and null for every other outcome.

## Consequences

- The audit's two probes are fixed, and regression tests keep them that way.
  - An item with trailing text now refuses.
  - An indented `### Other` heading now ends the section, so the member after it is not on the roster.
- A real roster written as `[A display name](...)` or `[@login](...) and more` refuses until this parser follows. The owner reviews such a change before collection.
- Mapping each detail to the reasons it may appear with is not checked in code. That is tracked in #27.
- The issue #1 comments pager in `protocol_timestamps.py` still has the old paging checks. #26 moves it onto `next_cursor`.
