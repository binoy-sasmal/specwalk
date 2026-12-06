# 0013. Decision brief

**Status:** Accepted (2026-12-06, Binoy)

## Context

Specwalk's outputs (plan section 7) are written for the builder: `spec.yaml`, `data_report.yaml`, `decisions.md`, the eval sets and configs. The decision owner has to approve the promise and the build decision. That person needs one short document that states what is being asked and shows the evidence behind it. Without one, the owner has to read the full spec, or approve a summary someone wrote by hand that may not match the evidence.

## Decision

Specwalk produces a **decision brief**: a one-to-two-page document for the decision owner.

- **Generated, never hand-written.** It is built from `spec.yaml`, `decisions.md`, `data_report.yaml` and the eval results.
- **Every claim links to its evidence**: a requirement, a data-report finding, a decision or an eval result.
- **Two levels of approval.**
  - *Item approvals* stay in `spec.yaml`. Each records who confirmed which requirement or fact, and when. The decision owner confirms requirements, and the source owner confirms data facts.
  - *The decision approval* is on the brief: the decision owner approves the build decision and the promise, bound to the brief's hash. A changed brief needs a new approval.
- **The brief pins its spec revision.** It records the hash of the exact `spec.yaml` revision it was generated from, so approving the brief's hash also fixes that spec revision.
- **Generation refuses** if any consequential spec item that is unapproved or conflicting is missing from the brief's open decisions.
- **Contents:**
  - the request, in the stakeholder's words;
  - the proposed promise: which question types are in and which are out;
  - risk findings and gaps;
  - the evidence;
  - success thresholds;
  - cost and latency estimates;
  - the open decisions, each with an approve and a decline field.
- **Not a PRD.** It summarises and asks. It does not duplicate the spec.
- **It does not affect the pre-registration.** No protocol rule, threshold or gate changes.

## Consequences

- Any change to the brief's sources after approval produces a new brief with a new hash, which needs a new approval.
- The brief is generated in the builder's workspace. In P3 its links for acceptance results point to scores and run records, never to sealed cases, expected evidence or holdout text.
- A decision approval can't hide an unsettled spec item. Each one is either already approved in `spec.yaml` or appears in the brief as an open decision.
- P1b's approval binding covers both levels. Item approvals bind to the spec revision they confirm, and the decision approval binds to the brief's hash.
- Which spec items count as consequential has to be defined in code before generation can enforce the refusal. Without that definition the refusal can't be enforced.
