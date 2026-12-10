# Architecture Decision Records

One file per decision: `NNNN-short-title.md`, numbered in order.

Each ADR has three short sections:
- **Context:** what forced the decision.
- **Decision:** what was decided, by whom, on what date.
- **Consequences:** what follows, including what becomes harder.

ADRs are never edited after acceptance, except for errata; a later ADR supersedes an earlier one and says so.

An accepted ADR may receive a status line marking it superseded, and dated notes pointing to later ADRs. Its decision text is never edited.

**Errata.** A wording correction that doesn't change a decision may be made in place. The ADR then gets a dated line under `## Errata` at its end: `Erratum YYYY-MM-DD (#issue): '<old>' corrected to '<new>'; decision unchanged.` Any change to a decision needs a new ADR. The decisions made during planning are listed in `docs/HANDOFF.md` and are turned into ADRs in the first Claude Code session.
