# 0068. Sample-size gates

**Status:** Proposed (2026-12-25; ticket #174). Accepted when the PR that adds it is merged.

## Context

Pre-registration §8 sets three gates. §7.7 and the §16 rows of 2026-12-05 and 2026-12-25 say what a primary group and an undeterminable label are. Left to the code: what counts as complete input, which failures refuse and which abort, and what a failed gate may record while §9 still hides the holdout's composition.

## Decision

The plan and the orchestrator's amendment on #174 (ADR 0053), 2026-12-25 (`gates.py`, pure functions):

| Gate | Passes with | Counts |
|---|---|---|
| Development minimum | 40 | primary groups among the pool groups kept after quarantine; reserve groups never count |
| Judgeability | 10 of 20 | representatives whose label is not "undeterminable" ("not documented" is judgeable; a search capped before completion is not) |
| Holdout minimum | 25 | primary groups kept after eligibility, grouping and cutoff removal; the §9 incident rule applies the same 25 again |

- **A group is primary** if its representative is (§7.7), so one primary member is enough.
- **Refused:** `development_minimum_not_met`, `judgeability_gate_not_met`, `holdout_minimum_not_met`. Zero primary groups from complete data is refused too.
- **Aborted:** `gate_input_invalid`, before any minimum is judged. `gate_cases_differ`: a group is empty, or the kept and taken-out groups do not hold exactly `cases` members with `cases` distinct IDs. `judgements_invalid`: not exactly 20 booleans, even if 10 are already true.
- **`cases` comes from an independent source**, never from the list being checked. For the development side it is the text manifest: `eligible - reserved` for the pool, `reserved` for the reserve. The holdout command must name its own independent source; that is not decided here.
- **Logged counts:** the two development-side refusals keep the run's counts; a holdout refusal records none.
- **Not decided here:** when the counts of a failed holdout gate are published. It is an owner decision.
- **The draw of the 20 is not decided here.** §8 says "the representatives of **20** non-reserved development groups (selected by the seed)". Which groups qualify and how they are drawn is an owner decision.

## Consequences

- The completeness check compares numbers, not membership: a missing case replaced by a foreign one passes it. Binding the input files to their manifest is the caller's job.
- Duties of the holdout command, not yet written:
  - Before labels are locked, publish only whether the gate passed, the eligible total and manifest hashes (§9). Its only count key is the eligible total, since completed and aborted runs log counts too.
  - Seal its results before it refuses; the holdout is collected once.
- Passing every development case to the cutoff split (ADR 0064) belongs to the holdout CI ticket.
