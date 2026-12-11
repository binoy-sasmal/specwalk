# Specwalk pre-registration: Renovate reference case (v3)

*Status: **DRAFT**. Revised after two independent audit rounds. Committed in **two stages** (section 9): stage A before any data is collected, stage B before the holdout is collected. After stage A, the only values that may be added without a deviation entry are the stage B values named in section 7. Every other change goes into the deviation log (section 16).*

*Companion to the Specwalk plan (`docs/plan.md`, v3.7). Author inputs were provided on 2026-12-05. Items still marked **[AUTHOR, stage B]** or **[AUTHOR, before P3]** are filled in later, as the protocol specifies.*

---

## 1. Purpose and scope of the claim

This document fixes in advance how the reference case is collected, sealed, predicted, labelled and scored. The author builds and evaluates alone, so committing these rules before the author has inspected any case-level holdout content is the main protection against fitting the rules to the results.

**What the results can and can't claim:**
- They describe **novel information needs in observable "Request Help" discussions where a Renovate core maintainer wrote and accepted the answer**. They don't estimate coverage across all Renovate help requests.
- With about 25 primary cases, each case moves a proportion by about four percentage points. Even zero costly errors in 25 cases leaves a one-sided 95% upper bound of about 11%. Results are a **descriptive case study**, not a precise safety estimate.
- Solo custody makes the procedure auditable. It can't prove the author never looked.

## 2. What was known when these rules were written

- **Project selection** used aggregate counts from an exploration session. The predicate there: question created in the window; the accepted answer written **and** marked accepted before the window closed; answer author and accepter both on the core-maintainer roster (they **may be different people**). The results were 77 before / 65 after with a 1 June 2026 cutoff, and 101 / 41 with a 1 August 2026 cutoff. These are **pre-filtering** counts; the final deduplicated, version-and-platform-resolvable totals are unknown.
- The exploration inspected the roster file at the cutoff commit, issue-template routing, docs folder layout, release tags and licences. It queried discussion **metadata only** (timestamps, category, account logins); no titles, bodies or answers were requested.
- **Renovate PR #43679** (clarifying `local>` preset syntax; opened 29 May 2026, merged 1 June 2026 at 08:41 UTC, after the cutoff) is known to the author. It is **kept out of** prompts, examples, retrieval, test selection and label adjudication. Any comparison with it happens only after primary scoring.
- **Author attestation (2026-12-05):** "I have not read any Renovate discussion created on or after 2026-06-01, and I had not read the Renovate documentation when I confirmed section 3." 

## 3. The owner decision and decision rule

**Confirmed by the author on 2026-12-05, before reading the Renovate documentation.**

- **Decision:** whether to offer a docs assistant answering Renovate configuration and behaviour questions from the published docs, for users who state their **Renovate version and platform**.
- **Outcomes:** build (broad promise) / scoped pilot (named question types only) / don't build.
- **Costly error (scorable definition):** an answer that recommends a configuration or states a behaviour that is **wrong for the stated version and platform**, presented without hedging or a referral. A wrong option name, wrong semantics, or advice only valid for another version all count.
- **Question types (fixed now):**
  1. option semantics and configuration syntax;
  2. presets and config inheritance;
  3. platform- or host-specific behaviour;
  4. package-manager- or datasource-specific behaviour;
  5. scheduling, grouping, automerge and PR behaviour;
  6. troubleshooting from logs or errors;
  7. other.
  Each case gets exactly one type, assigned during labelling (development) or before reveal (holdout). A **major type** has at least 5 primary groups in the non-reserved development pool.
- **Metrics** (primary stratum, section 6):
  - *Success rate* = successes (section 13) ÷ all judgeable primary cases, **including** terminal failures (which are not successes).
  - *Costly-error rate* = cases with a costly error ÷ all judgeable primary cases, including terminal failures (which can't be costly errors but stay in the denominator).
  - *Undeterminable* cases (section 12) are excluded from both numerators and denominators and always reported with their count.
- **Two decisions at two points:**
  - **Preliminary (P0):** from the 20 hand-traced development cases (section 8), recorded in writing: which question types look answerable from the frozen docs. This picks the first experiment; it isn't the formal decision.
  - **Formal (P3 freeze):** the decision rule is applied to the **frozen discovery-informed RAG system's outputs on the non-reserved development pool**, scored with this rubric, before any holdout prediction exists.
- **Decision rule:** a major type enters the promise if its development success rate is **≥ 70%** and its costly-error rate is **≤ 5%**. The decision is build if all major types qualify, a scoped pilot if some do, and don't build if none do.
- **What the holdout can do:** it **confirms** a promised type if that type reaches both thresholds (≥ 70% success, ≤ 5% costly errors) on the holdout. With only a handful of holdout cases per type, ≤ 5% means in practice **zero** costly errors per promised type; this strictness is intended. It **overturns** a promised type (narrower scope or don't build) if it falls below either. A promised type with **zero judgeable holdout cases** is reported as **unconfirmed** and stays provisional. The holdout never widens the scope.
- These are the author's judgements, reported as such.

## 4. Sources and identities

| Item | Pinned as |
|---|---|
| Repository | `renovatebot/renovate`, by **repository node ID** (recorded at stage A) |
| Category | "Request Help", by **category node ID** (recorded at stage A) |
| Roster | Core maintainers in `docs/usage/about-us.md` at the cutoff commit, recorded as **GitHub account IDs** (not logins, which can change). Applied to both windows. |
| Bots | Excluded if the actor type is `Bot`, the login ends in `[bot]`, or the account is on a fixed list. The list is produced by the stage A setup script (all accounts of type `Bot` among development-window actors, plus any account the roster file or repository describes as automation) and committed before collection results are used. |
| Deleted accounts | Shown as `ghost` or null: the case is excluded and counted. |
| Corpus | **Authoritative commit SHA:** the last commit on the default branch with a committer date before 2026-06-01T00:00:00Z. The exploration found `6f9411c7d48238544861baca9b6b484d73899b39`. The script recomputes it and **stops on mismatch**. Generated reference docs are built from that commit using its own lockfile and pinned build tooling, so no later guidance can enter. |

## 5. Population and time policy

**Windows** (half-open, UTC):
- Development: [2025-12-01T00:00:00Z, 2026-06-01T00:00:00Z)
- Holdout: [2026-06-01T00:00:00Z, 2026-12-05T00:00:00Z)

**Population:** discussions **observable at a recorded extraction time** in the pinned repository and category. Historical states (earlier categories, earlier accepted answers, deleted discussions) can't be reconstructed and aren't claimed.

**A discussion is eligible if all of these hold:**
1. Created within the window, and currently in the pinned category.
2. It has a currently chosen answer, written **and** chosen before the window's end.
3. The answer's author and the account that chose it are both on the roster. They may be different roster members.
4. The question's author is not on the roster, not a bot and not deleted.

**One time rule for all text used:** the question title, question body, accepted answer and any reply used for personas or labels must be **created before the window's end** and show **no edit after it** (`lastEditedAt` absent or before the end). Text failing either test, or whose state can't be read, is excluded from that use, and the case is excluded if the question or the accepted answer is affected. This applies to both windows.

**Exclusions are counted only for reasons observable at extraction time:**
- no current chosen answer;
- answer created or chosen at or after the window's end;
- answer author or chooser not on the roster;
- question author on the roster, a bot, or deleted;
- question or accepted answer created or edited at or after the window's end, or edit state unreadable;
- currently locked with reason spam or off-topic;
- null actor or missing timestamp.

Past states that can't be observed (earlier categories, earlier or unmarked answers, deleted or transferred discussions) aren't counted or claimed. A missing current answer is recorded only as "no current answer".

## 6. Version and platform

- **Parser:** the version comes only from the form's version field. The first three-part number is used; prereleases and tags are excluded; multiple conflicting versions make the case "version-unknown". The platform comes from the form's platform field, normalised to a fixed list: the platform module names present in the repository at the cutoff commit (`lib/modules/platform/`), lowercased, with hosted and self-hosted variants of the same platform mapped to one name (e.g. GitHub.com and GitHub Enterprise → `github`). The stage A setup script generates the list and its alias table, which are committed before collection results are used. Anything else becomes "platform-unknown".
- **Existence check:** the version must exist as a release tag created before the cutoff. Otherwise the case is "version-unknown" (or "post-cutoff version" if the tag exists but is later).
- **Strata:**
  - *Primary:* version and platform both resolved. Used for the promise, the minimum count and the decision rule.
  - *Version-unknown*, *platform-unknown*, *post-cutoff version:* reported separately, never dropped silently.
- An existing old version doesn't guarantee the cutoff docs describe it. Whether the docs cover it is decided in labelling (section 12).

## 7. Duplicates, information needs and the P1a reserve

1. **Seed (fixed now):** the first 16 hex characters of SHA-256 of the string `renovate-prereg-v2|` followed by the authoritative corpus SHA.
2. **P1a reserve, before any tuning or inspection:** a development discussion is reserved if SHA-256(seed + discussion node ID), taken modulo 5, equals 0 (about 20%). Reserved cases are never inspected until P1a.
3. **Input text:** only what the asker could see: title and question body. No answers, acceptance cues or labels.
4. **Normalisation:** Unicode NFKC, lowercase, whitespace collapsed; code blocks and logs kept with markers.
5. **Detection:** exact match; MinHash near-duplicates; semantic duplicates with the pinned embedding model (section 10).
6. **Compatibility:** two cases are compatible only if, whenever both are known, they have the **same platform** and the **same major and minor version**.
7. **Grouping (group-wide compatibility):**
   - First, cases with known version and platform are grouped. A case joins a group only if it is similar to at least one member **and compatible with every member**; otherwise it starts a new group.
   - Then cases with unknown version or platform are processed in creation order. Each joins the single most similar group it is compatible with, or stays alone. Unknown cases never merge two groups, so they can't bridge incompatible groups.
   - Ties are broken by earliest creation time, then node ID.
   - **Representative:** the earliest primary-stratum member, or the earliest member if none is primary. A group counts towards the primary gate only if its representative is primary.
8. **Across boundaries:** a whole holdout group is removed if any member matches any development member, including the reserve. A development group that crosses the reserve boundary is quarantined and excluded from both sides.
9. **Tuning (stage A, on non-reserved development data only):**
   - **Candidate pairs (fixed now):** all non-reserved development pairs are scored with both similarity measures. 100 pairs are drawn by the seed: 20 from each quintile of the maximum of the two similarity scores.
   - The author labels each pair as "same information need under compatible conditions" or not, seeing only asker-visible text.
   - **Joint threshold choice:** evaluate every combination of MinHash threshold and cosine threshold on a grid of 0.05 steps; choose the combination with the highest F1. Ties go to the higher MinHash threshold, then the higher cosine threshold.
10. **[AUTHOR, stage B]** Record the chosen MinHash threshold and cosine threshold. These are the only stage B values.

## 8. Sample-size gates

- **Order in stage A:** P1a reserve → duplicate tuning → grouping of the non-reserved pool → development minimum → judgeability sample.
- **Development minimum:** at least **40 primary groups** in the non-reserved development pool, after grouping. If fewer, the case is stopped and the result reported before any holdout collection.
- **Development judgeability gate:** the representatives of **20** non-reserved development groups (selected by the seed) are traced by hand through the frozen docs. The gate passes if at least **10** are judgeable (section 12). If not, stop before holdout collection. **This is the only tracing allowed before the holdout is sealed.**
- **Holdout minimum:** at least **25 primary groups** after all filtering.
- **No extension:** the holdout end date is fixed. If fewer than 25 primary groups survive, the published outcome is "insufficient sample", reported with the counts. Switching to FastAPI needs a new pre-registration before its own collection, and the failed Renovate gate is published.

## 9. Collection, sealing and publication

**Stage A**
1. Commit this file with everything complete except the section 7 thresholds. Trigger a **public CI run** that records the commit hash, so the commit time can be checked independently.
2. Collect the **development window only**, by a date-safe method: GitHub's discussion search with a server-side creation-date range, split by month so no query exceeds the result cap, with a completeness check against the counts. Holdout-window text is never fetched in this stage.
3. Run the gates and the tuning (sections 7–8).

**Stage B**, all before holdout collection:
4. **Collector demonstrated** on development data and on synthetic boundary cases: edits, answer replacement, transfers, duplicate pages, partial GraphQL errors, boundary timestamps, retries and resume. The exact query, pagination, ordering, null handling and failure policy are committed. Only a complete extraction is sealed.
5. **Deduplication implementation committed:** input fields, shingle size, MinHash seed and signature size, embedding revision and digest, pooling, truncation, clustering and tie-break, tuning results and split manifest. Tested on a synthetic chain where A matches B and B matches C across the cutoff.
6. **Isolation tested** with synthetic sentinel questions: stdout, stderr, exceptions, CI artifacts, logs, traces, caches, vector stores, temp files and git history must not leak them. Shared caches and telemetry are disabled for collection and acceptance.
7. Commit the section 7 values; trigger a second public CI run.
8. Collect the holdout **once**. Write two encrypted artifacts with **separate keys**:
   - `questions.enc`: opaque case IDs and asker-visible fields only;
   - `references.enc`: accepted answers, answer metadata and group membership. It is **immutable** once sealed; labels go into a separate `labels.enc` (section 12).
   Both contain a canonical record manifest, so an authorised auditor can later verify membership and the pairing between questions and references.
9. A manifest binds the protocol commit, script, dependency lock, corpus SHA, query, extraction times, counts and ciphertext hashes. It's committed and referenced by a public CI run.

**Published before predictions and labels are locked:** only whether the 25-group gate passed, the total eligible count, and the manifest hashes. Per-stratum counts, exclusions, discussion IDs and URLs are published only **after** labels are locked, because they reveal composition and could lead the builder to cases.

**Incident rule (objective):** any holdout case whose question text, accepted answer or label was displayed to the author, or given to any agent that proposes or changes the build, before the labels are locked is **excluded** and logged with the date. If exclusions take the primary count below 25, the outcome is "insufficient sample". If more than 20% of holdout cases are excluded under this rule, the acceptance claim is withdrawn and the reason published.

## 10. Models

| Role | Model | Rules |
|---|---|---|
| **Generator** (all scored runs) | `gpt-oss-120b` | Training cutoff June 2024. The **served checkpoint** must have documented provenance: no later fine-tunes, adapters or distillation of unknown date. Unknown provenance is rejected. |
| Generator provider for frozen runs | **[AUTHOR, before P3]** | Chosen from development runs only (cost, availability, revision stability), by the P3 freeze at the latest. Recorded in the freeze artifact before any acceptance prediction. Automatic routing and fallback disabled. |
| Generator settings | Reasoning effort **low** (fixed now); temperature, maximum output tokens, top-k, context limits chosen from development runs and frozen at P3 | — |
| Agents | `gpt-oss-120b` in development | Never receive holdout data; their role is to propose the build from development data. |
| Stakeholder simulator | DeepSeek (pinned name) | Development and regression only. |
| Development judge | DeepSeek (pinned name) | **Excluded from acceptance labelling and scoring.** |
| Embedding model | **`BAAI/bge-base-en-v1.5`** (fixed now). Used for duplicate detection in stage A and for retrieval later. | Local. The stage A setup step records the Hugging Face commit revision and the SHA-256 digest of the weight files on first download; these are committed **before any tuning**, and any later change is a deviation. |
| Reranker | Pinned at P0.5 | Local. |

- **Generator-change rule:** a generator whose training data extends to 2026-06-01 or later can't be scored on this holdout; the harness enforces this. A different generator chosen **after** acceptance results needs fresh cases for any new claim, whatever its cutoff.
- **Handover changes (P4):** if the coding agent's build differs materially from the frozen build, any new acceptance claim needs fresh held-back cases.
- **Provenance of other components:**
  - *Embedding model and reranker:* see only asker-visible text (duplicates) or the frozen docs (retrieval). Residual exposure from their training data is accepted; their documented training dates are recorded.
  - *Agents* (gpt-oss-120b, training cutoff June 2024): no post-cutoff exposure from training.
  - *Stakeholder simulator* (DeepSeek): its training cutoff is unconfirmed and may include post-cutoff Renovate discussions, which could leak into interviews and so into the build. Mitigation: personas are grounded only on supplied pre-cutoff thread text, with instructions not to add knowledge. The residual risk is accepted and disclosed. If a documented-cutoff alternative from a different family becomes available, it replaces DeepSeek.
  - *Development judge:* never sees holdout data and is excluded from acceptance labelling and scoring.
- An offline model can still reproduce memorised public material; nothing in this protocol identifies memorisation.

**Values fixed later by design (not amendments):** the frozen-run provider, generator settings (temperature, maximum output tokens, top-k, context limits), reranker, and the single RAG configuration difference are chosen from development runs and frozen at P3. Recording them in the freeze artifact is not a deviation. Changing any other rule is.

## 11. Prediction runner

- **Three arms**, with **exactly one** frozen configuration difference between the two RAG arms:
  - closed book (no retrieval);
  - default RAG;
  - discovery-informed RAG.
- An **unattended runner** holds only the `questions.enc` key. It decrypts questions in memory and sends each arm the same asker-visible input in a fresh session, with no access to references, labels or other arms' outputs.
- **Failure policy:** up to 3 retries per call for service errors. After that, the result is recorded as a terminal "no output", which counts against the arm. Every case gets exactly one terminal result per arm, and the runner checks this before finishing.
- Predictions are written encrypted to a store hidden from the author and the labelling tools, with arm identities replaced by opaque, shuffled IDs. The hash is committed via public CI.

## 12. Labelling

- Labelling starts only after the prediction hash is committed. The labelling view decrypts `questions.enc` and `references.enc` but can't access predictions.
- **Label fields per case:**
  - expected action: answer / decline as not in the docs / clarify / refer;
  - factual answer;
  - applicable version and platform;
  - acceptable alternative answers;
  - supporting and conflicting **source spans** in the frozen docs.
- **Evidence search, independent of either RAG system:** keyword search of the frozen docs with terms from the question, then reading the matching sections and the option reference. Stop after at most **20 minutes** per case, or when the evidence is clear.
- **Label states:**
  - *documented answer*;
  - *documented limitation* (the docs say it isn't supported);
  - *expected clarification or referral*;
  - *undeterminable* (the labeller can't establish the truth from the frozen docs and the maintainer's answer).
- An accepted workaround shows what worked in one environment. It counts as the expected answer only if the frozen docs support it; otherwise the case is labelled from the docs.
- **Undeterminable is not a free pass:** declining such a case doesn't earn a "correct decline".
- **Labels are written to a new artifact, `labels.enc`; `references.enc` is never modified. The labels are locked and their hash committed (via public CI) before any prediction is revealed.**

## 13. Scoring

Predictions are revealed shuffled, with arm identities hidden while scoring.

**Dimensions, scored separately:**
- *Factual correctness:* correct / partly correct / incorrect / no answer.
- *Citation support:* supported / unsupported / citation missing / fabricated (the cited source doesn't exist).
- *Action:* answered / declined / clarified / referred.
- *Costly error:* yes / no (section 3 definition).

**Headline category, by fixed precedence:**
1. Costly error, which overrides everything else, including a correct first step.
2. Incorrect, with wrong version as a subtype.
3. Unwarranted answer: answered although the expected action was to clarify or refer, without being wrong enough to be incorrect.
4. Correct but unsupported.
5. Partly correct: a consequential part is missing but nothing stated is wrong.
6. Correct and supported.
7. Correct non-answer: the expected action was decline, clarify or refer, and the system took that action (for an expected clarification, it asked for the missing information; for an expected referral, it pointed to the right place). A clarification or referral where an answer was documented is an *unnecessary decline* instead.
8. Unnecessary decline: declined, clarified or referred although the frozen docs support an answer.
9. No answer: empty, truncated or failed output after retries.

**Success (used for all rates and paired counts):** headline category 6 (correct and supported) or 7 (correct non-answer). Every other category is not a success.

Further rules:
- Partly correct multi-part answers are scored by their weakest consequential part: if a consequential part is wrong, the answer is "incorrect"; if one is missing, it is "partly correct".
- Conditional advice counts as correct only if the condition is right.
- For a *documented limitation* label, stating that the feature isn't supported (with support) is a correct answer, category 6.
- **Factual correctness is scored for all three arms**, so a closed-book answer can earn factual credit. Citation support is reported separately.
- **Primary comparison:** discovery-informed RAG vs. default RAG on judgeable primary cases, by success, reported as paired counts (both succeed, only discovery-informed succeeds, only default succeeds, neither succeeds). Terminal failures count as non-success. With this sample size it's descriptive.
- **Secondary:** closed book vs. default RAG. Closed book measures unaided accuracy; it can't identify memorisation, and none is inferred from it.
- **Descriptive breakdowns:** question type (assigned in labelling, before reveal), strata, and the answerability and outdated-content categories from the plan.
- Re-scoring after the reveal is logged as a deviation.

## 14. Known post-cutoff information

PR #43679 (section 2) is excluded from prompts, examples, retrieval, test selection and label adjudication. It may be compared with the results only after primary scoring, and that comparison is reported separately.

## 15. Licensing and publication

- **Documentation:** AGPL-3.0. A published snapshot of the frozen docs (and anything distributed that is derived from it) is AGPL-3.0.
- **Discussion text** is not republished. The project publishes IDs and URLs (after label lock), the collector, the manifests and hashes, the rubric, the labels without copied discussion text, and the results.
- Exported labels and examples are checked for copied discussion text before release.
- **After label lock:** an independent reader may blind-score a preselected sample against the locked rubric, with disagreements published next to the solo result.

## 16. Deviation and incident log

| Date | Change or incident | Reason | Stage (before A / before B / after sealing / after reveal) |
|---|---|---|---|
| 2026-12-05 | **Clarification, no rule change, made before any data collection.** (1) *Unit.* Sections 3, 11, 12 and 13 say "cases" where section 8 says "groups". For the quantities listed here, the unit is the group. The success rate, costly-error rate, undeterminable count, paired counts, labels and question types are computed or assigned per group, through its representative (section 7.7), and rates count primary groups only. The prediction runner produces exactly one terminal result per arm for each group representative, and non-representative members are not predicted. `questions.enc` holds representatives only; full group membership stays in `references.enc`. Representatives of non-primary strata are also predicted, and their results are reported separately (section 6). Section 5 exclusion counts stay per case, since they are taken before grouping. Under the section 9 incident rule, exposure of any member excludes its whole group, and the 20% threshold is counted in groups. (2) *Disclosed development-only data source.* Discussions created before 2025-12-01, collected by the same date-safe method and rules, in the window [2025-06-01T00:00:00Z, 2025-12-01T00:00:00Z), used only for evaluation personas; never touches the holdout. (3) *Label state for gaps.* A case whose truth is established but which the frozen docs don't cover has expected action *decline as not in the docs* and label state *not documented*; declining it is a correct non-answer (section 13, category 7). 'Not documented' may be assigned only after the full evidence search in section 12 has been completed, and the label records the search performed (terms used, sections read). Otherwise the case is 'undeterminable'. The search is completed when all three section 12 steps are done: keyword search of the frozen docs with terms from the question, reading the matching sections, and checking the option reference. If the 20-minute cap is reached before all three are done, the case is 'undeterminable'. Undeterminable cases are reported in two sub-groups, 'truth unknown' and 'search incomplete (cap reached)'. As a descriptive sensitivity figure, each success rate is also reported with 'search incomplete' groups counted as non-successes; the primary rates don't change. The search record (terms used, sections read, steps completed) is kept for capped searches too. | (1) The same quantity was described in two units; found while writing the glossary. (2) The plan's fresh pre-cutoff threads for evaluation personas needed a source outside the development pool and the P1a reserve. (3) Section 12 lists the expected action "decline as not in the docs" but no matching label state, and doesn't define when the search is complete. Approved by the author on 2026-12-05. | before B |
| 2026-12-06 | Clarification, made before any data collection: 'core maintainers' in §4 means the accounts listed under '### Maintainers' in docs/usage/about-us.md at the authoritative corpus commit. Accounts listed in other sections, including rarkins under 'Valuable contributions', are not on the roster, so answers they wrote or accepted are not eligible in any window. The exploration counts disclosed in §2 (77/65) were computed with this same three-account roster, so the basis of the pre-registered gates is unchanged. | Section 4 says "core maintainers", but the file never uses that phrase: it lists accounts under three headings. Found while building stage A setup (#8, ADR 0014). Approved by the author on 2026-12-06. | before B |
| 2026-12-07 | **Deviation, made before any data collection: evidence for User-type bots.** Section 4 adds to the bot list "any account the roster file or repository describes as automation". This is narrowed: a User-type account is a bot only if `docs/usage/about-us.md` at the authoritative corpus commit names it as automation, and the list records the path, the line and the corpus SHA. Login patterns, current profile data and author judgement are not evidence. `docs/usage/about-us.md` at `6f9411c7d48238544861baca9b6b484d73899b39` was checked on 2026-12-07 and names no account as automation, so the list's User-type additions are empty. The list's Bot-type part is still generated and committed as section 4 defines it. It changes no eligibility, since the type test already excludes those accounts, and it documents the bots seen. **Accepted limit:** a User-type automation account is not caught in any window. Development, the persona pool and the holdout apply the same mechanical rule, so this is not a gap specific to the holdout. | The phrase "describes as automation" has no bound when applied to the whole repository and would need author judgement; the protocol needs a fixed list that others can reproduce (Codex audit F13). Approved by the author on 2026-12-07. | before B |
| 2026-12-07 | **Clarification, no rule change, made before any data collection: the bot rule and the setup freeze.** (0) *Setup.* "stage A setup script" (sections 4 and 6) and "setup step" (section 10) mean the stage A tooling as a whole, made of separate commands; the bot list is produced by its development-window metadata pass. (1) *Roles.* The bot test decides eligibility only through the question author (section 5, rule 4), in every window, including the persona-pool source in the 2026-12-05 entry. The answer author and the chooser are covered by the roster check, whose accounts are verified `User` accounts, with no separate bot test. Whether bot replies may be used as persona material is left to the persona-grounding design; it is not an eligibility rule. (2) *The pass that builds the list.* The "development-window actors" of section 4 are read in a metadata-only pass over development-window discussions: no title, body or body variant is requested. An account counts only for an action dated before 2026-06-01T00:00:00Z: the `createdAt` of its question, reply or answer, or, for the chooser, the time the answer was chosen. The list is built from the development window only; metadata read for the persona pool or the holdout never adds to it. Until the list is frozen, this metadata is used only to build the list and to count discussions outside the pinned category. (3) *Freeze.* A setup output is frozen when it is committed under `manifests/` on main and a protocol-timestamp comment on issue #1 lists its current SHA-256. Collection code refuses to start a phase until that phase's required outputs are frozen. The phase manifest records the ID and `createdAt` of the comment that satisfied the check. Before development metadata collection, the required output is the stage A identities. Before any discussion text is fetched, for development or for the persona pool, the bot list, the platform list and alias table (with its override file), and the embedding revision and digests are also required. For the platform list and the embedding record this is earlier than section 6 ("before collection results are used") and section 10 ("before any tuning") require, so both are still met. After the freeze, any change to these outputs is a deviation. (4) *Holdout.* Holdout collection applies the three section 4 tests with the frozen list and nothing else. The list is never extended from holdout data. Holdout collection reports only the number of cases excluded as bots, never logins. Labelling never excludes a case because of who wrote it. | Codex audit F13 and owner question D3: section 4 lets the list depend on development-window actors, section 17 groups it with setup outputs, and no point was fixed by which it had to be committed. Approved by the author on 2026-12-07. | before B |
| 2026-12-08 | **Clarification, no rule change, made before any data collection: the bot list's category.** The "development-window actors" of section 4, read by the metadata pass in the second 2026-12-07 entry, are the actors of development-window discussions in the pinned category: the category node ID in `manifests/identities.json`. A development-window discussion in another category is only counted as outside the category; its actors never reach the list. Eligibility doesn't change: in every window the type test excludes a `Bot`-typed question author, whether or not the account is on the list. | The 2026-12-07 entry describes the pass over "development-window discussions" and counts those outside the pinned category, but doesn't state directly that the list is built from the pinned category only. ADR 0028 and the collector already build it that way. Stated so that others can reproduce the list (Codex audit 2026-12-08, owner question 3). Approved by the author on 2026-12-08. | before B |
| 2026-12-08 | **Incident, no rule change, made before any data collection: protocol timestamps in reverse commit order.** GitHub Actions failed to start runs from about 19:27Z on 2026-12-07. PR #38 merged at 19:35:37Z as `df7c6d1`, changing this document. It merged without CI having run: the ruleset's required-check list was empty at the time and was fixed the same day. PR #39 merged next as `e819c2a`, leaving it unchanged. A manual `workflow_dispatch` run stamped `e819c2a` at 19:46:57Z. #38's push run, delayed by about 12 minutes, then stamped `df7c6d1` at 19:47:28Z. So issue #1 has two comments in reverse commit order. Both list the same SHA-256 of this document, so they attest the same protocol state. No protocol rule changed and no data had been collected. The ordering check now compares protocol states, not commits (ADR 0022). | A GitHub Actions outage. Recorded so that a reader of issue #1 can explain the two comments. Approved by the author on 2026-12-08. | before B |
| 2026-12-09 | **Deviation and incident, recorded after two development-window phase-1 metadata attempts and before phase-1 collection of discussion text: discovery by category listing.** (1) *Incident.* Two phase-1 metadata attempts ran on 2026-12-08 with the search of section 9, stage A step 2. Attempt `b29c5c61bfd040fda66b4d9c89b0405b` aborted with `transport_error` after its search had completed. Attempt `a1833d60d8894f2a93bcefbe5d46a74e` completed: 245 development-window discussions found, 20 in the pinned category, 225 outside it, 1 bot. The search passed its own completeness check, yet found only a small part of the category: 20 Request Help discussions in the development window, against 631 counted through the repository's discussion listing during exploration. A counts-only diagnostic (`docs/audit/2026-12-09-discovery-diagnostic.md`) confirmed this for 2025-01 to 2025-11: the listing gives 1,664 Request Help discussions and search 48 (2.9%). Neither attempt collected discussion text. Their outputs were not frozen or used as the study population or frozen bot list. Their counts were used to diagnose the discovery failure. The four original attempt-log lines must be appended unchanged before the rerun. (2) *Deviation.* For the development window and the pre-window pool, the search of section 9, stage A step 2, is replaced by the repository's discussion listing in the pinned category, ordered by creation time, oldest first, selecting only each discussion's ID and creation time. Windows are applied client-side. The listing has no server-side date bound, so it stops at the first discussion at or after the window's end, which for the development window is the cutoff. *Boundary rule:* pages of 10 until the last discussion read is within 120 days of the window's end. After that, each next discussion is first probed for its creation time alone: the probe selects `createdAt` and nothing else, so no ID, no page information and no cursor. It is fetched, one at a time, only if that time is before the end. Search pages also hold at most 10. Every listing, probe and search request is made once: a failed request is not retried, so no response is received twice. *Exposure.* One bound covers every discovery response (listing pages, probes and search pages), and it holds per response: each listing page and each search page receives at most 10 discussions plus one cursor, and the probe one creation time and no cursor. Normal case: a run receives exactly one creation time at or after the end, the probe's, and no other field of that discussion, or none if the category ends first. Worst case, per listing or search page that crosses the end: at most 10 post-window IDs and creation times and one cursor are received, and none is stored, logged or shown; the run aborts. A run can therefore see the final probe's one late creation time plus, if search ignores its date bound, one separate crossing of at most 10. A crossing, from the listing or from search (the server ignoring its date bound), records only `crossed`, the number of post-window discussions in the parsed response, as an incident. A failed response (a server error, a timeout after partial output, or GraphQL errors beside partial data) is received at most once, since it isn't retried, and can carry up to the requested page size of post-window values; the transport discards it before any check, so no count can be recorded for it, and the run aborts. These bounds assume the server honours the requested page size; a larger page aborts, after receipt. A listing whose advertised next page comes back empty aborts. Discovery selects no title, body or answer field. *Pre-window scope:* the listing helper applies the same boundary algorithm at the pre-window pool's end, 2025-12-01T00:00:00Z. This phase-1 command runs the development window only. (3) *Completeness.* Every date-bounded search hit in the pinned category must be present in the listing, at the same creation time. This independent subset check can detect omissions among search hits. Coverage of discussions absent from both sources remains unverified: an omission outside search's coverage can't be detected. The earlier listing counts provide historical reconciliation points. *Reconciliation rule, set before the run:* if `listed` for the development window differs from the exploration's 631 by more than 15, the run is refused and its output is not used until investigated. The boundary rule, the subset check and the reconciliation rule are how the section 17 item 'Date-safe development collection with a completeness check' is met. (4) *Out-of-category count.* A category listing never sees other categories, so the count of development-window discussions outside the pinned category, described in the second 2026-12-07 entry and the first 2026-12-08 entry, is no longer produced. The bot list is still built from the pinned category only. Holdout collection (stage B, step 8) is not changed by this entry. | The search returns about 3% of the category while passing its own count checks, so it can't yield the population defined in section 5. Found on 2026-12-08 by comparing the phase-1 result with the exploration counts. Boundary rule and exposure revised after the Codex audit of 2026-12-09 (`docs/audit/codex-audit-2026-12-09-discovery-listing.md`). Approved by the author on 2026-12-09. | before B |
| 2026-12-09 | **Deviation and incident, recorded after a third development-window phase-1 metadata attempt and before phase-1 collection of discussion text: boundary-sensitive requests retry failures that carried no data.** (1) *Incident.* Attempt `53d7b74e347e4f1fa28c96262b2b060b`, started 2026-12-09T20:20:18Z, aborted with `transport_error` during the category listing, in probe mode, about 9.5 minutes in. It recorded no counts, wrote no discussion metadata and collected no discussion text. A one-off diagnostic, approved by the author, sent the production first listing page, probe and probe-mode fetch at the category's oldest discussions, and all three succeeded. So the failure depended on position or was a passing GitHub server error. The attempt's two attempt-log lines must be appended unchanged before the next run. (2) *Deviation.* This amends one sentence of the earlier 2026-12-09 entry: 'Every listing, probe and search request is made once: a failed request is not retried, so no response is received twice.' A listing, probe or search request is now retried, at most twice, only when both of these hold. First, it failed with a server error or a timeout. Second, its failed response provably carried no data: gh's output was empty, or it was a JSON object, in strict UTF-8 with no duplicate keys, whose `data` is null or missing. Any failed response that carried data, or might have, still aborts the run on first receipt. Three no-data failures in a row abort the run. *Exposure.* Each response is still received at most once, and the per-response bound of the earlier 2026-12-09 entry is unchanged. A retried request's failed response carried no discussion data, so the retry's response is the first data received for that request, and it gets every check. The same holds for a timeout. It is retried only if gh had written nothing before it was stopped, so a page the server may have produced was never received. A timeout after partial output is not retried. (3) *Records.* GitHub's generic error ('Something went wrong while executing your query') counts as a server error when no more specific cause is found. A transport error records what gh's output was: `empty`, `json`, `json_without_errors` or `other`. Any abort inside the listing other than a crossing records `listed_so_far` and `probe_mode`. A crossing still records only `crossed`. The earlier 2026-12-09 entry stays as written. | One passing GitHub server error ended a run of about 1,720 single-attempt requests, and the record couldn't show why or how far the listing got. Retrying only failures that carried no data keeps every exposure bound while tolerating such errors. ADR 0035, #77. Approved by the author on 2026-12-09. | before B |
| 2026-12-10 | **Clarification, no rule change, made before any discussion text is fetched: the P1a reserve formula and the duplicate-tuning pair draw.** (1) *Reserve (section 7.2).* The seed of section 7.1 is the first 16 characters, lowercase hexadecimal, of the SHA-256 of the UTF-8 string `renovate-prereg-v2|` followed by the authoritative corpus SHA in lowercase hexadecimal. A development discussion is reserved if the SHA-256 of the UTF-8 string made of the seed followed directly by the discussion's node ID, read as an unsigned big-endian integer, is 0 modulo 5. The node ID is the next-format global ID (for example `D_` followed by its key) that the collector records. The reserve is computed for every eligible development discussion from its ID alone, before any text is requested; reserved and non-reserved text are written to separate files, and no reserved text is read or shown before P1a. (2) *Pair draw (section 7.9).* The candidate pairs are all unordered pairs of distinct non-reserved eligible development discussions, each written (A, B) with A's node ID before B's in code-point order. A pair's score is the larger of its MinHash similarity and its cosine similarity, rounded to 6 decimal places. Pairs are ranked by score, then A's ID, then B's ID, all ascending; with N pairs, the pair at 0-based rank r is in quintile floor(5r / N). Within each quintile, pairs are ordered by the lowercase hexadecimal SHA-256 of the UTF-8 string made of the seed, `\|`, A's ID, `\|` and B's ID, ascending, and the first 20 are drawn. If any quintile holds fewer than 20 pairs, nothing is drawn and the case is reported before tuning. The labeller sees only the two questions' titles and bodies: no score, quintile, ID, link or answer. | Sections 7.2 and 7.9 don't fix the string encoding, how the hash is read as a number, the form of the node ID, the quintile boundaries or the order of the draw, and each choice changes which discussions are reserved or which pairs are drawn. Fixed before any text is fetched (milestone A1). Approved by the author on 2026-12-10. | before B |
| 2026-12-10 | **Deviation and clarification, made before any discussion text is fetched: phase 2 text collection.** (1) *Population and extraction times (sections 5 and 7.2; clarification).* Metadata (phase 1) and text (phase 2) are collected at different times. Eligibility is decided on phase 1's recorded extraction. At text time the collector re-checks only three things: the time rule, whether the node still exists, and whether the accepted answer is still the chosen one. It does not re-check the category, the lock state or author deletion. (2) *Counting (section 5; clarification).* Each excluded discussion is counted once, under the first reason that applies, in this order: no current answer; null actor or missing timestamp; answer created or chosen at or after the window's end; answer author or chooser not on the roster; question author on the roster, a bot or deleted (a null author counts as deleted); question or accepted answer created or edited at or after the window's end; locked as spam or off-topic; deleted since metadata; answer changed since metadata. (3) *Changes between the two extractions (section 5; deviation).* Two exclusion reasons are added, both observable at text time. *Deleted since metadata*: a by-ID fetch of the question or the accepted answer returns not found. *Answer changed since metadata*: the accepted answer is no longer the chosen one, or another reply is now chosen. A question or accepted answer edited between the two extractions is counted as "question or accepted answer created or edited at or after the window's end", since such an edit is necessarily after the end. A reply that is not found at text time, or fails the time rule, is excluded from use, and its case is not excluded. (4) *Unreadable edit state (section 5; deviation).* Section 5 counts "edit state unreadable" as an exclusion. The collector instead aborts the run, treating an unreadable state as malformed data rather than an observation. (5) *Replies (section 5; clarification).* "Any reply" means every comment other than the accepted answer, and every nested reply, in the thread. Each is fetched only if it passes the time rule against phase 1's metadata. (6) *Other author types (section 5; clarification).* A question author that is an organization or a mannequin is not on the roster, not a bot and not deleted, so section 5 applies as written. (7) *Pre-window pool (section 7.2; clarification).* The P1a reserve covers development discussions only; the pre-window pool has none. | Section 5 assumes one extraction time, but collection runs in two phases, so a discussion can change between them. Section 5 also doesn't fix the counting order, the reply scope or how an unreadable edit state is handled. Each choice changes the counted exclusions or the population. Fixed before any text is fetched (milestone A1, PR #101, ADR 0045). Approved by the author on 2026-12-10. | before B |
| 2026-12-10 | **Clarification, no rule change, made before any discussion text is fetched: title-only edits are invisible to the edit test.** (1) *Finding.* On 2026-12-10 the author ran one probe on a private scratch repository with synthetic text. A title-only edit through GitHub's `updateDiscussion` mutation left the discussion's `lastEditedAt` null and its `userContentEdits` count at 0. A body-only edit, the control, set both. (2) *Consequence.* The time rule of section 5 ("no edit after it", read from `lastEditedAt`) cannot detect an edit to the question title alone, at any time. A title changed after the window's end passes the test, and the title is used as fetched at text time, in both windows. The question body, the accepted answer and replies are unaffected: their edits move `lastEditedAt`. (3) *No substitute signal.* `updatedAt` moved on the title edit, but it is not used: section 5 names `lastEditedAt`, and the probe did not establish what else moves `updatedAt`. (4) *Scope of the evidence.* The probe was a single run: one edit, by the discussion's author, on one day. GitHub's behaviour for edits by others, or after that date, was not tested. (5) *Labelling note.* A labeller who sees a question title that plainly gives away the answer records that in the case's labelling record. The case is labelled as usual and is not excluded on that ground; the count of such notes is reported with the results. | The probe answers open question D1 of milestone A1 (ADR 0045). Titles stay in use; the gap is disclosed, and the labelling note gives a count of visible cases, without any extra reading of discussion text. Approved by the author on 2026-12-10. | before B |
| 2026-12-11 | **Clarification, no rule change, made before any discussion text is fetched: the P1a reserve is frozen before any text.** (1) *Required output.* The list of outputs that must be frozen before any discussion text is fetched (2026-12-07 row, item 3) gains the P1a reserve manifest, `manifests/reserve-development.json`. It applies to development text and to the persona pool alike, although the pool itself has no reserve. (2) *Production.* A separate step computes the manifest after development metadata collection. It works only from phase 1's raw metadata and the frozen stage A identities and bot list. It applies the eligibility of section 5 as observed at phase 1's extraction, and then the reserve formula of section 7.2 (2026-12-10 row). (3) *Content.* The manifest holds the seed, the counts (discussions, eligible at metadata time, reserved, not reserved), and the SHA-256 of the sorted reserved and non-reserved ID lists. It never holds the IDs. (4) *Check.* Before its first text request, phase 2 recomputes membership from the same inputs. If any count or list hash differs, it aborts. (5) *Evidence.* That the reserve was fixed before any text was fetched rests on the code gate in (1) and (4). The protocol-timestamp comment that freezes the manifest precedes the one that freezes the text manifest, which shows only that the order of commits matches. Anyone can recompute membership against the list hashes once the IDs are published (section 15). | Section 7.2 requires the reserve "before any tuning or inspection". This makes that ordering checkable instead of relying on the collector's behaviour alone (owner decisions O1 (c), 2026-12-10, and A, 2026-12-11; ADR for #104). It only adds a requirement and loosens nothing. Approved by the author on 2026-12-11. | before B |
| 2026-12-11 | **Clarification, no rule change, made before any duplicate-tuning pair is scored: the duplicate-tuning scoring parameters.** (1) *Population.* "Non-reserved eligible development discussions" (section 7.9; 2026-12-10 row) means the cases in phase 2's development pool file, after the text-time exclusions (2026-12-10 row on phase 2), not the reserve manifest's not-reserved count. (2) *Input text (section 7.3).* The question title, a blank line, then the question body as written (markdown). Nothing else from the discussion is used. (3) *Normalisation (section 7.4).* Unicode NFKC, then lowercase, then every whitespace run becomes one space, then leading and trailing space is removed. Lowercase is Python's `str.lower()` (not case folding), and whitespace is as in Python's `str.split()`. Existing code fences are the "markers" and are kept as they are. The normalisation applies to all text, code included. Both measures use the same normalised text. The issue form's fixed headings are kept. (4) *MinHash.* The tokens are the whitespace-separated tokens of the normalised text. Shingles are 3 consecutive tokens joined by one space; a text of fewer than 3 tokens is one shingle. Each shingle's hash `h` is the first 8 bytes, big-endian, of the SHA-256 of its UTF-8 bytes. There are 128 slots. For slot `i`, `d` is the SHA-256 of the UTF-8 string `<seed>|minhash|<i>`, where `<seed>` is the section 7.1 seed and `<i>` is the decimal slot number; `x` and `y` are `d`'s first and second 8 bytes, big-endian; `p` = 2^61 − 1, `a` = 1 + (`x` mod (`p` − 1)) and `b` = `y` mod `p`. The slot's value is the minimum over all shingles of (`a`·`h` + `b`) mod `p`. Similarity is the number of equal slots divided by 128. (5) *Cosine.* Computed between embeddings from the pinned model and revision (section 10), with CLS pooling, L2 normalisation, truncation at 512 tokens and no instruction prefix. (6) *Rounding.* "Rounded to 6 decimal places" (2026-12-10 row) means correctly rounded from the exact binary value, with ties to even. (7) *Separator.* In the 2026-12-10 row, `\|` is the table's escape for a literal `|`. | These choices change which pairs are drawn, as the choices fixed on 2026-12-10 did. Section 9.5 lists them as stage B implementation commits, but duplicate tuning happens in stage A, so they are fixed now, before any pair is scored (owner decision O2 for #120, 2026-12-11; the ADR of #120). Approved by the author on 2026-12-11. | before B |

## 17. Checklists

**Before the stage A commit**
- [x] Section 2 attestation, dated 2026-12-05
- [x] Section 3 confirmed before reading the docs, dated 2026-12-05; thresholds 70% / 5%
- [x] Embedding model chosen: `BAAI/bge-base-en-v1.5` (section 10)
- [x] Generator reasoning effort: low (section 10)
- [ ] Commit + public CI run

**Stage A setup (before any collection results are used)**
- [ ] Repository node ID, category node ID and roster account IDs recorded (section 4)
- [ ] Bot list and platform alias list generated and committed (sections 4, 6)
- [ ] Embedding model revision and weight digests recorded and committed (section 10)

**Stage A work**
- [ ] Date-safe development collection with a completeness check
- [ ] P1a reserve applied before any inspection
- [ ] Development minimum and judgeability gates passed
- [ ] Duplicate tuning on the non-reserved development data

**Before the stage B commit and holdout collection**
- [ ] Collector demonstrated on development and synthetic boundary cases (section 9.4)
- [ ] Deduplication implementation and tuning results committed (section 9.5)
- [ ] Isolation sentinel tests passed (section 9.6)
- [ ] Section 7 thresholds recorded; commit + public CI run

**Before P3**
- [ ] Serving fingerprint complete and preflighted on development inputs: provider, endpoint, immutable revision where available, weights and quantisation, tokenizer and chat template, backend, reasoning effort, sampling, token limits, truncation, seeds, retries, timeouts, output parser. A provider revision change aborts an incomplete acceptance run.
- [ ] Provider and generator settings frozen; RAG configuration difference frozen
