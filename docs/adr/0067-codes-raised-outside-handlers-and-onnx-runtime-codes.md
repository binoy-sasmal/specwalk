# 0067. Codes raised outside handlers everywhere; ONNX runtime failure codes

**Status:** Proposed (2026-12-25). Accepted when the PR that adds it is merged. Amends ADRs 0051, 0057 and 0060.

## Context

A fixed code raised inside an `except` block keeps the original exception in `__context__`; `from None` only hides it from display. That original can hold what was being parsed: a `JSONDecodeError` holds the whole document, which for the duplicate-tuning pool is discussion text. ADR 0057 (A06) fixed `agents/`, `llm/` and `rag/`, and ADR 0060 added `embedding.py`. The collection modules still raised 21 codes this way (#150).

Separately (A13), an error from the ONNX runtime reached the CLI as `unexpected_error`. The runtime also prints by itself: the installed Python wrapper has fallback on by default and prints the native error to stdout before it retries, and native logging writes to stderr.

## Decision

Orchestrator plan of #150 as amended, 2026-12-25.

- A fixed code is raised after the handler that saw the failure, in every module. The AST guard walks all of `src/specwalk`, so a new module is covered without being listed.
- JSON nested past the parser's depth takes the same code as other malformed JSON at the `text` and `tuning` sites.
- A new abort reason, `embedding_runtime_failed`, with details `session_load_failed` and `inference_failed`. It is not a refusal. `embedding_output_invalid` keeps its meaning: output was returned and was bad.
- Only two calls are wrapped, each with `except Exception`, because the runtime's error types share no narrower base: the creation of the `InferenceSession` and `session.run`. Ctrl-C passes through.
- The session is created with fallback off, and the session and each run log fatal errors only. Provider, threads, determinism and the identity string do not change.

## Consequences

- An error record no longer names the native error type.
- This covers session and run logging, not every text the runtime can write: its default logger is not configured.
- A native crash ends the process and cannot be coded. A failure in `get_inputs` or `get_outputs`, or in the tokenizer at inference, stays `unexpected_error`.
- No unit test runs the real runtime, so the owner runs `specwalk stage-a embedding-check` after the merge and confirms the identity line is unchanged.
