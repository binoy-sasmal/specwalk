# 0005. Role-based model registry

**Status:** Proposed (2026-12-05, Binoy; chosen during planning, plan v3.6)

## Context

Development moves across providers: a fake provider, then local or Groq `gpt-oss-20b`, then Groq `gpt-oss-120b`, then one pinned paid provider for frozen runs. The simulator and judge use a different model family. Frozen runs need the exact model and provider recorded, and acceptance runs need a check that the generator can't have seen the holdout.

## Decision

- **Code asks for a model role, never a provider.** There are eight roles: generator, interviewer, scout, experiment, eval designer, supervisor, simulator and judge.
- **`registry.yaml` maps each role** to a provider, a model and parameters.
- **Provider-specific code lives only in `specwalk/llm/adapters/`.** Adapters are built in this order:
  1. `openai_compat` (Groq, DeepSeek, OpenAI, Cerebras, Together, OpenRouter, local);
  2. `anthropic`;
  3. `bedrock`, when needed.
- **Each model has a capability profile:** tool calling, structured output, reasoning effort, context size, rate limits, training cutoff and where data is processed.

## Consequences

- Switching provider is a config change during development only. For frozen runs, provider, model and parameters are part of the run fingerprint.
- The training cutoff in the capability profile is what the contamination guard checks (ADR-0002).
- Each adapter needs contract tests. Unit tests use the fake provider and never call a real model.
- A shared rate limiter, a budget gateway and a response cache keyed by provider, model, parameters and prompt hash all sit behind the registry.
