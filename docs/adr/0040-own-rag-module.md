# 0040. Specwalk builds its own RAG module

**Status:** Accepted (2026-12-10, Binoy). Supersedes ADR 0008.

## Context

ADR 0008 kept evalgate-rag, a separate repository, as the RAG system on which Specwalk tests its architecture decisions. Plan v3.9 section 8 listed the gaps evalgate-rag had to close first (P0.5): ingestion that keeps block locators, a typed config contract, the development set as a runner input, a fingerprint that detects re-ingestion and chunking changes, and role-scoped retrieval. Closing them meant two repositories, ordered pull requests across both, and a pinned evalgate-rag version in every run fingerprint.

## Decision

Binoy decided on 2026-12-10 to decouple evalgate-rag completely.

- Specwalk gets its own **RAG module**, in this repository:
  - hybrid retrieval: BM25 plus dense retrieval with the pinned embedding model, `BAAI/bge-base-en-v1.5` (pre-registration section 10);
  - a local reranker, pinned at P0.5 (pre-registration section 10);
  - the generator as pre-registration section 10 fixes it.
- The former evalgate-rag prerequisites become the module's P0.5 requirements (plan section 8):
  - ingestion that keeps locators, versions and parser identity;
  - development and acceptance sets as runner inputs;
  - a fingerprint covering corpus, parser, chunker and index identity;
  - an isolated index per run;
  - a config contract that rejects unsupported fields;
  - role-scoped retrieval, under the same condition as before.
- The write boundary of ADR 0009 is unchanged. The experiment agent proposes typed experiments, and a separately authorised runner, now in this repository, performs index builds and evaluation runs.
- The corpus is built from the authoritative corpus commit and never vendored (ADR 0006).

## Consequences

- ADR 0008 is superseded. No evalgate-rag version is pinned or recorded; the run fingerprint covers the module's own identity instead.
- No cross-repository pull requests. The config contract is the boundary inside this repository.
- The module is hybrid and reranks by default. The option catalogue's hybrid-retrieval and reranking interventions become changes to fusion weighting and top-k before reranking.
- The pre-registration doesn't mention evalgate-rag, so it is unchanged and needs no section 16 row.
