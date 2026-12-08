# Rank open-source reference projects

> I'm attaching my project plan (discovery-agent-plan-v3.4.md). Read the "Solo setup" section first, especially "Choosing the reference project" and the "Selection gate".\
> \
> Task: find and rank 3–5 open-source projects that would make a good public reference case for this project. The reference case is a docs assistant evaluated on real user questions from GitHub Discussions, scored against versioned documentation.\
> \
> Criteria (from the plan):\
> 1\. Questions are routed to GitHub Discussions (not Slack, Discord or a forum), with maintainers marking accepted answers.\
> 2\. Documentation lives in a repository and is versioned (ideally a frozen copy per release; otherwise recoverable through git tags).\
> 3\. Some known outdated or missing documentation, e.g. a major version transition.\
> 4\. An open licence that allows redistributing the docs. Separately, check what may be done with discussion text, since it isn't covered by the repo licence.\
> 5\. Enough distinct, version-resolvable questions with maintainer answers on BOTH sides of a cutoff date, not dominated by environment-specific debugging, unanswered reports or repeated upgrade questions.\
> 6\. Lower risk that models have memorised the answers (e.g. a recent major version).\
> 7\. Bonus: relevance to AI/RAG engineering.\
> \
> STRICT RULE (self-blind holdout): Do not read, quote, list or summarise individual discussion titles, bodies or answers created after [CUTOFF, e.g. 2026-06-01]. Prefer aggregate signals only: counts, repository structure, issue-template routing, licences, release tags, docs folder layout. If a source would show you post-cutoff discussion content, don't use it, or extract only numbers. Never include post-cutoff discussion content in your answer.\
> \
> Method:\
> \- Choose your own way to explore and find candidates.\
> \- Verify with primary sources where possible (the repository itself, its .github/ISSUE_TEMPLATE/config.yml, LICENSE files, docs folder structure, release tags, GitHub's terms for user content).\
> \- Clearly separate what you verified from what you estimated.\
> \
> Output:\
> 1\. Ranked table: project, docs versioning, where questions go, licence (docs / discussion text), estimated question volume on both sides of the cutoff, memorisation risk, main risk.\
> 2\. Recommendation with reasoning, and the runner-up.\
> 3\. What you couldn't verify, and how I can check it myself without reading post-cutoff discussions.\
> 4\. Any candidate that looks attractive but fails a criterion, and which one.
>
> User context
>
> Attachments:
> - discovery-agent-plan-v3.4.md: `./discovery-agent-plan-v3.4.md`

<details><summary>6 previous messages</summary>

> I’ll read the solo setup and selection gate first, then check candidate repositories and count-only sources using June 1, 2026 as the cutoff.
>
> <details><summary>Searched the web</summary>
>
> Searched the web for `https://docs.github.com/en/site-policy/github-terms/github-terms-of-service`
>
> Searched the web for `https://raw.githubusercontent.com/fastapi/fastapi/master/.github/ISSUE_TEMPLATE/config.yml`
>
> </details>
>
> The public search counts show FastAPI and Next.js have the largest answered pools so far. I now have access to GitHub’s metadata API, so I can check who wrote and marked accepted answers without requesting any discussion text.
>
> <details><summary>Searched the web</summary>
>
> Searched the web for `https://fastapi.tiangolo.com/how-to/migrate-from-pydantic-v1-to-pydantic-v2/`
>
> Searched the web for `https://raw.githubusercontent.com/renovatebot/renovate/main/.github/ISSUE_TEMPLATE/config.yml`
>
> Searched the web for `https://api.github.com/repos/renovatebot/renovate/contents/.github/DISCUSSION_TEMPLATE?ref=6f9411c7d48238544861baca9b6b484d73899b39`
>
> Searched the web for `https://github.com/renovatebot/renovate/pull/35305`
>
> </details>
>
> Renovate and FastAPI lead on different criteria. Renovate has a much larger pool of accepted answers, while FastAPI’s question form requires exact versions. I’ll cross-check answer authors and markers against people who merged project PRs before the cutoff.
>
> <details><summary>Searched the web</summary>
>
> Searched the web for `https://raw.githubusercontent.com/renovatebot/renovate/main/docs/usage/about-us.md`
>
> </details>
</details>

**Renovate is the strongest reference case. FastAPI is the runner-up.** Renovate had **77 pre-cutoff and 65 post-cutoff questions** where a named core maintainer wrote the accepted answer and a named core maintainer marked it accepted. FastAPI had **25 and 30** using its published repository-management team. Renovate also has a documented ambiguity that crossed the cutoff itself, which makes it a particularly good case for testing a frozen docs assistant. [Renovate maintainer roster](https://github.com/renovatebot/renovate/blob/6f9411c7d48238544861baca9b6b484d73899b39/docs/usage/about-us.md) · [FastAPI team roster](https://github.com/fastapi/fastapi/blob/0ee8a2424953b7553f25100edfa47514e3a9c651/docs/en/data/members.yml) · [Renovate docs clarification](https://github.com/renovatebot/renovate/pull/43679)

I used **June 1, 2026 at 00:00 UTC** as the cutoff. The two windows cover December 1, 2025–May 31, 2026 and June 1–December 4, 2026, inclusive. I counted questions created in each window whose accepted answer was also written and selected before that window closed. All post-cutoff checks used only counts or metadata. No individual post-cutoff discussion title, body, or answer was read or included.

### Ranked shortlist

Each volume cell gives **before / after**. *Both* means the answer author and the person who marked it accepted each met the stated maintainer test. They can be the same person. These are measured candidate pools, before filtering for distinct, version-resolvable information needs.

| Rank | Project and docs versioning | Where questions go | Docs / discussion-text licence | Question volume before / after | Memorisation risk, estimated | Main selection risk |
|---|---|---|---|---|---|---|
| **1** | **Renovate**. Tagged `docs/usage` plus generated reference material. Rebuild the docs from the same commit as the source. [Tagged docs](https://github.com/renovatebot/renovate/tree/43.0.0/docs) · [Docs build](https://github.com/renovatebot/renovate/blob/43.0.0/package.json) | The issue chooser sends configuration and behaviour questions to Discussions. Counted **Request Help**. [Routing](https://github.com/renovatebot/renovate/blob/6f9411c7d48238544861baca9b6b484d73899b39/.github/ISSUE_TEMPLATE/config.yml) | AGPL-3.0-only for project-authored repository material / discussion republication permission unverified. [Licence](https://github.com/renovatebot/renovate/blob/43.0.0/license) · [Package declaration](https://github.com/renovatebot/renovate/blob/43.0.0/package.json) | **631 / 581** questions, **268 / 265** accepted, **129 / 91** answered by named core maintainers, **77 / 65 both** | **Medium**. Frequently renamed options make release-specific behaviour a better test than generic dependency-update advice. [Config migration](https://docs.renovatebot.com/config-migration/) | Exact version is optional. Platform, hosting mode, private config, or logs may be decisive. [Question form](https://github.com/renovatebot/renovate/blob/6f9411c7d48238544861baca9b6b484d73899b39/.github/DISCUSSION_TEMPLATE/request-help.yml) |
| **2** | **FastAPI**. English docs and tutorial examples are recoverable per release. Pin both when resolving code includes. [Tagged source](https://github.com/fastapi/fastapi/tree/0.119.0) | The issue chooser explicitly directs questions and problems to **Questions**. The form requires FastAPI, Pydantic, and Python versions. [Routing](https://github.com/fastapi/fastapi/blob/0ee8a2424953b7553f25100edfa47514e3a9c651/.github/ISSUE_TEMPLATE/config.yml) · [Question form](https://github.com/fastapi/fastapi/blob/0ee8a2424953b7553f25100edfa47514e3a9c651/.github/DISCUSSION_TEMPLATE/questions.yml) | MIT / discussion republication permission unverified. [Licence](https://github.com/fastapi/fastapi/blob/0.119.0/LICENSE) | **159 / 178** questions, **69 / 59** accepted, **48 / 41** answered by the named team, **25 / 30 both** | **Medium–high**. Basic usage is familiar. The changing FastAPI–Pydantic compatibility rules offer a more discriminating test. [Migration guide](https://fastapi.tiangolo.com/how-to/migrate-from-pydantic-v1-to-pydantic-v2/) | Smaller pool after enforcing both maintainer conditions. Some questions need Starlette, Pydantic, or deployment evidence beyond the FastAPI corpus. |
| **3** | **Next.js**. Tagged MDX includes separate App Router and Pages Router trees. Version 16 shipped in October 2025 with breaking changes. [Tagged docs](https://github.com/vercel/next.js/tree/v16.0.0/docs) · [Release announcement](https://nextjs.org/blog/next-16) | The issue chooser sends questions to Discussions. Counted **Help** and **App Router**, excluding showcases and ideas. [Routing](https://raw.githubusercontent.com/vercel/next.js/canary/.github/ISSUE_TEMPLATE/config.yml) | MIT / discussion republication permission unverified. [Licence](https://github.com/vercel/next.js/blob/v16.0.0/license.md) | **330 / 101** questions, **138 / 43** accepted, **57 / 18** answered by sampled human PR mergers, **5 / 4 both** | **High** for common routing questions. Version 16 offers narrower tests around caching and changed defaults. [Upgrade guide](https://nextjs.org/docs/app/guides/upgrading/version-16) | The author-versus-marker distinction matters most here. The merger test is incomplete, but I could verify only four post-cutoff cases meeting both roles with it. |

For Renovate I used the three people explicitly listed as core maintainers at the cutoff. For FastAPI I used the listed maintainer and the published team that manages the repository. For Next.js I used a weaker proxy: human accounts observed merging PRs in a sample of up to 100 merged PRs per month in the pre-cutoff window. The Next.js figures can therefore undercount maintainers. GitHub exposes the accepted answer and its selector as separate fields. [FastAPI’s description of its team](https://github.com/fastapi/fastapi/blob/0ee8a2424953b7553f25100edfa47514e3a9c651/docs/en/docs/fastapi-people.md) · [GitHub Discussions API](https://docs.github.com/en/graphql/reference/discussions)

### Why Renovate wins

Renovate has the most room to discard duplicates and environment-specific debugging while retaining a viable evaluation. Its version field also works in practice. In a separate **pre-cutoff-only** check, **87 of 117** eligible questions had a three-part version in the designated Renovate field. The equivalent FastAPI figure was **16 of 20**. These denominators cover unedited-since-cutoff questions where a repository-associated human wrote and marked their own accepted answer. They differ from the named-roster counts above. I did not extrapolate either rate to the holdout.

The strongest evidence for Renovate is a specific documentation change. A PR clarifying the `local>` preset syntax opened **May 29** and merged **June 1 at 08:41 UTC**, after the freeze. That gives you a concrete ambiguity to inspect in the May 31 corpus independently of any held-out question. A plausible owner decision is whether the assistant can answer configuration questions from the published docs when the user supplies a version and platform. [Clarification PR](https://github.com/renovatebot/renovate/pull/43679) · [Cutoff docs tree](https://github.com/renovatebot/renovate/tree/6f9411c7d48238544861baca9b6b484d73899b39/docs/usage)

**FastAPI is the better choice if relevance to serving AI/RAG applications carries more weight.** Its required version fields give you a practical way to distinguish framework behaviour from dependency behaviour. It also has documented instances of guidance needing clarification, including middleware execution order and the interaction between CORS wildcards and credentials. Both fixes predate the cutoff, so they establish a history of ambiguity without implying that those gaps survived the freeze. [Middleware clarification](https://github.com/fastapi/fastapi/pull/13699) · [CORS clarification](https://github.com/fastapi/fastapi/pull/9829)

### Discussion rights and the remaining selection gate

**Public reproducibility and permission to redistribute verbatim text are separate decisions.** GitHub’s terms say authors retain ownership. Section D.5 grants rights tied to GitHub’s functionality, and D.6 addresses contributions under a repository licence. I could verify the docs licences, but found no project-specific grant clearly covering off-platform republication of these discussion questions and answers as a dataset. For a public release, publish the collector, frozen docs SHA, selection rules, and aggregate results. Keep the verbatim holdout sealed. If you want to ship the text itself, obtain a licence covering both the question and answer from their respective rights holders. [GitHub Terms of Service, §D](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#d-user-generated-content)

**The unresolved criterion is how many distinct, docs-answerable or genuinely docs-missing cases survive.** A marked answer, an exact version, and a large pool each help, but none establishes that the answer can be judged from the frozen corpus. I would run the remaining gate this way:

1. **Reproduce the counts without retrieving text.** Paginate `repository.discussions` by `CREATED_AT`. Request `createdAt`, `category.name`, `answerChosenAt`, `answerChosenBy.login`, `answer.createdAt`, and `answer.author.login`. Join both logins to a cutoff-pinned roster and emit totals only. This also lets you change the date window without opening a discussion listing. [GitHub GraphQL fields](https://docs.github.com/en/graphql/reference/discussions)
2. **Use the plan’s 5–10 manual traces on pre-cutoff questions.** Record whether the package version resolves, whether private environment details are indispensable, and whether the frozen docs contain sufficient, ambiguous, or missing evidence. Group questions that ask for the same underlying fact. This is the cheapest way to discover that a promising pool is mostly setup debugging. [Project plan, P0](./discovery-agent-plan-v3.4.md:258)
3. **Run those fixed rules inside the sealed collector.** Have it emit only counts for version-resolvable cases, unresolved environments, repeated information needs, cross-cutoff duplicates, and cases needing later adjudication. Keep ambiguous cases sealed until scoring. Set the minimum useful case count before seeing those totals. Measure memorisation with the plan’s closed-book baseline on the frozen model. [Holdout and baseline design](./discovery-agent-plan-v3.4.md:162)

### Attractive candidates I would pass over

- **Pydantic AI fails the routing criterion.** It is the closest topical match, but its issue chooser explicitly sends users to **Slack** for questions and help. A GitHub-only sample would miss the support channel the project directs users toward. [Official routing](https://raw.githubusercontent.com/pydantic/pydantic-ai/main/.github/ISSUE_TEMPLATE/config.yml)
- **Pydantic itself has thin post-cutoff volume under your acceptance rule.** Its question category had **30 / 10** questions and **12 / 7** accepted answers. Only **two** post-cutoff accepted answers had a repository-associated human author, and I could verify **zero** where both author and marker appeared in the sampled PR-merger roster. Its versioned docs and AI relevance are appealing, but I would choose FastAPI for this cutoff. [Question routing](https://raw.githubusercontent.com/pydantic/pydantic/main/.github/ISSUE_TEMPLATE/config.yml) · [Versioned migration docs](https://docs.pydantic.dev/2.12/migration/)

> Thanks. Please apply exactly the same method (same cutoff, windows, maintainer-roster rule for both answer author and accepter, counts and metadata only, no post-cutoff content) to two more candidates: deepset-ai/haystack and duckdb/duckdb (docs in duckdb/duckdb-web). Report the same table row for each, and say whether either beats Renovate or FastAPI. Also tell me how the Renovate and FastAPI "both" counts change if the cutoff moves to 2026-08-01.

<details><summary>2 previous messages</summary>

> I’ll keep June 1 as the blind boundary for all four projects and use metadata only. For the August sensitivity check, I’ll report the exact windows so the new counts are comparable.
>
> <details><summary>Searched the web</summary>
>
> Searched the web for `DuckDB core team maintainers duckdb github DuckDB Labs team developers governance DuckDB foundation ...`
>
> Searched the web for `'License Grant to Other Users' in https://docs.github.com/en/site-policy/github-terms/github-terms-of-service`
>
> </details>
</details>

**Renovate remains first and FastAPI second.** DuckDB is the stronger of the two new candidates, but even if every accepted DuckDB answer qualified, its pool would be only **10 before / 12 after** the June cutoff. FastAPI already has **25 / 30** with both maintainer roles verified. Haystack has the closest RAG fit, but **zero accepted questions before the cutoff**.

### June 1 cutoff

Counts are **before / after**, using December 1, 2025–May 31, 2026 and June 1–December 4, 2026, inclusive, in UTC. A question counted as accepted only if the answer was written and marked before its window closed. I queried category, timestamps, and account metadata only. No discussion titles, bodies, or answer text were requested.

| Project | Docs versioning | Where questions go | Licence, docs / discussion text | Question volume before / after | Memorisation risk, estimated | Main risk |
|---|---|---|---|---|---|---|
| **DuckDB** | The pinned `duckdb-web` tree contains `current`, `lts`, and archives for 0.10 and 1.0–1.3. The docs repo has its own commit history, so a cutoff corpus can pin the website SHA directly. [Cutoff docs tree](https://github.com/duckdb/duckdb-web/tree/384e0f85ade33ef8751810e2e3190c802b4dd474/docs) | The engine repo’s issue chooser explicitly directs general questions to Discussions. Counted **Q&A** only. [Routing](https://github.com/duckdb/duckdb/blob/a427ff82a2fe266f967e6ee835e8e50392076f65/.github/ISSUE_TEMPLATE/config.yml) | **MIT** in the docs repo / off-platform republication permission unverified. [Docs licence](https://github.com/duckdb/duckdb-web/blob/384e0f85ade33ef8751810e2e3190c802b4dd474/LICENSE) | **49 / 28** questions, **10 / 12** accepted. PR-merger proxy: **0 / 0** authored, **0 / 0** both. Exact named-maintainer counts unknown. | **Medium–high** for common SQL, lower for release-specific behaviour. The docs repo records a concrete omission involving a profiling mode. [Docs fix](https://github.com/duckdb/duckdb-web/pull/6824) | Even the upper bound is small before filtering for duplicates, version evidence, or environment-specific debugging. |
| **Haystack** | The cutoff repo lists **12 minor-version snapshots, 2.18–2.29**, alongside separately versioned API reference docs. [Version manifest](https://github.com/deepset-ai/haystack/blob/c4a5a718d6551519daabf9434c5893712d64e884/docs-website/versions.json) · [Docs tree](https://github.com/deepset-ai/haystack/tree/c4a5a718d6551519daabf9434c5893712d64e884/docs-website) | The issue chooser directs questions to Discussions, while the README also recommends Discord for general advice. Counted **Questions** only. [Routing](https://github.com/deepset-ai/haystack/blob/c4a5a718d6551519daabf9434c5893712d64e884/.github/ISSUE_TEMPLATE/config.yml) · [README](https://github.com/deepset-ai/haystack/blob/c4a5a718d6551519daabf9434c5893712d64e884/README.md) | **Apache-2.0** at repo root for project-authored material / off-platform republication permission unverified. [Repo licence](https://github.com/deepset-ai/haystack/blob/c4a5a718d6551519daabf9434c5893712d64e884/LICENSE) | **2 / 8** questions, **0 / 3** accepted. PR-merger proxy: **0 / 1** authored, **0 / 1** both. Exact named-maintainer count is **0** before and unknown after. | **Medium** for release-specific components. A PR adding the `FileContent` docs page opened May 31 and merged June 8, giving a concrete gap across the freeze. [Docs PR](https://github.com/deepset-ai/haystack/pull/11444) | The two-sided selection gate fails even before applying a maintainer test. |

**Roster limitation.** I could not verify a cutoff-dated list of individual maintainers for either new candidate. Haystack’s `CODEOWNERS` names an engineering team whose membership I could not retrieve. DuckDB’s maintainer-approval workflow routes requests to an internal repo. I therefore reported the same fallback used previously for Next.js: sample up to 100 merged PRs per month in the six pre-cutoff months and test **both** the answer author and the accepter against the resulting human mergers. That identified 14 accounts for Haystack and four for DuckDB. DuckDB’s proxy zero means no matches among those four. The raw accepted totals make the ranking independent of that uncertainty. [Haystack CODEOWNERS](https://github.com/deepset-ai/haystack/blob/c4a5a718d6551519daabf9434c5893712d64e884/.github/CODEOWNERS) · [DuckDB approval workflow](https://github.com/duckdb/duckdb/blob/a427ff82a2fe266f967e6ee835e8e50392076f65/.github/workflows/PRNeedsMaintainerApproval.yml)

For both projects, the docs licence supports redistributing project-authored documentation under its terms. I found no project-specific grant clearly covering republication of verbatim discussion questions and answers in an off-platform benchmark. [GitHub Terms, §D](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#d-user-generated-content)

### Moving the cutoff to August 1

I reran the June counts and reproduced them exactly. For August, I checked the cutoff-pinned rosters: the same three Renovate core maintainers and seven FastAPI team members qualified. The main comparison holds the observation dates fixed and moves only the cutoff. The final column shows the alternative if you want to preserve a six-month development window. [Renovate roster at August cutoff](https://github.com/renovatebot/renovate/blob/2e9431465f6226e766b3aefafc3725359dfb0ad5/docs/usage/about-us.md) · [FastAPI roster at August cutoff](https://github.com/fastapi/fastapi/blob/95f8322ee1dcda7ceace7b1c4f6c9915b36d748f/docs/en/data/members.yml)

| Project | June 1, both before / after | August 1, both before / after, same Dec 1 start | Change | August 1, both before / after, Feb 1 start |
|---|---:|---:|---:|---:|
| **Renovate** | 77 / 65 | **101 / 41** | **+24 / −24** | **84 / 41** |
| **FastAPI** | 25 / 30 | **39 / 19** | **+14 / −11** | **28 / 19** |

The post-August window ends December 4 in both calculations. FastAPI’s gain of 14 before the cutoff exceeds its loss of 11 after because moving the boundary also gives older questions two additional months to acquire an accepted answer. **Renovate still has 41 maintainer-qualified holdout candidates at the later cutoff, versus 19 for FastAPI**, before filtering for version evidence and distinct information needs.
