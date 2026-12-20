# Specwalk research round 2 — What aggregate checks miss

20 December 2026 · Specwalk `875dbbe` · Static review

## 1. Summary

**Start with paired retrieval outcomes.** Suppose a fusion change fixes two demo questions and breaks two others. The verdict correctly says `unchanged`, but the reader cannot see the trade. A replay that swaps which questions hit could also match every recorded count. [ADR 0055](../adr/0055-v01-retrieval-experiment.md) defines the measure and [ADR 0061](../adr/0061-v01-reaudit2-fixes-e-remeasure-canonical-fingerprint-partial-clone.md) specifies the replay comparison.

Ranked by expected value for effort, with evidence in §3.

1. Show gains, losses and ties. Bind replay to the ordered question outcomes.
2. Turn each important requirement into a small family of expected behaviours, including changes that should leave the action alone.
3. Distinguish an available citation from a reviewed claim. Expose requirements still awaiting support checks.
4. Save the stakeholder’s first answer before revealing conflicting evidence. Preserve later revisions separately.
5. Test three distinct failures separately — exposure, impossible success and erroneous decline.
6. Make label-only edits visible in a development-set version comparison.
7. Spend scarce interview turns on questions whose possible answers lead to different decisions.
8. Check for log truncation against an independently retained head when handing off a run.

The [demo](../../README.md#limitations) has owner-written retrieval questions. The [plan §§7–9, 14](../plan.md) calls for a versioned development set and separate sealed acceptance. These proposals estimate engineering value. None establishes a performance gain.

## 2. Candidates

### Area 1 — Golden eval sets

| Name and link | Type | Decision | Reason |
|---|---|---|---|
| [CheckList][cl] | Paper | Pick | Its test matrix makes behavioural omissions visible. |
| [LangSmith][ls] | Docs | Pick | Version history distinguishes label repairs from new cases. |
| [BIG-bench][bb] | Project | Pick | Its canary experiment states exactly what a negative result misses. |
| [LiveBench §2.7](https://arxiv.org/pdf/2406.19314) | Paper | Skip | Fresh monthly material addresses exposure, but rolling updates conflict with a fixed window. |
| [Lee et al.](https://aclanthology.org/2022.acl-long.577/) | Paper | Skip | Train–validation text overlap is a different target from compatible information needs. |

### Area 2 — Retrieval experiments

| Name and link | Type | Decision | Reason |
|---|---|---|---|
| [PyTerrier][pt] | Docs | Pick | Connects per-query measurements to baseline comparisons and saved results. |
| [Card et al.][power] | Paper | Pick | Explains why disagreement counts matter to statistical power. |
| [ir_measures](https://github.com/terrierteam/ir_measures/blob/main/docs/getting-started.rst) | Project | Skip | Per-topic iteration overlaps the selected experiment interface. |
| [ranx](https://github.com/AmenRa/ranx) | Project | Skip | Broader ranking comparison and fusion tooling adds little to one typed change. |

### Area 3 — Provenance and replay

| Name and link | Type | Decision | Reason |
|---|---|---|---|
| [Certificate Transparency][ct] | Docs | Pick | A prior log head addresses a documented integrity gap. |
| [Inspect AI][ia] | Docs | Pick | Shows where to check permissions against executable arguments. |
| [ALCE][al] | Paper | Pick | Separates statement support from the relevance of each citation. |
| [Temporal Python](https://docs.temporal.io/develop/python/best-practices/testing-suite) | Docs | Skip | Workflow-history replay alone would leave the independent measurement check to Specwalk. |
| [LangGraph](https://github.com/langchain-ai/langgraphjs/blob/main/docs/docs/concepts/time-travel.md) | Docs | Skip | Checkpoint exploration is lower priority than verifying a completed prefix. |

### Area 4 — Elicitation

| Name and link | Type | Decision | Reason |
|---|---|---|---|
| [Rao and Daumé][ev] | Paper | Pick | Values clarification through possible answers and their usefulness. |
| [Buçinca et al.][bias] | Paper | Pick | Provides an explicit unaided-then-assisted decision procedure. |
| [LLMREI §III.B](https://arxiv.org/pdf/2507.02564) | Paper | Skip | Structured follow-up pathways help phrasing, but leave the decision to spend a turn open. |
| [Qulac](https://github.com/aliannejadi/qulac) | Project | Skip | Query facets help disambiguate search intent. Owner authority is the harder issue here. |

Repository context only, from cached snapshots. [BIG-bench](https://github.com/google/BIG-bench) showed 3.2k stars, Apache-2.0 and archival on 17 April 2026. [PyTerrier](https://github.com/terrier-org/pyterrier) showed 512 stars, MPL-2.0 and [release 1.1.2](https://github.com/terrier-org/pyterrier/releases). [Inspect](https://github.com/UKGovernmentBEIS/inspect_ai) showed 3.6k stars, MIT and [tool-event fixes](https://inspect.aisi.org.uk/CHANGELOG). These did not affect ranking.

## 3. Per pick

### 1A. CheckList — build related cases

[§§2.1–2.2][cl] cross capabilities with minimum functionality, invariance under harmless edits and expected directional changes. For each requirement revision, have a reviewer specify the action, supporting source span or rationale, origin, flags and relation to a parent case. Code checks links and lists uncovered applicable cells. An empty cell needs review, never an invented label.

For an invented export policy, answer a documented format question, retain that action after paraphrase, clarify when two editions differ and the edition is missing, and refer an exception reserved for an administrator. Decline only where the truth is established and a recorded complete search finds no documentation. A documented limitation can itself answer the question. Specwalk’s [glossary](../../GLOSSARY.md#expected-behaviour-and-labels) already separates flags, actions and uncertainty. Related variants add coverage without becoming independent pool groups.

### 1B. LangSmith — make revisions inspectable

[“Create a new version of a dataset”, “Tag a version” and “Use `list_examples`”][ls] describe example mutations creating versions, read-only historical views and selecting versions by tag or time. Borrow the view locally. Compare stable IDs and canonical digests over content, label, evidence, requirement revision and origin. Show added, removed and changed counts, including relabels with identical question text. Bind both runs to one digest. A repaired case starts a new comparison of both configurations, as [plan §14](../plan.md) already requires.

Specwalk has stronger split constraints. [Protocol §§7–9](../pre-registration.md) reserve before tuning, combine exact, MinHash and semantic matching, require group-wide compatibility, quarantine reserve crossings and remove a holdout group on any development match. Test an unknown-platform bridge and a match through a nonrepresentative. Follow §8’s tuning-before-judgeability order where the plan’s P0 table differs. No extra pre-seal tracing.

### 1C. BIG-bench — distinguish exposure tests

[`bigbench/benchmark_tasks/training_on_test_set/README.md`, “Canary GUID”, “Git commit hash” and “Limitations and future work”][bb] compare model likelihoods for repository markers against controls. Copied material can lose the marker. A clean result cannot certify absence of memorisation.

Use invented markers locally to detect leakage into output, caches or traces. Separately, a harness that credits an impossible retrieval is broken. A valid decline must still pass its own fixture. [Plan §9](../plan.md) already distinguishes these. [Protocol §§9–11](../pre-registration.md) also separate question and reference keys, bind ciphertext hashes to a manifest and lock blinded predictions before labelling. Hashes check artifact identity. They cannot establish who saw plaintext. Keep the temporal cutoff and checkpoint provenance gate.

### 2A. PyTerrier — compare the same questions

[Running Experiments → API → `Experiment`][pt] exposes per-query scores, improved/degraded counts, baseline significance tests and saved-run reuse. [`pyterrier/_evaluation/_experiment.py`, `Experiment`, lines 480–509][ptc] retains other systems’ rows in existing summaries. Never infer comparison membership from a directory.

**Snapshot discrepancy.** The [API’s `baseline` entry][pt] accepts lists and system names. The [linked source, lines 350–367][ptc] rejects a string for list-based systems and casts a supplied baseline to a single integer for validation. Snapshots may differ in age. Avoid assuming parity across releases.

Specwalk already checks one changed leaf and fingerprints each retrieval configuration. Bind the pair to the same question digest and invariant settings, rebuild derived indexes independently, and compare ordered hit bits before aggregation. Keep the digest internal. Report both-hit, gained, lost and neither. Increasing k expands the search allowance and cannot lose a hit here. It cannot demonstrate better ordering or answer quality.

### 2B. Card et al. — show how little moved

[“With Little Power Comes Great Responsibility”, §§2–3, Table 1][power] describes prospective power simulation and McNemar’s paired accuracy test, which uses discordant pairs. With four gains and zero losses the exact two-sided probability under independent fair directions is 2 × (1/2)⁴ = 0.125. Extra ties do not change that conditional calculation.

This illustration assumes exchangeable win/loss directions under the null. Larger k violates that premise by construction. Selected demo questions also lack a population sampling claim. Report counts only. [Protocol §§3, 8](../pre-registration.md) already define group gates and promise thresholds. Passing a gate gives no guarantee of power for a particular effect. Never extend the window or turn a p-value into a deployment rule.

### 3A. Certificate Transparency — retain a prior head

[RFC 9162 §§4.9–4.10][ct] bind tree size, time and root in a signed tree head. [§2.1.4](https://www.rfc-editor.org/rfc/rfc9162.html#section-2.1.4) defines consistency proofs between versions. Adapt only the checkpoint principle. At handoff retain the engagement ID, sequence and chain head independently of SQLite. Verify the chain through that sequence before trusting a later suffix. A missing required receipt aborts verification.

Specwalk already folds state and checks tool results, prompt decisions and open-run measurements on [resume](../../README.md#resume). A receipt addresses the [undetected suffix deletion](../../GLOSSARY.md#agents) that those checks miss. It protects only the witnessed prefix. Rewriting both copies or losing an unwitnessed tail remains possible. A neighbouring writable file offers no independent assurance.

### 3B. Inspect AI — approve the executable request

[Tool Approval → Auto Approver][ia] rejects unhandled calls in approval mode and describes native argument conversion, defaults and execution from approved JSON. Bridged calls have different guarantees. [Tasks → Task Options](https://inspect.aisi.org.uk/tasks) exposes per-sample message, token, time and cost limits.

Specwalk already charges before model calls and limits scout tools in code ([README](../../README.md#architecture)). For future tools, validate the fully expanded request against role, phase and source permissions, then execute that identical value. Bind the policy revision to replay. Recompute the decision and result digest from authorised inputs without spending again. Count retries separately from logical calls. A character cap cannot certify token cost.

### 3C. ALCE — inspect support in both directions

[§3.3, Figure 3][al] tests joint support for each statement and checks individual citations for relevance using entailment models. Specwalk already verifies that a locator was returned and a cited finding reached the draft ([glossary](../../GLOSSARY.md#agents)). Neither establishes support.

Split a compound requirement into reviewable claims. Show the complete cited set for each, then ask which links contribute. Two passages can jointly support one claim. Preserve a reviewer’s disputed or unchecked status against the exact revision. Code renders counts and never promotes a valid ID or model opinion to verified fact.

### 4A. Rao and Daumé — ask what would change

[§2, equation 1 and §2.3][ev] rank clarification questions by weighting the utility of an updated post by possible answer probabilities. Adapt the decision structure without inventing calibrated probabilities. Have the model propose a pending decision ID and possible consequences. Code checks distinct allowed outcomes and an eligible respondent. Prefer unresolved costly errors, break ties by stable ID and leave unknowns open.

The [plan §§4–5](../plan.md) already asks for consequential questions. Route a scope choice to the decision owner, a documentation claim to the scout and a gap confirmation to the source owner. Do not spend one of eight questions asking a stakeholder to predict a measurable retrieval result.

### 4B. Buçinca et al. — separate initial and revised choices

[§3.2.2, “Update”][bias] requires an initial unaided choice, then reveals advice and permits revision. [§3.1][bias] describes a food-choice task. Transfer the sequence only. It gives no estimate of anchoring in requirements interviews.

The demo interviews before scouting and skips resolution ([README](../../README.md#architecture)). When resolution arrives, append an initial answer or explicit unknown, an evidence-shown event with finding IDs, then a linked revision or confirmation. Keep recommendations out of the first prompt. A changed answer records a revision. It cannot establish undue influence, especially with simulators.

## 4. Ideas table

S means a local change, M crosses components and L crosses a trust boundary. For every row, models may propose only. Code validates, rejects forbidden actions, aborts malformed inputs and writes every number. Preserve pinned models, providers, corpus, thresholds and seeds. Fingerprint changed contracts. No reserve or holdout access. Any use affecting registered inputs, arms, selection, scoring or freeze rules **needs ADR and owner approval**, including promotion of a synthetic prototype.

| Idea | Source | Specwalk component | Area | Effort | Expected value | Conflicts and safeguards |
|---|---|---|---|---|---|---|
| Paired counts and outcome digest | [PyTerrier][pt], [Card][power] | Demo diagnostics, resume, renderer | 2 | M | High, catches offsetting changes | Keep verdict and k unchanged. No inference. |
| Requirement families | [CheckList][cl] | Synthetic development export | 1 | M | High, finds missing actions | Changing registered inputs **needs ADR and owner approval**. |
| Claim review | [ALCE][al] | Spec renderer, review record | 3 | M | High, surfaces unsupported claims | Review only. No model scoring. |
| Unaided answer gate | [Update][bias] | Resolution fold | 4 | M | High, preserves initial view | Changing comparison arms **needs ADR and owner approval**. |
| Separate leak and harness controls | [BIG-bench][bb] | Synthetic integrity tests | 1 | S | High, diagnoses false passes | Never insert markers into real cases. |
| Version diff | [LangSmith][ls] | P1a comparison manifest | 1 | M | High, catches label drift | Registered use **needs ADR and owner approval**. |
| Decision branches | [EVPI][ev] | Interview proposal validator | 4 | M | Medium, saves turns | Registered selection **needs ADR and owner approval**. |
| Independent receipt | [RFC 9162][ct] | Log verifier, handoff | 3 | L | High if custody is independent | No automatic publication or acceptance metadata. |
| Expanded argument check | [Inspect][ia] | Tool dispatcher and replay | 3 | M | Medium, prevents permission drift | Deny unhandled tools. Preserve caps. |

## 5. Ideas to reject

- **Rolling acceptance refresh** ([LiveBench §2.7](https://arxiv.org/pdf/2406.19314)). Replenishing a shortfall defeats the fixed insufficient-sample outcome.
- **Likelihood probes as clearance** ([BIG-bench][bb]). Marker absence cannot resolve training exposure. Additional model calls buy no permission to relax the guard.
- **Saved results selected by name or automatic significance stars** ([PyTerrier][pt]). Names omit execution identity and the demo lacks a defensible sampling design.
- **Automatic entailment verdicts** ([ALCE][al]). They introduce another model and bypass human adjudication. Keep the planned semantic checker experiment separate.
- **A full transparency service** ([RFC 9162][ct]). For small local logs, checking a retained prefix is simpler than operating proof infrastructure.

## 6. Overlap with round 1

[Round 1 §§1, 4–5](inspiration-2026-12-20.md) proposed reverse links, neutral questions and falsifiable predictions. [CheckList][cl] adds relationships between cases. [ALCE][al] extends the reverse index from visibility to support review. [EVPI][ev] gives the question’s stated purpose a test, while [Update][bias] reinforces the rejection of recommended initial answers. [Card][power] adds a limit to the prediction ticket. A correct directional prediction may still tell us little. The receipt addresses lost history independently of the earlier review-to-test record.

## 7. Suggested v0.2 tickets

Use invented `syn-` fixtures and a fake provider. Start each integrity change with a failing negative control. Keep prototypes disconnected from registered loaders and runners.

1. **Detect equal-total replay drift.** For baseline 1100 and candidate 1010, render one of each paired outcome and preserve `unchanged`. Substituting 1001 on replay must abort before a call. Reject duplicate or missing IDs.
2. **Check behavioural coverage and versions.** Exercise all four actions, one invariant paraphrase and an orphan requirement. A label-only edit changes the digest and blocks pairing. Reordering canonical records does not. Reject an unknown origin.
3. **Expose unchecked support.** Give two claims the same valid finding, with one disputed. Preserve distinct statuses, invalidate review after an evidence edit and reproduce identical output on replay.
4. **Separate three integrity controls.** Detect a planted sentinel in a fake cache without echoing it. Fail an impossible success. Accept an independently labelled valid decline. Removing the leak clears only the first alarm.
5. **Protect the unaided choice.** Reject a reveal before an answer, resume after reveal without a second charge and retain both choices. A fact-only branch routes to the scout. Identical consequences spend no stakeholder turn.
6. **Verify a witnessed prefix offline.** With a separately supplied synthetic receipt, accept an intact extension, reject truncation before the receipt and detect a recomputed chain with a changed prefix. Label the remaining suffix unwitnessed.

## 8. Not checked

Static public snapshots only. No paywall blocked a pick. The standalone Inspect limits URL and raw BIG-bench paper source were unavailable. I used the task options and task README instead. I could not verify recent commit dates across repositories or match all documentation to exact builds. I ran no external code, benchmark or model call and examined no protected material or demo question text. Independent receipt custody, real hardware drift and effects on human decisions remain untested.

[cl]: https://aclanthology.org/2020.acl-main.442.pdf
[ls]: https://docs.langchain.com/langsmith/manage-datasets
[bb]: https://github.com/google/BIG-bench/blob/main/bigbench/benchmark_tasks/training_on_test_set/README.md
[pt]: https://pyterrier.readthedocs.io/en/latest/experiments.html
[ptc]: https://pyterrier.readthedocs.io/en/latest/_modules/pyterrier/_evaluation/_experiment.html
[power]: https://aclanthology.org/2020.emnlp-main.745.pdf
[ct]: https://www.rfc-editor.org/rfc/rfc9162.html#section-4.9
[ia]: https://inspect.aisi.org.uk/approval.html
[al]: https://aclanthology.org/2023.emnlp-main.398.pdf
[ev]: https://aclanthology.org/P18-1255.pdf
[bias]: https://arxiv.org/pdf/2102.09692
