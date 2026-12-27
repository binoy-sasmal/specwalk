# Specwalk

Specwalk turns a vague request for an AI system into a data-checked spec, an evaluation set and tested architecture decisions. This glossary covers both the product and the Renovate reference case used to evaluate it. Where `docs/pre-registration.md` defines a term, its wording wins.

## Counting units

**Discussion**:
A raw GitHub Discussion thread, before any eligibility rule is applied.
_Avoid_: Thread (except for persona source text), post

**Case**:
A discussion that meets the eligibility rules for its window.
_Avoid_: Item, sample

**Information need**:
What the asker actually wanted to know, independent of wording. Cases with the same information need under compatible version and platform form one group. A concept, never a count.

**Group**:
The cases that share one information need after duplicate detection. The counting unit for every gate, rate and paired count, always scored through its representative.
_Avoid_: Cluster, question (as a count)

**Representative**:
The single case that stands for a group: its earliest primary-stratum member, or its earliest member if none is primary.

**Similar**:
Two cases whose MinHash similarity or cosine similarity is at or above its threshold, each rounded to 6 places (§16, 2026-12-25; ADR 0064).

**Compatible**:
Two cases that agree on platform and on major.minor version, each compared only when both cases have it (§7.6; §16, 2026-12-25; ADR 0064).

**Quarantined group**:
A development group with a member similar to and compatible with a case across the P1a reserve boundary. Excluded whole, from the non-reserved pool or the reserve (§7.8; §16, 2026-12-25).

**Removed group**:
A holdout group with a member similar to any development case, compatible or not. Removed whole (§7.8; §16, 2026-12-25; ADR 0064).

**Primary stratum**:
Cases whose version and platform are both resolved. Only primary groups count towards the promise, the development and holdout minimums and the decision rule.
_Avoid_: Clean cases, main set

**Primary group**:
A group whose representative is in the primary stratum, so one primary member is enough (§7.7; ADR 0068).

**Development minimum**:
At least 40 primary groups among the non-reserved pool groups left after quarantine; reserve groups never count. Fewer is a refusal before any holdout collection (§8; ADR 0068).

**Judgeability gate**:
At least 10 of the representatives of "**20** non-reserved development groups (selected by the seed)" (§8) are judgeable: traced by hand through the frozen docs, the label is not undeterminable. Which groups qualify for the 20 and how they are drawn is an owner decision, not yet made (ADR 0068).

**Holdout minimum**:
At least 25 primary groups after all filtering. Fewer is the outcome "insufficient sample" (§8; ADR 0068).

**Stratum**:
One of primary, version-unknown, platform-unknown or post-cutoff version. Non-primary strata are reported separately and never dropped silently. Each case has one, taken in this order: version-unknown, else platform-unknown, else post-cutoff version, else primary. A post-cutoff case is not primary although its version is known. The order is fixed by the 2026-12-25 pre-registration section 16 row on the parser (ADR 0063).

**Unknown cause**:
Why a case's version or platform is unknown: heading missing, heading repeated, not stated, conflicting or no release tag. A case keeps one per unknown axis. "Not stated" also covers a version stated only with a suffix or a joined prefix, and the form's "Other" platform option (ADR 0063).

**Version inputs**:
The frozen file the parser reads beside the platform list: the form's version and platform headings, and each release tag's creation time (`manifests/version-inputs.json`, not yet produced; ADR 0063).

**Release tag**:
A tag named `X.Y.Z` with a published GitHub Release that is neither a draft nor a prerelease; its creation time is that Release's publication time (pre-registration section 16, 2026-12-25; ADR 0063).

## Evaluation sets

**Development pool**:
The eligible cases from the development window, including the P1a reserve.

**P1a reserve**:
About a fifth of the development pool, selected by seed, which no one inspects until P1a. It holds the "unseen variation".
_Avoid_: Validation set, test split

**Development set**:
The versioned evaluation set used for building: pool cases from the non-reserved development pool plus designer-added cases. Each case records which of the two it is.
_Avoid_: Dev pool (a different thing), golden set

**Pool case**:
A development-set case taken from a real discussion in the non-reserved development pool. The formal decision rule counts only pool cases.

**Designer-added case**:
A development-set case the eval designer adds to cover behaviour the pool lacks. Never derived from reserved or holdout material, and never counted by the formal decision rule.
_Avoid_: Synthetic case (ambiguous with test sentinels)

**Acceptance set**:
Sealed cases, expected evidence and scoring rules that the builder never sees, used once to accept or overturn a frozen build. In a real engagement a custodian holds it.
_Avoid_: Sealed set, test set, golden set

**Holdout**:
The reference case's acceptance set, built by time: eligible discussions created after the cutoff, collected and sealed by script.

**Golden eval set**:
The development set and the acceptance set taken together. Used only in summary wording.

**Pre-window pool**:
Discussions created before the development window, collected by the same rules, used only for evaluation personas.
_Avoid_: Old pool, archive

## People in an engagement

**Stakeholder**:
Anyone the interviewer questions.
_Avoid_: User (that means the end users of the system being scoped)

**Decision owner**:
The one person who approves the build decision and the promise, on the decision brief, and who confirms requirements as item approvals in `spec.yaml`. Data facts are confirmed by the source owner instead (ADR 0013).
_Avoid_: Workflow owner, approver

**Source owner**:
The person who authorises access to a source, confirms gaps in it, and confirms data facts as item approvals in `spec.yaml` (ADR 0013).

**Custodian**:
The person or process that holds the acceptance set out of the builder's reach. In the reference case, the holdout script stands in for the custodian.

**Operator**:
The person running the engine. May interview, but approves only if they are also the decision owner.

**Persona**:
A simulated stakeholder grounded on one discussion thread, holding only what the asker knew, never the maintainer's answer.
_Avoid_: Simulated user, bot

## The decision

**Promise**:
The set of major question types the assistant commits to answer for users who state their version and platform. Build means every major type is promised, scoped pilot means some are, don't build means none are.
_Avoid_: Scope, pilot scope, support promise

**Costly error**:
An answer that recommends a configuration or states a behaviour that is wrong for the stated version and platform, presented without hedging or referral.
_Avoid_: Costly issue

**Risk finding**:
Evidence surfaced during discovery that, if missed, would lead to a costly error.
_Avoid_: Costly issue

**Decision brief**:
A one-to-two-page document the decision owner approves, with the approval bound to its hash. It is generated from `spec.yaml`, `decisions.md`, the data report and the eval results, and every claim links to its evidence. It summarises and asks, and never duplicates the spec (ADR 0013).
_Avoid_: PRD, executive summary

**Consequential spec item**:
A spec item that has at least one downstream dependent in the dependency chain (a decision in `decisions.md`, a config value, a promised question type or an eval item), or any item about data access, permissions or the costly error, even with no dependents. The decision brief cannot be generated while one is unapproved or conflicting and missing from its open decisions (ADR 0013).

## Expected behaviour and labels

**Expected action**:
What a correct system should do with a case: answer, decline (not in the docs), clarify, or refer.
_Avoid_: Abstain, expected behaviour

**Label state**:
The evaluator's verdict on a case after the freeze, from the frozen docs and the maintainer's answer: documented answer, documented limitation, not documented, expected clarification or referral, or undeterminable.

**Not documented**:
A label state where the truth is established but the frozen docs don't cover it, so the expected action is decline. Assigned only after a full, recorded evidence search.
_Avoid_: Unanswerable

**Undeterminable**:
A label state where the labeller can't establish the truth from the frozen docs and the maintainer's answer, or where the full evidence search for *not documented* wasn't completed. Excluded from rates; declining such a case earns no credit.
_Avoid_: Unresolved (the engine's term)

**Answerability**:
The engine's verdict on a question during discovery, scoped to a user role, source version and sample: evidence found, unresolved in the authorised sample, or gap confirmed by the source owner. Not a label state.

**Unresolved**:
An answerability verdict meaning the engine found no evidence in the authorised sample. It is neither a confirmed gap nor a reason to decline automatically.
_Avoid_: Undeterminable (the evaluator's term), unanswerable

**Restricted**:
A case flag: the answer exists but the asker's role may not see it. Not an expected action.

**Outdated**:
A case flag: the retrievable evidence is superseded for the stated version, as of the frozen corpus. Not an expected action.

## Systems compared

**Arm**:
One system scored on the same cases in a comparison. In the acceptance run the arms are closed book, default RAG and discovery-informed RAG.
_Avoid_: Variant, condition

**Default RAG**:
The RAG arm built without discovery. Differs from discovery-informed RAG in exactly one frozen configuration setting.
_Avoid_: Baseline RAG

**Discovery-informed RAG**:
The RAG arm whose one configuration difference comes from a tested discovery decision.

**Unexamined setting**:
A configuration value chosen without case-specific evidence, recorded as such in `decisions.md` rather than as a decision.
_Avoid_: Default (reserved for the default RAG arm)

**RAG module**:
Specwalk's own retrieval-augmented generation pipeline and its authorised runner, built in this repository: hybrid BM25 and dense retrieval with the pinned embedding model, a reranker pinned at P0.5 and the generator of pre-registration §10. Both RAG arms are configurations of it (ADR 0040).
_Avoid_: evalgate-rag (no longer used)

**Parallel build**:
Building and testing agent and RAG code before the holdout is sealed, on synthetic data and the frozen corpus docs only. No Renovate discussion reaches any agent or RAG run until the seal (ADR 0041).

**Source gate**:
`specwalk.rag.sources`, the one module through which every agent and RAG loader reads. It admits synthetic fixtures and the frozen corpus only, and refuses everything else, including anything under `data/`, before a file is opened (ADR 0044).

**Synthetic fixture**:
Invented text about an invented tool, under `tests/fixtures/synthetic/`. Every record carries `"synthetic": true` and a `syn-` ID. It is never built from a real discussion or from Renovate docs text (ADR 0041, ADR 0044).
_Avoid_: Synthetic case (a designer-added case is meant), sentinel (a marker string used to prove text doesn't leak)

**Freeze artifact**:
The file, created at the P3 freeze, holding the frozen-run values named in pre-registration §10.

## Agents and model roles

**Model role**:
The named job a model call fills: generator, interviewer, scout, experiment, eval designer, supervisor, simulator or judge. Five roles are agents; generator, simulator and judge are not.
_Avoid_: Provider, model (when the job is meant)

**Model registry**:
The file `src/specwalk/llm/registry.yaml` mapping each model role to a provider, a model and typed parameters, with an optional per-model profile holding its training cutoff. The contamination guard reads the cutoff; code never names a provider (ADR 0005, ADR 0048).

**Service error**:
A provider failure worth retrying: HTTP 408, 429 or 5xx, a timeout, a connection fault or a truncated body. Up to 3 retries (4 attempts), then a terminal result. Any other provider error aborts the run (ADR 0048).

**Terminal result**:
The one outcome an arm records per case: an answer, or `no_output` after the retries. The runner checks that every arm holds exactly one per case before it returns (ADR 0048; pre-registration section 11).

## Agents

**Engagement**:
One discovery run for one stakeholder: a request in, an interview, a scouting pass, at most one typed experiment and a spec out. Its handle is `run-eng-` and 26 hex digits, and everything it did is in one event log (ADR 0050). One that stops has no spec, and leaves a stopped report.
_Avoid_: Session, run (a run is a RAG run)

**Interview topic**:
The interviewer model's own label for a question, from a closed list: `workflow`, `baseline`, `costly_error`, `decision`, `evidence` or `other`. It is not checked, and it does not show that the topic was covered. Code lists the named topics no question was filed under (ADR 0081).
_Avoid_: A scout's search topic

**Spec**:
`runs/<engagement_id>/spec.md`, written by `Log.write_spec` once an engagement's experiment is measured. Code writes every number, locator, fingerprint and hash of it from the log; the generator model writes only the goal, the requirements and the open questions, which are labelled as not checked. It is not the section 11 evaluation and makes no research claim (ADR 0056).

**Stopped report**:
`runs/<engagement_id>/stopped.md`, written by code from the log when an engagement stops: why it stopped and what it reached. It holds no goal or requirements, its title and first line say it is not a specification, and no event records it: a resume writes a missing or changed one again, after it measures the logged numbers again (ADR 0080).
_Avoid_: Spec, partial spec

**Spec draft**:
The `spec_drafted` event: the generator's goal, requirements (each citing finding IDs `f1`.. of the data report and, in `stated_in`, where the generator says the stakeholder stated it, if anywhere: `request` or the question IDs `q1`.. of the answers; code does not check that claim) and open questions, as STRICT JSON. Its prose holds no number (a digit is allowed only right after a letter or `_`), and a cited ID its prompt did not show (the report lacks it, or the prompt hid it to fit the cap) is refused (`finding_unknown`; a resume checks a logged draft the same way, ADR 0059), and so is a cited answer the interview does not hold (`answer_unknown`, checked by the fold too, ADR 0078). Replay re-renders `spec.md` from it with no model call (ADR 0056).

**Event log**:
The append-only SQLite file `runs/<engagement_id>/events.sqlite`: every event an engagement recorded, each with a sequence number, a unique event ID, the head it was proposed against and a place in a hash chain. State is a pure fold of it. SQLite triggers refuse UPDATE and DELETE (ADR 0050).

**Discover command**:
`specwalk discover <request.md>` starts an engagement and interviews the owner in the terminal; `--resume <id>` continues it. Both refuse unless stdin and stdout are terminals (ADR 0052). `--verify <id>` checks an engagement and needs no terminal (ADR 0073); `--head <seq>:<hash>` adds a head receipt to check (ADR 0074).

**Demo request**:
The markdown file the owner writes under `demo/` from the docs only, read by `sources.read_demo_text` and nothing else. `demo/` is a source-gate root that `Source` and the other readers don't know (ADR 0052). It is accepted only as committed at HEAD at that exact path with no link, byte for byte or differing only by CRLF line endings (ADR 0060): an existing file that isn't is refused `demo_not_committed`. A demo repository that is a partial clone, by `extensions.partialclone`, a `remote.*.promisor` not set false, or any `remote.*.partialclonefilter` whatever its value, is refused `demo_partial_clone` before any object is read (ADR 0061).

**Pending question**:
A `question_asked` event with no `answer_recorded` yet. After a crash or Ctrl-C it is shown again from the log, with no model call (ADR 0052).

**Verify on open**:
The checks every open of an event log runs, in order, each failing as `event_log_corrupt:<detail>`: the stored schema (`schema`), exactly one `meta` row (`meta`), a known version (`schema_version`), the folder's engagement (`engagement`), a sequence of 1..n (`sequence`) and the hash chain (`chain`). Cutting events off the end of the log is not detected: nothing outside the file anchors its head (ADR 0050). A head receipt catches a cut before its sequence number (`event_log_corrupt:head`), but it is not an on-open check.

**Engagement verification**:
`specwalk discover --verify <id>`: an offline, read-only check of an engagement in any phase, where everything its fingerprint records still matches. It runs verify on open, the head receipt if one is given, the checks of a resume without the closed refusal, the spec record and `spec.md` against the log, a stopped engagement's stopped report against the log, and every logged measurement again. A pass says the log and the files agree with each other and with the corpus and question set, not that any model text is true. Without a receipt it also does not say that nothing was cut off the end or that the chain was not rebuilt; with one, that still holds only after the receipt's sequence number (ADR 0073, ADR 0074).
_Avoid_: Verify on open (only the log's own checks)

**Head receipt**:
A log's last `<seq>:<hash>`, printed when a run ends and by `--verify`. `--verify --head` passes only if the log still holds that event, so a cut end or a rebuilt chain shows, up to that sequence number. It counts only if kept where whoever can edit the log cannot also change it, together with the engagement's handle (ADR 0074).

**Hash chain**:
Each event's `hash` is the SHA-256 of the previous event's hash (64 zeros for the first) followed by the event's other fields as canonical JSON, so editing any stored event breaks every hash after it (ADR 0050).

**Stale proposal**:
An append whose `base_seq` isn't the log's head. It is refused (`proposal_stale`), never merged. The same `event_id` with the same actor, kind and payload is instead a no-op that returns the existing sequence number, so a replay after a crash records one event (ADR 0004, ADR 0050).

**Log reader**:
A verified, read-only view of an event log, opened with mode `ro`. It has no `append`; a paired engagement's partner log is opened this way (ADR 0050).

## The corpus

**Authoritative corpus commit**:
The commit the reference case's corpus is built from: the last commit on the default branch with a committer date before the cutoff (pre-registration section 4), pinned as `6f9411c7d48238544861baca9b6b484d73899b39`. Stage A setup recomputes it under both readings and stops unless both give the pinned SHA.

**Corpus variant**:
Which part of the docs at the authoritative corpus commit a RAG run uses, recorded in its fingerprint. `usage-md` is the lean variant: the markdown under `docs/usage/` only, without the generated reference docs of pre-registration section 4 (ADR 0044, #96).

**Run fingerprint**:
The SHA-256 of a run's canonical identity: corpus source, SHA, variant and file count; parser, chunker, index, embedder and reranker identities; the validated RAG config; the prompt-template hash; provider, model and parameters (ADR 0046). The parameters are typed: `reasoning_effort`, `temperature` and `max_tokens` (`1` and `1.0` fingerprint alike). The closed-book arm has its own identity: provider, model, parameters, template hash and `retrieval: "off"` (ADR 0048).

**First-parent reading**:
The authoritative corpus commit found by following each commit's first parent from the default branch head to the first commit with a committer date before the cutoff.

**Date reading**:
The authoritative corpus commit found as the commit with the latest committer date before the cutoff among all commits in the default branch's history. A tie refuses.

**Roster**:
The Renovate core maintainers: the accounts listed under the `### Maintainers` heading of `docs/usage/about-us.md` at the authoritative corpus commit, recorded as GitHub account IDs (pre-registration section 4, ADR 0014). An eligible case's answer must be written and accepted by roster members. Applied to both windows.
_Avoid_: Core team, maintainers (for anyone listed under another heading)

**Bot**:
An account whose GitHub actor type is `Bot`, whose login ends in `[bot]`, or that is on the bot list, `manifests/bots.json` (pre-registration section 4). A case whose question author is a bot is not eligible. The test applies only to the question author; answer authors and choosers are covered by the roster. The list holds the `Bot`-typed actors of development-window discussions, counted only for actions before the cutoff, plus User-type accounts that `docs/usage/about-us.md` at the authoritative corpus commit names as automation (none). The same rule applies in every window (ADR 0021).
_Avoid_: Automation account (for a User-type account not on the list)

**Platform list**:
The normalisation target for a case's platform: every subfolder of `lib/modules/platform/` at the authoritative corpus commit, lowercased (pre-registration section 6, ADR 0025). Recorded in `manifests/platforms.json`.

**Platform alias table**:
The map from each option of the Request Help form's platform dropdown, by alias key (case folded, whitespace collapsed), to one module on the platform list, or to null for platform-unknown. A value not in the table is platform-unknown (ADR 0025).
_Avoid_: Platform mapping (alone)

**Platform override file**:
`manifests/platform-overrides.json`: the author's reviewed entries that resolve form options with no derived mapping, to a module or to null. It may only fill gaps, never overrule a derived mapping (ADR 0025).

**Embedding record**:
`manifests/embedding.json`: the resolved Hugging Face commit of `BAAI/bge-base-en-v1.5` and the SHA-256 of every downloaded file, with weight files marked, each checked against the Hub's own hashes at that commit (pre-registration section 10, ADR 0026).

**Protocol timestamp**:
A comment the protocol-timestamp workflow posts on issue #1 when a protocol file or manifest changes on main. It records:
- the commit (the pushed tip);
- the workflow run;
- the runner's clock in the hash step (labelled "Run started", but not GitHub's run start);
- the SHA-256 of each protocol file and of each file under `manifests/`.

GitHub sets the comment creation time, so the author can't backdate it (ADR 0018).

**Frozen setup output**:
A setup output committed under `manifests/` on main whose current SHA-256 the newest protocol timestamp lists. Collection refuses a phase until that phase's required outputs are frozen (`Phase.RESERVE` needs identities and bots; `Phase.TEXT` also needs the reserve manifest), and any later change to one is a deviation (ADR 0021, ADR 0024).
_Avoid_: Freeze (alone; that word means the P3 freeze), committed or merged (when the timestamp is meant)

**Admitting comment**:
For one gate check, the newest counted protocol timestamp. It lists a frozen file's current SHA-256, so it lets the gate pass (ADR 0031).

**Attesting comment**:
For one frozen file, the earliest counted protocol timestamp that lists that path with the file's current SHA-256: the first evidence of that exact content (ADR 0024, ADR 0031).

**Phase manifest**:
The committed record of one collection phase, for example `manifests/metadata-development.json` for phase 1. It records, for each frozen file, the gate's admitting and attesting comments. It also records the listing record, the search check's slices, the phase's counts and the attempt that wrote it, but never discussion text (ADR 0024, ADR 0028, ADR 0030, ADR 0031, ADR 0034).
_Avoid_: Collection manifest

**Protocol state**:
A maximal stretch of first-parent commits with the same `docs/pre-registration.md` SHA-256. The stage A summary has exactly one row per protocol state (ADR 0018).
_Avoid_: Run (that word means a workflow run)

**Stage A summary**:
`manifests/stage-a.md`: the protocol timestamps at each change of the pre-registration hash, starting with the stage A commit (ADR 0014). Setup writes it only if the rows match the local first-parent history of `docs/pre-registration.md`, one row per protocol state (ADR 0018).

**Specwalk commit**:
The commit of this repository that produced a manifest. Stage A setup refuses to run if a tracked file outside `manifests/` differs from it (ADR 0014).

## Running commands

**Attempt log**:
The append-only record in `manifests/` of every run of a Specwalk command, including runs that fail. Each run adds a start entry, written before any external call, and an outcome entry. Entries hold only fixed codes, IDs and counts, never response or error text. The command is an enumerated value, and each command has its own permitted phases, windows and count keys (ADR 0019). Earlier entries are never rewritten.
_Avoid_: Run log, audit log

**Completed**:
The outcome of a run that finished its work.

**Refused**:
The outcome of a run that a rule stopped on purpose before it did the forbidden work, for example a window that reaches the cutoff. Recorded with a fixed reason code, one of a fixed set of refusal reasons (ADR 0039).

**Aborted**:
The outcome of a run stopped by a failure: a transport error, a timeout, a failure a check detected (for example an incomplete commit history), an unexpected error or an interruption. Recorded with a fixed reason code, never one of the refusal reasons (ADR 0039); the console shows only that code and the name of the error record.
_Avoid_: Failed (as an outcome name)

**Error record**:
The file the command line writes to the gitignored `data/raw/errors/` when a run aborts. It holds only exception type names, a failed GitHub call's category and error types, and frames as `module:function:line`. It never holds an exception message, source text or local values (ADR 0019).
_Avoid_: Traceback, crash log

## Testing

**Pinned GraphQL schema**:
The copy of GitHub's public GraphQL schema in `tests/fixtures/`, fixed by its SHA-256. Tests validate every query Specwalk sends against it, offline. Updating it is a deliberate edit (ADR 0023).

**Metadata-only query**:
A GraphQL query that selects only fields on an explicit allow-list (IDs, dates, counts, pager fields and similar) and no text field: no title, body, commit message or blob text, and no commit author or committer (a `GitActor`, which carries a name and email). A field that returns the `Actor` interface, such as `Discussion.author` or `answerChosenBy`, is an identity: it may select only `__typename`, `login` and `databaseId`. Every query is metadata only unless the tests exempt it by name, with their normalized text pinned. An exempt document names its repository (and issue) in that text; the corpus object reader's code fixes the commit (ADR 0038). Collection, setup and text queries have separate allow-lists, so a pair allowed for setup (such as a category's `name`) fails in a collection query (ADR 0023, ADR 0028, ADR 0036).
_Avoid_: Safe query

**Text query**:
The one registered document that reads discussion text: `node(id:)` with scalar fields only (`title`, `body`, times, `isAnswer`), pinned as normalised text and sent only by the sanctioned text reader (ADR 0045).

**Sanctioned text reader**:
`text._read_text`, the only function that sends the text query. It aborts before sending a node that fails the time rule against phase 1's metadata. It doesn't gate on the reserve itself: phase 2 requires the frozen reserve manifest, and `select_and_fetch` verifies membership against it before the first text request (ADR 0045, ADR 0047).

**P1a reserve manifest**:
`manifests/reserve-development.json`, written by `specwalk collect reserve` from phase 1's metadata before any text exists: the seed, counts and the SHA-256 of the sorted reserved and non-reserved ID lists, never the IDs. Phase 2 requires it frozen and recomputes membership against it (ADR 0047).

**Pool** (phase 2):
Phase 2's non-reserved text file, after the text-time exclusions: the population of the tuning draw (ADR 0049).

**Tuning draw**:
The 100 development pairs, 20 per score quintile, drawn by `specwalk tune draw` for the author to label (pre-registration §7.9; ADR 0049). IDs and scores stay under `data/raw/tuning/`.

**Pair label**:
The author's yes or no on "same information need under compatible conditions" for one drawn pair, appended to `labels-development-{attempt}.jsonl` (ADR 0049).

**Labelling view (pairs)**:
What `specwalk tune label` prints: the two titles and bodies of the current pair and its position, nothing else, in an interactive terminal only (ADR 0049).

**Embedder identity**:
The string `OnnxEmbedder.identity`, recorded in the tuning draw manifest (and later in run fingerprints): the model, revision, the digests of the ONNX and tokenizer files, pooling, normalisation, truncation, prefix, batch and thread settings, and the onnxruntime and tokenizers versions (ADR 0051).

**Time rule**:
A text may be used only if it was created before the window's end and its `lastEditedAt` is absent or before the end; an unreadable time aborts, the fail-closed default while O7 is open (ADR 0045; pre-registration section 5).

**Exclusion reason**:
The one count under which an ineligible case is recorded, the first rule it fails in a fixed order; the keys are `eligibility.Exclusion` (ADR 0045).

**Query registry**:
The fixed list of every GraphQL document Specwalk may send, in `specwalk/queries.py`. Each document is collection, setup, text or exempt. Both the real and the fake transport refuse any other document before anything is sent (ADR 0036).

**Category listing**:
How phase 1 finds discussions: the pinned category's discussions, read oldest first in pages of 10 with their IDs and creation times only, with windows applied client-side. Search is kept only as an independent completeness check on it, also in pages of 10. A discovery request (listing page, boundary probe, search page) is retried only after a server error or timeout whose response carried no data, so no data is received twice (ADR 0035). A listing or search page that crosses the window's end has received at most 10 IDs and creation times and one cursor; the run aborts and records only `crossed`, their number, as an incident (ADR 0034). Once the search check has passed, the run records `search_in_category`, the number of search hits the listing has, each checked against it (ADR 0037).
_Avoid_: Discussion search (for discovery)

**Boundary probe**:
In the category listing's last 120 days before a window's end, a request that reads only the next discussion's creation time, with no ID and no cursor. The discussion is fetched only if that time is before the end; the first time at or after it ends the listing and is discarded (ADR 0034).

**Slice**:
A half-open UTC piece of a collection window that one discussion search covers (since ADR 0034, in the search check only): a calendar month, or a 7-day or 1-day run split from a slice that reached the 1,000-result cap. Each slice is reconciled to its own reported count (ADR 0027), which doesn't make it complete (ADR 0034). A slice that reached the cap is a split parent: its children's reported counts must add up to its own. A slice that was paged rather than split is a leaf, and only leaves keep IDs (ADR 0029).
_Avoid_: Chunk, batch

**Seen locator**:
A raw block locator that some earlier tool call of the scout's engagement returned (a search hit, or a `read_block` it read). Findings and `read_block` may name only seen locators; the fold checks this again from the log (ADR 0054).

**Rendered locator**:
A raw locator as the scout's model sees it: `&`, `"`, `<` and `>` escaped (`escape_locator`). Code stores raw locators only. The scout may cite either form (ADR 0071); for P3's citation scoring ADR 0050 D5 still allows the rendered form only.

**Provenance check**:
The rule that every locator and search ID a scout proposal names was returned or made by an earlier tool call. A failure is a charged rejection (`provenance_unseen`), checked when the proposal arrives and again in the fold (ADR 0054).

**Repeated search**:
A scout search whose BM25 words (the lower-case words the index reads) are the same set as those of an earlier search whose results are in full in the prompt the proposal answered. It is not run: a charged rejection (`search_repeated`) that also spends one tool call. A search whose results no longer show may be repeated. Every resume and verify rebuilds the prompt of each logged search and aborts on one that was a repeat (ADR 0075).

**Demo question set**:
The owner's questions about the docs in `demo/questions.jsonl`, each with one to five expected `(doc, heading)` sections. It is read by `sources.read_demo_records` and nothing else, checked against the corpus before any model call, and recorded in the fingerprint by hash and count only. It is the population of the demo experiment, not an evaluation set (ADR 0055), and, like the request, is accepted only as committed at HEAD at that exact path with no link, byte for byte or differing only by CRLF line endings (ADR 0060).

**Typed change**:
The one change the `experiment` role proposes to the baseline retrieval config: `larger_top_k` (a rise in `retrieval_top_k`, at most 20) or `reweight_fusion` (a rise in `bm25_weight`, at most 4.0). Code checks it is a rise inside the cap with exactly one differing leaf, and records a refusal as `intervention_unsupported` or `experiment_invalid` (ADR 0055).

**hit@k (demo)**:
For one demo question, 1 if any block retrieved at the config's own `retrieval_top_k` lies in any expected section (a section includes its subsections), else 0. A measurement is the hit count, the question total and the IDs of the questions that hit, never a float rate. It is not the section 11 retrieval metric (ADR 0055, ADR 0076).

**Gained and lost questions**:
The questions only the changed config hits (gained) and only the baseline hits (lost), paired by ID. `spec.md` names them; the console counts them. A larger `retrieval_top_k` loses none (ADR 0076).

**Retrieval identity**:
What an in-memory retrieval measurement was made with: corpus, parser, chunker, index, embedder, reranker and config. It has no generator fields; its hash is the measurement's fingerprint (ADR 0055).

**Result digest**:
The SHA-256, in `tool_called.result_sha256`, of the canonical JSON of the raw locators and capped texts a scout tool gave (ADR 0058). It binds a logged call to the text the tool gave, which a prompt need not have shown in full. Every resume replays each logged call and aborts `event_malformed:invalid_value` if the locators or the digest differ. The tool's name and argument are bound by the event, not by the digest.

**Prompt cap**:
The most characters one request to a role's model may hold (12 000, `gateway.MAX_PROMPT_CHARS`), checked before the call is charged and fingerprinted in `roles` (ADR 0058). It bounds one request, not throughput, and counts characters as a proxy for tokens at roughly 3 to 1. The scout drops the text of older results to fit it; a prompt still over it is `engagement_stopped{prompt_too_large}`. Every resume rebuilds the prompt of each logged charge and size stop and checks it both ways: a charge fitted, a stop did not (ADR 0059).

**Start envelope**:
What every version of an event log shares about its first event: actor `engine`, kind `engagement_started`, event ID `engagement:started` and a `fingerprint` that is a dict in the payload. A resume reads only these, from the raw event, to check the fingerprint before the fold applies the current payload models, so a log from older code reports what changed and not `missing_field` (ADR 0059).
