# Specification

v0.1 demo, not the section 11 evaluation. It makes no research claim.
- Engagement: run-eng-f1118023c558412dbc7b4dcd0a

## Request

The owner's words, quoted.
> Could an AI assistant use the official Renovate docs to answer our team's setup questions?
> We spend a lot of time trying to figure out what applies to us.
> My main worry is that someone follows advice that sounds right and ends up with the wrong setup.
> 

## Interview

The interviewer's questions are model text; the answers are the owner's.
- Question 1 (asked by the interviewer model):
> What specific types of setup questions does your team need answered from the Renovate documentation?
- Answer 1 (typed by the owner):
> I have no counts, but typical questions are: which package rule settings can be combined, which setting wins when shared or inherited config and a repo's own config disagree, what works on GitHub versus Bitbucket, and how to schedule, group or automerge updates. The configuration options and config overview pages are the hardest, because it is hard to tell which parts apply to our setup. A wrong answer that sounds right is worse than no answer.
- Question 2 (asked by the interviewer model):
> Do you have a preferred format for the AI’s answers \(e.g., concise bullet points, detailed explanations, or references with links to specific sections of the Renovate docs\)?
- Answer 2 (typed by the owner):
> Plain text with links to the documentation sections used. Start with the direct answer in one or two sentences, then a short explanation. Use numbered steps only when things must be done in order. No long excerpts: a link is enough. If a setting is involved, include a small renovate.json snippet to copy, and say which file it belongs in. Keep typical answers under about 200 words. If the answer depends on our platform or setup, say so clearly.
- Question 3 (asked by the interviewer model):
> Which version\(s\) of Renovate does your team currently use, and do you need the AI to handle multiple versions in its answers?
- Answer 3 (typed by the owner):
> I do not know the exact version, and it may not be the same everywhere. We self-host Renovate, so the version is whatever we have deployed. The assistant does not need to handle several versions. It should use one pinned copy of the docs, commit 6f9411c7d48238544861baca9b6b484d73899b39, and say so in its answers. If our version may differ from those docs, it should warn that an option could be missing or behave differently, and tell the person to check their version first.
- Question 4 (asked by the interviewer model):
> How do you plan to integrate the AI assistant with your team's workflow—via a chat interface, a CLI tool, or another method?
- Answer 4 (typed by the owner):
> Nothing is decided yet. The simplest useful start is a basic chat or question box where a person types a question and gets an answer with links to the docs. A command-line tool would also be fine for a first version. It should only answer questions: it must not edit renovate.json, open pull requests or change any settings. A person reads the answer, checks the linked section and makes the change. Links to other tools can wait until the answers have proved reliable.
- Question 5 (asked by the interviewer model):
> Do you have any constraints on how the AI accesses the Renovate documentation \(e.g., offline access, read‑only API, local copy\), and where should that documentation be stored for the assistant to use?
- Answer 5 (typed by the owner):
> Use a local, read-only copy of the docs/usage folder from renovatebot/renovate at commit 6f9411c7d48238544861baca9b6b484d73899b39. Search only that copy, not the live website, forums or GitHub discussions, so every citation can be checked against the same text. I have no fixed rule on where it is stored; next to the assistant is fine. Updating the copy should be a deliberate step, and answers should be checked again afterwards. Full offline use is not required.
- Question 6 (asked by the interviewer model):
> When a question is ambiguous or could have multiple valid answers, how should the assistant respond—should it list all possibilities, ask clarifying questions, or provide a default answer with a disclaimer?
- Answer 6 (typed by the owner):
> Ask one short clarifying question first if the answer depends on something we have not said, such as the platform or which config file is involved. If there are still several valid answers, list the two or three most likely, say when each one applies, and link the docs section for each. Do not pick one silently or give a default with only a disclaimer, because people may copy it without reading the warning. If the docs do not settle it, say so and suggest asking a teammate.
- Question 7 (asked by the interviewer model):
> When a question could apply to multiple platforms \(e.g., GitHub vs Bitbucket\), should the assistant assume a default platform or always ask which platform you’re using before answering?
- Answer 7 (typed by the owner):
> Do not assume a default platform. We use GitHub and Bitbucket, so a silent guess could give someone the wrong setup. Ask only when the platform changes the answer and the person has not said which one they use. If the answer is the same on both, just answer and say it applies to both. If the difference is small, give both versions, clearly labelled, instead of asking. Remember the platform once it is named. Link the docs section that shows the difference.
- Question 8 (asked by the interviewer model):
> Are there any security or privacy constraints on how the assistant accesses or stores the Renovate documentation or user queries that we should be aware of?
- Answer 8 (typed by the owner):
> I know of no formal rules, so please treat this as an open point to confirm. The Renovate docs are public, so storing them is not a concern. Questions are different: people may paste config that contains tokens, passwords or private repository names. The assistant should tell people not to paste secrets, and should never repeat or store one. Keep saved questions to a minimum. If an outside AI service is used, people should know their questions are sent to it.

## Goal

Written by the generator model. Not checked against the documents.
> Provide an AI assistant that answers Renovate setup queries using the pinned documentation while warning about potential mis‑configurations

## Requirements

Written by the generator model. A number in a requirement is not checked.
- R1: Answer must be plain text with a brief answer, short explanation and a link to the relevant doc section
- no document cited (from the interview)
- R2: Include a small renovate.json snippet when a setting is referenced and indicate the file location
- no document cited (from the interview)
- R3: When platform or config context is missing, ask a clarifying question before answering
- no document cited (from the interview)
- R4: Cite the local documentation copy at the specified commit and warn if the user’s Renovate version may differ
- R4 cites f1 (gap): searches t7

## Findings

Each claim is the scout model's, quoted. A number in it is the model's, not checked.

### Evidence

None.

### Gaps

- f1 (gap): searches t7
> The Renovate documentation does not contain any guidance about using the official docs to answer setup questions via an AI assistant, nor does it address concerns about wrong setups from AI-provided advice.

### Contradictions

None.

## Data coverage

- Documents seen: 4 of 73
- Blocks seen: 6 of 1722
- Blocks cited by findings: 0
- Tool calls: 7 (searches 7, empty searches 0, reads 0)

## Retrieval experiment

- Change: larger_top_k, retrieval_top_k 5 -> 10
- Baseline: hits 14/15 (retrieval_top_k 5, bm25_weight 1.0, dense_weight 1.0)
- Candidate: hits 14/15 (retrieval_top_k 10, bm25_weight 1.0, dense_weight 1.0)
- Verdict: unchanged
- Baseline fingerprint: 4c736beb24ed01961d6dd7b8b9a5812585c892d1c8fa06105c835fab5b0dc171
- Candidate fingerprint: 58ff672970cc21a575e2d94f2fa9f33badf2f7cc3788cb2e685a5daa5e804ed3
- Question set: 15 questions, sha256 9969a6a69238d10acf52dba272f99786217a91a82fd6122acfd734b8cadb052b
For larger_top_k the verdict can only be improved or unchanged: the larger list holds the smaller one.

## Open questions

Written by the generator model. A number in a question is not checked.
- How should the assistant handle storage or deletion of user queries that may contain sensitive information

## Limitations

- The goal, the requirements and the open questions are model text. Only the finding IDs they cite are checked to exist; their truth is not checked.
- A finding is the scout model's claim. Its locators were returned by code-run tools over the pinned corpus; that the claim follows from them is not checked.
- The experiment measures one retrieval setting on the owner's questions: a hit is an expected section among the top blocks. It is one change, with no significance test.
- A bare URL in model text may become a link in some markdown viewers.
- Only the numbers in Data coverage, Retrieval experiment and Provenance are written by code from the records; numbers in quoted or model text are not checked.

## Provenance

- Corpus: 6f9411c7d48238544861baca9b6b484d73899b39 (usage-md, 73 files)
- Request sha256: ce97e463a44ec69008ee4adc99f751fb775d5245773d3a2ffe0db0302ed4a5e1
- Spec draft output sha256: 0401eab20ee88924e45db227f88229a61711efb7145cc4333388ef5e539353e1
- Render version: spec-md-v2
