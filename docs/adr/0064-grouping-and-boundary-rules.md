# 0064. Grouping and boundary rules

**Status:** Proposed (2026-12-25; ticket #173). Accepted when the PR that adds it is merged. The protocol rules are the pre-registration §16 row of 2026-12-25 on grouping, boundary rules and the tuning prediction (#181).

## Context

Pre-registration §7.5 to §7.8 define grouping and the boundaries but leave open: when two cases are "similar"; what a known case does when it is similar to two groups; which group is "most similar"; how a development group "crosses" the reserve boundary; what a holdout member "matching" means; and whether a post-cutoff version is known. Each choice changes the group counts behind the §8 minimums. §7.8 also needs features of reserved cases, and the §16 row of 2026-12-10 says no reserved text is read before P1a.

## Decision

Binoy, 2026-12-25 (`grouping.py`, `duplicates.py`):

- **Similar.** MinHash similarity at or above its threshold, or cosine at or above its own, similarities and thresholds rounded to 6 places. Identical normalised text has MinHash 1, so exact match needs no separate test.
- **Compatible.** Platform and major.minor are compared separately, each only when both cases have it. A post-cutoff version counts as known.
- **Known cases** (both axes) are grouped first: a group is everything connected by similar and compatible links, so a case similar to two compatible groups merges them. Compatible known cases share one platform and minor, so a merge cannot make an incompatible group. §7.7 forbids merging for unknown cases only.
- **The other cases** follow, by (creation time, node ID). Each joins the one most similar group among those where it is similar to at least one member and compatible with every member, else starts a group. It never merges two. A group's similarity is the highest pair score (`duplicates.score`) over its similar members. Ties go to the group whose current earliest member (not its founder) is first by (creation time, node ID).
- **Representative** (§7.7, unchanged): the earliest primary member, else the earliest.
- **Reserve boundary.** Reserved and non-reserved cases are grouped separately. A group on either side is quarantined whole if any member is similar to and compatible with any case on the other side. Both sides are tested against the groups as first formed.
- **Cutoff.** A holdout group is removed whole if any member is similar to any development case (pool, reserve and quarantined), compatible or not.
- **Reserved text (a deviation, recorded in that row).** A script may read a reserved case's title and body to compute similarity features, version and platform. Nobody sees the text and no agent receives it.
- **Tuning prediction** (§7.9, built by the threshold ticket): a pair is predicted a duplicate if it is similar and compatible.

The module is pure: features in, no text, no file, no clock, no CLI command. Bad input (including an empty group, an empty pool or reserve, an empty `development`, a development case at or after the cutoff, or a holdout case before it) raises a `ValueError` with a fixed message that names no ID. A `None` signature or vector raises `TypeError` instead. An empty holdout is not bad input: it returns two empty lists. Either error is a caller defect, logged as `unexpected_error`; there is no new reason code.

## Consequences

- Merging can chain loosely related questions into one group, and fewer groups make the §8 minimums no easier to reach. Similar and compatible known cases always share a group, whatever their creation order. Only the second pass depends on the order, and there two similar, compatible cases can end up apart.
- Quarantine and removal take whole groups, so one long chain can take many cases.
- Every pair is compared in pure Python (`shortcut:` in `grouping.py`).
- **Duties of the caller (#174 and the holdout wiring):**
  - Require `version-inputs.json` and `platforms.json` in `frozen_setup._REQUIRED`, read the bytes `require_frozen` returns, and call `stratify` once over pool plus reserve (`stratify` and `version-inputs.json` come with #172).
  - Group pool and reserve separately, and quarantine before counting the development minimum.
  - Check `is_reserved` on both files, and that the number of development members equals the text manifest's `eligible`, pool plus reserved. The module cannot see a missing case.
  - Use the identities in the tuning draw manifest and the stage B thresholds on both sides.
  - Store which cases are quarantined only under `data/raw/`; print and commit counts and hashes only, never quarantined or removed IDs. The stored list reveals that a non-reserved case resembles some reserved case, and nothing else about the reserve.
  - A holdout caller prints no removal, quarantine or stratum count before labels are locked.
- **Open:** how the development side of the cutoff comparison reaches the holdout CI run (#15). It is fixed before the stage B commit.
- ADR 0049's "the reserved file is never opened" stays true for tuning only.
