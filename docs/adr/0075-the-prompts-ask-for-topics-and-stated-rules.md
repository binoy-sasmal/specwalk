# 0075. v0.2: the prompts ask for a search of each topic and for every stated rule, and a shown search is not run again

**Status:** Proposed (2026-12-26; ticket #208). Accepted when the PR that adds it is merged. It narrows ADR 0054 (what spends the tool budget), ADR 0058 ("repeat a search to see them again"), ADR 0059 (what a resume checks) and ADR 0056 (the generator's prompt), without editing them. It also extends ADR 0072's one-time exception to ADR 0057 to one comparison (see "The live comparison"). No pinned model, provider, generation parameter, corpus SHA, threshold, seed, call or tool budget, or prompt cap changes.

## Context

The finished demo run ([`docs/demo-run/2026-12-26/`](../demo-run/2026-12-26/README.md)) produced a thin spec. The scout made seven searches in nearly the same words, the last three identical, saw 4 of 73 documents, and searched for none of the topics the answers named. The spec left out rules the stakeholder had stated, and one requirement cited a finding that does not support it. It is one run, so it shows little on its own. The prompts allowed all of it: the scout's asked about "the request" and said to repeat a search to see its results again, and the generator's never asked for the stated rules. A plan, one plan review and the orchestrator's binding amendment (ADR 0053) settled the design.

## Decision

- **A shown search is not run again.** A `search` is refused `search_repeated` when the set of its BM25 words (`rag.retrieve.tokens`) equals that of an earlier search whose results are in full in the prompt the proposal answered. Case, order, punctuation and repeated words don't count: the same words give the same scores, apart from rounding that can swap near-ties. A search whose results no longer show may be repeated. "Shown" is `scout.shown`, the count the prompt itself uses, so near the cap it is one result or none, not always two.
- **The refusal.** Recorded as `proposal_rejected{search_repeated}` with no detail and never raised. It is charged to `scout_calls` and resets the malformed streak, as `provenance_unseen` does: the output was well formed.
- **It also spends one tool call,** although nothing is run. Otherwise a scout that only repeats would keep "Tool calls left" above 0, use up its 12 scout calls and stop `budget_exhausted`, which is terminal and writes no spec. The fold counts these in `State.repeats`, and the tool budget counts calls run plus refused repeats. The tool budget is checked before the repeat, so with no call left a repeat is `tool_budget_exhausted`. After a repeat that spends the last call, the prompt carries the no-calls-left note instead of the repeat note.
- **Order of checks:** schema, tool budget, repeat, provenance.
- **Resume and verify** also check each logged search against the prompt rebuilt from the log before it: a search that repeats one that prompt showed is `event_malformed:invalid_value`. The fold, which has no prompt, requires of a `search_repeated` that an earlier search exists and that a tool call is left.
- **The scout's prompt** now asks what the documents say on the subject matter of the request and answers, not on the system to be built; says to search each topic in words the documents would use and to report when they are covered; and, in place of "repeat a search", says to read a block to cite it later and that a result that no longer shows is not a gap. The four-tools sentence is shortened to win back room. No sentence names a corpus topic.
- **The generator's prompt** now asks for every firm rule the stakeholder stated, including what the system must not do, to join related rules within the length limit rather than leave one out, to leave out a rule's number (a digit is `proposal_malformed`), and to cite only a finding that supports the requirement.

### What the rule does not catch

Reworded searches, which are left to the prompt: on the demo run the rule would have caught the sixth and seventh searches only. Repeated `list_documents` and `read_block` calls. A rule that refused a search with the same *results* was rejected: two different searches that find nothing look alike, and a gap needs its own search to cite.

### Not checked on resume

A logged `search_repeated` is not checked against what its prompt showed. The refused query is stored only as a hash of the model's output, so a log forged to hold a refusal of a search that was not a repeat passes, with one tool call fewer.

## The live comparison (owner decisions, 2026-12-26)

- It runs before this change is merged: 6 runs of the old version and 6 of the new, replaying the v0.1 demo's request and answers, with only the scout and the generator live.
- The AI-drafted demo answers may be reused for this comparison only. This extends ADR 0072's one-time exception to ADR 0057, and to nothing else.
- The independent audit is waived for this replay only, and stays due before the next real run.
- The checklist, the pass rule and the results are recorded on issue #208, not here. The change merges as it is only if it meets the pass rule.

## Measured sizes

Characters of 12,000, by code, before at `bdc3f98` and after with this change. The floor is the largest inputs (a 2,000-character request, 8 pairs of 500 and 500) with no tool result. Where results are shown, they are search results: no figure here covers a `list_documents` listing or long `read_block` texts.

| Scout floor under | before | after |
|---|---|---|
| no note | 11,642 | 11,651 |
| the invalid-output note (the longest) | 11,805 | 11,814 |
| the repeat note (new) | | 11,744 |

The scout's system text goes from 1,456 to 1,465 characters; a test holds it to at most 1,475. A test builds a case modelled on a typical interview (a 252-character request, 8 pairs of 166 and 455, six older searches and two full results of five previews) and pins the four sizes after the change. It is constructed and conservative: eight results with one tool call left after a repeat can't occur with a budget of 8. Both results show in full with the repeat note, at 11,971, and with no note, at 11,878 (before: 11,869). Under the invalid-output and provenance notes only one shows, at 12,041 and 12,033 for two, as before (12,032 and 12,024).

The generator's floor with every finding hidden goes from 11,407 to 11,620 (`finding_unknown`) and from 11,423 to 11,636 (`proposal_malformed`), which leaves 364 characters for #188.

**Measured offline by the orchestrator** (2026-12-26, on `bdc3f98`, no model call): the frozen corpus, the demo run's request and eight question and answer pairs, eight topic searches, four older headers and every ordered pair of last two results (56), at the 12,000 cap. Not repeated here: the building worktree has no corpus.

| Scout system text | Its length | Note | Two full results fit | Median | Largest |
|---|---|---|---|---|---|
| Before | 1,456 | none | 56 of 56 | 11,595 | 11,740 |
| After | 1,465 | none | 56 of 56 | 11,604 | 11,749 |
| After | 1,465 | 92 characters (the repeat note has 93) | 56 of 56 | 11,696 | 11,841 |

One search result was 1,556 to 2,123 characters and the longest locator 182. It is one interview: longer questions leave less room, and then one full result shows.

## Consequences

- **Older logs no longer resume or verify** with a build that has this change: the fingerprint differs. For the v0.1 demo log, which is closed and so never resumes, `--verify` passed at commit `a8a4b74` (the owner's run with the real embedder, #184) and aborts `engagement_fingerprint_mismatch:templates` from this change on. Logs from before `scout-tools-v2` already failed before it (ADR 0070, ADR 0071).
- **No test shows better quality.** The tests pin the rule, the wording and the sizes. Whether the scout covers more, or the spec keeps more rules, is what the live comparison is for.
- **The scout may report less evidence than it searches for.** The report prompt shows two results in full, so a wider search does not by itself give more to cite. A gap can cite a search whose results the scout can no longer see, so wider searching could add false gaps (#207, not addressed).
- A refused repeat does not show in the console's or `spec.md`'s "tool calls", which count the calls run.
- Joined requirements may be vaguer, the scout may use all its tool calls more often, and the model may ignore the prompt at low effort.
- Pre-registration section 16: no row (v0.2 is not an evaluation run).

## Independent source (decision rule 11)

For the repeat rule: the BM25 tokeniser the index itself uses, the corpus index the replay runs each logged search against, and the fingerprinted template and cap the prompt is rebuilt with. None of these is read from the log. The earlier queries and their order do come from the log, so the check shows that the log is consistent with the rule, not that it is true.
