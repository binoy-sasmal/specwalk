# 0042. Lean first release

**Status:** Accepted (2026-12-10, Binoy). Supersedes ADR 0013 only for the first release's approval: one decision-owner approval instead of two levels.

## Context

Plan v3.9 ran seven phases before the interview-ready release: P0, P0.5, P1a, P1b, P2 and P3, then P4 and P5. The first showable result is the P3 acceptance run. Phases P1b, P2 and P4 add a second client, the semantic checker, the eval designer, two-level approval, the handover test, judge calibration and an external benchmark. None of them is needed to reach that result.

## Decision

Binoy decided on 2026-12-10.

- **First release:** P0 → P0.5 → P1a (lean) → P3 (lean).
- **P1a (lean) contains:**
  - the supervisor and state machine;
  - the interviewer, for one stakeholder;
  - the scout, with deterministic tools;
  - **a lean experiment agent.** It picks one option-catalogue intervention with a falsifiable hypothesis and proposes it as a typed experiment to the authorised runner (ADR 0009). The result fixes P3's single configuration difference;
  - the spec, the development eval set (frozen and versioned per comparison) and the decision brief;
  - the single-agent baseline, which is the main comparison;
  - a minimal MCP server: start → pending question → answer → resume.
- **Simplified approval:** one decision-owner approval, bound to the hash of the spec revision or brief shown.
- **The main comparison's keep-or-drop rule** is decided before testing. It is applied at the P3 (lean) gate, and the first release reports the result, negative or not.
- **Deferred to "Later":**
  - the full P1b: the Agent Skill, the two-client test, two-level approval binding (ADR 0013) and the operator-approval test;
  - P2: the semantic checker, and the eval designer beyond freezing the development set per comparison;
  - the full P4 suite: the handover test, judge calibration, the Hyper-τ-bench run, lighter checks, regression scenarios and the expanded integrity suite;
  - multi-stakeholder interviews.
- P5 is unchanged and follows the first release.

## Consequences

- ADR 0013's two levels of approval, and its consequence "P1b's approval binding covers both levels", apply only once the full P1b is built. Until then the decision owner gives one approval bound to a hash. ADR 0013 carries a dated note.
- The first release makes no host-compatibility claim (no two-client test) and no machine-handover claim.
- The development set has no designer-added cases in the first release; it holds pool cases only.
- Until judge calibration runs, the development judge informs development only. It never labels or scores acceptance (pre-registration section 10).
- The P3 rule for scoring a later handover is still fixed before the acceptance run. The pre-registration's "Handover changes (P4)" rule applies when the handover test runs.
- The pre-registration is unchanged and needs no section 16 row.
