# 0013. Decision brief

**Status:** Accepted (2026-12-06, Binoy)

## Context

Specwalk's outputs (plan section 7) are written for the builder: `spec.yaml`, `data_report.yaml`, `decisions.md`, the eval sets and configs. The decision owner has to approve the promise and the build decision. That person needs one short document that states what is being asked and shows the evidence behind it. Without one, the owner has to read the full spec, or approve a summary someone wrote by hand that may not match the evidence.

## Decision

Specwalk produces a **decision brief**: a one-to-two-page document for the decision owner.

- **Generated, never hand-written.** It is built from `spec.yaml`, `decisions.md`, `data_report.yaml` and the eval results.
- **Every claim links to its evidence**: a requirement, a data-report finding, a decision or an eval result.
- **It is the artifact the decision owner approves.** The approval is bound to its hash, so a changed brief needs a new approval.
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
- The glossary says the decision owner approves "the spec and the build decision", and `spec.yaml` keeps an approval state. How those relate to approving the brief's hash is still open. It is for the owner to settle before P1b's approval binding is built.
