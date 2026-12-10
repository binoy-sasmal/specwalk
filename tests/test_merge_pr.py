"""scripts/merge_pr.py: the orchestrator's only merge route (docs/orchestration/PLAYBOOK.md).

A fake gh stands in for GitHub: no test calls the network.
"""

import importlib.util
import json
import subprocess

import pytest

from specwalk.paths import REPO_ROOT

_spec = importlib.util.spec_from_file_location("merge_pr", REPO_ROOT / "scripts" / "merge_pr.py")
assert _spec and _spec.loader
merge_pr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(merge_pr)

HEAD = "a" * 40
OLD = "b" * 40
REQUIRED = ["test (ubuntu-latest)", "test (windows-latest)"]


def check_run(name, conclusion="SUCCESS", status="COMPLETED"):
    return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion}


OWNER = "binoy-sasmal"
OUTSIDER = "someone-else"


def comment(body, login=OWNER):
    return {"author": {"login": login}, "body": body}


def verdict(word, sha=HEAD, login=OWNER):
    return comment(f"Reviewer verdict: {word} for {sha}\n\nNo findings.", login)


def pr(**overrides):
    base = {
        "state": "OPEN",
        "isDraft": False,
        "baseRefName": "main",
        "headRefOid": HEAD,
        "changedFiles": 2,
        "statusCheckRollup": [check_run(name) for name in REQUIRED],
        "comments": [verdict("APPROVE")],
    }
    return base | overrides


def rules(contexts=tuple(REQUIRED)):
    return [
        {"type": "deletion", "parameters": None},
        {
            "type": "required_status_checks",
            "parameters": {"required_status_checks": [{"context": c} for c in contexts]},
        },
    ]


CODE_ONLY = [
    {"filename": "src/specwalk/rag/retrieval.py", "previous_filename": None},
    {"filename": "docs/adr/0044-retrieval.md", "previous_filename": None},
]


class FakeGh:
    def __init__(self, view=None, ruleset=None, files=None, fail=None):
        self.view = pr() if view is None else view
        self.ruleset = rules() if ruleset is None else ruleset
        self.files = CODE_ONLY if files is None else files
        self.fail = fail  # the subcommand that exits non-zero
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        if args[0] == "api":
            kind = "files" if any(a.endswith("/files") for a in args) else "rules"
        else:
            kind = args[1]
        if kind == self.fail:
            raise merge_pr.GhError
        if kind == "view":
            return self.view if isinstance(self.view, str) else json.dumps(self.view)
        if kind == "rules":
            return json.dumps(self.ruleset)
        if kind == "files":
            return "".join(json.dumps(f) + "\n" for f in self.files)
        if kind == "merge":
            return ""
        raise AssertionError(f"unexpected gh call {args}")

    @property
    def merged(self):
        return [c for c in self.calls if c[:2] == ["pr", "merge"]]


def run(fake, argv=("42",)):
    return merge_pr.main(list(argv), run=fake)


def test_a_green_approved_code_only_pr_is_merged_at_the_checked_head(capsys):
    fake = FakeGh()
    assert run(fake) == 0
    [call] = fake.merged
    assert call == [
        "pr",
        "merge",
        "42",
        "--repo",
        merge_pr.REPO,
        "--merge",
        "--match-head-commit",
        HEAD,
    ]
    assert capsys.readouterr().out == "merged: 42\n"


def test_the_merge_never_deletes_the_branch():
    fake = FakeGh()
    run(fake)
    assert not any("--delete-branch" in c or "-d" in c for c in fake.merged)


@pytest.mark.parametrize(
    "path",
    [
        "docs/pre-registration.md",
        "docs/plan.md",
        "CLAUDE.md",
        "src/specwalk/CLAUDE.md",
        "claude.md",
        "manifests/identities.json",
        "Manifests/identities.json",
        ".claude/settings.json",
        ".claude/agents/track-a.md",
        ".github/workflows/ci.yml",
        "DOCS/Plan.md",
        "scripts/merge_pr.py",
        "tests/test_merge_pr.py",
        ".gitignore",
        "data/.gitignore",
        "docs/orchestration/PLAYBOOK.md",
        "docs/orchestration/codex-audits.md",
        "docs/audit/codex-audit-2026-12-11.md",
        "Docs/Audit/x.md",
    ],
)
def test_a_change_under_a_protected_path_is_refused(path, capsys):
    files = [*CODE_ONLY, {"filename": path, "previous_filename": None}]
    fake = FakeGh(view=pr(changedFiles=3), files=files)
    assert run(fake) == 1
    assert fake.merged == []
    assert capsys.readouterr().out == f"refused: protected_path: {path}\n"


@pytest.mark.parametrize(
    "old",
    [
        "manifests/x.json",
        "scripts/merge_pr.py",
        "tests/test_merge_pr.py",
        ".gitignore",
        "docs/orchestration/PLAYBOOK.md",
        "docs/audit/codex-audit-2026-12-09.md",
    ],
)
def test_a_rename_out_of_a_protected_path_is_refused(old, capsys):
    files = [{"filename": "src/x.txt", "previous_filename": old}]
    fake = FakeGh(view=pr(changedFiles=1), files=files)
    assert run(fake) == 1
    assert capsys.readouterr().out == f"refused: protected_path: {old}\n"
    assert fake.merged == []


@pytest.mark.parametrize(
    "path",
    [
        "manifests-old/x.json",
        "docs/plan.md.txt",
        "docs/planning.md",
        "src/claude_md.py",
        "scripts/merge_pr.py.bak",
        "scripts/other.py",
        "tests/test_merge_pr_extra.py",
        "src/gitignore.py",
        "docs/orchestration-notes.md",
        "docs/audits/x.md",
    ],
)
def test_lookalike_paths_are_not_protected(path):
    fake = FakeGh(view=pr(changedFiles=1), files=[{"filename": path, "previous_filename": None}])
    assert run(fake) == 0


@pytest.mark.parametrize(
    ("rollup", "detail"),
    [
        ([check_run(REQUIRED[0])], REQUIRED[1]),  # one required check never reported
        ([check_run(REQUIRED[0]), check_run(REQUIRED[1], "FAILURE")], REQUIRED[1]),
        ([check_run(REQUIRED[0]), check_run(REQUIRED[1], "", "IN_PROGRESS")], REQUIRED[1]),
        ([check_run(REQUIRED[0], "SKIPPED"), check_run(REQUIRED[1])], REQUIRED[0]),
        (  # a rerun that failed beside an earlier success
            [*(check_run(n) for n in REQUIRED), check_run(REQUIRED[0], "FAILURE")],
            REQUIRED[0],
        ),
        (
            [
                check_run(REQUIRED[0]),
                {"__typename": "StatusContext", "context": REQUIRED[1], "state": "PENDING"},
            ],
            REQUIRED[1],
        ),
    ],
)
def test_a_required_check_that_is_not_green_is_refused(rollup, detail, capsys):
    fake = FakeGh(view=pr(statusCheckRollup=rollup))
    assert run(fake) == 1
    assert fake.merged == []
    assert capsys.readouterr().out == f"refused: check_not_green: {detail}\n"


def test_a_green_status_context_counts_as_green():
    rollup = [
        check_run(REQUIRED[0]),
        {"__typename": "StatusContext", "context": REQUIRED[1], "state": "SUCCESS"},
    ]
    assert run(FakeGh(view=pr(statusCheckRollup=rollup))) == 0


def test_an_empty_required_check_list_aborts(capsys):
    # The ruleset once had an empty list and a PR merged without CI (pre-registration §16, 12-08).
    fake = FakeGh(ruleset=rules(contexts=()))
    assert run(fake) == 2
    assert fake.merged == []
    assert capsys.readouterr().out == "aborted: no_required_checks\n"


@pytest.mark.parametrize(
    ("comments", "code"),
    [
        ([], "no_approval"),
        ([comment("LGTM")], "no_approval"),
        ([comment("Some text. Reviewer verdict: APPROVE for " + HEAD)], "no_approval"),
        ([verdict("APPROVE", login=OUTSIDER)], "no_approval"),
        ([verdict("REQUEST_CHANGES"), verdict("APPROVE", login=OUTSIDER)], "changes_requested"),
        ([verdict("APPROVE", OLD)], "stale_approval"),
        ([verdict("APPROVE"), verdict("REQUEST_CHANGES")], "changes_requested"),
        ([verdict("APPROVE"), verdict("APPROVE", OLD)], "stale_approval"),
    ],
)
def test_without_a_current_reviewer_approval_the_pr_is_refused(comments, code, capsys):
    fake = FakeGh(view=pr(comments=comments))
    assert run(fake) == 1
    assert fake.merged == []
    assert capsys.readouterr().out == f"refused: {code}\n"


def test_the_latest_verdict_wins_when_it_approves():
    comments = [verdict("REQUEST_CHANGES", OLD), comment("fixed"), verdict("APPROVE")]
    assert run(FakeGh(view=pr(comments=comments))) == 0


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"state": "CLOSED"}, "not_open"),
        ({"state": "MERGED"}, "not_open"),
        ({"isDraft": True}, "draft"),
        ({"baseRefName": "release"}, "wrong_base"),
    ],
)
def test_a_pr_that_is_not_an_open_ready_pr_into_main_is_refused(overrides, code, capsys):
    fake = FakeGh(view=pr(**overrides))
    assert run(fake) == 1
    assert fake.merged == []
    assert capsys.readouterr().out == f"refused: {code}\n"


def test_a_file_list_shorter_than_the_pr_says_aborts(capsys):
    fake = FakeGh(view=pr(changedFiles=3))
    assert run(fake) == 2
    assert fake.merged == []
    assert capsys.readouterr().out == "aborted: file_count_mismatch\n"


@pytest.mark.parametrize(
    "view",
    [
        "not json",
        pr(headRefOid="abc"),
        pr(isDraft="no"),
        pr(statusCheckRollup=None),
        pr(statusCheckRollup=[{"__typename": "Mystery", "name": REQUIRED[0]}]),
        {k: v for k, v in pr().items() if k != "comments"},
        pr(comments=[{"body": "Reviewer verdict: APPROVE for " + HEAD}]),
        pr(comments=[{"author": None, "body": "x"}]),
    ],
)
def test_a_malformed_pr_view_aborts(view, capsys):
    fake = FakeGh(view=view)
    assert run(fake) == 2
    assert fake.merged == []
    assert capsys.readouterr().out == "aborted: malformed\n"


@pytest.mark.parametrize("files", [[{"previous_filename": None}], [{"filename": 3}]])
def test_a_malformed_file_entry_aborts(files, capsys):
    fake = FakeGh(view=pr(changedFiles=1), files=files)
    assert run(fake) == 2
    assert capsys.readouterr().out == "aborted: malformed\n"


@pytest.mark.parametrize("kind", ["view", "rules", "files"])
def test_a_failed_gh_call_aborts(kind, capsys):
    fake = FakeGh(fail=kind)
    assert run(fake) == 2
    assert fake.merged == []
    assert capsys.readouterr().out == "aborted: gh_failed\n"


def test_a_failed_merge_aborts(capsys):
    assert run(FakeGh(fail="merge")) == 2
    assert capsys.readouterr().out == "aborted: merge_failed\n"


@pytest.mark.parametrize("argv", [[], ["42", "43"], ["0"], ["-1"], ["42abc"], ["#42"]])
def test_anything_but_one_pr_number_aborts_before_calling_gh(argv, capsys):
    fake = FakeGh()
    assert run(fake, argv) == 2
    assert fake.calls == []
    assert capsys.readouterr().out == "aborted: bad_argument\n"


def test_gh_raises_on_a_non_zero_exit_and_never_echoes_its_output(monkeypatch, capsys):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="SENTINEL-OUT", stderr="SENTINEL-ERR")

    monkeypatch.setattr(merge_pr.subprocess, "run", fake_run)
    with pytest.raises(merge_pr.GhError):
        merge_pr.gh(["pr", "view", "42"])
    assert "SENTINEL" not in "".join(capsys.readouterr())


def test_gh_returns_stdout_on_success(monkeypatch):
    def fake_run(cmd, **kwargs):
        assert cmd[0] == "gh"
        return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

    monkeypatch.setattr(merge_pr.subprocess, "run", fake_run)
    assert merge_pr.gh(["pr", "view", "42"]) == "{}"


# The settings route every agent merge through this script (CLAUDE.md amendment 2026-12-10).
SETTINGS = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("shell", ["Bash", "PowerShell"])
def test_raw_gh_pr_merge_is_denied_and_only_the_script_is_allowed(shell):
    permissions = SETTINGS["permissions"]
    assert f"{shell}(gh pr merge:*)" in permissions["deny"]
    assert f"{shell}(uv run python scripts/merge_pr.py:*)" in permissions["allow"]
    assert f"{shell}(gh api*merge*)" in permissions["deny"]


def test_reading_anything_under_data_is_denied():
    assert "Read(./data/**)" in SETTINGS["permissions"]["deny"]
