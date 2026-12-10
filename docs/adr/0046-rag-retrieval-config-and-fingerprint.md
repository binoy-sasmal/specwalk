# 0046. RAG retrieval, config contract and run fingerprint

**Status:** Proposed (2026-12-10; ticket C1.3, #94). Accepted when Binoy merges the PR that adds it. Builds on ADR 0044, whose Decision already covers the in-memory index under `runs/`; no separate in-memory-index ADR is needed.

## Context

ADR 0044 chose in-memory exact search over Postgres + pgvector and said the corpus file count goes into the run fingerprint in C1.3. Pre-registration section 10 freezes the difference between the two RAG arms at P3, so the config and the fingerprint have to carry every setting that can change what retrieval returns.

## Decision

- **Retrieval.** Standard-library BM25 (k1=1.5, b=0.75, Lucene idf, lower-cased `\w+` tokens) and exact cosine search, fused by weighted reciprocal rank fusion (default `rrf_k=60`).
  - The BM25 list holds only chunks scoring above 0, and only fused scores above 0 are kept.
  - Every list breaks ties on `(-score, position)`, where position is (document path, block).
  - The reranker is a slot offering `none` only, until #89.
- **Config contract.** `RagConfig` is a strict, frozen Pydantic model: `max_chars`, `retrieval_top_k`, `bm25_weight`, `dense_weight`, `rrf_k`, `reranker`. Each weight may be 0 but not both. Unknown fields, missing keys and wrong types abort (`config_invalid`, detail `unknown_field`, `missing_field` or `invalid_value`); the exception carries the code only, never a field name or value. `retrieval_top_k` is the number of chunks retrieval returns; it is not the generator's sampling top-k of pre-registration section 10, which belongs in `parameters`. The BM25 parameters and the tokenizer are constants in the index identity, not config fields.
- **Fingerprint.** SHA-256 over canonical JSON (sorted keys, compact separators, ASCII-escaped, NaN refused) of the whole validated config plus the identities taken from the built index: corpus (source, SHA, variant, file count), parser, chunker, index, embedder, reranker. Provider, model, parameters and the prompt-template hash are in it too. This ADR does not name any setting as the difference between the arms; section 10 freezes that at P3.
  - In C1.3, `provider`, `model`, `parameters` and `prompt_template_sha256` are supplied by the caller. C1.4 (#95) must take them from the resolved registry role and the loaded template.
  - Parameter values `1` and `1.0` give different canonical JSON; C1.4 must handle that.
  - `save_index` builds the run identity from the index it saves, so a saved fingerprint always describes that index.
- **Corpus identity.** A frozen-corpus identity is `(frozen_corpus, 40-hex commit, usage-md, file count)`. A synthetic run is `(synthetic, SHA-256 of the canonical JSON of its files, synthetic, file count)`, with files keyed by their real path under the synthetic root, so `..`, letter case and links give one key per file. A validator ties the SHA format and the variant to the source. Corpus files are a read-only mapping.
- **File count (decision rule 11).** The count goes into the fingerprint, as the owner chose on 2026-12-10 (ADR 0044). No independent source of the count exists. It is recorded so a later run can be compared against an outside count. `Index.build` aborts if the count differs from the files.
- **Run folder.** The run ID is supplied by the caller and matches `run-[0-9a-z-]{1,60}`. `runs/<run_id>/` must be new (one atomic `mkdir`, no prior `exists()`), and `runs/` must not lie in `data/`, `sealed/` or `holdout/`, checked lexically and after resolving links. The saved `index.json` holds the fingerprint, chunk locators, SHA-256 of each chunk text and vectors, never chunk text. Nothing in `rag/` reads it back. `runs/` is gitignored.
- **Embedder.** The `Embedder` protocol has one method, `embed(texts)`, and an `identity` string. A query/document split (for example bge's query instruction) would be a Track C change to the protocol. The deterministic fake is hashed term counts. Track A's real embedder must return plain Python `list[list[float]]` (for example via `.tolist()`); the index rejects numpy scalars, bools and strings as `embedding_malformed`.
- **Dependency.** Pydantic v2 becomes a runtime dependency, confirming the CLAUDE.md section 5 default (`pydantic>=2`; the lock gains only Pydantic and its own dependencies).
- **Reason codes**, each with one meaning: `config_invalid`, `run_identity_invalid`, `embedding_malformed`, `index_empty`, `corpus_count_mismatch`, `synthetic_path_duplicate`, `run_id_malformed`, `run_dir_failed` (the folder couldn't be created) and `index_write_failed` (the folder exists but `index.json` couldn't be written) are aborted; `run_exists` and `run_dir_forbidden` are refused.

## Consequences

- Any new config field must be added to the fingerprint test, which lists every field of the run identity, corpus identity and config.
- C1.4 replaces the four caller-supplied fingerprint fields (`shortcut:` in `run_identity`).
- A lean run and a synthetic run can't pass as the full corpus: source, variant and file count differ.
- The count is not checked against an outside source, so the `docs/usage/` selection filter stays unverified (ADR 0044).
