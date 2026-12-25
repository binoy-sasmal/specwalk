"""Grouping and the boundary rules (#173; pre-registration sections 7.5-7.8). Synthetic data only.

A vector is `[cos a, sin a]` for an angle `a`, so the cosine of two cases is the cosine of the angle
between them. At the default cosine threshold of 0.8, 30 degrees apart is similar and 60 is not. A
default signature shares no slot with another key's, so MinHash is 0 unless a test says otherwise.
"""

import itertools
import math
import random
import traceback
from datetime import UTC, datetime, timedelta, timezone

import pytest

from specwalk import grouping
from specwalk.corpus import CUTOFF
from specwalk.duplicates import Thresholds
from specwalk.grouping import Member

T = Thresholds(0.5, 0.8)
START = datetime(2026, 1, 1, tzinfo=UTC)
MICRO = timedelta(microseconds=1)


def member(
    key: str,
    angle: float = 0.0,
    *,
    t: int = 0,
    platform: str | None = "github",
    minor: str | None = "1.1",
    primary: bool | None = None,
    signature: str | None = None,
) -> Member:
    radians = math.radians(angle)
    return Member(
        "D_" + key,
        START + timedelta(hours=t),
        platform,
        minor,
        platform is not None and minor is not None if primary is None else primary,
        (int.from_bytes(key.encode(), "big"),) * 128
        if signature is None
        else tuple(map(ord, signature)),
        [math.cos(radians), math.sin(radians)],
    )


def ids(groups) -> list[list[str]]:
    """Each group as its keys, both levels sorted: membership only, not order."""
    return sorted(sorted(m.id[2:] for m in g) for g in groups)


def grouped(*members, thresholds=T) -> list[list[str]]:
    return ids(grouping.group(members, thresholds))


# --- the first pass: known version and platform ---


def test_similar_compatible_cases_form_one_group():
    a = member("a", 0, t=1)
    assert grouped(a, member("b", 10, t=2)) == [["a", "b"]]
    assert grouped(a, member("b", 10, t=2, platform="gitlab")) == [["a"], ["b"]]
    assert grouped(a, member("b", 10, t=2, minor="1.2")) == [["a"], ["b"]]
    assert grouped(a, member("b", 60, t=2)) == [["a"], ["b"]]  # below both thresholds


def test_a_patch_release_is_not_part_of_the_minor():
    assert grouping.compatible(member("a", minor="41.0"), member("b", minor="41.0"))
    assert not grouping.compatible(member("a", minor="41.0"), member("b", minor="41.1"))


def test_a_case_similar_to_one_member_joins():
    chain = member("a", 0, t=1), member("b", 30, t=2), member("c", 60, t=3)
    assert grouped(*chain) == [["a", "b", "c"]]
    assert grouped(chain[0], chain[2]) == [["a"], ["c"]]  # the ends alone are not similar


def test_a_known_case_similar_to_two_groups_merges_them():
    a, c = member("a", 0, t=1), member("c", 60, t=2)
    assert grouped(a, c, member("b", 30, t=3)) == [["a", "b", "c"]]
    assert grouped(a, c) == [["a"], ["c"]]
    assert grouped(a, c, member("b", 30, t=3, minor="1.2")) == [["a"], ["b"], ["c"]]


def test_the_first_pass_does_not_depend_on_creation_order():
    cases = [
        ("a", 0, "1.1"),
        ("b", 30, "1.1"),
        ("c", 60, "1.1"),
        ("d", 10, "1.2"),
        ("e", 150, "1.1"),
    ]
    results = {
        str(
            grouped(
                *(member(k, a, t=t, minor=v) for (k, a, v), t in zip(cases, times, strict=True))
            )
        )
        for times in itertools.permutations(range(5))
    }
    assert results == {str([["a", "b", "c"], ["d"], ["e"]])}


# --- the second pass: version or platform unknown ---


def test_known_cases_go_first_even_if_created_later():
    early = member("u", 28, t=1, minor=None)
    k1, k2 = member("a", 0, t=2), member("b", 50, t=3, minor="1.2")
    # In creation order u would found a group and a would join it; k2 is its closer case.
    assert grouped(early, k1, k2) == [["a"], ["b", "u"]]


def test_equal_scores_go_to_the_group_with_the_earliest_member():
    u = member("u", 25, t=9, minor=None)

    def run(t_a, t_b):
        return grouped(member("a", 0, t=t_a), member("b", 50, t=t_b, minor="1.2"), u)

    assert run(1, 2) == [["a", "u"], ["b"]]
    assert run(2, 1) == [["a"], ["b", "u"]]
    assert run(1, 1) == [["a", "u"], ["b"]]  # equal times: the node ID decides


def test_scores_equal_after_rounding_to_6_places_are_a_tie():
    def at(key, cos, **kwargs):
        return member(key, **kwargs)._replace(vector=[cos, math.sqrt(1 - cos * cos)])

    u = member("u", t=9, minor=None)  # at 0 degrees, so its cosine to `at(..)` is `cos`
    a, b = at("a", 0.9000001, t=1), at("b", 0.9000004, t=2, minor="1.2")
    assert grouped(a, b, u) == [["a", "u"], ["b"]]  # unrounded, b is the closer group


def test_the_tie_looks_at_the_earliest_member_not_the_founder_or_the_list_order():
    founder = member("a", 0, t=5)
    first = member("v", 50, t=3, minor=None)  # not similar to `a`: its own group
    second = member("w", 25, t=7, minor=None)
    assert grouped(founder, first, second) == [["a"], ["v", "w"]]

    # A group's earliest member can be one that joined it: u (t=1) joins a (t=5).
    other = member("b", 50, t=3, minor="1.2")
    late = member("w", 25, t=7, minor=None)
    assert grouped(founder, other, late) == [["a"], ["b", "w"]]
    joined = member("u", 0, t=1, minor=None)
    assert grouped(founder, other, joined, late) == [["a", "u", "w"], ["b"]]


def test_a_merged_group_keeps_its_earliest_member_in_the_tie():
    u = member("u", 25, t=9, minor=None)
    merged = member("a", 0, t=1), member("c", 0, t=4)  # processed around b
    b = member("b", 50, t=2, minor="1.2")
    assert grouped(*merged, b, u) == [["a", "c", "u"], ["b"]]


def test_the_most_similar_group_is_the_one_with_the_highest_pair_score():
    u = member("u", 0, t=9, minor=None)
    a = member("a", 18, t=2), member("b", 36, t=3)  # best 0.951, average 0.880
    other = member("c", -25, t=1, minor="1.2")  # 0.906, and earlier, so a tie would pick it
    assert grouped(*a, other, u) == [["a", "b", "u"], ["c"]]


def test_a_member_that_is_not_similar_does_not_raise_the_group_score():
    u = member("u", 0, t=9, minor=None, signature="u" * 128)
    x = member("x", 72, t=1, signature="u" * 64 + "y" * 64)  # similar by MinHash: 0.5
    y = member("y", 28, t=2, signature="w" * 64 + "y" * 64)  # cosine 0.883 to u: below 0.9
    z = member("z", 90, t=3, minor="1.2", signature="u" * 77 + "q" * 51)  # MinHash 0.602 to u
    assert grouped(u, x, y, z, thresholds=Thresholds(0.5, 0.9)) == [["u", "z"], ["x", "y"]]


def test_an_unknown_case_never_bridges_two_groups():
    a, b = member("a", t=1), member("b", t=2, platform="gitlab")
    u = member("u", t=3, platform=None)
    assert grouped(a, b) == [["a"], ["b"]]
    assert grouped(a, b, u) == [["a", "u"], ["b"]]


def test_compatibility_is_with_every_member():
    first = member("a", t=1, minor=None)
    second = member("b", t=2, platform=None)
    third = member("c", t=3, platform="gitlab", minor=None)
    assert grouped(first, second, third) == [["a", "b"], ["c"]]
    assert grouped(second, third) == [["b", "c"]]


@pytest.mark.parametrize(
    ("times", "expected"),
    [
        ((1, 2, 3), [["a", "b"], ["c"]]),
        ((3, 2, 1), [["a"], ["b", "c"]]),
        ((1, 1, 1), [["a", "b"], ["c"]]),  # equal times: the node ID decides
    ],
)
def test_unknown_cases_are_taken_by_creation_time_then_id(times, expected):
    # b fits either of a and c, which never fit each other: whoever is older gets it.
    cases = (
        member("a", t=times[0], minor=None),
        member("b", t=times[1], platform=None),
        member("c", t=times[2], platform="gitlab", minor=None),
    )
    for order in itertools.permutations(cases):
        assert grouped(*order) == expected


@pytest.mark.parametrize(
    ("axes", "joins"),
    [
        ({"platform": None, "minor": "1.2"}, False),
        ({"platform": None, "minor": "1.1"}, True),
        ({"platform": "gitlab", "minor": None}, False),
        ({"platform": "github", "minor": None}, True),
        ({"platform": None, "minor": None}, True),
    ],
)
def test_a_partly_unknown_case_is_checked_on_its_known_axis(axes, joins):
    result = grouped(member("a", t=1), member("u", t=2, **axes))
    assert result == ([["a", "u"]] if joins else [["a"], ["u"]])


def test_an_unknown_case_below_the_thresholds_stays_alone():
    assert grouped(member("a", 0, t=1), member("u", 60, t=2, minor=None)) == [["a"], ["u"]]


def test_an_unknown_case_can_join_another_unknown_case():
    pair = member("u", 0, t=1, minor=None), member("v", 10, t=2, minor=None)
    assert grouped(*pair) == [["u", "v"]]


def test_a_post_cutoff_version_is_known():
    k = member("k", 0, t=1)
    u = member("u", 28, t=2, minor=None)
    p = member("p", 50, t=3, minor="1.2", primary=False)
    # Were p second-pass, u would join k first and p would be left alone.
    assert grouped(k, u, p) == [["k"], ["p", "u"]]


def test_the_representative_is_the_earliest_primary_member():
    early = member("a", t=1, primary=False)
    primary = member("b", t=2)
    assert grouping.representative([early, primary, member("c", t=3)]) == primary
    none = [member("c", t=3, primary=False), early]
    assert grouping.representative(none) == early and not grouping.representative(none).primary
    zoned = member("b")._replace(created=START.astimezone(timezone(timedelta(hours=5))))
    assert grouping.representative([zoned, member("a")]).id == "D_a"
    assert grouping.representative([member("c"), zoned]).id == "D_b"


def test_groups_and_members_come_in_creation_order():
    a, b, c = member("c", 0, t=1), member("b", 120, t=2), member("a", 10, t=3)
    assert [[m.id[2:] for m in g] for g in grouping.group([b, a, c], T)] == [["c", "a"], ["b"]]


MIX = (
    member("a", 0, t=1),
    member("b", 50, t=2, minor="1.2"),
    member("c", 150, t=3),
    member("u", 25, t=4, minor=None),
    member("v", 70, t=5, minor=None),
)


def test_input_order_changes_nothing():
    expected = grouping.group(MIX, T)
    for order in itertools.permutations(MIX):
        assert grouping.group(order, T) == expected
    assert ids(expected) == [["a", "u"], ["b", "v"], ["c"]]
    # u is tied between a and b: making b the earlier one moves it.
    later = MIX[0]._replace(created=START + timedelta(hours=3))
    assert grouped(later, *MIX[1:]) == [["a"], ["b", "u", "v"], ["c"]]


def test_invariants_on_a_seeded_population():
    rng = random.Random(0)
    cases = [
        member(
            f"m{i:02}",
            rng.uniform(0, 360),
            t=rng.randrange(20),
            platform=rng.choice(["github", "gitlab", None]),
            minor=rng.choice(["1.1", "1.2", None]),
        )
        for i in range(60)
    ]
    groups = grouping.group(cases, T)
    assert sorted(m.id for g in groups for m in g) == sorted(m.id for m in cases)
    for g in groups:
        assert all(grouping.compatible(a, b) for a, b in itertools.combinations(g, 2))
    where = {m.id: n for n, g in enumerate(groups) for m in g}
    known = [m for m in cases if m.platform is not None and m.minor is not None]
    for a, b in itertools.combinations(known, 2):
        cos = sum(x * y for x, y in zip(a.vector, b.vector, strict=True))
        if grouping.compatible(a, b) and round(cos, 6) >= T.cosine:
            assert where[a.id] == where[b.id]
    # Not vacuous: there are shared groups, and unknown cases inside them.
    assert any(len(g) > 2 for g in groups)
    assert any(len(g) > 1 and any(m.minor is None for m in g) for g in groups)


# --- the reserve boundary ---


def reserve(pool, reserved):
    """((pool kept, pool quarantined), (reserve kept, reserve quarantined)), as keys."""
    result = grouping.split_at_reserve(grouping.group(pool, T), grouping.group(reserved, T), T)
    return tuple((ids(kept), ids(out)) for kept, out in result)


def test_a_group_that_matches_the_other_side_is_quarantined_whole():
    c, b = member("c", 60, t=1), member("b", 30, t=2)  # c represents; only b is similar to a
    a, far = member("a", 0, t=3), member("r", 180, t=4)
    assert reserve([c, b], [a, far]) == (([], [["b", "c"]]), ([["r"]], [["a"]]))
    assert reserve([c, b], [far]) == (([["b", "c"]], []), ([["r"]], []))


def test_both_sides_of_a_crossing_are_excluded():
    a, b = member("a", 0, t=1), member("b", 30, t=2)
    x, y = member("x", 120, t=3), member("y", 240, t=4)
    assert reserve([a, x], [b, y]) == (([["x"]], [["a"]]), ([["y"]], [["b"]]))
    assert reserve([b, y], [a, x]) == (([["y"]], [["b"]]), ([["x"]], [["a"]]))


def test_an_incompatible_match_does_not_cross_the_reserve():
    pool = [member("a", t=1)]
    for other in (member("r", t=2, minor="1.2"), member("r", t=2, platform="gitlab")):
        assert reserve(pool, [other]) == (([["a"]], []), ([["r"]], []))
    assert reserve(pool, [member("r", t=2)]) == (([], [["a"]]), ([], [["r"]]))


def test_one_member_is_enough_to_cross_whatever_the_rest_of_its_group_can_match():
    k1, k2 = member("a", 100, t=1), member("b", 50, t=2, minor="1.2")
    u = member("u", 28, t=3, minor=None)  # joins b, on minor 1.2
    reserved = member("r", 0, t=4)  # minor 1.1: incompatible with b, similar to u alone
    assert reserve([k1, k2, u], [reserved]) == (([["a"]], [["b", "u"]]), ([], [["r"]]))
    assert reserve([k1, k2], [reserved]) == (([["a"], ["b"]], []), ([["r"]], []))


# --- the cutoff ---


def held(key, angle=0.0, *, t=0, **kwargs):
    return member(key, angle, **kwargs)._replace(created=CUTOFF + timedelta(hours=t))


def cutoff(holdout, development):
    kept, removed = grouping.split_at_cutoff(grouping.group(holdout, T), development, T)
    return ids(kept), ids(removed)


def test_the_chain_across_the_cutoff_removes_the_whole_holdout_group():  # section 9.5
    a = member("a", 0)
    c, b = held("c", 60, t=1), held("b", 30, t=2)
    other = held("h", 180, t=3)
    assert cutoff([c, b, other], [a]) == ([["h"]], [["b", "c"]])
    assert cutoff([c, other], [a]) == ([["c"], ["h"]], [])  # c alone does not match a


def test_a_reserved_case_alone_removes_a_holdout_group():
    pool, reserved = member("p", 180), member("r", 0)
    assert cutoff([held("h")], [pool, reserved]) == ([], [["h"]])
    assert cutoff([held("h")], [pool]) == ([["h"]], [])


def test_a_one_shot_development_iterable_is_read_once_and_not_as_empty():
    holdout, a = [[held("h")]], member("a")
    kept, removed = grouping.split_at_cutoff(holdout, iter([a]), T)  # pyright: ignore[reportArgumentType]
    assert (ids(kept), ids(removed)) == ([], [["h"]])
    with pytest.raises(ValueError, match="empty side"):
        grouping.split_at_cutoff(holdout, iter([]), T)  # pyright: ignore[reportArgumentType]


def test_holdout_removal_ignores_compatibility():
    holdout = [held("h", signature="s" * 63 + "h" * 65)]
    near = member("a", 30, platform="gitlab", minor="9.9")
    assert cutoff(holdout, [near]) == ([], [["h"]])
    below = member("a", signature="s" * 128)._replace(vector=[0.799999, 0.600001333])
    assert cutoff(holdout, [below]) == ([["h"]], [])  # MinHash 63/128, cosine 0.799999


def test_the_cutoff_itself_is_the_holdout():
    at = member("a")._replace(created=CUTOFF)
    before = member("a")._replace(created=CUTOFF - MICRO)
    after = member("h")._replace(created=CUTOFF)
    grouping.split_at_cutoff([[after]], [before], T)
    with pytest.raises(ValueError, match="development case at or after the cutoff"):
        grouping.split_at_cutoff([[after]], [at], T)
    with pytest.raises(ValueError, match="holdout case before the cutoff"):
        grouping.split_at_cutoff([[after._replace(created=CUTOFF - MICRO)]], [before], T)
    grouping.split_at_reserve([[before]], [[member("b")]], T)
    for sides in (([[at]], [[member("b")]]), ([[member("b")]], [[at]])):
        with pytest.raises(ValueError, match="development case at or after the cutoff"):
            grouping.split_at_reserve(*sides, T)


# --- bad input and output hygiene ---

SENTINEL = "SENTINELNODE"
GOOD = member(SENTINEL + "a")
DEFECTS = {
    "threshold 0": (GOOD, Thresholds(0.0, 0.8), "threshold"),
    "threshold above 1": (GOOD, Thresholds(0.5, 1.000001), "threshold"),
    "threshold NaN": (GOOD, Thresholds(math.nan, 0.8), "threshold"),
    "threshold bool": (GOOD, Thresholds(True, 0.8), "threshold"),
    "threshold text": (GOOD, Thresholds(0.5, "0.8"), "threshold"),  # pyright: ignore[reportArgumentType]
    "legacy id": (GOOD._replace(id="X_" + SENTINEL), T, "discussion ID"),
    "bare prefix": (GOOD._replace(id="D_"), T, "discussion ID"),
    "id not text": (GOOD._replace(id=7), T, "discussion ID"),
    "naive time": (GOOD._replace(created=datetime(2026, 1, 1)), T, "creation time"),
    "time as text": (GOOD._replace(created="2026-01-01T00:00:00Z"), T, "creation time"),
    "empty platform": (GOOD._replace(platform=""), T, "platform"),
    "platform not text": (GOOD._replace(platform=1), T, "platform"),
    "patch version": (GOOD._replace(minor="1.1.0"), T, "minor version"),
    "leading zero": (GOOD._replace(minor="01.1"), T, "minor version"),
    "leading zero in minor": (GOOD._replace(minor="1.01"), T, "minor version"),
    "non-ASCII digit": (GOOD._replace(minor="١.1"), T, "minor version"),
    "minor not text": (GOOD._replace(minor=1.1), T, "minor version"),
    "primary not a bool": (GOOD._replace(primary=1), T, "primary"),
    "primary without platform": (GOOD._replace(platform=None), T, "primary"),
    "primary without minor": (GOOD._replace(minor=None), T, "primary"),
    "short signature": (GOOD._replace(signature=GOOD.signature[:127]), T, "signature"),
    "signature float": (GOOD._replace(signature=(1.0,) * 128), T, "signature"),
    "zero vector": (GOOD._replace(vector=[0.0, 0.0]), T, "vector"),
    "NaN vector": (GOOD._replace(vector=[math.nan, 1.0]), T, "vector"),
    "infinite vector": (GOOD._replace(vector=[math.inf, 1.0]), T, "vector"),
    "text vector": (GOOD._replace(vector=["1", "0"]), T, "vector"),
    "empty vector": (GOOD._replace(vector=[]), T, "vector"),
    "vector lengths": (GOOD._replace(vector=[1.0, 0.0, 0.0]), T, "vector"),
}
CLEAN = member(SENTINEL + "b")


def calls(bad: Member, thresholds: Thresholds):
    """The three entry points, the defect on each side that can hold it."""
    later = CLEAN._replace(created=CUTOFF)
    held_bad = bad._replace(created=CUTOFF) if bad.created == START else bad
    return (
        lambda: grouping.group([CLEAN, bad], thresholds),
        lambda: grouping.split_at_reserve([[bad]], [[CLEAN]], thresholds),
        lambda: grouping.split_at_reserve([[CLEAN]], [[bad]], thresholds),
        lambda: grouping.split_at_cutoff([[later]], [bad], thresholds),
        lambda: grouping.split_at_cutoff([[held_bad]], [CLEAN], thresholds),
    )


def messages(call, expected, capsys) -> str:
    with pytest.raises(ValueError, match=expected) as info:
        call()
    out = capsys.readouterr()
    return "".join(traceback.format_exception(info.value)) + repr(info.value) + out.out + out.err


@pytest.mark.parametrize("name", DEFECTS)
def test_bad_input_raises_without_naming_an_id(name, capsys):
    bad, thresholds, expected = DEFECTS[name]
    for call in calls(bad, thresholds):
        assert SENTINEL not in messages(call, expected, capsys)


def test_clean_input_raises_nothing():
    for call in calls(GOOD, T):
        call()


def test_repeated_ids_and_empty_sides_raise(capsys):
    later = GOOD._replace(created=CUTOFF)
    cases = (
        (lambda: grouping.group([GOOD, GOOD], T), "repeated"),
        (lambda: grouping.split_at_reserve([[GOOD]], [[GOOD]], T), "repeated"),
        (lambda: grouping.split_at_cutoff([[later]], [GOOD], T), "repeated"),
        (lambda: grouping.split_at_reserve([], [[GOOD]], T), "empty side"),
        (lambda: grouping.split_at_reserve([[GOOD]], [], T), "empty side"),
        (lambda: grouping.split_at_cutoff([[later]], [], T), "empty side"),
        (lambda: grouping.split_at_reserve([[GOOD], []], [[CLEAN]], T), "empty group"),
        (lambda: grouping.split_at_reserve([[GOOD]], [[CLEAN], []], T), "empty group"),
        (lambda: grouping.split_at_cutoff([[]], [GOOD], T), "empty group"),
    )
    for call, expected in cases:
        assert SENTINEL not in messages(call, expected, capsys)
    assert grouping.group([], T) == []  # nothing to group is not a defect
    assert grouping.split_at_cutoff([], [GOOD], T) == ([], [])  # nor is an empty holdout


def test_the_sentinel_check_bites(capsys):
    def leak():
        raise ValueError(f"empty side {GOOD.id}")

    assert SENTINEL in messages(leak, "empty side", capsys)
