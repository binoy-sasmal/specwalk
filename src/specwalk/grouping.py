"""Grouping and the boundary rules (pre-registration sections 7.5-7.8; #173). Pure functions: no
I/O, no clock. Input is features, never text.

A case is known when it has both a platform and a minor version (a post-cutoff one included).
The rules are the section 16 row of 2026-12-25 on grouping (ADR 0064).

A bad input raises a fixed message: it is a caller defect, and no ID is ever named.

shortcut: every pair is compared in pure Python, O(n^2); vectorise if a pool outgrows a few
thousand cases.
"""

import itertools
import math
import re
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import NamedTuple

from specwalk import duplicates
from specwalk.collect import _pinned
from specwalk.corpus import CUTOFF
from specwalk.duplicates import Thresholds

_MINOR = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


class Member(NamedTuple):
    id: str
    created: datetime
    platform: str | None
    minor: str | None  # major.minor
    primary: bool  # in the primary stratum, so not a post-cutoff version
    signature: tuple[int, ...]  # `duplicates.signature`
    vector: list[float]  # the embedding


Group = list[Member]


def compatible(a: Member, b: Member) -> bool:
    """Platform and minor version, each compared only when both cases have it."""
    return all(
        x is None or y is None or x == y for x, y in ((a.platform, b.platform), (a.minor, b.minor))
    )


def _order(member: Member) -> tuple[datetime, str]:
    return member.created, member.id


def _known(member: Member) -> bool:
    return member.platform is not None and member.minor is not None


def _score(a: Member, b: Member, thresholds: Thresholds) -> float | None:
    """The pair's score if the two are similar, else None."""
    minhash = duplicates.minhash_similarity(a.signature, b.signature)
    cosine = duplicates.cosine(a.vector, b.vector)
    if not duplicates.similar(minhash, cosine, thresholds):
        return None
    return duplicates.score(minhash, cosine)


def _matches(a: Member, b: Member, thresholds: Thresholds) -> bool:
    """Similar and compatible."""
    return compatible(a, b) and _score(a, b, thresholds) is not None


def _check(thresholds: Thresholds, members: Sequence[Member]) -> None:
    if not all(type(t) in (int, float) and 0 < t <= 1 for t in thresholds):  # NaN fails too
        raise ValueError("a threshold is not a number in (0, 1]")
    for m in members:
        if not _pinned(m.id, "D_"):
            raise ValueError("not a next-format discussion ID")
        if not (isinstance(m.created, datetime) and m.created.utcoffset() is not None):
            raise ValueError("a creation time is not a timezone-aware datetime")
        if not (m.platform is None or (isinstance(m.platform, str) and m.platform)):
            raise ValueError("a platform is neither None nor a non-empty string")
        if not (m.minor is None or (isinstance(m.minor, str) and _MINOR.fullmatch(m.minor))):
            raise ValueError("a minor version is neither None nor major.minor")
        if not isinstance(m.primary, bool) or (m.primary and not _known(m)):
            raise ValueError("primary is not a bool, or set without both platform and minor")
        if not (
            len(m.signature) == duplicates.PERMUTATIONS and all(type(x) is int for x in m.signature)
        ):
            raise ValueError("a signature is not 128 integers")
        if not (
            len(m.vector) == len(members[0].vector)
            and all(isinstance(x, int | float) for x in m.vector)
            and 0 < duplicates.norm(m.vector) < math.inf  # NaN and empty fail too
        ):
            raise ValueError("a vector differs in length or has no finite non-zero norm")
    if len({m.id for m in members}) != len(members):
        raise ValueError("a repeated discussion ID")


def group(members: Sequence[Member], thresholds: Thresholds) -> list[Group]:
    """The cases grouped by section 7.7; members and groups in (creation time, node ID) order.

    Known cases first: a group is everything connected by similar and compatible links, so a case
    similar to two groups merges them (compatible known cases share one platform and minor).
    Then the rest in order: each joins the one most similar group among those where it is similar
    to a member and compatible with every member, or starts one. It never merges two."""
    _check(thresholds, members)
    ordered = sorted(members, key=_order)
    groups: list[Group] = []
    for member in filter(_known, ordered):
        merged, rest = [member], []
        for g in groups:
            if any(_matches(member, other, thresholds) for other in g):
                merged += g
            else:
                rest.append(g)
        groups = [*rest, merged]
    for member in itertools.filterfalse(_known, ordered):
        best = None  # ((-score, earliest member), group)
        for g in groups:
            if not all(compatible(member, other) for other in g):
                continue
            scores = [s for other in g if (s := _score(member, other, thresholds)) is not None]
            if scores:
                rank = -max(scores), min(map(_order, g))
                if best is None or rank < best[0]:
                    best = rank, g
        if best is None:
            groups.append([member])
        else:
            best[1].append(member)
    return sorted((sorted(g, key=_order) for g in groups), key=lambda g: _order(g[0]))


def representative(members: Group) -> Member:
    """The earliest primary member, else the earliest; the group is primary if it is."""
    return min(members, key=lambda m: (not m.primary, m.created, m.id))


def _flat(groups: Sequence[Group]) -> list[Member]:
    if not all(groups):
        raise ValueError("an empty group")
    return [m for g in groups for m in g]


def _check_sides(thresholds: Thresholds, *sides: list[Member]) -> None:
    if not all(sides):
        raise ValueError("an empty side: nothing to compare against")
    _check(thresholds, [m for side in sides for m in side])


def _split(
    groups: Sequence[Group], others: list[Member], match: Callable[[Member, Member], bool]
) -> tuple[list[Group], list[Group]]:
    """(kept, out): a group goes out whole if any member matches any of `others`."""
    kept, out = [], []
    for g in groups:
        (out if any(match(a, b) for a in g for b in others) else kept).append(g)
    return kept, out


def split_at_reserve(
    pool_groups: Sequence[Group], reserve_groups: Sequence[Group], thresholds: Thresholds
) -> tuple[tuple[list[Group], list[Group]], tuple[list[Group], list[Group]]]:
    """((pool kept, pool quarantined), (reserve kept, reserve quarantined)): a group crosses if a
    member is similar to and compatible with a case on the other side (section 7.8). Both sides are
    tested against the groups as given."""
    pool, reserve = _flat(pool_groups), _flat(reserve_groups)
    _check_sides(thresholds, pool, reserve)
    if any(m.created >= CUTOFF for m in pool + reserve):
        raise ValueError("a development case at or after the cutoff")

    def crosses(a: Member, b: Member) -> bool:
        return _matches(a, b, thresholds)

    return _split(pool_groups, reserve, crosses), _split(reserve_groups, pool, crosses)


def split_at_cutoff(
    holdout_groups: Sequence[Group], development: Sequence[Member], thresholds: Thresholds
) -> tuple[list[Group], list[Group]]:
    """(kept, removed): a holdout group is removed if a member is similar to any development case,
    compatible or not (section 7.8). `development` is every one: pool, reserve and quarantined."""
    holdout = _flat(holdout_groups)
    development = list(development)  # read once: a one-shot iterator must not look empty later
    if not development:
        raise ValueError("an empty side: nothing to compare against")
    _check(thresholds, [*holdout, *development])
    if any(m.created >= CUTOFF for m in development):
        raise ValueError("a development case at or after the cutoff")
    if any(m.created < CUTOFF for m in holdout):
        raise ValueError("a holdout case before the cutoff")

    def similar(a: Member, b: Member) -> bool:
        return _score(a, b, thresholds) is not None

    return _split(holdout_groups, development, similar)
