# 0006. Renovate docs are never vendored; discussion text is never republished

**Status:** Proposed (2026-12-05, Binoy; chosen during planning)

## Context

Specwalk's code is Apache-2.0. The Renovate docs are AGPL-3.0, so copying them into this repository would put AGPL material in it. Redistribution permission for discussion text is a separate question from the docs licence.

## Decision

- The corpus is fetched at build time from the authoritative corpus commit, pinned in pre-registration section 4. Generated reference docs are built from that commit with its own lockfile.
- No Renovate docs are committed to this repository.
- Discussion text (titles, bodies, answers) is never republished. The project publishes only:
  - IDs and URLs, after label lock;
  - the collector;
  - manifests and hashes;
  - the rubric;
  - labels without copied discussion text;
  - the results.

## Consequences

- A published snapshot of the frozen docs, and anything distributed that is derived from it, is AGPL-3.0.
- Tests use synthetic text, never docs or discussion excerpts.
- Exported labels and examples are checked for copied discussion text before release (pre-registration section 15).
