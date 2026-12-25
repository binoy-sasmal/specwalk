"""The sample-size gates (#174; pre-registration section 8; ADR 0068). Synthetic data only."""

import json
from datetime import UTC, datetime

import pytest
from conftest import assert_no_sentinel
from test_grouping import member

from specwalk import attempts, gates
from specwalk.attempts import Aborted, Allowed, Command, Detail, Reason, Refused, attempt

SENTINEL = "SENTINEL-gate-5c1e"


def alone(n: int, prefix: str = "p"):
    """n groups of one primary case each."""
    return [[member(f"{prefix}{i}", t=i)] for i in range(n)]


def develop(kept, out, cases: int) -> None:
    """The development caller: count, then judge."""
    gates.require_development_minimum(gates.primary_groups(kept, out, cases))


def judgements(true: int, false: int) -> list[bool]:
    return [True] * true + [False] * false


@pytest.mark.parametrize("primary", [0, 39])
def test_under_40_primary_groups_the_development_minimum_is_refused(primary):
    with pytest.raises(Refused) as info:
        develop(alone(primary), [], primary)
    assert info.value.reason == Reason.DEVELOPMENT_MINIMUM_NOT_MET


@pytest.mark.parametrize("primary", [40, 41])
def test_40_primary_groups_meet_the_development_minimum(primary):
    develop(alone(primary), [], primary)


@pytest.mark.parametrize("primary", [0, 24])
def test_under_25_primary_groups_the_holdout_minimum_is_refused_without_a_count(primary):
    with pytest.raises(Refused) as info:
        gates.require_holdout_minimum(primary)
    assert str(info.value) == "holdout_minimum_not_met"
    assert info.value.reason == Reason.HOLDOUT_MINIMUM_NOT_MET


@pytest.mark.parametrize("primary", [25, 26])
def test_25_primary_groups_meet_the_holdout_minimum(primary):
    gates.require_holdout_minimum(primary)


@pytest.mark.parametrize("judgeable", [0, 9])
def test_under_10_judgeable_of_20_the_judgeability_gate_is_refused(judgeable):
    with pytest.raises(Refused) as info:
        gates.require_judgeability(judgements(judgeable, 20 - judgeable))
    assert info.value.reason == Reason.JUDGEABILITY_GATE_NOT_MET


@pytest.mark.parametrize("judgeable", [10, 20])
def test_10_judgeable_of_20_meet_the_judgeability_gate(judgeable):
    gates.require_judgeability(judgements(judgeable, 20 - judgeable))


# Each holds 10 or more True, so without the check the gate would pass, not refuse.
@pytest.mark.parametrize(
    "judged",
    [
        judgements(10, 9),
        judgements(10, 11),
        [*judgements(10, 9), 1],
        [*judgements(10, 9), 0],
        [*judgements(10, 9), None],
        [*judgements(10, 9), "yes"],
    ],
    ids=["nineteen", "twenty-one", "one", "zero", "none", "string"],
)
def test_anything_but_20_booleans_aborts(judged):
    with pytest.raises(Aborted) as info:
        gates.require_judgeability(judged)
    assert (info.value.reason, info.value.detail) == (
        Reason.GATE_INPUT_INVALID,
        Detail.JUDGEMENTS_INVALID,
    )


def test_only_groups_with_a_primary_member_count():
    others = [
        [member("version", t=50, minor=None)],
        [member("platform", t=51, platform=None)],
        [member("late", t=52, primary=False)],  # post-cutoff version: both axes known
    ]
    groups = alone(39) + others
    assert gates.primary_groups(groups, [], 42) == 39

    # One later primary member makes its group primary.
    others[0].append(member("later", t=60))
    assert gates.primary_groups(groups, [], 43) == 40


def test_a_group_with_two_primary_members_counts_once():
    pair = [member("a", t=1), member("b", t=2)]
    assert gates.primary_groups([pair], [], 2) == 1


def test_groups_taken_out_do_not_count():
    kept, out = alone(39), alone(5, "q")
    assert gates.primary_groups(kept, out, 44) == 39
    assert gates.primary_groups([*kept, out[0]], out[1:], 44) == 40


# Each variant takes 39 complete groups, which alone would be refused.
def _missing(kept):
    return kept, [], 40


def _uncounted(kept):
    return kept, [], 38


def _extra_repeat_in_kept(kept):
    return [kept[0] * 2, *kept[1:]], [], 39


def _extra_repeat_in_kept_and_out(kept):
    return kept, [kept[0]], 39


def _one_missing_one_repeated(kept):
    return [*kept[:-1], kept[0]], [], 39


def _empty_group_in_kept(kept):
    return [*kept, []], [], 39


def _empty_group_in_out(kept):
    return kept, [[]], 39


@pytest.mark.parametrize(
    "plant",
    [
        _missing,
        _uncounted,
        _extra_repeat_in_kept,
        _extra_repeat_in_kept_and_out,
        _one_missing_one_repeated,
        _empty_group_in_kept,
        _empty_group_in_out,
    ],
)
def test_incomplete_input_aborts_before_the_minimum_is_judged(plant):
    with pytest.raises(Aborted) as info:
        develop(*plant(alone(39)))
    assert (info.value.reason, info.value.detail) == (
        Reason.GATE_INPUT_INVALID,
        Detail.GATE_CASES_DIFFER,
    )
    with pytest.raises(Refused):  # control: the same input, complete
        develop(alone(39), [], 39)


@pytest.fixture
def counted(monkeypatch):
    """Lets a command record the count key `n`."""
    allowed = Allowed(frozenset(), frozenset(), frozenset({"n"}))
    monkeypatch.setitem(attempts.COMMANDS, Command.STAGE_A_SETUP, allowed)


def clock() -> datetime:
    return datetime(2026, 1, 2, tzinfo=UTC)


@pytest.mark.parametrize(
    ("judge", "logged"),
    [
        (lambda: gates.require_development_minimum(9), {"n": 9}),
        (lambda: gates.require_judgeability(judgements(9, 11)), {"n": 9}),
        (lambda: gates.require_holdout_minimum(9), {}),
    ],
    ids=["development", "judgeability", "holdout"],
)
def test_only_a_development_side_refusal_logs_its_count(tmp_path, counted, judge, logged):
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(Refused):
        with attempt(log, clock, Command.STAGE_A_SETUP) as run:
            run.counts["n"] = 9
            judge()
    assert json.loads(log.read_text(encoding="utf-8").splitlines()[-1])["counts"] == logged


def _sentinel_groups(n: int):
    return [[member(f"{SENTINEL}{i}", t=i)] for i in range(n)]


@pytest.mark.parametrize(
    "call",
    [
        lambda: develop(_sentinel_groups(39), [], 39),
        lambda: develop(_sentinel_groups(39), [], 40),
        lambda: develop(_sentinel_groups(39), _sentinel_groups(1), 39),
        lambda: develop([*_sentinel_groups(39), []], [], 39),
        lambda: gates.require_judgeability([SENTINEL] * 20),  # pyright: ignore[reportArgumentType]
        lambda: gates.require_judgeability([False] * 20),
        lambda: gates.require_holdout_minimum(gates.primary_groups(_sentinel_groups(24), [], 24)),
    ],
    ids=["refused", "missing", "repeated", "empty", "judgements", "judged", "holdout"],
)
def test_no_case_id_leaves_the_gates(tmp_path, caplog, capsys, call):
    with pytest.raises((Refused, Aborted)) as info:
        with attempt(tmp_path / "attempts.jsonl", clock, Command.STAGE_A_SETUP):
            call()
    assert_no_sentinel(SENTINEL, exc=info.value, caplog=caplog, capsys=capsys, folder=tmp_path)


def test_the_sentinel_check_catches_a_leaking_gate(capsys, monkeypatch):
    def leaking(group):
        print(group[0].id)
        return group[0]

    monkeypatch.setattr(gates, "representative", leaking)
    gates.primary_groups(_sentinel_groups(1), [], 1)
    with pytest.raises(AssertionError):
        assert_no_sentinel(SENTINEL, capsys=capsys)
