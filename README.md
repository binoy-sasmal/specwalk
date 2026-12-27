# Specwalk

*Walk the request before you write the spec.*

Specwalk is a multi-agent discovery system for AI projects. It interviews stakeholders, checks their claims against the real data, and turns a vague AI request into a data-checked spec, a golden evaluation set and architecture decisions written as testable predictions, then proves those decisions with a downstream RAG build.

**Status:** `main` is v0.3, in progress; the last tag is `v0.2.0`. It is a vertical slice: one command, `specwalk discover`, runs the whole path once, from a typed request to a `spec.md`. It is a demo, not the pre-registered evaluation, and it makes no research claim (see [Limitations](#limitations)). v0.2 made a run easier to check: it can be verified offline, and `spec.md` shows which findings the accepted draft's prompt showed, what became of them, and where the generator says each requirement was stated. After the `v0.2.0` tag came a topic for each interview question and `stopped.md`. An audit by Claude Opus 5.6, the same model that ran the build, covered `v0.1.0` to `40cc2eb` and found no blocker; its [re-audit](docs/audit/claude-reaudit-2026-12-27.md) and the [closing check](docs/audit/claude-reaudit-2026-12-27-addendum.md) found the fixes (ADR 0082) complete at `8136e0a`. The effect of the prompt changes on spec quality is unmeasured. A live run of v0.1 and its weak spots are in [`docs/demo-run/2026-12-26/`](docs/demo-run/2026-12-26/README.md); its interview answers were drafted by an AI assistant, so it is not a real stakeholder interview. The evaluation protocol is pre-registered before any held-out data is collected.

- Plan: [`docs/plan.md`](docs/plan.md)
- Pre-registration: [`docs/pre-registration.md`](docs/pre-registration.md)
- Protocol timestamps: GitHub issue #1 (written by CI on every protocol change)

## What `main` does

You are the stakeholder. `specwalk discover` reads a request you wrote, then:

1. **Interviews** you in the terminal: an interviewer model asks at most 8 questions, and you type every answer. It files each question under one topic (`workflow`, `baseline`, `costly_error`, `decision`, `evidence` or `other`), and `spec.md` lists the named topics no question was filed under.
2. **Scouts** the pinned Renovate usage docs: a scout model asks code-run tools (`list_documents`, `search`, `read_block`) for text, then reports findings that cite what the tools returned.
3. **Experiments**: code measures one retrieval setting on your own question set, an experiment model proposes one typed change (a larger `retrieval_top_k` or a higher `bm25_weight`), code checks and measures it, and the verdict is `improved`, `unchanged` or `worse`.
4. **Specifies**: a generator model drafts the goal, requirements and open questions, and code renders `runs/<id>/spec.md`, writing every number of the data coverage, experiment and provenance sections itself, and, under Findings, whether the accepted draft's prompt showed each finding and how many blocks a gap's searches returned. If the run stops instead, code writes `runs/<id>/stopped.md` from the log: what the run reached, and why it stopped.

Every model call sends the request, your answers and excerpts of the docs to Groq. Everything is recorded in an append-only event log, so an interrupted engagement can be resumed. The single-agent baseline, the MCP server and the supervisor are not built yet (ADR 0052 "Deferred", ADR 0056 "Deferred"), and neither is the golden evaluation set. The topics (ADR 0081) and `stopped.md` (ADR 0080) are not in the `v0.2.0` tag, and nor are the changes of ADR 0082. The decisions behind this slice are ADRs 0050, 0052, 0054 to 0061, 0069 to 0071 and 0073 to 0082 in [`docs/adr/`](docs/adr/).

## Setup

You need Python 3.12 and [uv](https://docs.astral.sh/uv/).

```powershell
uv sync
```

**Model key.** The key is read from the environment only, and must never be written to a file. The registry names the variable, `GROQ_API_KEY`.

```powershell
$env:GROQ_API_KEY = '<your key>'
```

With no key, a run aborts with `aborted: provider_key_missing` at its first model call. The engagement already exists and stays resumable, but every attempt spends one call of that role's budget (ADR 0052 Consequences).

**Corpus.** The corpus is the Renovate usage docs (`docs/usage`) at the pinned commit `6f9411c7d48238544861baca9b6b484d73899b39`. It is not in the repository. This command makes a shallow, sparse fetch into the gitignored `corpus/<sha>/`; it needs git and contacts github.com/renovatebot/renovate, so only you run it:

```powershell
uv run python -m specwalk.rag corpus-build
```

Without it, `discover` aborts with `aborted: corpus_missing`. A second build refuses with `refused: corpus_exists`.

**Embedder.** The retrieval experiment uses the local model `BAAI/bge-base-en-v1.5` (ONNX). Its files live in the gitignored `models/BAAI/bge-base-en-v1.5/`. The committed record `manifests/embedding.json` pins revision `a5beb1e3e68b9ab74eb54cfd186867f64f240e1a` and every file's SHA-256. Run this once, from the repository root. It contacts Hugging Face, so only you run it. Take the whole snapshot: pass no `allow_patterns`.

```powershell
uv run python -c "from huggingface_hub import snapshot_download; snapshot_download('BAAI/bge-base-en-v1.5', revision='a5beb1e3e68b9ab74eb54cfd186867f64f240e1a', local_dir='models/BAAI/bge-base-en-v1.5')"
uv run specwalk stage-a embedding-check
```

The second command is offline: it checks the local files against the record. Missing or changed files give `aborted: embedding_files_unbound:model_file_missing` or `:model_file_differs`.

> **Do not run `specwalk stage-a embedding`.** It is the one-time stage A step: it rewrites `manifests/embedding.json` and `attempts.jsonl`, contacts GitHub and Hugging Face, and refuses a model folder that is not empty.

## Run

```powershell
uv run specwalk discover demo/request.md
```

Run it from the repository root, in a real terminal. If stdin or stdout is not a terminal, the run is refused with `refused: stakeholder_not_interactive`. This is a tripwire against an agent acting as the stakeholder, not a proof: the boundary rests on you (ADR 0052, ADR 0057). `--verify` needs no terminal (see [Verify](#verify)).

**Rules for what you write.**
- Write the request, the question file and every answer from the Renovate docs only. Never paste or paraphrase a Renovate discussion into an engagement (owner decision O7; ADR 0052, ADR 0057). The gate cannot check this.
- The request is 1 to 2000 characters, otherwise `refused: request_empty` or `refused: request_too_large`.
- An answer is 1 to 500 characters. A blank or longer answer is asked for again.
- The committed demo files are your own words. Nothing checks that they come from the docs.

**The demo gate.** `demo/` is read through the source gate (`rag/sources.py`), which accepts a demo file only as the commit at `HEAD` holds it (ADR 0057, ADR 0060, ADR 0061):
- The gate returns `HEAD`'s blob, read with `ls-tree` and `cat-file` after a `config` check. It runs no filter or textconv and reads no `.gitattributes`, `core.autocrlf` or `-text`. Commit your edits first, or the run is refused with `refused: demo_not_committed`.
- Line endings: a save that differs from the blob only in CRLF line endings passes (mixed endings included). Adding or dropping a final newline is an edit. A CRLF blob saved as LF, a lone CR, a BOM or any other changed byte is refused as `demo_not_committed`.
- A symlink or junction anywhere below the repository root on the path, or a path whose letter case differs from the tracked one (this matters on Windows), is `demo_not_committed`.
- The path is relative to your current folder, so run from the repository root. From another folder the path reads as `source_unknown` or `source_unreadable`.
- A partial clone aborts with `aborted: demo_partial_clone`, before any object is read, on every git version. That means a repository with `extensions.partialclone`, any `remote.<name>.promisor` that is not one of git's false spellings (`false`, `no`, `off`, `0`), or any `remote.<name>.partialclonefilter`, whatever its value. Use a full clone: this is a repository fault, not a git fault.
- A git step that fails (`config`, `ls-tree` or `cat-file`) aborts with `aborted: demo_git_failed`.

**Startup order** (`cli.py`), before any model call:
1. Terminal check (not for `--verify`). A new run then reads the request through the demo gate and checks its size; a resume or a verify checks the handle instead (`engagement_id_malformed`), and a verify then checks the shape of `--head` (`head_malformed`).
2. The corpus (`corpus_missing`).
3. The question file through the demo gate.
4. The embedder is loaded and checked against `manifests/embedding.json`. Loading does not embed anything.
5. The question set is mapped to corpus sections. A heading that does not map aborts as `aborted: expected_unmapped:<detail> (demo-qNN)`, with the question's ID and nothing else. Fix the file, commit it and run again.
6. The model registry, then the engagement starts, resumes or is verified.

The `embedding: n/m` lines come later, when the experiment phase measures its baseline (after the scout phase). They can appear in more than one series. With the real embedder the first pass over the corpus took about six and a half minutes in the demo run, on the owner's PC.

**Phases and budgets.** `interviewing` (at most 8 questions), `scouting`, `experimenting`, `specifying`, then `done`. Calls to a model are charged before they are made, and the limits are enforced in code: 12 interview calls, 12 scout calls, 8 tool calls, 3 experiment calls and 4 spec calls (`state.py`). That is at most 31 charged model calls per engagement. A call that ends `provider_rate_limited` was not answered, so its charge is given back; every other call keeps its charge, an aborted one included. On the last scout call that the budget allows, the prompt says that no tool call is left, so that a report can still be made; a tool call made anyway is handled as on any other call, and the run then stops `budget_exhausted` (ADR 0082). A search with the same words as one whose results the scout's prompt still shows is not run, and it spends one tool call (ADR 0075); the `tool calls` of the result line and of `spec.md` count the calls that were run. A prompt is capped at 12,000 characters per role.

## Resume

```powershell
uv run specwalk discover --resume run-eng-<26 hex>
```

The CLI prints its own hint as `specwalk discover --resume <id>`: add `uv run` in front.

- You can resume after Ctrl-C, after end of input at an answer prompt (`aborted: answer_input_closed`, which prints no hint), after `provider_rate_limited`, or after any other model-call abort. The handle is on the `engagement:` line.
- A resume runs the startup again (the handle check, the corpus, the question file, the embedder and the question mapping; not the request file) and then checks the log in this order: the fingerprint (corpus, tools, role bindings and prompt caps, templates, embedder, question set and the rest it records); the fold of the log; a replay of every logged tool call; a check of every logged prompt decision (among them, that no logged search repeats one its prompt showed, ADR 0075); the closed refusal; and the re-measure. A stopped engagement whose `stopped.md` is missing or differs is measured again and has the file written before the closed refusal (ADR 0080).
- Everything the fingerprint records must match: under a changed corpus, question file, prompt cap, model registry or embedder (or anything else it records), a log fails with `aborted: engagement_fingerprint_mismatch:<field>`. This applies to closed engagements too. The fingerprint holds no commit or code version, so another build works if those fields are unchanged and it reproduces what the log records. A log whose hash chain or schema is broken fails with `aborted: event_log_corrupt:<detail>`, one that cannot be opened with `aborted: event_log_unreadable`, and a chain-valid log that is inconsistent (a recorded measurement, tool result or decision the code does not reproduce) with `aborted: event_malformed:<detail>`. A well-formed handle with no log is `aborted: engagement_unknown`. After any of these, start a new engagement, but try `--resume` once before giving up on `event_log_unreadable` (see below).
- A done or stopped engagement whose log is intact is refused with `refused: engagement_closed`. A stop is terminal and writes no spec; what it reached is in `runs/<id>/stopped.md`. A resume of a stopped engagement first writes that file again if it is missing or differs, **over any edits of yours**, and then refuses (ADR 0080). A closed resume still loads the embedder, but never embeds the corpus, with one exception: writing `stopped.md` again for a stop after the baseline measures first, which embeds the corpus once. If a folder has taken the file's place, the resume aborts `stopped_write_failed`: remove the folder and resume again. To check a closed engagement, use [`--verify`](#verify).
- `event_log_unreadable` can follow a crash that left a rollback journal beside the log. `--verify` writes nothing, so it cannot roll the journal back; `--resume` can, so try it once. On an engagement that is still open, `--resume` also carries the run on and can call the model.
- A finished engagement's `spec.md` that is lost or changed cannot be written again: the log holds what it needs, but no command does it.
- After the baseline is logged, a resume that is not closed measures the baseline again (and the candidate, if its measurement is logged) before its first step. This embeds the corpus once per resume and prints `embedding: n/m` lines, so a Ctrl-C or a rate limit after the scout phase makes the next resume start with a long pass that looks silent between lines. With the real embedder, expect about as long as the first pass (see Run). A resume during the interview or the scout phase does not embed.
- The re-measure expects the same questions to hit, not only the same number (ADR 0076). On other hardware, a near-tie can flip, even one that only swaps two questions, and the resume aborts with `aborted: event_malformed:invalid_value`. That is terminal for the engagement, and a forged log gives the same message. The remedy is a new engagement (ADR 0061).
- `provider_rate_limited` is resumable, and the rate-limited call gives its charge back, so resuming too early does not use up a phase's budget (ADR 0082). The line before the abort, `rate limited; the provider asks for a wait of N s`, says how long to wait. Resuming earlier can still end the run: if four attempts in a row fail and none asks for a wait of over 90 s, the engagement stops as `stopped (no_output)`, which is final (limitation 3).

## Verify

```powershell
uv run specwalk discover --verify run-eng-<26 hex>
uv run specwalk discover --verify run-eng-<26 hex> --head <seq>:<hash>
```

Checks a finished, stopped or open engagement offline (ADR 0073). It calls no model, needs no key and no terminal, asks nothing and writes nothing under `runs/`.

Opening the log runs the checks every open runs (schema, identity, sequence, hash chain). Then, in this order:
1. With `--head`, the receipt: the log must still hold the event it names (`event_log_corrupt:head`). On an intact log, that code means the receipt was mistyped or belongs to another engagement.
2. The checks a resume runs: the fingerprint, the fold of the log, the replay of every logged tool call and every logged prompt decision. It does not refuse a closed engagement.
3. If the log records a spec: code renders it again from the log, and its hash and size must be the logged ones (`event_malformed:invalid_value`). Then `runs/<id>/spec.md` on disk must have the logged hash (`spec_file_unbound:missing` or `:differs`). If the engagement stopped: code renders `stopped.md` from the log, and the file on disk must be those bytes (`stopped_file_unbound:missing` or `:differs`); the log records no hash of it. A missing file, as after a crash at the stop, is written by `--resume`. A `stopped.md` beside a finished or open engagement is ignored.
4. Every logged measurement is measured again against your question set, a closed engagement's included.

A pass prints:

```
engagement: run-eng-<26 hex>
embedding: n/m
verified: <phase>, events: <n>, measured again: <nothing|baseline|baseline and candidate>
head: <seq>:<hash>
receipt: matches event <seq>, later events not covered: <n>
stopped: runs/<id>/stopped.md sha256=<hex> (matches the log)
spec: runs/<id>/spec.md sha256=<hex> (matches the log)
```

The `receipt:` line appears only with `--head`, and the `stopped:` line only for a stopped engagement, whose last line is always `spec: none recorded in the log`. The last line is `spec: none recorded in the log` if the log records no spec, even if a `spec.md` is on disk (a crash after the write can leave one). The `embedding: n/m` lines appear only if something is measured.

**The head receipt** (ADR 0074). A run that ends, done or stopped, prints `head: <seq>:<hash>`: the number and hash of its log's last event. If writing `stopped.md` fails at a stop, no `result:` or `head:` line is printed; `--verify` prints the head once a resume has written the file. A passing `--verify` prints the same line for an engagement in any phase. Given back with `--head`, it proves that the log still holds that event. Keep it, with the `engagement:` line, where whoever can edit the log cannot also change it (outside `runs/` at the least). The demo run's receipt is in the published [`manifest.json`](docs/demo-run/2026-12-26/manifest.json) (`head_seq` and `head_hash`). `--verify` of the demo log passed at commit `a8a4b74`. ADR 0075 changed the prompts, so with a build that has it, `--verify` of that log aborts `engagement_fingerprint_mismatch:templates`.

The receipt is compared first. `engagement_fingerprint_mismatch`, `event_malformed`, `spec_file_unbound` and `stopped_file_unbound` from a `--head` run mean it matched. Any other failure may mean it was never compared.

**What a pass does not prove.** Without `--head`: that no events were cut off the end of the log, or that nobody rebuilt the whole hash chain with altered but consistent records, including your text and a model's text or choices. With `--head`, both still hold only for events after the receipt's `<seq>`, and nothing is shown about edits or cuts made before the receipt was taken. Either way: which build wrote the log, and that any model text is true. Nor, again only where no receipt covers it, does a pass show that the run's limits (the call and tool budgets and `malformed_limit`) are this build's defaults, since they are read from the log; that a recorded time is true, or is a time at all; or that a model call logged as aborted failed for the logged reason. That reason now matters: a `provider_rate_limited` abort is not counted against the budget. For `stopped.md`, a pass shows that it is what this build renders from this log, not that the two were not changed together. If the `engagement_stopped` event is cut off, the log reads as open and the file is ignored: only `--head` catches that, and a receipt printed at the stop names that event.

**What must match.** Everything the fingerprint records, among it the corpus, the question file (`demo/questions.jsonl` as committed for the run), the prompt caps, the model registry and the embedder, or it aborts with `aborted: engagement_fingerprint_mismatch:<field>`. A recorded field that this build does not know aborts `event_malformed:unknown_field`. The fingerprint holds no commit or code version, so another build works if those fields are unchanged and it reproduces what the log records. A change to the fold or the renderer without a version bump also shows as `aborted: event_malformed:invalid_value` (for `stopped.md`, as `stopped_file_unbound:differs`), and so can an honest log on other hardware, where a near-tie flips (ADR 0061).

**Cost.** For a log with a measurement, one embedding pass over the corpus; the demo run's first pass took about six and a half minutes, and a verify was not timed.

## Outputs

| Path | What it is |
|---|---|
| `runs/<id>/events.sqlite` | The append-only, hash-chained event log of the engagement (ADR 0050). Tamper-evident, not tamper-proof. |
| `runs/<id>/spec.md` | The spec, rendered by code. Its sections are `Specification`, `Request`, `Interview`, `Goal`, `Requirements`, `Findings` (`Evidence`, `Gaps`, `Contradictions`), `Data coverage`, `Retrieval experiment`, `Open questions`, `Limitations` and `Provenance`. `Interview` shows each question's topic, labelled as the interviewer model's, and lists the named topics no question was filed under (ADR 0081). Each finding says whether the accepted draft's prompt showed it and which requirements cite it, and a gap lists its searches with their queries and block counts (ADR 0077). Each requirement lists the findings it cites and where the generator says the stakeholder stated it, if anywhere: the request or an answer. Code does not check that claim (ADR 0078). A format character in anyone's text is written as visible `\uXXXX` text, so joined emoji, zero-width joiners and soft hyphens show as escapes (ADR 0082). A failed write can leave `spec.md.tmp`, which the next write replaces (ADR 0056). |
| `runs/<id>/stopped.md` | Written by code when an engagement stops, never for a finished one (ADR 0080). Its title and first line say that it is not a specification. It holds why it stopped, the request, the interview with its topics, and the findings, data coverage and experiment as far as the run reached them. `Goal`, `Requirements` and `Open questions`, and any of `Findings`, `Data coverage` and `Retrieval experiment` that the run did not reach, say that they were not reached, or that the engagement stopped there. The report ends with `Limitations` and `Provenance`. Format characters are escaped as in `spec.md`. A failed write can leave `stopped.md.tmp`, which the next write replaces. |
| `data/raw/errors/<uuid>.txt` | An error record, written only for `aborted: unexpected_error`. It holds exception type names and frame names, no text. |

`runs/` is gitignored. The log, the spec and the stopped report hold your request, your answers and model text (ADR 0056 "Exposure"), so review them before you share them.

The first finished live run is in [`docs/demo-run/2026-12-26/`](docs/demo-run/2026-12-26/README.md): its `spec.md`, a transcript and a manifest. Its interview answers were drafted by an AI assistant, so it is not a real stakeholder interview (ADR 0072). `events.sqlite` is not committed; its SHA-256 is in the manifest.

## Console and exit codes

On stdout:

| Line | Meaning |
|---|---|
| `engagement: run-eng-<26 hex>` | The handle, printed once startup is done. |
| `embedding: n/m` | Progress of an embedding pass (see Run and Resume). |
| `[n/8] <question>` then `> ` | The interviewer's question, wrapped to the terminal's width (half of it for text that is not ASCII), with every further line starting with two spaces. A terminal can still re-wrap a line if it is resized afterwards, or if it is narrower than 20 columns (40 for text that is not ASCII). Format characters, zero-width joiners and soft hyphens among them, show as `\uXXXX`. Your answer is the line you type. |
| `answer must be 1 to 500 characters` | The answer was blank or too long, and is asked again. |
| `result: <done\|stopped> (<reason>), questions asked: N, tool calls: N, findings: N` | How the engagement ended. |
| `experiment: <intervention> <old> -> <new>; hits a/t -> b/t, gained g, lost l (<verdict>)` | Printed when the experiment was measured. `g` and `l` count the questions only the change hits and only the baseline hits; `spec.md` names them by ID. The verdict is `improved`, `unchanged` or `worse`. |
| `spec: runs/<id>/spec.md sha256=<hex>` | Printed when the spec was written. `--verify` adds ` (matches the log)`. |
| `stopped: runs/<id>/stopped.md sha256=<hex>` | Printed when a run stops, after the other lines. `--verify` adds ` (matches the log)`. |
| `verified: <phase>, events: <n>, measured again: <what>` | `--verify` passed every check. |
| `head: <seq>:<hash>` | The last event's number and hash: printed when a run ends, and by `--verify`. |
| `receipt: matches event <seq>, later events not covered: <n>` | `--verify --head`: the log still holds the receipt's event. |
| `spec: none recorded in the log` | `--verify`: the log records no spec. |

On stderr:

| Line | Meaning |
|---|---|
| `refused: <code>` | A rule judged complete data and said no. |
| `aborted: <code>[:detail]` (plus ` (demo-qNN)` for a question) | The data or environment was incomplete or malformed. |
| `aborted: provider_rate_limited; resume with: specwalk discover --resume <id>` | The only abort that prints a hint. |
| `aborted: unexpected_error (error record: <file>)` | An error with no code. The record is under `data/raw/errors/`. |
| `interrupted; resume with: specwalk discover --resume <id>` | Ctrl-C. No hint if the handle was not valid yet, or during `--verify`. |
| `rate limited; waiting N s` | A 429 that asked for a wait of up to 90 s. A longer one aborts. |
| `rate limited; the provider asks for a wait of N s` | A 429 that asked for more than 90 s. It is printed just before the abort; resume after that long. |
| `aborted: event_malformed:invalid_value` | On a resume or a verify: a recorded measurement, decision or (verify only) spec record differs from what the code rebuilds. Terminal for a resume. |

**Exit code:** for a run or a resume, 0 only when the engagement is `done` (reason `spec_written`). `--verify` returns 0 when every check passed, whatever the phase. A usage error, such as `--head` without `--verify`, exits 2. Everything else returns 1: a stop (`budget_exhausted`, `malformed_limit`, `no_output` or `prompt_too_large`), a refusal, an abort and Ctrl-C.

**Refused and aborted.** *Refused* means a rule judged complete data and said no. *Aborted* means the data or environment was incomplete or malformed (CLAUDE.md decision rule 1; GLOSSARY "Refused" and "Aborted"). Codes you are likely to meet:

| Code | Kind | Where it comes from |
|---|---|---|
| `stakeholder_not_interactive`, `request_empty`, `request_too_large` | refused | Run |
| `demo_not_committed`, `source_unknown` | refused | The demo gate |
| `demo_git_failed`, `demo_partial_clone`, `source_unreadable` | aborted | The demo gate |
| `corpus_missing` | aborted | The corpus |
| `embedding_files_unbound:model_file_missing`, `:model_file_differs` | aborted | The embedder |
| `expected_unmapped:<detail> (demo-qNN)` | aborted | The question mapping |
| `provider_key_missing`, `provider_rate_limited`, `provider_request_rejected` | aborted | The model call |
| `answer_input_closed` | aborted | The answer prompt |
| `engagement_closed` | refused | Resume |
| `spec_file_unbound:missing`, `:differs` | aborted | Verify |
| `stopped_file_unbound:missing`, `:differs` | aborted | Verify, a stopped engagement |
| `stopped_write_failed` | aborted | A stop, or the resume of one |
| `head_malformed`, `event_log_corrupt:head` | aborted | Verify with `--head` |
| `engagement_fingerprint_mismatch:<field>`, `event_malformed:<detail>`, `event_log_corrupt:<detail>`, `event_log_unreadable`, `engagement_unknown` | aborted | Resume, verify |

This is not the full list. The enums are the source: `src/specwalk/agents/errors.py`, `src/specwalk/llm/base.py`, `src/specwalk/rag/sources.py`, `src/specwalk/rag/config.py` and `src/specwalk/attempts.py`.

## Architecture

The run, from the terminal to `spec.md`:

```mermaid
flowchart TD
    owner["Owner at a terminal: request path and every answer"]
    cli["specwalk discover: terminal check, then startup"]
    gate["Source gate: rag/sources.py"]
    demo["demo request and question file: HEAD blob only, partial clone refused"]
    corpus["corpus/SHA: pinned commit, read from git objects"]
    emb["Local ONNX embedder, checked against manifests/embedding.json"]
    bench["Bench: owner questions mapped to corpus sections"]
    tools["Scout tools in code: list_documents, search over BM25, read_block"]
    engine["Engine: one step at a time, folds the log"]
    gw["Gateway: call budgets, 12000 character prompt cap, strict JSON parse, contamination guard"]
    groq["Groq openai/gpt-oss-120b, four roles"]
    log[("runs/ID/events.sqlite: append-only, hash-chained")]
    spec["runs/ID/spec.md via Log.write_spec"]

    owner --> cli
    cli --> gate
    gate --> demo
    gate --> corpus
    cli --> emb
    demo --> bench
    corpus --> bench
    emb --> bench
    corpus --> tools
    cli --> engine

    subgraph phases ["Engine phases"]
        interviewing["interviewing"]
        awaiting["awaiting_answer"]
        scouting["scouting"]
        experimenting["experimenting"]
        specifying["specifying"]
        done["done"]
        stopped["stopped: terminal, no spec"]
        interviewing -->|"question asked"| awaiting
        awaiting -->|"answer recorded"| interviewing
        interviewing --> scouting
        scouting --> experimenting
        experimenting --> specifying
        specifying --> done
        interviewing -.-> stopped
        scouting -.-> stopped
        experimenting -.-> stopped
        specifying -.-> stopped
    end

    engine --> interviewing
    owner -->|"answer, 1 to 500 characters"| awaiting
    engine -->|"model call"| gw
    gw --> groq
    scouting <-->|"code runs the tool, provenance check"| tools
    bench -->|"baseline and candidate measure, no model call"| experimenting
    engine -->|"every event"| log
    log -->|"folded on every resume"| engine
    specifying --> spec
    report["runs/ID/stopped.md via Log.write_spec"]
    stopped -->|"code, from the log"| report
```

The checks a resume runs, in order (ADR 0059, ADR 0061):

```mermaid
flowchart LR
    r1["Envelope fingerprint"] --> r2["Fold of the log"]
    r2 --> r3["Tool replay"]
    r3 --> r4["Prompt decision check"]
    r4 --> r5{"Closed?"}
    r5 -->|"yes"| r7{"Stopped, and stopped.md missing or different?"}
    r7 -->|"yes"| r8["Re-measure, then write stopped.md"]
    r8 --> refused["refused: engagement_closed"]
    r7 -->|"no"| refused
    r5 -->|"no"| r6["Re-measure: baseline, then candidate"]
    bench2["Bench: embedder and questions"] --> r6
    bench2 --> r8
    r6 --> step["First step of the engagement"]
```

`--verify` runs the same checks without the closed refusal, checks `spec.md`, or a stopped engagement's `stopped.md`, before the re-measure, and takes no step (ADR 0073, ADR 0080).

- The source gate is the one place a demo file or the corpus is read. It refuses `data/`, `sealed/`, `holdout/`, key files and anything else it does not know (ADR 0041, ADR 0052).
- Models propose, and code decides. Budgets, the prompt cap, the phase order, provenance and the verdict are enforced in code, not by prompts. A scout finding may cite only a locator that a tool call returned.
- Text from documents is untrusted data: it is quoted, escaped and labelled, never followed as an instruction.
- The `resolving` phase of ADR 0050 is not run yet.
- Every run records a fingerprint: the corpus, chunker, tools, role bindings, prompt templates, embedder and question set. A resume under a different one aborts.

## Limitations

1. **No research claim.** A demo, not the section 11 evaluation. It makes no research claim: there is no holdout, no baseline comparison, and the spec calls are not generator runs for section 11 (ADR 0055 Context, ADR 0056 Context and "The role", ADR 0052 Consequences "Deferred").
2. **A demo-only question set.** The experiment's questions are written by the owner from the docs. A hit means the expected section is among the top blocks retrieved, which is the owner's judgement and not checked. It is one change with no significance test, and `larger_top_k` cannot come out worse. The gained and lost questions describe this question set only. The question set is recorded as its count and a hash, and each measurement as the IDs that hit, never a question's text (ADR 0055 "Independent source" and "Known limits", ADR 0076).
3. **Free-tier limits (unverified).** As the owner read them on Groq's rate-limits page on 2026-12-14 for `openai/gpt-oss-120b`: 10 requests a minute, 100 requests a day, 8K tokens a minute and 200K tokens a day (the owner's comment on #148). They were not re-checked, and they change, so check them before a run.
   - At most 31 model calls are charged per run, so 100 requests a day allows about 3 worst-case runs. A typical run is about 60k tokens, so 200K a day is also about 3. The worst case in ADR 0058 is about 161k tokens, which is one run a day.
   - Retries are requests too: a call makes up to 4 attempts, and each counts against the daily cap. A rate-limited call keeps no charge, so the 31 does not bound the requests of a run that was resumed after one.
   - Unverified: if 8K tokens a minute holds, two calls in a row can pass it, and the scout makes up to 12 calls with tool runs between. So waits (`rate limited; waiting N s`) are likely while scouting. A wait of up to 90 s is waited out. Four failed attempts in a row end the call, and the engagement stops as `stopped (no_output)`, which is terminal. A wait hint of over 90 s aborts as `provider_rate_limited`, which is resumable and keeps no charge (ADR 0057, ADR 0082). A request answered 413 aborts as `provider_request_rejected`.
4. **Prompt caps bound size, not throughput.** A prompt is capped at 12,000 characters per role. The 3:1 character-to-token ratio is unverified, and code-heavy or non-ASCII text costs more tokens, so the caps do not bound actual token use. The scout shows full text for only its last 2 tool results. It is told to search each topic of the request and answers, and code refuses only a search that uses the same words as one still shown: reworded searches and repeated listings and reads run, and no test shows that the scout or the spec got better (ADR 0075). The generator's findings are hidden from the tail to fit the cap, so at maximum inputs no 300-character finding fits and the draft may be able to cite none. A draft that cites a hidden finding is refused (`finding_unknown`), as is one that cites an answer the interview does not hold (`answer_unknown`), and `spec.md` marks each hidden finding as not shown for the accepted draft (ADR 0077, ADR 0078). A scout stop `prompt_too_large` is possible well below the maximum inputs, and is terminal. Measured through the engine after eight searches, it starts at about 8,200 of the 10,000 characters of request, questions and answers when each query has its full 200 characters, about 8,600 with queries of 150, and about 9,300 with queries of 60. A `read_block` header holds a locator of up to 1,000 characters, which can lower the figure further (ADR 0058 "A12" and its follow-on bullets, ADR 0059, ADR 0082).
5. **A build that changes the fingerprint cannot resume or verify an old log.** Both fail with `engagement_fingerprint_mismatch:<field>`, closed engagements included. A recorded float or boolean where the code now has an integer differs too. To carry on, start a new engagement (ADR 0057, ADR 0058 Consequences, ADR 0061). ADR 0075 is such a change: logs from before it no longer resume or verify with a build that has it. The v0.1 demo log is one: `--verify` passed on it at commit `a8a4b74`. ADRs 0076 to 0082 are seven more.
6. **A stop is final.** A stop such as `no_output` (a transient outage, see 3) ends the engagement, and a stopped engagement has no spec and cannot be carried on. What it reached is in `stopped.md`, which holds no goal or requirements (ADR 0052, ADR 0056, ADR 0080).
7. **Model text is unchecked.** The goal, requirements, open questions and the scout's claims are model text. So is the topic beside each question: the interviewer's own label, which does not show that the topic was covered (ADR 0081). Only the IDs a requirement cites (findings, answers, the request) are checked to exist, and a citation is a link the model chose, not proof that the source supports the requirement. Only the numbers in Data coverage, Retrieval experiment and Provenance, and the block counts under Findings, are written by code, and the digit rule on model prose can refuse a draft that is fine (ADR 0056, ADR 0058 "A10").
8. **A resume or a verify embeds the corpus again.** With the real embedder the first pass took about six and a half minutes in the demo run; neither a resume nor a verify was timed. A near-tie can flip on other hardware and abort an honest one as `event_malformed:invalid_value`, even when the totals stay equal (ADR 0055, ADR 0061, ADR 0076).
9. **Provenance of owner text rests on the owner.** The terminal check is a tripwire, not a proof. The demo files are committed, which fixes what was read but not where it came from (ADR 0057 O7 (a)).
10. **Groq's finish-reason list is unverified offline.** The demo run met no unknown value. One aborts as `provider_response_malformed` (ADR 0057). The scout calls native tools, and the other three roles ask for Groq's strict structured output. A reply Groq refuses as invalid counts as a rejected proposal, and a request it refuses for any other reason aborts as `provider_request_rejected` (ADR 0069, ADR 0070). Groq refuses a scout reply that calls no tool, and three refused replies in a row stop the run with no spec (`malformed_limit`, ADR 0079). No `done` reply from the interviewer has been seen live since it gained a `topic`: if the model fills the topic in there, the reply is rejected, and three in a row stop the run (ADR 0081).
11. **Test isolation is not a sandbox.** The guards that keep tests off `data/` and the network cover this process's Python calls. Native I/O, subprocesses and lexical-path limits remain (ADR 0060 "A11").
12. **A native embedder failure can end as `unexpected_error`.** If the ONNX session fails to build or run, the run can end as `aborted: unexpected_error (error record: <file>)`. The record holds type and frame names only. The engagement has its handle by then, so it can be resumed, and the resume re-measures (tracked in #150).

## Licence

Code: [Apache-2.0](LICENSE). Third-party documentation used in the reference case is not included in this repository; it is fetched at build time under its own licence.
