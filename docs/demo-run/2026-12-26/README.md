# The v0.1 demo run, 26 December 2026

One real run of `specwalk discover demo/request.md`, from the request to a finished spec. It is a demo: it makes no research claim and is not the pre-registered evaluation.

| File | What it is |
|---|---|
| [`spec.md`](spec.md) | The spec, byte for byte as the run wrote it |
| [`transcript.md`](transcript.md) | The interview, every search and each result, built from the event log |
| [`manifest.json`](manifest.json) | The engagement ID, code commit, models and hashes |

The event log itself is not committed. Its SHA-256 and the hash of its last event are in the manifest.

## Who wrote the stakeholder's side

**This is not a real stakeholder interview.** An AI assistant (Claude) drafted all eight answers, and the owner entered them at the terminal. Two fixed sentences in the spec need correcting for this run:

- "typed by the owner" is true of the typing only;
- "the answers are the owner's" is not true.

The answers mix assumptions with suggestions and do not describe a real team. The assistant also knew the project: it had read the code, the plan and the test questions. Answers 3 and 5 name the pinned docs commit, which a stakeholder would not know. So requirement R4, on the pinned docs version, repeats the project's own design and was not discovered in the interview.

ADR 0057 says that no LLM agent acts as the stakeholder; [ADR 0072](../../adr/0072-ai-drafted-answers-in-the-v01-demo-run.md) records this run as an exception.

The owner wrote the request and the 15 test questions with Codex, from the pinned Renovate docs only.

## What happened

- The run took 16 and a half minutes and 18 model calls. No model reply was rejected.
- Search found an expected section for 14 of the 15 test questions. Returning 10 results instead of 5 did not change that.
- This was the third live attempt with these inputs, and the first to finish. Between the second and third attempts, two live rehearsals replayed earlier answers with a fake embedder, and the second finished (ADR 0070). The first attempt stopped because the scout's replies were empty, and the second aborted when Groq rejected a request. Both faults were fixed before this run (#202, #205). The interviews differed each time.

## What is weak

The spec is published as it came out, not rerun for a better one.

- **The scout hardly looked at the docs.** It made seven near-identical searches, the last three word for word the same. It saw 4 of 73 documents and never searched for package rules, config precedence or platforms, which the answers name.
- **Its one finding is of little use.** It says the docs do not cover using an AI assistant to answer setup questions.
- **No requirement is supported by the docs.** R1 to R3 cite nothing. R4 cites that finding, which does not support it.
- **Rules from the answers are missing from the requirements,** for example: say so when the docs do not settle a question, change no settings, and tell people not to paste secrets.

These are tracked in #208.
