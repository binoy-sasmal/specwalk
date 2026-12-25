import re

import pytest
import yaml

from specwalk.llm.registry import _UniqueKeyLoader
from specwalk.paths import REPO_ROOT

WORKFLOWS = REPO_ROOT / ".github" / "workflows"


def test_protocol_timestamps_are_recorded_only_on_main():
    # Push is already limited to main; the job guard also covers manual dispatch (ADR-0018).
    workflow = (REPO_ROOT / ".github" / "workflows" / "protocol-timestamp.yml").read_text(
        encoding="utf-8"
    )
    assert "  record:\n    if: github.ref == 'refs/heads/main'  #" in workflow


# Workflows use a closed list of actions and never name the data folder (#15, ADR 0065).
# Each allowed action with the inputs it may take.
_ALLOWED = {"actions/checkout": set(), "astral-sh/setup-uv": {"version"}}
_DATA = re.compile(r"(?<![a-z0-9])data(?![a-z0-9])", re.IGNORECASE)


def _strings(node: object):
    """Every string in the parsed workflow, keys included (PyYAML reads the key `on` as True)."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            yield from _strings(key)
            yield from _strings(value)
    elif isinstance(node, list):
        for item in node:
            yield from _strings(item)


def _step_problem(step: object) -> str | None:
    if not isinstance(step, dict) or ("uses" in step) == ("run" in step):
        return "unreadable"
    if "run" in step:
        return None if isinstance(step["run"], str) else "unreadable"
    uses = step["uses"]
    if not isinstance(uses, str):
        return "unreadable"
    name = uses.split("@")[0]
    if name not in _ALLOWED:
        return "action not allowed"
    inputs = step.get("with", {})
    if not isinstance(inputs, dict) or set(inputs) - _ALLOWED[name]:
        return "input not allowed"
    return None


# shortcut: can't follow what a run script or the CLI does (e.g. tar of "."); the section 9.6
# sentinel tests and the holdout workflow's own ticket must cover that.
def _problems(workflow: object) -> list[str]:
    found: set[str] = set()
    for text in _strings(workflow):
        if _DATA.search(text):
            found.add("names data/")
        if "uv_cache_dir" in text.lower():  # Windows runners ignore the case of env names
            found.add("moves the uv cache")
    jobs = workflow.get("jobs") if isinstance(workflow, dict) else None
    if not isinstance(jobs, dict) or not jobs:
        return sorted(found | {"unreadable"})
    for job in jobs.values():
        if not isinstance(job, dict):
            found.add("unreadable")
            continue
        if "uses" in job:
            found.add("reusable workflow")
            continue
        if "container" in job or "services" in job:
            found.add("container not allowed")
        steps = job.get("steps")
        if not isinstance(steps, list) or not steps:
            found.add("unreadable")
            continue
        found.update(problem for step in steps if (problem := _step_problem(step)))
    return sorted(found)


def _workflow_files():
    return sorted(p for p in WORKFLOWS.iterdir() if p.suffix.lower() in (".yml", ".yaml"))


def _load(path):
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)  # noqa: S506


def _ci():
    """A fresh, clean parse of the real ci.yml to plant a defect in."""
    workflow = _load(WORKFLOWS / "ci.yml")
    assert _problems(workflow) == []
    return workflow


def test_workflows_use_only_listed_actions_and_never_name_data():
    assert {p.name: _problems(_load(p)) for p in _workflow_files()} == {
        p.name: [] for p in _workflow_files()
    }


def test_the_check_reads_the_real_workflows():
    assert {"ci.yml", "protocol-timestamp.yml"} <= {p.name for p in _workflow_files()}


ACTION = ["action not allowed"]
INPUT = ["input not allowed"]
DATA = ["names data/"]
BOTH = ["action not allowed", "names data/"]
CACHE = ["moves the uv cache"]
UNREADABLE = ["unreadable"]


def _upload(path):
    return {"uses": "actions/upload-artifact@v4", "with": {"path": path}}


@pytest.mark.parametrize(
    ("step", "expected"),
    [
        (_upload("."), ACTION),
        (_upload("${{ github.workspace }}"), ACTION),
        (_upload("**/*.json"), ACTION),
        (_upload("data/raw/"), BOTH),
        (_upload("data"), BOTH),
        ({"uses": "actions/cache@v4", "with": {"path": "."}}, ACTION),
        ({"uses": "actions/cache/save@v4", "with": {"path": "."}}, ACTION),
        ({"uses": "./.github/actions/x"}, ACTION),
        ({"uses": "docker://alpine"}, ACTION),
        ({"uses": "astral-sh/setup-uv@v7", "with": {"cache-local-path": "."}}, INPUT),
        ({"uses": "actions/checkout@v4", "with": {"path": "x"}}, INPUT),
        ({"uses": "actions/checkout@v4", "with": "x"}, INPUT),
        ({"uses": "astral-sh/setup-uv@v7", "with": None}, INPUT),
        ({"run": "tar czf out.tgz ./data"}, DATA),
        ({"run": "Get-Content DATA\\RAW\\errors\\x.txt"}, DATA),
        ({"run": "ls", "working-directory": "data/raw"}, DATA),
        ({"run": "ls", "env": {"OUT": "data/raw"}}, DATA),
        ({"run": "ls", "env": {"DATA": "x"}}, DATA),
        ({"run": 'echo "UV_CACHE_DIR=." >> "$GITHUB_ENV"'}, CACHE),
        ({"run": "ls", "env": {"uv_cache_dir": "."}}, CACHE),
        ("actions/checkout@v4", UNREADABLE),
        ({"name": "neither"}, UNREADABLE),
        ({"uses": "actions/checkout@v4", "run": "ls"}, UNREADABLE),
        ({"uses": 5}, UNREADABLE),
        ({"run": ["ls"]}, UNREADABLE),
    ],
)
def test_a_planted_step_is_found(step, expected):
    workflow = _ci()
    workflow["jobs"]["test"]["steps"].append(step)
    assert _problems(workflow) == expected


@pytest.mark.parametrize(
    ("job", "expected"),
    [
        ({"uses": "o/r/.github/workflows/x.yml@v1"}, ["reusable workflow"]),
        ({"runs-on": "ubuntu-latest"}, UNREADABLE),
        ({"steps": {"run": "ls"}}, UNREADABLE),
        ({"steps": []}, UNREADABLE),
        ("ls", UNREADABLE),
        ({"container": "alpine", "steps": [{"run": "ls"}]}, ["container not allowed"]),
        ({"services": {"db": {}}, "steps": [{"run": "ls"}]}, ["container not allowed"]),
        ({"env": {"UV_CACHE_DIR": "."}, "steps": [{"run": "ls"}]}, CACHE),
        ({"steps": [_upload("."), _upload(".")]}, ACTION),
    ],
)
def test_a_planted_job_is_found(job, expected):
    workflow = _ci()
    workflow["jobs"]["planted"] = job
    assert _problems(workflow) == expected


def test_a_planted_workflow_env_is_found():
    workflow = _ci()
    workflow["env"] = {"UV_CACHE_DIR": "${{ github.workspace }}"}
    assert _problems(workflow) == CACHE


@pytest.mark.parametrize("text", ["jobs:\n  yes: {}\n  on: {}\n", "a: 1\na: 2\n"])
def test_a_colliding_key_is_refused(tmp_path, text):
    # YAML keeps the last of two equal keys, so a whole job could vanish before the check.
    path = tmp_path / "planted.yml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        _load(path)


@pytest.mark.parametrize("workflow", [None, [], {}, {"jobs": {}}])
def test_a_workflow_without_jobs_is_unreadable(workflow):
    assert _problems(workflow) == UNREADABLE


def test_a_word_that_only_contains_data_passes():
    workflow = _ci()
    workflow["jobs"]["test"]["steps"].append({"run": "uv run pytest tests/test_metadata.py"})
    assert _problems(workflow) == []
