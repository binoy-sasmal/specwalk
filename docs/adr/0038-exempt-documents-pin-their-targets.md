# 0038. The exempt GraphQL documents fix their own targets

**Status:** Accepted (2026-12-10, Binoy)

Amends ADR 0036's consequence that the registry does not cover variables, for the two exempt documents. ADR 0036 is otherwise unchanged.

## Context

ADR 0036 pins the two exempt documents as normalized text. These are the documents that read text on purpose. Their targets still came from variables:
- `corpus._OBJECT_QUERY` selects blob `text` and took `$owner`, `$name` and `$expression`;
- `protocol_timestamps._COMMENTS_QUERY` selects issue-comment `body` and took `$owner`, `$name` and `$number`.

A caller in the owning module could aim either one at another repository, issue or commit, and both transports would accept it. The `/code-review` of #55 found this, and it was already true under ADR 0023. Ticket #83.

## Decision

Binoy decided on 2026-12-09 (#83).

- **`_COMMENTS_QUERY`** names `repository(owner: "binoy-sasmal", name: "specwalk")` and `issue(number: 1)` in its text. It is built from `REPO_OWNER`, `REPO_NAME` and `ISSUE`. Its only variable is `$after`.
- **`_OBJECT_QUERY`** names `repository(owner: "renovatebot", name: "renovate")` in its text. It is built from `corpus.OWNER` and `NAME`, as the listing queries are. Its only variable is `$expression`.
- **The commit.** `corpus._read_object(gh, expression)` is the only function that sends `_OBJECT_QUERY`, and `read_at_pinned` calls it.
  - It refuses an expression unless it is a plain `str` that starts with the full pinned SHA and a colon, `f"{PINNED_SHA}:"`. A Git `<rev>:<path>` expression splits at the first colon, so this fixes the revision.
  - Refused examples: another SHA, `HEAD`, an empty revision, an abbreviated or uppercase SHA, `<sha>^` or `<sha>~1`, and the bare SHA.
  - The refusal is `UnpinnedExpression`, raised before anything is sent. It has a fixed message without the expression. It is not a `ValueError`, which `read_at_pinned` raises for a missing, binary or truncated file. The attempt log records it as `unexpected_error`: it is a code defect, not a protocol decision, so it gets no new reason code.
- **Pins.** The two pinned normalized texts are regenerated. A change to the owner, name or issue number now fails its pin.
- **Tests:**
  - the pins, with five target-change controls;
  - each exempt document's variable set is exactly `{expression}` or `{after}`, with controls in which either document takes `$owner` again;
  - a static test that only `_read_object` loads `_OBJECT_QUERY` in `corpus.py`, with a control for a second function;
  - the expression guard: 11 refused cases with 0 requests, a fixed-message sentinel check, and an accepted case;
  - `PINNED_SHA` is 40 lowercase hex characters and equals the `corpus_sha` of `manifests/identities.json` (stage A's record, the source of truth). It also equals that of `bots.json`, `embedding.json`, `platforms.json` and `metadata-development.json`, all read only.

## Consequences

- Changing either document's target changes its pinned text, so the change is visible in review and needs the test edited deliberately.
- `_COMMENTS_QUERY` can read only this repository's issue #1. `_OBJECT_QUERY` can read only the corpus repository, and through `_read_object` only at the pinned commit.
- **What the static test covers.** It checks that only `_read_object` loads `_OBJECT_QUERY` by name. ADR 0036's reference test separately flags any `"…_QUERY"` string in `src/`, so a `globals()` or `getattr` lookup is caught. A function in `corpus.py` that rebuilt the same text from `OWNER` and `NAME` would pass the registry without the guard, and no test catches that. Review has to.
- Window bounds and search strings in the other documents remain the collector's responsibility (ADR 0036).
- A future need to read another repository or issue needs a new document, a registry entry, a pin and an ADR.
