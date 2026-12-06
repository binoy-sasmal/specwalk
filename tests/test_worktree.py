import subprocess

import pytest

from specwalk.attempts import Reason, Refused
from specwalk.worktree import clean_head


def git(root, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=root,
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "manifests").mkdir()
    (tmp_path / "code.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "manifests" / "attempts.jsonl").write_text("{}\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def test_clean_worktree_gives_the_head_commit(repo):
    assert clean_head(repo) == git(repo, "rev-parse", "HEAD")


def test_manifest_changes_and_untracked_files_do_not_count(repo):
    (repo / "manifests" / "attempts.jsonl").write_text("{}\n{}\n", encoding="utf-8")
    (repo / "scratch.txt").write_text("new\n", encoding="utf-8")

    assert clean_head(repo) == git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize("staged", [False, True], ids=["unstaged", "staged"])
def test_a_changed_tracked_file_refuses(repo, staged):
    (repo / "code.py").write_text("x = 2\n", encoding="utf-8")
    if staged:
        git(repo, "add", "code.py")

    with pytest.raises(Refused) as info:
        clean_head(repo)
    assert info.value.reason == Reason.WORKTREE_DIRTY
