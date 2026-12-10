# 0044. RAG module, first build: source gate, lean corpus, in-memory index

**Status:** Accepted (2026-12-10, Binoy; milestone C1, #91). Supersedes ADR 0007 only for the RAG index: in-memory exact search instead of Postgres + pgvector.

## Context

ADR 0040 brings the RAG module into this repository. ADR 0041 lets it be built before the seal, on synthetic data and the frozen corpus docs only, and that rule has to hold in code, not only in prompts. Pre-registration section 4 builds the corpus from the authoritative corpus commit, with generated reference docs, and ADR 0006 forbids vendoring it. Pre-registration section 9.5 commits the embedding model's pooling and truncation for duplicate detection at stage B, so a second embedding implementation could drift from it.

## Decision

Binoy approved the C1 plan on 2026-12-10.

- **Source gate.** Every agent and RAG loader reads through `specwalk.rag.sources`. It admits two sources only:
  - **synthetic fixtures**, under `tests/fixtures/synthetic/`, where every record carries `"synthetic": true` and a `syn-` ID;
  - **the frozen corpus**, under `corpus/<PINNED_SHA>/`.

  It refuses everything else, before any file is opened. Paths under `data/`, `sealed/` and `holdout/`, and `*.age` and `*.key` files, are refused even when the path is reached through a symlink, a junction, a hard link (any regular file with more than one name), `..` or a different letter case. A test checks that no module in `specwalk/rag/` reads a file outside the gate.
- **Synthetic fixtures** describe an invented tool with invented docs. They contain no Renovate docs text, no paraphrase of a real discussion and no `local>` topic.
- **Corpus fetch:**
  - one commit, fetched by its SHA (`--depth=1 --no-tags --filter=blob:none`), sparse-checked-out in cone mode with `docs/usage` as the cone, so the working tree also holds the repository's root files and the files directly in `docs/`;
  - the fetched SHA is verified;
  - the remote is removed afterwards. Git before 2.45 ignores `GIT_NO_LAZY_FETCH`, so with no remote a missing blob can never be fetched later.

  No history arrives, so no post-cutoff commit message reaches the workspace. Corpus text is read only from git objects at the pinned SHA, by `read_corpus`, never from the working tree: `read_text` and `read_records` refuse corpus paths. The reader admits only `docs/usage/**.md` blobs, aborts on an empty result, and refuses a corpus that has a remote. Each reason code has one meaning (for example `corpus_missing`: no repository; `corpus_commit_absent`: no pinned commit; `corpus_sha_mismatch`: the fetch returned another commit; `corpus_object_mismatch`: the object store returned another blob). Completeness (decision rule 11): no outside file count exists, and the owner chose on 2026-12-10 to rely on the hash binding instead. Each blob is re-hashed (SHA-1 over `blob <size>\0` and its bytes) against the oid listed under the pinned commit, so the content is bound to that commit, and an empty result aborts as `corpus_empty`. The remaining limit: the `docs/usage/` + `.md` selection filter is not checked against an outside count. The file count goes into the run fingerprint in C1.3 (#94). Entries that are not regular files (mode other than 100644 or 100755) abort. The owner runs the fetch, since it contacts renovatebot/renovate.
- **Lean corpus variant `usage-md`:** the markdown under `docs/usage/` only. `corpus_variant` is part of every run fingerprint, so a lean run can't pass as the full section 4 corpus. The generated reference docs (#96) are due before the P0.5 gate.
- **Embeddings:**
  - the RAG module depends on an `Embedder` protocol, and C1 uses a deterministic fake;
  - the repository has one real implementation, owned by Track A, because its pooling and truncation are committed at stage B;
  - it runs `onnx/model.onnx`, a weight file whose digest the embedding record holds.
- **Index:** in-memory exact search, built fresh for each run in its own folder under `runs/`, which must be gitignored before C1.3, never under `data/`. The run refuses if the folder already exists.
- **Reranker:** a pluggable slot whose only implementation is `none` while #89 is open.
- **Model layer and runner** follow ADR 0005 and pre-registration section 11 as written:
  - the generator role is mapped in `registry.yaml`, with a contamination guard on its training cutoff;
  - an `openai_compat` adapter, Groq first;
  - the three arms, with exactly one configuration difference between the two RAG arms;
  - the section 11 retry and terminal-result policy.

  Encryption and shuffled arm IDs wait for P3.

## Consequences

- Any new agent or RAG loader must read through the gate. The architecture test enforces this inside `specwalk/rag/`; agent packages added in C2 must be added to that test.
- Postgres + pgvector is no longer needed for the first release. Langfuse, if used for tracing, still runs under ADR 0007. ADR 0007 carries a dated note.
- Retrieval quality measured on the lean corpus is not evidence about the full corpus, and the fingerprint keeps the two apart.
- Until Track A's embedder lands, no run uses real embeddings. The real-model check is a step the owner runs.
- In-memory exact search scales with corpus size. It is fine for one project's docs; revisit if a corpus grows past what fits in memory.
