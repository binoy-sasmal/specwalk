# Specwalk: High-Level Project Plan (v4.0)

*Project name: **Specwalk** (repository `specwalk`, Python package and CLI `specwalk`, benchmark `specwalk-bench`). Status: ready to start P0, December 2026. Revised after three independent audits and a review against the [AI System Design Guide](https://github.com/ombharatiya/ai-system-design-guide) (chapters 06, 07, 08, 10, 12, 13, 14). v4.0 records the owner decisions of 2026-12-10 (see "Changes in v4.0").*

> **One-liner:** A multi-agent discovery system that turns a vague AI request into a data-checked spec, a golden eval set and tested architecture decisions, and proves those decisions with a downstream RAG build.

**Key decisions**
- **Multi-agent, with a reason for every agent.** Five agents, each with a concrete justification. Models propose; deterministic code enforces permissions, state transitions and budgets.
- **The core interaction:** the interviewer establishes what users need while the data scout independently checks what the corpus supports. When the two disagree, the system decides whether the conflict is worth a stakeholder's time.
- **Closed loop.** Architecture choices are falsifiable predictions, tested by an experiment agent on Specwalk's own RAG module (section 8). Acceptance questions are a sealed, time-based holdout.
- **Solo, public and reproducible.** Built by one person as an open-source project. The reference case uses a public open-source project with real user questions, so anyone can reproduce it (see "Solo setup" below).
- **Usable by others.** An Agent Skill drives the engine through MCP. The first release ships a minimal MCP server; the Skill and the two-client test come later (section 14).
- **Lean first release.** P0 → P0.5 → P1a (lean) → P3 (lean). Agent and RAG code may be built before the seal on synthetic data and the frozen corpus docs only (section 14).
- **No fixed deadline.** Work is split into phases with gates; confirming a decision, measuring an uncertainty and deciding not to build are all valid outcomes.

### Solo setup

The product is designed for real engagements with decision owners, source owners and custodians. **Evaluating the project**, however, is done by one person, so the roles the audits assumed are filled as follows:

| Role in the plan | Solo substitute | Limitation |
|---|---|---|
| Real case and decision owner | **Public reference case:** an open-source project with versioned documentation and active GitHub Discussions or issues. The owner decision is written down by the project author: **what the pilot promises to answer, from which documentation version**, e.g. *"Can a docs assistant for project X answer user questions about version N, and which kinds of question can it safely promise to answer?"* | A public case, not a customer engagement; presented as "real users, public data". The pilot decision, cost of error and acceptable coverage threshold are the author's judgements and are labelled as such. |
| Real user questions | Discussion and issue texts, word for word, collected **before** reading the docs | Askers may not reflect every user group |
| Source versions | Docs versioned through git tags and releases | — |
| Ground truth and confirmed gaps | Maintainers' accepted answers, and replies confirming something isn't documented | Not every question has a maintainer answer. A maintainer reply is evidence about the version and circumstances discussed; a working fix in a thread does **not** show the answer was documented at the cutoff. |
| Acceptance custodian | **Time-based holdout:** a script collects questions posted after a cutoff date, with their maintainer answers, and seals them (separate private repo or encrypted file) before any Renovate discussion reaches an agent or RAG run. Code may be built in parallel on synthetic data (section 14). The author doesn't read them before all three systems' predictions are locked. | An auditable self-blind procedure under the author's control; independent custody would be a stronger claim |
| Independent evaluation (Later, P4) | **Hyper-τ-bench**, written and held out by others | Measures the whole discovery intervention end to end (not RAG); an interviewer-specific claim needs a run that varies only the interviewer |
| Second engineer for the handover (Later, P4) | **A coding agent** from a different vendor builds from the handover bundle in a clean environment with builder-visible inputs only; every repair, clarification, workaround and failure is logged, and the result must reproduce | A machine-handover claim, not human usability. Vendor diversity doesn't guarantee independent blind spots. |
| Stakeholders to interview | **Simulators based on real discussion threads**: facts the asker knew are kept separate from maintainer-only answers; unsupported follow-ups get "unknown"; development personas come from the non-reserved development pool and evaluation personas from the pre-window pool (discussions created in [2025-06-01, 2025-12-01)); personas hold asker-known facts only (ADR-0010) | Simulated, not live. The author still chooses threads and what each persona knows. Human minutes, deferral and automation bias can't be inferred from simulators. |
| Human review (cheapest credibility gain) | **One asynchronous review** by a maintainer or experienced project user after P0: show the proposed promise, one costly error and two concrete examples; ask which questions they would promise to answer and what they would send to a human. Publish the correction and how it changed the scope, with permission. | Optional; no standing collaborator needed |

**Choosing the reference project:** active Discussions with maintainer answers, documentation across several versions, known outdated or missing documentation, and an open licence that allows redistribution.

**Decisions recorded in v3.6** (details in `pre-registration.md`):

| Decision | Choice | Reason |
|---|---|---|
| Reference project | **renovatebot/renovate** ("Request Help" Discussions, tagged `docs/usage`) | Largest two-sided pool where the accepted answer was both written and accepted by core maintainers (possibly two different people): 77 before / 65 after a 1 June 2026 cutoff. FastAPI (25 / 30) is the runner-up; Haystack failed the gate (no accepted answers before the cutoff); DuckDB was too small (at most 10 / 12). Docs licence: AGPL-3.0. |
| Generator model | **gpt-oss-120b**, pinned | Open weights (Apache 2.0); training cutoff June 2024, two years before the holdout; servable by several providers. |
| Holdout cutoff | **1 June 2026, 00:00 UTC** | Valid only for generators whose training cutoff is before it. A generator with a later training cutoff needs a fresh holdout with a later cutoff and a new pre-registration. |
| Second model family | **DeepSeek** for the stakeholder simulator and the development LLM judge | Different family from the agents, so simulator and judge don't share the interviewer's blind spots. Not used as the generator (training cutoff unconfirmed; model names change). |
| Development stack | Fake provider for unit tests → local or Groq `gpt-oss-20b` for plumbing → Groq free tier `gpt-oss-120b` for agent development → one pinned paid provider for frozen runs | Free-tier limits (about 200K tokens a day on Groq) are the bottleneck, not cost; frozen runs cost well under $1. Provider switching is allowed only during development. |
| Embeddings and reranker | Local models, pinned | Free, no rate limits, reproducible. |
| Local infrastructure | Docker Compose: Postgres + pgvector (+ Langfuse) | No AWS emulator: the project doesn't run on AWS, and emulated Bedrock only checks request formats. Revisit if the engine is ever deployed on AWS. |
| Known post-cutoff information | Renovate PR #43679 (`local>` preset clarification, merged 1 June 2026) | Disclosed in the pre-registration; not used to guide the build, only as a later check. |

**Selection gate (checked before committing to a project):**
- Enough **distinct, version-resolvable information needs on both sides of the cutoff** after duplicate removal (aggregate counts only, so the holdout isn't read). A forum dominated by environment-specific debugging, unanswered reports or repeated upgrade questions makes a poor acceptance set.
- A **development-only sample** shows questions can be judged from the frozen docs.
- **Redistribution permission for discussion text** is checked separately from the docs licence.
- A **separate development pool** is reserved for the P1a "unseen variation", so the P3 holdout stays sealed.

---

## 1. What it is

A multi-agent system for the discovery phase of an AI project, the work a forward-deployed engineer does before building. It interviews stakeholders, investigates their real data, and produces a spec, evaluation sets and tested architecture decisions that a builder or coding agent can act on.

Initial focus: **internal knowledge assistants (RAG)**.

## 2. Why it is useful

- Misunderstood objectives, unsuitable data and infeasible use cases are documented causes of AI project failure ([RAND, 2024](https://www.rand.org/pubs/research_reports/RRA2680-1.html)).
- Agents in particular skip discovery. In [Hyper-τ-bench](https://sierra.ai/blog/hyper-t-bench-evaluating-agents-that-build-agents) (Sierra, September 2026), the best solo configuration of a developer agent, building a customer-service agent from business records and a simulated client, passed 23.9% of held-out tasks, against 82.2% for an engineer paired with the same class of model. On tasks where the simulated client alone held context for 20–25 requirements, the developer agents asked at most four questions.
- Structured tools already exist: spec-driven development (GitHub Spec Kit's clarify step, Kiro, BMAD), design worksheets (Google PAIR), research on adaptive LLM interviews (LLMREI), and Hyper-τ-bench as a benchmark for agents that elicit requirements and then build. This project's focus is to **check stakeholder claims against the real data**, **trace every requirement and design choice to source evidence**, and **test architecture decisions downstream**. (The public write-up will describe the workflow actually demonstrated, rather than claim what other tools lack.)

## 3. Who the users are

| User | What they get |
|---|---|
| Forward-deployed engineers, solution architects, AI consultants | Evidence-backed discovery and a build-ready handover |
| Decision owners | A clear decision (build / scoped pilot / don't build) backed by inspectable evidence |
| Internal AI / platform teams | Consistent intake for AI use cases |
| Builders and coding agents | Spec, development eval set, tested configs, through CLI, MCP or the Skill |

## 4. What it does (one engagement)

1. **Collect needs first.** Record real user questions word for word, the current workflow and its baseline (e.g. handling time), the costly error, the build decision currently being considered, and the evidence that would change it. All of this happens **before** looking at documents.
2. **Interview.** Ask adaptively within a budget of stakeholder time, push back on vague answers, record unknowns as assumptions. Ask only where the answer would change a decision; work that doesn't depend on the answer continues.
3. **Investigate the data.** Read-only, sampled, versioned. Record how the sample was selected and what it may leave out.
4. **Check answerability.** For each question, scoped to a user role, a source version and the sample: *evidence found*, *unresolved in the authorised sample*, or *gap confirmed by the source owner*.
5. **Resolve conflicts.** When the evidence contradicts a stakeholder claim, decide whether to spend a stakeholder question on it, escalate it, or record it as an open risk. The stakeholder's own view is recorded **before** the agents' findings are shown, to limit automation bias; how often stakeholders simply defer to the agents is measured.
6. **Experiment.** Turn each consequential uncertainty into a falsifiable prediction and test it on the development set.
7. **Hand over.** Export what the builder may see; acceptance material stays sealed.

## 5. Multi-agent architecture

### Agents

| Agent | Responsibility | Why it is an agent |
|---|---|---|
| **Supervisor** | Proposes the next step: which agent to run, what to ask, what to escalate | Adaptive routing under uncertainty. **Code decides** whether the step is allowed (see Coordination). |
| **Interviewer** (one session per stakeholder) | Chooses the next question within the stakeholder's time budget; pushes back; records answers with who gave them | Adaptive questioning in conversation; isolated context per stakeholder |
| **Data scout** | Chooses the next authorised inspection when a parser drops content, sources disagree or known evidence is missing | Adaptive investigation; keeps bulky raw data out of other agents' context |
| **Experiment agent** (solution architect) | Turns a consequential uncertainty into a falsifiable prediction, submits it as a typed experiment to the authorised runner, reads the diagnostics, decides the next experiment or stops | A genuine act → observe → adjust loop with tools |
| **Eval designer** (development only; Later, P2) | Finds behaviours the development set doesn't yet cover, asks for adjudication, refines development cases | Adaptive coverage search. **Does not write the acceptance set** (see section 9). |

**Deterministic tools, not agents:** inventory, parsing, profiling, retrieval, state validation, schema checks, provenance checks, permission and version checks, budget accounting.

**Semantic checker (Later; kept only if earned):** not in the first release. A narrow second reader for disputes such as whether a cited passage actually supports a policy claim. It is retained only if the ablation shows it catches costly mistakes at an acceptable rate of false alarms and owner review time.

### Coordination: models propose, code decides

- **State machine.** Phase transitions, which agent may write which fields, budgets and approval validity are enforced in code. The supervisor's proposals are checked against those rules.
- **Proposals, not overwrites.** Every change is a typed proposal with a stable ID and a base revision. It is committed once; stale writes are rejected explicitly.
- **Safe to replay.** A resumed engagement restarts an interrupted step from the beginning, so any step that records an answer, charges a budget or sends a question must be safe to run twice. This is tested by crashing between recording an answer and acknowledging it.
- **Dependency tracking.** Evidence → requirement → config → eval item. Replacing a source or reversing an approval invalidates everything downstream of it.
- **Budgets per engagement**, covering retries, model calls, parser trials and fan-out. Token and cost caps and a spending-rate breaker are enforced **at a gateway outside agent code**, so an agent can't skip its own check. Every loop has three kinds of stop condition: success (a goal check that passes), failure (retry limit), and limits (iterations, time, tokens, no progress such as repeated calls or near-identical plans). When repeated work adds no new evidence, the system stops and returns its best partial result with the decisions still open.
- **Least privilege per agent.** Each agent has its own tool permissions and its own identity in traces: the scout is read-only. The experiment agent **proposes typed experiments**; a separately authorised runner performs index builds and evaluation runs. The agent itself holds no write tools and no outbound network access, so this is consistent with removing write tools whenever untrusted evidence is in context (section 11). No agent ever has more access than the person who started the engagement.
- **Durability decision.** A plain state machine over an append-only SQLite event log, plus idempotency keys, is sufficient (owner, 2026-12-12; the C2 ADR, which narrows ADR 0004), because no step has irreversible external effects. A durable-execution engine (e.g. Temporal) is not needed.
- **Edits are forks.** Rewriting past state creates a new branch; the original is kept for audit.
- **Waiting vs. blocked.** Waiting for a person is a different state from being unable to proceed. Every conflict has an owner and an expiry. **Silence never counts as approval.**
- **Who answered, who approved.** Every answer and approval records the respondent explicitly, separately from the chat or thread ID. Agents and hosts see only what their role allows, including in traces, citations and pending questions.
- **Stack:** a plain state machine with an append-only SQLite event log (owner, 2026-12-12; LangGraph was the earlier choice and may be revisited), Pydantic, a provider-neutral model layer, per-agent tracing.

## 6. What it considers

- **Business:** outcome, user workflow and baseline, costly error, decision owner, the decision being considered, risk tolerance, stakeholder time budget
- **Data:** sources, versions, how the sample was chosen and what it may miss, formats, quality, freshness, **outdated content**, permissions by role, PII, which source is authoritative
- **Technical:** latency, request volume, cost budgets, integrations, human review points
- **Regulatory inputs:** intended use, personal data handling, retention, data transfers, responsible reviewer. These are recorded for a human assessment; the tool makes no compliance determinations.
- **Adoption:** what would make users ignore the system

## 7. What it produces

**Visible to the builder**

| Output | Description |
|---|---|
| `spec.yaml` | Requirements with evidence, decision owner, approval state, dependencies. Evidence uses block-level locators (`doc / page / block`) plus parser name, version and tier, so a reviewer can open exactly the cited region. |
| `data_report.yaml` | Sources, sampling method and limits, parser findings, permission model, answerability per question |
| `decisions.md` | Each architecture decision as a falsifiable prediction: hypothesis, evidence, experiment, result, decision. Values without case-specific evidence are marked as *unexamined settings*. "One candidate", "search only" and "don't build" are allowed outcomes. |
| `configs/*.yaml` | Configs that follow an **explicit config contract**; the runner rejects unsupported fields |
| `eval/dev.jsonl` | Development questions with expected evidence (stable source spans) an expected action (answer / decline / clarify / refer), case flags (restricted, outdated), and its origin: pool case or designer-added (never derived from reserved or holdout material) |
| `assumptions_and_risks.md` | Open decisions, conflicts, sampling limits, feasibility verdict |
| `decision_brief.md` | One to two pages for the decision owner, generated (never hand-written) from `spec.yaml`, `decisions.md`, `data_report.yaml` and the eval results, with every claim linked to its evidence. Contains the request in the stakeholder's words, the proposed promise (question types in and out), risk findings and gaps, evidence, success thresholds, cost and latency estimates, and the open decisions with approve and decline fields. It is what the decision owner approves, with the approval bound to its hash. It summarises and asks; it is not a PRD (ADR 0013). |
| `data_card.md` (draft) | Provenance, how each corpus was acquired, licensing, PII findings, known gaps. Built from the scout's findings, for a human to complete. |

**Sealed (held by a custodian in real engagements; a time-based holdout in the reference case), never in the builder's workspace, tools or traces:** acceptance questions, expected evidence, source snapshot, allowed roles, scoring rules, ambiguity policy.

**Untrusted content:** text taken from documents is exported as quoted, typed evidence and marked as untrusted. It is never turned into instructions, and downstream models are expected to treat it as data.

## 8. Closed loop with Specwalk's RAG module

Architecture decisions are tested on Specwalk's **own RAG module**, built in this repository (ADR 0040, which supersedes ADR 0008). No external RAG project is a prerequisite.

**The module**
- **Retrieval:** hybrid: BM25 plus dense retrieval with the pinned embedding model (`BAAI/bge-base-en-v1.5`, pre-registration section 10).
- **Reranker:** local, pinned at P0.5 (pre-registration section 10).
- **Generator:** as pre-registration section 10 fixes it: `gpt-oss-120b`; the frozen-run provider and settings are recorded in the freeze artifact at P3.
- **Corpus:** the docs as built from the authoritative corpus commit (pre-registration section 4), never vendored into the repository (ADR 0006).
- **Runner:** a separately authorised runner in this repository performs index builds and evaluation runs. The experiment agent only proposes typed experiments (ADR 0009).

**Requirements, built at P0.5 (only what the first experiment needs)**

| Requirement | Why |
|---|---|
| Ingestion keeps block locators, source versions and parser identity | Evidence must lead back to the exact cited region |
| Development and acceptance sets are runner inputs; acceptance is read only in a separate, sealed environment | No fixed golden-set path; acceptance stays out of the builder's workspace |
| **Fingerprint covers corpus, parser, chunker and index identity; isolated index per run** | A re-ingestion or chunking change would otherwise hide the very effects being tested |
| Typed config contract; unsupported fields are rejected | A discovery config is either accepted without repair or rejected at the boundary |
| Role-scoped retrieval (a principal or role argument on search) | Makes permission tests possible |

Role-scoped retrieval follows later, unless P0 selects restricted data or disclosure as the costly error; then it must be enforced and tested before that corpus enters the pipeline.

**The loop**
1. **Pinned runner.** Every experiment pins the corpus and index identity, parser and chunker versions, retrieval settings, model and cache policy, and runs on an isolated index with a fresh evaluation cache.
2. **One uncertainty at a time.** The first experiment changes a single variable. *Example:* a stakeholder needs an exception that appears in a table; the parser drops that row. Compare the current parser with a table-preserving one, holding retrieval and generation fixed. Measure whether the row survives parsing, authorised evidence recall at top-k, supported answers, and the added ingestion cost. If the row survives both parsers, the hypothesis fails, and that is reported.
3. **Same runner for the default and the discovery-informed build.** Anything the builder had to repair or improvise is logged as a handover defect, not credited to discovery.
4. **Freeze, then accept.** The frozen build is scored once on the sealed acceptance set, in a separate environment. Results are reported as raw counts with denominators, by label state, with restricted and outdated cases flagged, with human adjudications and disagreements.
5. **Diagnose along the provenance chain:** source span → parsed text → index membership → authorised retrieval rank → context given to the generator → final claim. Failure classes: ingestion loss, chunking artifact, missed chunks (low recall), wrong chunks (low precision), stale embeddings or index, wrong version, permission error, lost in the middle, unsupported answer, made-up citation, over-hedged answer, faulty expected answer, ambiguous request. Retrieval is also measured per component (Recall@k, MRR, nDCG) alongside supported answers.
6. Acceptance failures that inform a change become regression cases. Any later acceptance claim needs fresh held-back cases.

### The experiment agent's option catalogue

Each option is linked to the failure pattern that justifies trying it, so proposals are evidence-driven rather than generic:

| Failure pattern observed | Candidate intervention |
|---|---|
| Content lost or garbled during parsing (tables, scans, reading order) | Higher parser tier, table-preserving parser, OCR route |
| Answer split across chunk boundaries, or chunks missing context | Parent–child chunking, contextual chunking / contextual retrieval |
| Exact terms (codes, IDs, names) missed despite hybrid retrieval | Change the weighting between BM25 and dense results (the module is hybrid by default) |
| Relevant chunks retrieved but ranked low | Larger top-k before reranking (the module reranks by default) |
| Multi-part questions retrieve only one part | Query decomposition, HyDE |
| Answers need chains of relationships across documents | GraphRAG, **only if** at least 30% of sorted retrieval failures need multi-hop links |
| Outdated or low-authority sources outrank official ones | Source authority and version as ranking signals |

Options without case-specific evidence are recorded as unexamined settings, not decisions.

## 9. How we know it works (evaluation)

**Acceptance integrity**
- **Time-based holdout:** acceptance cases are questions posted after a cutoff date, collected by script with their maintainer answers and sealed before any candidate selection, and before any Renovate discussion reaches an agent or RAG run (section 14).
  - **Pre-registered:** cutoff, collection window, eligibility rules, duplicate handling and exclusions are frozen before any results are inspected. A hash and group count of the holdout are recorded.
  - **Time boundaries apply to replies and edits too:** a pre-cutoff development thread can acquire a post-cutoff answer, which is excluded. Persona and development inputs use only cutoff-valid material.
  - **No live access:** evaluated agents have no live GitHub or web search. Cases are split by underlying information need, so paraphrases of the same question can't fall on both sides of the cutoff; near-duplicates of development questions are removed from the holdout by script. (In real engagements, an independent custodian holds this set.)
  - **Corpus frozen at the cutoff.** Maintainers often update docs because of a question, so each holdout question is scored against the docs **as they were at the cutoff**. Anything missing then is a genuine gap, and the expected action is to decline (label state *not documented*).
  - **Version mentions are a triage signal.** The script tags questions by the version they mention. If the frozen docs explicitly support "unavailable in this release", that is a valid answer; *not documented* may be assigned only after the full evidence search in pre-registration section 12, with the search recorded; otherwise the case is *undeterminable*, not an automatic decline.
  - **Order: freeze → predict → label blind → score.** Commit the scoring rubric before opening the holdout; lock the predictions of every compared system; then label expected evidence from the question, the maintainer reply and the frozen docs **while predictions stay hidden**; score once afterwards.
- **Three outcomes on the same questions:** closed book (no retrieval), default RAG, and discovery-informed RAG. Closed book vs. RAG shows the effect of supplying retrieved context (it can't rule out memorisation); default vs. discovery-informed RAG, with all other settings fixed, isolates the value of the tested discovery decision. Public discussions are likely in training data, so the cutoff is set after the generator model's training cutoff where possible.

**Eval integrity**
- Acceptance and held-out data are kept out of every agent's sandbox, including git history, caches and mounted volumes; no shared writable storage between runs.
- **Holdout isolation is enforced before P3**, since the acceptance result depends on the builder having had no access to held-out material through files, history, mounts or caches. The isolation sentinel tests (pre-registration section 9.6) cover the RAG module's index and caches. The expanded integrity suite (P4) is Later.
- **Harness canaries** (tasks that are impossible because of how the harness is set up) are included; a "pass" on one means the harness is broken. These are distinct from **valid declines**: correctly declining an unanswerable request passes.
- What actually ran is recorded from the executing side, never taken from an agent's own account.
- **Development runs return executor-measured diagnostics** to the experiment agent: at which stage of the provenance chain the evidence was lost (parsing, indexing, ranking, generation). It needs this to choose its next experiment. It never receives grader rationale or anything from the acceptance set, which stays sealed.
- Any LLM judge is calibrated against human labels on a sample, and the agreement rate is reported. Judge calibration is Later (P4); until then the development judge informs development only, and it never labels or scores acceptance (pre-registration section 10).
- Simulator models and versions are pinned; changing the simulator changes the test.

**The main comparison (done thoroughly)**
- **Interviewer + scout vs. a single agent with the same tools**, using the same model, total budget and opportunity for a second pass. Both arms use **the same routing policy, downstream stages, evidence access and total resources**, and the same stakeholder facts and response policy (follow-up questions may differ). Otherwise a win belongs to the whole supervised workflow, not to the pair. In real interviews, the order in which arms are run is accounted for, since a stakeholder who has already answered one arm may answer the second better. Paired runs repeated several times; reviewers don't know which variant produced the output; per-case differences reported alongside actual spend and stakeholder minutes (with simulators: simulated turns and review requests, since human minutes can't be inferred from simulator behaviour). The rule for keeping the multi-agent design is decided **before** testing and tied to the costly error and an acceptable review burden.

**External benchmark: Hyper-τ-bench (Later, P4)**
- Run a developer agent on [Hyper-τ-bench](https://github.com/sierra-research/hyper-tau-bench) (**pinned version**, since its scoring has changed) with and without the discovery system in front of it, scored on the benchmark's own held-out tests. This is an evaluation the project author didn't write. It measures the contribution of the **whole discovery system**; claiming an effect specific to the interviewer requires a run that varies only the interviewer. Caveat: the benchmark builds customer-service agents with tools, not RAG, so the RAG side is still tested through Specwalk's RAG module.

**Lighter checks (Later, P4)**
- Experiment agent vs. a bounded, rule-based candidate generator, under the same trial budget.
- Supervisor vs. fixed routing, spot-checked on the same frozen routing decisions.
- Eval designer's important coverage additions vs. a fixed coverage checklist.
- Semantic checker on vs. off, replayed on a frozen intermediate state (once the checker is built).
- Adaptive scout vs. a fixed inspection sequence using the same tools.
- Checklist (the Skill's fallback) as a separate comparison of the actual user experience, not a controlled baseline.

**Two levels of testing**
- **Mechanism tests** replay a frozen intermediate state (e.g. does the checker catch an unsupported policy claim?).
- **End-to-end runs** on paired cases check whether a correction survives all the way to the handover. Interviewer behaviour is never tested on a frozen transcript, since that removes the adaptive behaviour being tested.

**Regression scenarios (Later, P4)**
- Planted scenarios with stakeholder simulators, used to catch regressions only.

**Handover test (Later, P4)**
- A **coding agent from a different vendor than the engine's main model** builds from the builder-visible bundle in a clean environment, with no access to the author's workspace, so shared blind spots can't make the handover succeed for the wrong reasons. Each clarification it needs, each workaround, each failure and the time taken are logged, along with the acceptance outcome. This tests the main use case; a human handover test can follow if someone volunteers. Neither is a general usability claim.

**Scope of claims**
- One external case supports a case study. Broader claims about discovery quality need more independent cases.

## 10. Packaging and distribution

```
specwalk (Python package + CLI)    ← multi-agent engine
├── CLI                            ← main interface
├── RAG module and runner          ← hybrid retrieval, reranker, generator; runs typed experiments (section 8)
├── MCP server                     ← start / get pending question / answer / resume / export (minimal in the first release)
└── Agent Skill (SKILL.md)         ← entry point for others; drives the engine through MCP (Later)

specwalk-bench                     ← regression scenarios, simulators, scorer
```

- **Pending questions through MCP's Multi Round-Trip Requests.** In the stateless MCP 2026-07-28 spec, a tool returns `resultType: "input_required"`; the client fulfils the embedded requests and reissues the original call with `inputResponses`, echoing `requestState` when supplied. Each engagement is passed as an explicit handle created by the engine, so state lives in the engine, not in the session. **The fallback (pending question returned from a normal tool call, answered in a later call) is used whenever the client lacks the required elicitation capability**, including clients on the new revision.
- **Model access:** sampling through the client is deprecated, so the engine uses the user's own model key.
- **Modular model layer:**
  - Code asks for a **role** (`generator`, `interviewer`, `scout`, `experiment`, `eval_designer`, `supervisor`, `simulator`, `judge`), never a provider. `registry.yaml` maps each role to provider, model and parameters, so switching to Anthropic, OpenAI, Bedrock or others is a config change.
  - Adapters: `openai_compat` first (Groq, OpenAI, DeepSeek, Cerebras, Together, OpenRouter, local vLLM / Ollama, via `base_url`), then `anthropic`, then `bedrock` (Converse API) when needed.
  - **Capability profile per model:** tool calling, structured output, reasoning-effort parameter, context size, rate limits, **training cutoff**, and **where data is processed**. The harness refuses an acceptance run if the generator's training cutoff is on or after the holdout cutoff, and the registry can block providers for confidential corpora.
  - Shared rate limiter (reads `retry-after` and rate-limit headers), budget gateway, and a response cache keyed by provider, model, parameters and prompt hash.
  - Provider, model and parameters are part of every run's fingerprint. API keys come from environment variables only.
  - Contract tests per adapter; a fake provider for unit tests. The Bedrock adapter is tested with stubbed responses plus a short live smoke test.
- **Compatibility claims (Later, full P1b) are limited to two named, versioned clients**, tested for: clean setup, missing key or server, a declined question, a restart, and a duplicate submission.
- **Fallback:** without the engine, the Skill runs a guided checklist inside the host agent.
- **Deferred (Later):** the Skill and the two-client compatibility test (full P1b), Claude Code plugin, public leaderboard, Confluence connector, multi-stakeholder interviews.

## 11. Trust, security and privacy

- **Documented data path** for each named host. That includes the fact that a locally running engine still sends text into the host's (possibly cloud-hosted) chat.
- **Deletion boundary:** a clear list of what the engine can delete (sessions, checkpoints, traces, exports) and which copies others control (host chats, model provider records).
- Read-only, sampled, versioned access approved per source, with an audit log; PII redaction; an option to use a model the customer hosts.
- Permissions by role tested end to end, including traces, citations, pending questions, eval exports and handover.
- **Layered defence against prompt injection from documents:**
  1. Trust labels (system, user, retrieved-untrusted, tool output) travel with the content through the pipeline.
  2. Untrusted text is quoted and wrapped as data.
  3. **While untrusted text is in an agent's context, it loses write and network tools.**
  4. Outbound requests are limited to an allowlist.
  5. Outputs are checked for exfiltration markers, as a backstop only.
- **Parser workers are sandboxed:** they handle untrusted files, so they run with no cloud metadata access and restricted outbound network.
- **Approvals bound to what was shown:** each approval is tied to a hash of the exact spec revision or artifact the person saw, and expires. An approval shows the exact artifact being approved: the brief for the build decision, the spec items for item approvals. A summary of a different artifact is never shown in its place; the brief links to the full spec revision it was generated from. Answers relayed through someone else's chat stay *pending* until the decision owner confirms through an identified channel.
- A test for content that is correctly retrieved but outdated.
- The reference case uses an openly licensed public corpus that may be redistributed.

## 12. Scope and non-goals

- **In scope:** discovery, data investigation, answerability, tested architecture decisions, development eval design, handover, downstream validation on Specwalk's own RAG module.
- **Out of scope:** production connectors, hosting, building final systems for customers, compliance determinations.

## 13. Risks

1. **Acceptance measures agreement with the author** → sealed time-based holdout collected by script, separate environment, split by information need, Hyper-τ-bench as an evaluation written by others (Later), fresh held-back cases (a later cutoff) for every new acceptance claim.
2. **Downstream gains credited to the wrong component** → same pinned in-repo runner, one variable changed; builder repairs logged as handover defects once the handover test runs (Later).
3. **Plausible architectures mistaken for useful predictions** → falsifiable hypotheses; unexamined settings marked as such.
4. **Solo author bias** (one person writes the code, picks the case and makes the owner decision) → public case with real user questions, holdout sealed by script, simulators based on real threads, external benchmark (Later), claims limited to "real users, public data".
5. **Unsuitable reference project** (too few maintainer answers, little version history) → selection criteria checked in P0 before committing; switch projects if they aren't met.
6. **The sample can't support the promise** → record how the sample was selected and its limits; test for outdated content; gaps confirmed by maintainer replies where available, otherwise left as *unresolved*.
7. **Host boundary failures** (data paths, deletion, who approved) → documented per host; tested with the full P1b (Later). The first release makes no host compatibility claim.
8. **Rigour turning into a research programme** → a lean first release (P0 → P0.5 → P1a → P3); one thorough main comparison; everything else stays a lighter check or waits.
9. **Building before the seal lets Renovate content shape the build** → before the seal, agent and RAG runs use synthetic data and the frozen corpus docs only; no Renovate discussion enters any agent or RAG run until the seal (section 14).

## 14. Phases and gates

**First release:** P0 → P0.5 → P1a (lean) → P3 (lean). Everything under "Later" starts only after the first release.

### Parallel build before the seal

- Agent and RAG code may be built and tested **before the holdout is sealed**, using **synthetic data and the frozen corpus docs only** (ADR 0041).
- **No Renovate discussion** (development, P1a reserve, pre-window pool or holdout) is used by any agent or RAG run until the holdout is sealed.
- Stage A tooling is not an agent or RAG run. Collection, the P1a reserve, duplicate detection with the pinned embedding model and the judgeability sample run as pre-registration sections 7–9 define them.
- The pre-seal tracing limit is unchanged: the judgeability sample is the only tracing before the seal (pre-registration section 8). Candidate selection still waits for the seal.
- **Build in parallel, gate in order.** The P0.5 and P1a gates are checked after the seal, on development data. The reranker is pinned at the P0.5 gate (pre-registration section 10), so its choice never rests on synthetic data alone.

### First release

| Phase | Deliverable | Gate |
|---|---|---|
| **P0: A decision worth testing (solo)** | 1. Pick the reference project against the selection criteria. 2. Write down the owner decision, the costly error and what evidence would change it, **before** reading the docs. 3. Follow `pre-registration.md`: stage A commit → development collection → P1a reserve → the pre-registered judgeability sample (20 development cases traced by hand through the frozen docs, recording where evidence is found, missing, outdated or ambiguous) → duplicate tuning → stage B commit → holdout collected and sealed once. 4. Any further tracing and candidate selection wait until the holdout is sealed; agent and RAG code may be built in parallel under the rules above. 5. Make the decision in writing: build, scoped pilot (which question types are promised), or don't build. | A written decision that the evidence changed **or confirmed**, a clear costly error, and a sealed holdout. If the project fails the selection criteria, pick another one. |
| **P0.5: RAG module baseline** | Specwalk's own RAG module (section 8), only what the first experiment needs: hybrid retrieval (BM25 + the pinned embedding model), a reranker pinned here, the generator per pre-registration section 10; ingestion that keeps locators, config contract, development set as input, isolated reproducible runs | Checked after the seal. A chunking change produces a new fingerprint; configs are validated; **a baseline run reproduces from a clean index**; the reranker is pinned and recorded. Role-scoped retrieval is enforced and tested here if the corpus is restricted or disclosure is the costly error (consistent with section 8); otherwise later. |
| **P1a (lean): One complete path** | Supervisor and state machine, interviewer (one stakeholder), scout with deterministic tools, versioned proposals, CLI. **Lean experiment agent:** picks one option-catalogue intervention with a falsifiable hypothesis and proposes it as a typed experiment to the authorised runner; the result fixes P3's single configuration difference. Outputs: spec, development eval set (frozen per comparison) and decision brief. One decision-owner approval, bound to the spec or brief hash. Single-agent baseline (the main comparison). Minimal MCP server: start → pending question → answer → resume. **First single-variable comparison** on the RAG module. | On the known case **and one unseen variation**: provenance preserved, risk finding caught or correctly escalated, config accepted by the runner without repair, development result reproduced from a clean index |
| **P3 (lean): Closed loop and acceptance** | Frozen build; one acceptance run on the sealed holdout in a separate environment; diagnosis along the provenance chain; decision brief regenerated with the acceptance results | **First release:** a reproducible result that changed or confirmed a deployment decision. A negative result counts. The main comparison's keep-or-drop rule, decided before testing (section 9), is applied and reported, negative or not. |

### Later (after the first release)

| Phase | Deliverable | Gate |
|---|---|---|
| **P1b (full): Host round trip** | Agent Skill on top of the minimal MCP server; MRTR-based pending questions with the client fallback; two-level approval binding (ADR 0013) and the operator-approval test | The same paused interview completes in two named clients; survives a restart and a duplicate answer; costs and human interventions recorded |
| **P2: Semantic checker and eval designer** | Semantic checker experiment; the eval designer agent (coverage search, adjudication requests, designer-added cases) | The semantic checker is kept only if earned (section 5) |
| **P4: Full evaluation suite** | Lighter checks, regression scenarios, handover test, judge calibration, pinned Hyper-τ-bench run, expanded integrity suite | Pre-registered rules for the lighter checks applied; results published, including negative ones |
| **P5: Distribution and write-up** | Polished Skill and MCP, documentation, a 5-minute case walkthrough | **Interview-ready release** |
| **Other** | Multi-stakeholder interviews, Confluence connector, Claude Code plugin, public benchmark | As needed |

### Build notes per phase

| Phase | Notes |
|---|---|
| **P0** | Write down what the pilot promises to answer, from which docs version, before reading any docs. Run the selection gate. The only tracing before the holdout is sealed is the pre-registered judgeability sample; further tracing and candidate selection wait for the seal, while code is built in parallel (above). Persona construction waits until after the manual P0 decision. Optional: the asynchronous maintainer review once the decision exists. |
| **P0.5** | Narrowed scope (above): reproduce a baseline, not a result. Code is written in parallel with P0; the gate runs after the seal. |
| **P1a (lean)** | Gateway budget caps and stop conditions; per-agent tool permissions; trust labels and capability gating. **Typed experiment interface** between the experiment agent and the authorised runner (the write boundary), before the first comparison. **Document processing limited to the defect observed in P0:** keep source-version locators and parser identity; for a parser comparison, anchor expected evidence to the **original page region or table row**, since each parser may assign different block IDs. Generic parser escalation, OCR routing and MinHash/semantic deduplication are deferred unless the P0 sample calls for them. Freeze and version the development set for each comparison; if a failure reveals a missing case, create a new development version and rerun both configurations. The experiment agent picks its one intervention from the option catalogue, using the failure pattern in executor-measured diagnostics; it doesn't iterate. First generated decision brief, from the spec, decisions, data report and development results (ADR 0013). One decision-owner approval, bound to the hash of the spec revision or brief shown (ADR 0042). Define the main comparison's controls and its keep-or-drop rule exactly before running it. |
| **Before P3** | Holdout isolation enforced: no access to held-out material through files, git history, mounts or caches, including the RAG module's index. The pre-registration section 17 "Before P3" items: serving fingerprint preflighted; provider and generator settings frozen; RAG configuration difference frozen. |
| **P3 (lean)** | Run all three outcomes (closed book, default RAG, discovery-informed RAG). Follow freeze → predict → label blind → score. Decide before the acceptance run how a later handover test (P4) will be scored: if the coding agent reproduces the identical frozen build and index, compare against the existing result; if its build differs materially, log the difference and use fresh held-back cases (a later cutoff) for any new acceptance claim (pre-registration section 10). Regenerate the decision brief with the acceptance results; its links point to scores and run records, never to sealed material. The decision owner approves the build decision against the brief's hash (ADR 0042). Apply the main comparison's keep-or-drop rule and report it with the release. |
| **Later: P1b (full)** | MRTR-based pending questions with an engagement handle; fallback for clients without the elicitation capability. Approval binding at two levels (ADR 0013): item approvals in `spec.yaml` bound to the spec revision they confirm (the decision owner for requirements, the source owner for data facts), and the decision approval bound to the decision brief's hash, which also fixes the spec revision it was generated from; test one attempted approval by an operator who may interview but not approve. |
| **Later: P4** | Expanded integrity suite (harness canaries vs. valid declines, executor-side logs); judge calibration; pinned simulators; pinned Hyper-τ-bench run; spot-checks for supervisor and eval designer. Deferral and automation bias are measured only with real people (e.g. the maintainer review), never from simulators. The handover test is scored by the rule fixed at P3. |
| **Later: P5** | Draft data card output; provider capability profiles; write-up describes the demonstrated workflow. |

**The 5-minute walkthrough (target portfolio artifact):** the promise under consideration → the source evidence that challenged or confirmed it → the decision → the measured downstream consequence on the sealed holdout → what the coding agent still misunderstood in the handover (once the handover test has run).

## 15. Open questions

1. ~~Which reference project?~~ Decided: Renovate (v3.6).
2. ~~The owner decision and costly error for Renovate?~~ Decided: confirmed by the author on 2026-12-05, before reading the docs (`pre-registration.md` section 3).
3. ~~Cutoff and sealing?~~ Decided: 1 June 2026; sealing procedure in `pre-registration.md`.
4. Which single corpus defect and RAG module config change will the first experiment test?
5. What improvement over the single agent justifies the multi-agent design, at the stakeholder's time and cost budget?
6. Which two clients (and versions) define the first compatibility claim (Later, full P1b), and how is identity handled when the operator and the decision owner are different people?
7. Which coding agent attempts the handover, and what counts as a failed handover? (Later, P4)

---

## Amendment to v4.0 (owner decision, 2026-12-12)

- Section 5: the durability and stack lines now name a plain state machine with an append-only SQLite event log instead of LangGraph (milestone C2, owner decision O1; the C2 ADR records it and narrows ADR 0004).

## Changes in v4.0 (owner decisions, 2026-12-10)

- **evalgate-rag decoupled.** Specwalk builds its own RAG module: hybrid BM25 plus the pinned embedding model, a reranker pinned at P0.5, and the generator per pre-registration section 10. Section 8 rewritten; the evalgate-rag prerequisites became the module's P0.5 requirements; the option catalogue reflects a module that is hybrid and reranks by default. Key decisions, Solo setup, sections 5, 9, 10, 12, 13 and 15 updated; section 14 restructured into the first release and "Later", with the build notes moved to match. ADR 0040 supersedes ADR 0008.
- **Parallel build before the seal.** Agent and RAG code may be built before the holdout is sealed, using synthetic data and the frozen corpus docs only. No Renovate discussion is used by any agent or RAG run until the seal. The pre-seal tracing limit (pre-registration section 8) is unchanged; candidate selection still waits for the seal; gates run in order. ADR 0041.
- **Lean first release:** P0 → P0.5 → P1a (lean) → P3 (lean). P1a (lean) holds the supervisor and state machine, the interviewer (one stakeholder), the scout, a lean experiment agent that picks one option-catalogue intervention with a falsifiable hypothesis (P3's single configuration difference), the spec, development eval set and decision brief, the single-agent baseline and a minimal MCP server. Approval is one decision-owner approval bound to the spec or brief hash. The main comparison's keep-or-drop rule is applied at the P3 (lean) gate and reported, negative or not. Later: the full P1b (with two-level approval binding and the operator-approval test), P2's semantic checker and the eval designer beyond freezing the development set per comparison, the full P4 suite (handover test, judge calibration, Hyper-τ-bench, lighter checks, regression scenarios) and multi-stakeholder interviews. ADR 0042, which supersedes part of ADR 0013.
- **Pre-registration unchanged.** It doesn't mention evalgate-rag and has no rule against building before the seal, so no section 16 row is needed. Its "Handover changes (P4)" rule still applies when the handover test runs.

## Changes in v3.9 (decision brief)

- New output: the decision brief, a generated one-to-two-page document for the decision owner, approved against its hash (ADR 0013). Added to section 7 and to the P2 and P3 build notes. Approval has two levels: item approvals in `spec.yaml` and the decision approval on the brief (P1b note). Section 11 clarified: an approval shows the exact artifact being approved. The pre-registration is unchanged.

## Changes in v3.8 (vocabulary and ADRs)

- Vocabulary aligned with `GLOSSARY.md` and the pre-registration: decline (not abstain), expected action and case flags, label states including *not documented*, unexamined settings (not defaults), decision owner, promise, risk finding, groups as the counting unit.
- Development-set cases record their origin (pool case or designer-added); persona pools fixed (ADR-0010).
- Model roles listed in full (eight).
- Decisions from now on are recorded as ADRs in `docs/adr/`.

## Changes in v3.7 (name)

- Project named **Specwalk**: repository `specwalk`, package and CLI `specwalk`, benchmark `specwalk-bench`. Free on PyPI; no existing tool found using the name. SpecPilot and SpecProof were ruled out as existing spec tools.

## Changes in v3.6 (decisions recorded)

- Selection predicate worded precisely (answer author and accepter both core maintainers, possibly different people).
- P0 aligned with pre-registration v2/v3: two-stage commits; the only pre-seal tracing is the pre-registered judgeability sample; "all three systems" wording.

- Reference project chosen: Renovate, with the exploration results and runner-up recorded.
- Generator: gpt-oss-120b, pinned; holdout cutoff 1 June 2026; generator-change rule added.
- DeepSeek as the second model family for the simulator and development judge.
- Development stack, local embeddings and reranker, local infrastructure; AWS emulator not needed for now.
- Modular model layer specified: roles, registry, adapters, capability profiles with training cutoff and data location, automatic contamination guard.
- Known post-cutoff information disclosed.
- Details moved to a separate `pre-registration.md`.

## Changes in v3.5 (after the solo-setup audit)

- P3 order fixed: **freeze → predict → label blind → score** (replaces "label after scoring").
- Holdout pre-registered (cutoff, window, eligibility, dedup, exclusions; hash and count); time limits apply to replies and edits; no live GitHub or search for evaluated agents.
- Version mentions treated as a triage signal; unfound evidence is *unresolved*, not automatic abstention.
- Three outcomes reported: closed book, default RAG, discovery-informed RAG.
- Project selection gate added (distinct version-resolvable needs on both sides of the cutoff, development-only judgeability sample, discussion-text licence, separate pool for the P1a variation).
- Owner decision framed as what the pilot promises from which docs version, labelled as the author's judgement; maintainer replies treated as version-specific evidence.
- Simulator rules: asker-known vs. maintainer-only facts, "unknown" for unsupported follow-ups, fresh threads for evaluation; simulated turns reported instead of human minutes; personas built after P0.
- Hyper-τ-bench wording aligned (whole-intervention claim); handover claim limited to a reproducible machine handover.
- One asynchronous maintainer review added as the cheapest credibility gain.

## Changes in v3.4 (holdout and handover safeguards)

- Closed-book baseline: only the improvement over the generator without retrieval counts; cutoff after the model's training cutoff where possible.
- Corpus frozen at the cutoff; holdout questions scored against the docs as they were then.
- Holdout questions about post-cutoff features tagged by script and scored as abstention cases.
- Holdout unseen only until the freeze; labelling after the freeze is allowed and recorded.
- Handover coding agent from a different vendor than the engine's main model.

## Changes in v3.3 (solo setup)

- New **Solo setup** section: the project is built and evaluated by one person, as an open-source project.
- Reference case: a public open-source project with versioned docs and real user questions from GitHub Discussions or issues; maintainer answers as ground truth.
- Acceptance custodian replaced by a **time-based holdout** collected and sealed by script before any building.
- Second engineer replaced by a **coding agent** building from the handover bundle in a clean environment.
- Stakeholders simulated from real discussion threads; Hyper-τ-bench kept as the evaluation written by others.
- P0 rewritten as solo steps; risks updated (solo author bias, unsuitable reference project); open questions updated.
- The product itself still supports owners, custodians and approvers for real engagements.

## Changes in v3.2 (after the v3.1 consistency check)

- Hyper-τ-bench figures attributed precisely; benchmark version pinned; the P4 run claims a whole-system effect only.
- MCP round trip described precisely (`inputResponses`, `requestState`); fallback used whenever a client lacks the elicitation capability.
- P0.5 gate reproduces a baseline; P1a runs the first comparison; role-scoping gate aligned with section 8.
- P1a document processing trimmed to the defect observed in P0; expected evidence anchored to original page regions or table rows.
- Experiment agent receives executor-measured diagnostics on development runs (replaces the "short verdicts" rule); acceptance stays sealed.
- Holdout isolation enforced before P3; harness canaries distinguished from valid abstention cases.
- Write boundary: the experiment agent proposes typed experiments; a separately authorised runner performs index writes.

## Changes in v3.1 (after the third audit and the design guide review)

- **From the third audit:** main comparison controls defined (same routing, evidence, resources and stakeholder facts in both arms); P0.5 narrowed to the first experiment; development set versioned per comparison; P3/P4 acceptance double-use resolved; relayed approvals kept pending until the owner confirms.
- **Hyper-τ-bench** added as motivation, prior art and an external benchmark.
- **MCP 2026-07-28:** pending questions built on Multi Round-Trip Requests with engagement handles; own model key confirmed, since sampling is deprecated.
- **Eval integrity:** sandbox isolation from held-out data, canary tasks, executor-side logs, short verdicts to the experiment agent, judge calibration, pinned simulators.
- **Document processing:** tiered parsing with validation, block-level locators, parser identity on every block, sandboxed parser workers.
- **Security:** layered prompt-injection defence with capability gating, least privilege per agent, approvals bound to what was shown.
- **Loop control:** budgets enforced at a gateway, three kinds of stop condition, no-progress detection.
- **RAG depth:** experiment agent option catalogue with evidence-based rules, wider failure classes, per-component retrieval metrics, the scout's data checks.
- **Other:** automation bias measured; durability decision recorded; state edits as forks; provider capability profiles; draft data card output.
- Build notes attached to the phase where each applies.

## Changes in v3 (after the second audit)

- Orchestrator becomes a **supervisor agent plus a deterministic state machine** (models propose, code decides).
- Architect becomes an **experiment agent** with an act → observe → adjust loop; architecture decisions are falsifiable predictions.
- Critic split into **deterministic validators** plus an optional semantic checker that must earn its place.
- Eval designer limited to the development set; **acceptance held by a custodian** in a separate environment.
- The **interviewer–scout conflict** made the central multi-agent interaction.
- Coordination safeguards added: proposal IDs and revisions, replay-safe nodes, dependency tracking, budgets, waiting vs. blocked, recording who answered and who approved.
- **evalgate-rag prerequisites** added as P0.5.
- Pinned runner, single-variable first experiment, provenance chain, stable source spans as ground truth.
- MCP uses the **pending-question pattern**; tested in two named clients at P1b instead of at the end.
- P0 gate accepts confirmation and "don't build"; P1 split into P1a and P1b.
- Evaluation narrowed to **one thorough main comparison** plus lighter checks; mechanism tests separated from end-to-end runs.
- Narrower claims: "discovery is manual / not machine-readable" removed; deletion boundary and data path documented per host.
