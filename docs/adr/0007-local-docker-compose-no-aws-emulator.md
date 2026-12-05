# 0007. Local Docker Compose infrastructure, no AWS emulator

**Status:** Proposed (2026-12-05, Binoy; chosen during planning, plan v3.6)

## Context

The engine needs Postgres with pgvector, and optionally Langfuse for tracing. An AWS emulator was considered so the Bedrock adapter could be exercised locally.

## Decision

Run Postgres + pgvector (and Langfuse, if tracing is used) with Docker Compose. Don't use an AWS emulator. The project doesn't run on AWS, and emulated Bedrock only checks request formats.

## Consequences

- The Bedrock adapter is tested with stubbed responses plus a short live smoke test.
- If the engine is ever deployed on AWS, revisit this decision.
