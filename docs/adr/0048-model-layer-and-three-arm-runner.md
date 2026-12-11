# 0048. Model layer and three-arm runner

**Status:** Proposed (2026-12-11; ticket C1.4, #95). Accepted when the PR that adds it is merged. It completes the C1.4 items of ADR 0046 without rewriting it, and builds the model layer ADR 0005 chose and ADR 0044 scheduled.

## Context

Code asks for a role, never a provider (CLAUDE.md section 4, ADR 0005). Pre-registration section 10 pins the generator and its training cutoff, ADR 0002 forbids a generator trained on or after the corpus cutoff, and section 11 defines three arms with retries and a terminal result per case. Until now the run fingerprint took provider, model, parameters and the template hash from the caller (ADR 0046).

## Decision

- **Registry.** `src/specwalk/llm/registry.yaml` (a root file lies outside Track C's paths) has `providers`, `models` and `roles`. Each `models` entry is optional and may carry a `training_cutoff`. Unknown keys at any level, duplicate YAML keys, an undefined provider, a role outside the eight, a non-`https://` base URL and a lowercase `api_key_env` abort. `load_registry()` takes no path, so no caller can point it at `data/` (ADR 0041).
- **Typed parameters.** `reasoning_effort` (`low`, `medium`, `high`), `temperature` (>= 0, not `nan` or `inf`) and `max_tokens`, nothing else. Unknown fields are forbidden, so a generator `top_k` is refused. Under strict validation `1` and `1.0` become the same float, so both fingerprint alike (ADR 0046 asked C1.4 to handle this). No code check pins the model or `reasoning_effort`: the fingerprint records them and P3 freezes them.
- **Contamination guard.** `check_generator` is the one guard, called by `resolve` for the `generator` role and again at the start of `run_arms`. It re-validates the binding, then refuses a binding whose role isn't `generator` (`role_not_generator`), aborts one without a cutoff (`generator_cutoff_missing`) and refuses one whose cutoff is on or after `specwalk.corpus.CUTOFF.date()` (`generator_contaminated`). The cutoff is a quoted date: `YYYY-MM-DD`, or `YYYY-MM` read as the month's last day. An unquoted YAML date or datetime is refused. Other roles resolve without a cutoff, so C2 can register a model whose cutoff section 10 calls unconfirmed.
- **Departures from the ticket.**
  - A missing cutoff is **aborted**, not refused: unknown is incomplete data, not a judged violation (CLAUDE.md rules 1 and 3).
  - The HTTP transport is the standard library's `urllib`, not httpx: no new dependency. Owner item 9.1.
  - Four attempts per call (pre-registration section 11: "up to 3 retries"), where the ticket text says three failures.
- **Transport.** The `openai_compat` adapter posts to `<base_url>/chat/completions`. The opener has exactly four handlers (HTTPS with an explicit verifying context, no redirect, HTTP error processing and the default error handler): no file, ftp, data or plain-http scheme and no proxy, so the key goes only to `base_url`. `_post` refuses any URL not starting with `https://` before anything is opened (`provider_url_refused`). Timeout 120 s, response cap 1 MB. A certificate verification failure aborts (`provider_transport_failed`): it is an environment fault, not a service error. Every exception is raised outside its `except`, so no body, key or partial bytes reach `__context__`.
- **Service errors.** HTTP 408, 429, 500-599, a timeout, a connection fault or a truncated body are retried after 2, 4 and 8 seconds, then end as a terminal `no_output`. `Retry-After` is ignored (`shortcut:`, owner item 9.2). Any other HTTP status aborts the run (owner item 9.4).
- **Template and fingerprint.** One template: closed book is the RAG template with its context block removed, so the system message and question text are byte-identical across arms. The runner reads each template once and uses the same object to send and to hash. Provider, model and parameters come from the resolved role. The closed-book fingerprint has its own identity (`retrieval: "off"`, no corpus, index or config).
- **Arms.** Closed book, default RAG and discovery-informed RAG. The two RAG configs must differ in exactly one config leaf, counted over the flattened config: changing both weights is two differences. Corpus and embedder are shared by construction. Order is interleaved per case, closed book then default then informed, so throttling spreads over the arms.
- **Results.** Each arm gets exactly one terminal result per case, checked before the runner returns against the question file's IDs, the IDs parsed from the question file before the first call (decision rule 11: no count the runner reports about its own results is used). Results stay in memory; only the two saved indexes reach disk. Encryption, shuffled arm IDs and the predictions store are P3.
- **Hygiene.** Exceptions carry fixed codes only. A model output, question, key or response body appears in no exception, log or file; sentinel tests cover each. The question file is read through the source gate, so only synthetic records pass.
- **Reason codes**, each with one meaning. Aborted: `registry_unreadable`, `registry_malformed`, `registry_invalid`, `role_unmapped`, `generator_cutoff_missing`, `provider_key_missing`, `provider_key_malformed`, `provider_transport_failed`, `provider_request_rejected`, `provider_response_too_large`, `provider_response_malformed`, `questions_empty`, `question_malformed`, `case_id_duplicate`, `terminal_results_mismatch`. Refused: `role_not_generator`, `generator_contaminated`, `provider_url_refused`, `arms_not_one_difference`.
- **Dependencies.** `llm/` imports `STRICT`, `Detail`, `canonical_json` and `validated` from `rag.config`, so it depends on `rag.config`; `rag.config` imports `llm` for types only. `rag/runner.py` and `rag/run.py` import `llm` to take the role and its guard. An architecture test pins every file read in `llm/` to four call sites (the registry's read and `yaml.load` of a `SafeLoader` subclass, and the transport's open and read) and allows only a plain `import yaml`.

## Consequences

- A live call needs `GROQ_API_KEY` and is a stop-list item (owner item 9.6); nothing here makes one. Groq's exact response shape, the model ID and `reasoning_effort` support are unchecked until that smoke test.
- The corpus guard compares dates only: it cannot tell whether a provider silently serves a newer checkpoint (P3).
- Any aborting error ends the run and discards the results held in memory: a restart is from scratch, and a run that fails after the default arm's index was saved leaves that folder, which blocks the same run ID.
- The timeout bounds each socket operation, not the whole call (`shortcut:` in the adapter).
- A key that isn't printable ASCII aborts as `provider_key_malformed` (an unset or empty one stays `provider_key_missing`), so a trailing newline in the variable can't echo the key through `http.client`.
- The adapter sends `User-Agent: llm-client/1.0` because some providers' edges refuse urllib's default (unverified until the smoke test).
- A model entry is optional, so an undefined model reference doesn't abort yet; once C2 adds profile fields, an undefined model reference should abort.
- A run where every call fails at the connection level ends as `no_output` for every arm; a run-level stop needs an ADR before any acceptance run.
- 429 under heavy throttling can turn into `no_output` counted against an arm; honouring `Retry-After` may need a section 16 clarification before P3.
- `top_k` for the generator (section 10) stays refused until the P3 freeze decides what it means.
