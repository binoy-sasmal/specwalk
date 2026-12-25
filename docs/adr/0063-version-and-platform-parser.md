# 0063. The version and platform parser, and the four readings it is built on

**Status:** Proposed (2026-12-25; ticket #172). Accepted when the PR that adds it is merged. The four readings O1 to O4 below (field heading, version conflict, stratum precedence, tag creation time) are the owner's, not this ADR's: they are fixed by the pre-registration section 16 row of 2026-12-25 on the version and platform parser (#178), on main before any discussion text was fetched.

## Context

Pre-registration section 6 says where the version and platform come from and which strata exist, but leaves four things open: what happens when a form heading is missing or repeated, what "conflicting versions" means, which stratum a case unknown on both axes belongs to, and what a release tag's creation time is (a lightweight git tag has none). Nothing in the repository records the form's heading text: `platforms.json` holds only the form path and the platform field's id. ADR 0025 left open whether the form changed during the development window.

The plan, its review and the orchestrator's binding amendment on #172 settled what follows. A note on PR #192 then corrected the amendment's mention pattern to follow the section 16 row.

## Decision

`specwalk.strata` is pure: question bodies and two validated inputs in, one case per body out. It takes the question body only, so a title, answer or reply cannot reach it. No command calls it yet (#173 does).

- **Fields (O1).** A line ends at `\r\n`, `\r` or `\n` only. A heading line is exactly `### ` plus the field's label; trailing whitespace is ignored, and nothing else is. Lines inside code fences count: there is no markdown parser. The heading must occur exactly once, else that axis is unknown (`heading_missing`, `heading_repeated`; a renamed heading is missing). The field runs to the next line starting `### `, or to the end of the body, so a renamed next heading cannot pull log text into a field.
- **Version (O2).**
  - A *candidate* is `X.Y.Z` in ASCII digits with no leading zeros, optionally prefixed `v` or `V`, not preceded by an ASCII letter, digit, `.`, `_`, `+` or `-`, not followed by an ASCII letter, digit or `_`, and not followed by `.`, `+` or `-` and then an ASCII letter or digit. So a prerelease, a tag suffix (`1.2.3-full`) and a joined prefix (`renovate-1.2.3`) are not candidates. `@1.2.3`, `1.2.3@sha256:...` and a URL ending in `/1.2.3` are.
  - A *mention* is three dot-separated ASCII digit groups, joined to other text or not, that are not part of a longer dotted number: not preceded by a digit, or by a digit and a `.`, and not followed by a digit, or by a `.` and a digit. Leading zeros count, and mentions are compared as text. So an IP address is not a three-part number (`1.2.3 on 10.0.0.1` gives 1.2.3, and `10.0.0.1` alone is `not_stated`), but a dotted date is one (`1.2.3 (2026.05.31)` is conflicting, as is `1.2.3 / 01.2.3`).
  - No candidate: `not_stated`. Otherwise, mentions holding more than one distinct number: `conflicting`, judged before the tag lookup. Otherwise the first candidate is looked up; no such release tag: `no_release_tag`.
  - So an excluded number is never used as the version but does count as a conflict: `upgraded from 42.0.0 to 43.2.1-full` is conflicting, not 42.0.0. `1.2.3-full (1.2.3)` gives 1.2.3. A Node or other tool's version in the field also conflicts.
- **Where the code differs from the row's wording** (reported on #192; the code is unchanged, and which of the two changes is the owner's call):
  - The row ignores trailing *spaces* on a heading; the code ignores any trailing whitespace, tabs included.
  - The row says a number joined by a *letter or digit* is not usable; the code counts ASCII letters and digits only, so `é1.2.3` gives 1.2.3.
  - The row says a suffixed number is never used; the code misses a suffix whose `-`, `+` or `.` is followed by another mark, so `1.2.3--beta` and `1.2.3-_rc` give 1.2.3.
  - The row says two different numbers conflict "usable or not"; with no usable number the code records `not_stated`, not `conflicting` (`1.2.3-full 1.2.4-full`). The stratum is version-unknown either way.
- **The two conflict readings.** Section 6 says "the first three-part number is used" and "multiple conflicting versions make the case version-unknown".
  - (a), the row's and built here: any two different numbers conflict. It never picks between two stated versions. Under it, "the first number is used" only covers repeats of one number.
  - (b), preferred by the plan's reviewer: conflict only on a different major.minor, which is what compatibility (section 7.6) compares. It gives "the first number is used" more effect: `1.2.3 (was 1.2.4)` would give 1.2.3.
  - A third reading, "the first number always wins", would leave the conflict clause empty.
- **Platform.** The field is looked up in ADR 0025's alias table through `platform_for`. A value not in it (a bare module name included), and an option mapped to null such as "Other", are platform-unknown (`not_stated`). `platforms.read_aliases` accepts `platforms.json` only if its `corpus_sha` is the pinned one, its module list is a list of strings, its table is non-empty, every key is a non-empty alias key and every target is null or a listed module that is not a helper. The empty-key rule goes beyond the plan: an empty key would give a blank field a platform.
- **Tag creation time (O4).** A release tag is one named `X.Y.Z` with a published GitHub Release that is neither a draft nor a prerelease, and its creation time is the Release's publication time. This **narrows** section 6's "release tag": a tag with no published Release gives version-unknown. A time equal to the cutoff is not before it, so it is post-cutoff (half-open windows, section 5). The parser only reads the list; the producer of the list applies this definition.
- **Stratum (O3).** Both axes are kept on each case, and one stratum is derived in section 6's listing order: version-unknown, else platform-unknown, else post-cutoff version, else primary. A post-cutoff version stays on the case.
- **A heading found in no body aborts.** `stratify` is a whole-window call, made once over the full pool. If a non-empty batch has no body with one of the two headings, the headings are wrong and the run aborts `form_heading_unmatched`. User text never makes a single case abort, but this batch check does abort a window, the holdout included.
- **Version inputs.** `manifests/version-inputs.json` is defined and validated here, not created. Its keys are exactly `extracted_at` (UTC, not before 2026-12-05T00:00:00Z), `gh_version`, `specwalk_commit`, `corpus_sha` (the pinned one), `form` (ADR 0025's form path), `headings` (`version` and `platform`: two different, unpadded, single-line labels) and `release_tags` (name `X.Y.Z` to UTC time). The tags must include at least one before the cutoff and one at or after it: a list cut at the cutoff would turn "post-cutoff version" into "version-unknown". `platforms.json` is frozen, so the labels are not added to it.
- **Reason codes, all aborted.** `version_inputs_invalid` (details `version_inputs_malformed`, `version_inputs_corpus_differs`, `form_headings_invalid`, `release_tags_invalid`, `release_tags_one_sided`), `platform_table_invalid` (no detail), `form_heading_unmatched` (details `version_heading_unmatched`, `platform_heading_unmatched`). No rule here refuses: unknown values are results, not errors.

## Consequences

- **No live use yet.** It needs a frozen inputs file from a later, owner-run producer ticket.
- **Requirement on #173.** The phase that calls this code must list `version-inputs.json` and `platforms.json` in the gate's `_REQUIRED` and pass `read_inputs` and `read_aliases` the bytes `require_frozen` returns, never a second read of the files.
- **The producer's duties.** It reads the labels from the form at the pinned commit; finishes ADR 0025's open check over the development window, labels included (if one changed, it stops and asks; ADR 0025 is not edited); confirms how the form renders a heading, a blank answer and line endings; proves the tag list complete against an independent source, such as the tag refs (CLAUDE.md, decision rule 11); and reports how many `X.Y.Z` tags have no published Release when it records the list.
- **Holdout.** Section 9 forbids publishing per-stratum counts before labels are locked, so a holdout caller never prints strata or cause counts before then.
- **Reporting.** The version-by-platform table is reported with the strata (for the holdout, only after labels are locked). The code that reports counts does this; nothing here tallies.
- A form changed after the cutoff falls to unknown, or aborts the window if a heading is in no body.
- A hosted user who leaves the fields blank, and an asker on a release published after the cutoff, are not primary. Both lower the count towards the 25-group minimum; changing that would be a protocol deviation.
- How grouping treats a post-cutoff version or a case known on one axis only is #173's to build, under the second 2026-12-25 section 16 row (grouping and boundary rules).
- Pre-registration section 16: the parser's row of 2026-12-25. This PR adds none.
