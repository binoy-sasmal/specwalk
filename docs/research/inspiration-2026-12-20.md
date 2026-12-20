# What Specwalk can borrow from five discovery and engineering workflows

20 December 2026 · Specwalk `4ccfd66` · Read-only source review

## 1. Summary

**Start with the evidence a reader cannot see.** A requirement can cite a real finding that contradicts it. A contradiction can also disappear from the generator's input when the prompt fills up. Today's spec lists the findings, but a reader must reconstruct those relationships by hand. The first change below needs no new model call.

Ranked by expected value for effort, with source links in section 3.

1. **Show which findings reached the draft.** List every gap and contradiction alongside the requirements citing it. Distinguish omitted from the prompt, shown but uncited, and cited.
2. **Trace each review finding to a test.** Put the finding ID, binding amendment, negative control and reviewed commit together so a replacement worker can resume safely.
3. **Explain why a question matters.** Ask for the costly mistake or the decision it changes before spending another turn on implementation preferences.
4. **Separate explicit exclusions from unknowns.** Keep unanswered questions visible without converting silence into a scope decision.
5. **Report what the experiment could disprove.** Tie one prediction to the measured change and state what remains untested.
6. **Route unresolved decisions by who can settle them.** Keep a stakeholder choice separate from a fact the scout can check or a result the runner can measure.
7. **Check development coverage in both directions.** Find promised behaviours without cases and cases without a stated purpose. Start with invented fixtures.

The [README](../../README.md) defines the shipped demo. Its owner-written retrieval questions are **not a golden eval set**. The [plan, §§7–9 and 14](../plan.md) puts the versioned development set and brief in lean P1a, sealed acceptance in P3 and the eval designer later. The proposals below preserve that separation.

## 2. Per project

### GitHub Spec Kit

The [README][sk] takes principles and a feature request through specification, technical planning, tasks and implementation. The [spec template][ss] pairs prioritized stories with independent tests, scenarios and assumptions. The [task template][st] groups work and checkpoints by story. Test tasks are optional in that template.

[Clarify][sc] scans for missing or partial coverage, ranks by impact and uncertainty, asks one question at a time, saves integrated answers and reports deferrals after a five-question limit. [Analyze][sa] compares the spec, plan and tasks against project principles, reporting uncovered requirements and unmapped work. It allows inferred matches.

**A · Product.** Use explicit IDs for the reverse lookup. Specwalk already checks which finding IDs the generator saw. Keyword overlap would weaken that check. **B · Process.** Reuse the coverage review on the amended plan. Keep mandatory integrity TDD and negative controls under [CLAUDE.md](../../CLAUDE.md).

For example, suppose the scout returned three findings and the [prompt builder](../../src/specwalk/agents/spec_writer.py) fit only the first two. The [renderer](../../src/specwalk/agents/spec_md.py) could add this compact view from existing records.

| Synthetic finding | Shown to generator | Cited by | What a reviewer learns |
|---|---|---|---|
| f1 · contradiction | Yes | R2 | Check whether R2 addresses the conflict. A citation alone cannot settle it. |
| f2 · gap | Yes | None | The draft had access to the gap but left no requirement link. |
| f3 · contradiction | No | None | The prompt limit excluded the finding. Review it before accepting the scope. |

### Matt Pocock's skills

[Grilling][mg] groups questions whose prerequisites are settled, recommends answers and delegates fact-finding. [Grill with docs][mr] adds glossary and ADR work. [To-spec][ms] synthesizes the conversation into stories, implementation and testing decisions, and exclusions. [To-tickets][mt] turns that record into vertical slices with acceptance criteria and blockers. [Code review][mc] separates conformity to standards from fidelity to the originating spec.

**Documentation discrepancy.** The [README][mr] describes a module quiz in its architecture discussion and no interview in its catalogue. [To-spec][ms] rules out a new interview but explicitly checks proposed test boundaries with the user. Plan for that narrow confirmation.

**A.** Ask the stakeholder for decisions and let the scout investigate facts. Preserve the stakeholder's unaided answer before showing evidence or recommendations ([plan §4](../plan.md)). **B.** Specwalk already uses grill, specs, tickets, a glossary and ADRs. Add separate review conclusions for fidelity and integrity to the existing review, with one final verdict.

### Ralph and its PRD generator

The [PRD skill][rp] asks three to five targeted questions with lettered options, then writes a Markdown PRD with goals, small stories, verifiable criteria, non-goals, success metrics and remaining questions. The [converter][rc] orders stories by dependency and initializes their pass flags. The [README][rr] and [worker prompt][rw] describe fresh sessions taking one failing story, checking it, committing and passing context through Git, JSON and a progress log.

**Enforcement gap.** The [README][rr] ties completion to every story passing. The [shell loop][rs] tolerates agent command failures and checks combined output for a completion marker. It can exit successfully on that text alone, without rereading the flags or test results.

**A.** Borrow the distinction between non-goals and unanswered questions. Keep the [checked event log](../../README.md#resume) authoritative. **B.** Borrow the small handoff unit. The [playbook](../orchestration/PLAYBOOK.md) already requires independent review and successful checks on the approved head.

### Wayfinder

The [guide][wg] describes planning across sessions. A destination bounds an index of decisions, imprecise unknowns and exclusions. Precise questions become child issues with blockers. The [skill][ws] distinguishes conversation, prototype, research and prerequisite work. A session claims an available question, records its resolution, links it from the index and revisits newly expressible questions. Human decisions require a live exchange. The [guide][wg] hands a cleared map to specification and warns about verbose interviews and agent-chosen prototypes.

**A.** Treat a scout miss as unresolved in the sample. Only the source owner can confirm a gap ([glossary](../../GLOSSARY.md)). A closed research task cannot supply that approval. **B.** For multi-ticket uncertainties, add dependency links to owner queue #98. Preserve accepted ADRs and link superseding decisions. A second issue hierarchy would duplicate the queue.

### gstack

[Office hours][go] asks about the user's goal, checks prior designs, challenges [premises][gp] and presents alternatives for approval. Its [handoff template][gh] preserves open questions, review concerns and approval status in a design document. The [README][gr] connects that document to plan review, implementation, diff review, browser QA and a PR with check evidence.

The [review experiment][ge] compares review methods on planted bugs, records cost and keeps the frozen primary analysis separate from a sensitivity analysis. It withholds a secondary measure after the judge misses its agreement threshold. The [README][gr] distinguishes tested review modes from a newer default.

**A.** Show the limit of each measured claim next to the result. Specwalk already computes the verdict and excludes the development judge from acceptance ([protocol §§10–11](../pre-registration.md)). **B.** Attach evidence to the exact reviewed revision. A panel's published result does not establish a benefit for Specwalk's reviewer.

## 3. Ideas table

Source links name repository-relative files. A covers discovery and B covers engineering. S means one localized change, M spans a schema or several stages, L crosses evaluation boundaries. Value estimates are judgments.

| Idea | Source | Specwalk component | Axis | Effort | Expected value | Conflicts and safeguards |
|---|---|---|---|---|---|---|
| Reverse finding index | [templates/commands/analyze.md][sa] | `spec_md.py`, `spec_writer.shown` | A | S | High. Exposes hidden contradictions | Code derives links from validated IDs. Never infer support or reveal omitted text to the model. |
| Finding-to-test record | [skills/engineering/code-review/SKILL.md][mc], [README.md][gr] | Playbook steps 2–6, audit handoff | B | S | High. Makes fixes independently checkable | Advisory record only. Missing evidence stays open. Protected edits wait for owner. |
| Decision-linked questions | [templates/commands/clarify.md][sc], [skills/productivity/grilling/SKILL.md][mg] | `interviewer.py`, question events | A | M | High. Preserves scarce turns for risk | Model proposes a topic. Code enforces eight turns and prompt limits. Avoid leading defaults. |
| Explicit exclusions | [skills/prd/SKILL.md][rp] | Interview and spec renderer | A | M | High. Prevents implied commitments | Require an explicit stakeholder response. A model summary cannot approve scope. |
| Prediction and limits | [docs/evals/ship-panel-plain-reads-results.md][ge], [templates/spec-template.md][ss] | `experiment.py`, `spec_md.py` | A | M | Medium. Prevents overclaiming | Demo only. Code tests the prediction with existing counts. No new threshold or candidate search. |
| Route open decisions | [docs/engineering/wayfinder.md][wg], [skills/engineering/wayfinder/SKILL.md][ws] | Open questions and owner queue | A, B | M | Medium. Identifies the next responsible party | Fixed routes grant no access. No autonomous external research or automatic closure. |
| Development coverage report | [templates/commands/analyze.md][sa], [skills/prd/SKILL.md][rp] | P1a development export | A | M | High once cases exist. Exposes missing actions | Synthetic prototype only before seal. Applying to registered evaluation inputs **needs ADR and owner approval**. |
| Compare review methods on planted defects | [docs/evals/ship-panel-plain-reads-results.md][ge] | Milestone audit rehearsal | B | M | Medium. Tests whether extra review pays | Invented diffs only. Keep separate from product scoring and mandatory audit. |

Across all rows, retain model, provider, corpus, threshold and seed pins. Fingerprint changed prompts, schemas and renderers. Abort malformed records and refuse disallowed actions. Keep discussion material out of pre-seal agent work and acceptance material out of builder tools permanently. Any extension to registered inputs, arms, selection, scoring or freeze rules **needs ADR and owner approval** before work starts.

## 4. Ideas to reject

- **Recommended answers accepted by a bare yes** ([Clarify][sc], [Grilling][mg]). This can anchor the very stakeholder judgment the interview needs to elicit independently.
- **Completion by agent declaration** ([ralph.sh][rs]). A transcript fragment cannot prove a test passed, a phase finished or an owner approved.
- **Optional integrity tests** ([task template][st]). A plausible acceptance checklist cannot establish that a malformed record actually aborts.
- **Automatic research branches or deletion of invalidated decisions** ([Wayfinder][ws]). External reads risk exposure. Deletion loses the explanation for a superseded decision.
- **A default review panel** ([gstack results][ge]). Extra calls cost time. First measure incremental defects caught against the existing single review and binding amendment ([ADR 0053](../adr/0053-lighter-review-loop.md)).

## 5. Suggested v0.2 tickets

Each ticket is independent unless a dependency is named. Use synthetic fixtures and the fake provider throughout.

1. **Render a reverse index for risks.** Make overlooked gaps and contradictions visible.  
   Accept when every such finding appears once with its citing requirement IDs or a reason for no citation. Force prompt truncation and verify hidden and ignored findings differ. Replay produces identical bytes and no extra call.
2. **Carry review findings through the amendment and fix.** Give the reviewer a short evidence record.  
   Accept when a worked ticket links each blocker to its disposition, failing control, passing test and reviewed SHA. A changed head invalidates the verdict. Preserve ADR 0053's full-review triggers and owner-only protected paths.
3. **Record the decision behind each interview question.** Show a short neutral reason for asking.  
   Accept when an invented costly-error question survives interruption unchanged, an unknown topic fails validation, and an unanswered topic stays open at the existing limit. No additional call on redisplay.
4. **Distinguish exclusions, unresolved facts and pending choices.** Give each open item a route.  
   Accept when an explicit exclusion links to its answer, silence leaves the choice pending, and an unsuccessful search cannot confirm a gap. Render unknowns without creating external tickets.
5. **Record a prediction before measuring the candidate.** Make a failed expectation visible.  
   Accept when code compares a typed prediction with both recorded hit counts, preserves the existing verdict and rejects a prediction logged after measurement. An unchanged result can refute a predicted gain. Larger top-k cannot establish answer quality.
6. **Prototype a development coverage check.** Exercise the planned export without changing evaluation.  
   Accept when an invented promise with no case and a case with no linked purpose are both reported. Distinguish answer, decline, clarify and refer. Reject unknown origins and duplicate IDs. No real loaders, scoring or reserve access.

## 6. Not checked

This was static inspection of public branch snapshots, some cached at different dates. I did not verify installed skill versions, run outside tools, reproduce benchmark results or test live integrations. I could read gstack's results but could not retrieve its linked [preregistration][gpre] or [contract executable][gc]. I did not inspect protected data, demo questions or live engagements. The rankings estimate likely benefit, with no measured Specwalk uplift.

[sk]: https://github.com/github/spec-kit/blob/main/README.md
[sc]: https://github.com/github/spec-kit/blob/main/templates/commands/clarify.md
[sa]: https://github.com/github/spec-kit/blob/main/templates/commands/analyze.md
[ss]: https://github.com/github/spec-kit/blob/main/templates/spec-template.md
[st]: https://github.com/github/spec-kit/blob/main/templates/tasks-template.md
[mr]: https://github.com/mattpocock/skills/blob/main/README.md
[mg]: https://github.com/mattpocock/skills/blob/main/skills/productivity/grilling/SKILL.md
[ms]: https://github.com/mattpocock/skills/blob/main/skills/engineering/to-spec/SKILL.md
[mt]: https://github.com/mattpocock/skills/blob/main/skills/engineering/to-tickets/SKILL.md
[mc]: https://github.com/mattpocock/skills/blob/main/skills/engineering/code-review/SKILL.md
[rr]: https://github.com/snarktank/ralph/blob/main/README.md
[rp]: https://github.com/snarktank/ralph/blob/main/skills/prd/SKILL.md
[rc]: https://github.com/snarktank/ralph/blob/main/skills/ralph/SKILL.md
[rw]: https://github.com/snarktank/ralph/blob/main/prompt.md
[rs]: https://github.com/snarktank/ralph/blob/main/ralph.sh
[wg]: https://github.com/mattpocock/skills/blob/main/docs/engineering/wayfinder.md
[ws]: https://github.com/mattpocock/skills/blob/main/skills/engineering/wayfinder/SKILL.md
[go]: https://github.com/garrytan/gstack/blob/main/office-hours/SKILL.md
[gp]: https://github.com/garrytan/gstack/blob/main/office-hours/sections/premises.md
[gh]: https://github.com/garrytan/gstack/blob/main/office-hours/sections/design-and-handoff.md
[gr]: https://github.com/garrytan/gstack/blob/main/README.md
[ge]: https://github.com/garrytan/gstack/blob/main/docs/evals/ship-panel-plain-reads-results.md
[gpre]: https://github.com/garrytan/gstack/blob/main/docs/evals/ship-panel-plain-reads-prereg.md
[gc]: https://github.com/garrytan/gstack/blob/main/bin/gstack-skill-contract
