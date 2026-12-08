# 0025. The platform list and alias table

**Status:** Accepted (2026-12-08, Binoy)

## Context

Pre-registration section 6 normalises a case's platform to a fixed list: the platform module names in `lib/modules/platform/` at the cutoff commit, lowercased, with hosted and self-hosted variants mapped to one name. Anything else is platform-unknown. Stage A setup generates the list and its alias table (#9). ADR 0021 requires both, with any override file, to be frozen before any discussion text is fetched. ADR 0024 requires `platforms.json` to name that file under `override_file`.

A read-only check on 2026-12-08 at the corpus commit `6f9411c7` found:
- 12 subfolders in `lib/modules/platform/`: azure, bitbucket, bitbucket-server, codecommit, forgejo, gerrit, gitea, github, gitlab, local, scm-manager and `utils`, which holds helper code;
- in `.github/DISCUSSION_TEMPLATE/request-help.yml`, the platform field is the optional dropdown `self-hosted-platform` with six options;
- one option, `Other (please specify)`, names no module.

A second check listed the commits that touched the form, reading only commit IDs and dates. It found:
- The dropdown was introduced on 2025-11-03 (`af90fbb`).
- Its options are unchanged from then to the corpus commit, which covers the development window. The form after the cutoff was not checked.
- Before that, the form had no platform field. Platform and version shared one free-text field.

## Decision

Binoy decided on 2026-12-08 (ticket #9).

- **Command.** The list and the table are written by a separate command, `specwalk stage-a platforms`, so the frozen `identities.json` is not rewritten. Like `stage-a setup`, it:
  - refuses a dirty worktree;
  - checks the corpus commit;
  - logs its attempt;
  - writes `manifests/platforms.json` only once every check has passed.
- **YAML.** The form is read with PyYAML's `safe_load`. PyYAML is a new direct runtime dependency; it was already in the lock through huggingface-hub.
- **The list.**
  - Every subfolder (tree entry) of `lib/modules/platform/` at the corpus commit, lowercased and sorted. Files never count.
  - The reading is literal, so `utils` is listed. No option can map to it.
- **The form field.**
  - It is the one body item with id `self-hosted-platform`, of type `dropdown`, in `.github/DISCUSSION_TEMPLATE/request-help.yml` at the corpus commit.
  - Setup refuses with `platform_form_unparseable` if any of these holds:
    - the item is missing, repeated or of another type;
    - an option isn't non-empty text;
    - two options share an alias key.
- **Normalisation.**
  - An alias key is the option with case folded and whitespace runs collapsed to one space.
  - The same function builds the keys and looks values up (`platform_for`), so lookups ignore case and whitespace.
- **Derived mapping.**
  - An option maps to a module only when exactly one module's name appears in it as whole words, in order. Words are runs of `[a-z0-9]`, and a module name's words are split at `-`.
  - `GitHub Enterprise Server` maps to `github`.
  - A label like `Bitbucket Server` matches both `bitbucket` and `bitbucket-server`, so it gets no derived mapping.
- **Override file.**
  - `manifests/platform-overrides.json`, written and reviewed by the author: a JSON object of option → module name or `null`.
  - `null` means platform-unknown.
  - An entry may only fill an option that has no derived mapping, with a listed module or `null`. An entry for an already mapped option, for a key that isn't a current option or for a value that is neither a module nor null refuses with `platform_override_invalid`. So does a file that isn't a JSON object, and two keys with the same alias key.
  - A key repeated in the file refuses too, which `json.loads` alone would hide.
  - Any option still unresolved is printed by name, quoted so it prints as one escaped line, and setup refuses with `platform_unmapped`.
- **The manifest.** `platforms.json` holds:
  - the shared fields;
  - the form path and field id;
  - the list;
  - the alias table, keyed by alias key;
  - `override_file`: the override file's name, or `null` when there is none;
  - `override_sha256`, computed from the same bytes that were parsed.
- **Licence.** The alias keys are the form's option labels, short labels rather than docs, so ADR 0006 holds. Tests use invented labels.
- **Pre-window pool.** Pre-window cases created before 2025-11-03 are platform-unknown under section 6 as written. No rule reads the old free-text field, and there is no deviation. The pre-window pool feeds no stratified count or gate (pre-registration sections 6 and 8 and the 2026-12-05 clarification).

## Consequences

- The real form needs an override entry, `"Other (please specify)": null`, before setup can pass.
- The platform field is optional, so users of the Mend-hosted app will often leave it blank. Those cases are platform-unknown, which may thin the primary stratum and so the section 8 gates. Section 6 fixes the platform field as the source, so nothing is inferred from the first dropdown.
- **For the version-parser ticket:** two older form changes are expected to affect only the pre-window pool. Their dates were not checked: only the form at `555066c` (2024-10-11) and at the corpus commit were compared. The version-parser ticket confirms both before relying on this.
  - The first dropdown's option `Self-hosted Renovate` became `Self-hosted Renovate CLI`.
  - At `555066c`, the field `self-hosted-version` asked for platform and version together. At the corpus commit it asks for the version only.
- If the form changed after the cutoff, a holdout value that is not in the frozen table, such as a new or renamed label, becomes platform-unknown under section 6. Only the CI holdout counts would show it, and it could affect the holdout minimum of 25 primary groups.
- `platform_for` is the lookup that development collection (#12, #13) uses. A value it doesn't know, a blank field included, is platform-unknown.
