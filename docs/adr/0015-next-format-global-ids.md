# 0015. Next-format GitHub global IDs and visible GraphQL warnings

**Status:** Accepted (2026-12-06, Binoy)

## Context

The first real stage A setup run got legacy global node IDs (`MDE…`) for the repository and the "Request Help" category. GitHub flagged them with a `DEPRECATION` warning in `extensions.warnings`, naming the next-format ID (for example `DIC_kwDOBJLedM4B6RkB`). Pre-registration section 4 pins both identities by node ID, so the recorded IDs must not be in a deprecated format. The transport dropped `extensions` without showing it.

## Decision

- Every GraphQL call sends the header `X-Github-Next-Global-ID: 1`, set once in the gh transport, so every node ID Specwalk records is in the next format.
- Setup refuses with `legacy_node_id`, before any write, unless the repository node ID starts with `R_` and the category node ID with `DIC_`. Those are the next-format type prefixes; legacy IDs are base64 and never contain `_`. So the header can't silently stop working.
- GraphQL warnings are shown on stderr and are not fatal. Each warning prints as one line: its type, plus the `data` fields whose key and value look like identifiers. Free text, such as the message or link, is never printed, in keeping with the rule that output holds only IDs, counts and fixed messages. A warning that can't be read prints as `graphql warning: unreadable`.

## Consequences

- Manifests produced before this change hold legacy IDs. They were never committed. Setup is rerun after this change.
- A warning's message is never shown, so reading a new warning type may require a manual query.
