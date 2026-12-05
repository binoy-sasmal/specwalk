# 0001. Renovate as the reference case

**Status:** Proposed (2026-12-05, Binoy; chosen during planning, plan v3.6)

## Context

Specwalk is built and evaluated by one person. The evaluation needs a public open-source project with real user questions, maintainer answers that can serve as ground truth, versioned documentation and a redistributable licence. It also needs enough cases on both sides of a time cutoff to support a sealed holdout.

## Decision

Use `renovatebot/renovate`: the "Request Help" Discussions as the question source and the docs at the pinned cutoff commit as the corpus. Identities, windows and eligibility are pinned in `docs/pre-registration.md` (sections 2, 4 and 5).

The deciding count, before filtering, was cases whose accepted answer was written and accepted by core maintainers: Renovate 77 before / 65 after the 1 June 2026 cutoff. Other options:
- FastAPI (25 / 30): runner-up.
- Haystack: failed the gate, with no accepted answers before the cutoff.
- DuckDB: too small, at most 10 / 12.

## Consequences

- The docs are AGPL-3.0 (see ADR-0006).
- If the development minimum or the judgeability gate fails, the case stops and the failure is published. Switching to FastAPI needs a new pre-registration (pre-registration section 8).
- Renovate PR #43679 is known post-cutoff information. It is kept out of the build, as CLAUDE.md and pre-registration section 14 require.
- Results describe one public case, not a customer engagement.
