# 0071. The scout may cite a locator as it reads, and each kind of finding has its own shape

**Status:** Proposed (2026-12-25; ticket #205). Accepted when the PR that adds it is merged. It supersedes one rule of ADR 0054: that a raw locator which differs from its rendered form is not a citation. The rest of ADR 0054's provenance rule stands.

## Context

A live rehearsal of ADR 0070 with the owner's approval passed every call to Groq, but the scout never got a report accepted: five proposals in a row were rejected and the calls ran out. The rejected prompts were sent again and the replies read:

- **Every locator was right except for its escaping.** The prompt shows `Types of config &gt; Config precedence`, and the model writes `Types of config > Config precedence`. The same fault blocked `read_block`. Almost every locator holds a `>`, because it joins the headings.
- **Evidence came with both locators and searches.** ADR 0070's tool asked for both fields on every finding, so the model filled in both, and the proposal model refuses that.

## Decision

- **`ScoutTools.raw` accepts both spellings:** the rendered locator and the raw one. Nothing else maps: no trimming, no case folding, no nearest match.
- **What was seen still decides.** A cited block must have been returned by an earlier tool call, in either spelling, and the log keeps the raw form.
- **One block cited in two spellings is one citation.** A finding that lists it twice is refused `provenance_unseen`.
- **The build fails closed** (`scout_index_invalid:locator_not_unique`) if one block's raw locator equals another's rendered one, so a citation is never ambiguous.
- **The report tool offers two finding shapes:** evidence and contradiction with `locators`, and a gap with `searches`. The note after an invalid output says so too. `scout.Proposal` is unchanged.

## Consequences

- Text shown to the model is escaped as before. Only the reading of its citation is wider.
- The tool contract is `scout-tools-v2`, so older logs don't resume.
- A model that misspells a locator in any other way is still refused.
