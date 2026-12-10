"""The D1 probe script: target refusal and step-to-step comparison (no real calls)."""

import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "probe_title_edit.py"
_spec = importlib.util.spec_from_file_location("probe_title_edit", _PATH)
assert _spec and _spec.loader
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


@pytest.mark.parametrize(
    "repo",
    ["renovatebot/renovate", "RenovateBot/other", "binoy-sasmal/specwalk", "Binoy-Sasmal/SpecWalk"],
)
def test_renovate_and_this_repository_are_refused(repo):
    with pytest.raises(SystemExit, match="refused"):
        probe.check_target(repo)


@pytest.mark.parametrize("repo", ["", "owner", "owner/", "/name", "a/b/c"])
def test_a_malformed_target_is_refused(repo):
    with pytest.raises(SystemExit, match="usage"):
        probe.check_target(repo)


def test_a_scratch_repository_passes():
    assert probe.check_target("someone/scratch") == ("someone", "scratch")


def _state(edited, count):
    return {"lastEditedAt": edited, "userContentEdits.totalCount": count}


def test_summary_compares_each_step_with_the_one_before():
    # The title edit moved nothing; the body edit moved both: the control bites.
    states = [_state(None, 0), _state(None, 0), _state("2026-12-10T00:00:10Z", 1)]
    assert probe.summary(states) == [
        "title-only edit moved lastEditedAt: False",
        "title-only edit moved userContentEdits.totalCount: False",
        "body-only edit (control) moved lastEditedAt: True",
        "body-only edit (control) moved userContentEdits.totalCount: True",
    ]


def test_a_control_that_moves_nothing_reads_false():
    # Negative control: a set lastEditedAt that doesn't change on the body edit is not a move.
    states = [_state(None, 0), _state("t1", 1), _state("t1", 1)]
    assert probe.summary(states)[2] == "body-only edit (control) moved lastEditedAt: False"
