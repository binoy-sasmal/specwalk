# 0008. evalgate-rag stays a separate repository

**Status:** Accepted (2026-12-05, Binoy). Superseded by ADR 0040 (2026-12-10).

## Context

Specwalk's architecture decisions are tested on evalgate-rag, an existing RAG evaluation project in its own repository (`binoy-sasmal/evalgate-rag`). Plan section 8 lists the gaps it must close first (P0.5): ingestion that keeps block locators, a typed config contract, the development set as a runner input, and a fingerprint that detects re-ingestion and chunking changes.

## Decision

evalgate-rag stays a separate repository. The P0.5 fixes are made there, in that repository's own pull requests, not merged or vendored into Specwalk. Specwalk talks to it only through the config contract and the authorised runner.

## Consequences

- Each Specwalk run pins the evalgate-rag version it ran against, as part of the run fingerprint.
- A change that crosses both repositories needs two pull requests, in order.
- The config contract is the interface between the two, so unsupported fields are rejected at that boundary.
