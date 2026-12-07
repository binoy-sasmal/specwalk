import hashlib
import subprocess

import pytest

from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.worktree import clean_head, prereg_history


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


def commit_prereg(root, text, message):
    """Commits the pre-registration with `text` (or deletes it for None); returns the SHA."""
    path = root / "docs" / "pre-registration.md"
    if text is None:
        git(root, "rm", "-q", "docs/pre-registration.md")
    else:
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(text.encode("utf-8"))  # bytes: no newline translation
        git(root, "add", ".")
    git(root, "commit", "-q", "--allow-empty", "-m", message)
    return git(root, "rev-parse", "HEAD")


def sha256(text):  # independent of the reader: hashes the text we wrote
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.fixture
def history(tmp_path):
    """A repository whose second commit is stage A; returns (root, stage A commit)."""
    git(tmp_path, "init", "-q", "-b", "main")
    commit_prereg(tmp_path, "draft\n", "before stage A")
    return tmp_path, commit_prereg(tmp_path, "v1\n", "stage A")


def test_prereg_history_follows_first_parents_from_stage_a(history):
    root, stage_a = history
    git(root, "switch", "-q", "-c", "side")
    commit_prereg(root, "side draft\n", "side 1")
    commit_prereg(root, "v2\n", "side 2")
    git(root, "switch", "-q", "main")
    other = commit_prereg(root, "v1\n", "plan only")  # main moves on: a real merge
    git(root, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    merge = git(root, "rev-parse", "HEAD")

    assert prereg_history(merge, root, stage_a=stage_a) == [
        (stage_a, sha256("v1\n")),
        (other, sha256("v1\n")),
        (merge, sha256("v2\n")),
    ]


def assert_history_aborts(head, root, stage_a, detail):
    with pytest.raises(Aborted) as info:
        prereg_history(head, root, stage_a=stage_a)
    assert (info.value.reason, info.value.detail) == (Reason.LOCAL_HISTORY_INCOMPLETE, detail)


def test_prereg_history_aborts_in_a_shallow_clone(history, tmp_path_factory):
    root, stage_a = history
    head = commit_prereg(root, "v2\n", "change")
    clone = tmp_path_factory.mktemp("clone")
    git(clone, "clone", "-q", "--depth", "1", root.as_uri(), ".")

    assert_history_aborts(head, clone, stage_a, Detail.SHALLOW_REPOSITORY)


def test_prereg_history_aborts_when_stage_a_is_not_a_first_parent(history):
    root, _ = history
    git(root, "switch", "-q", "-c", "side")
    side = commit_prereg(root, "v2\n", "side")
    git(root, "switch", "-q", "main")
    commit_prereg(root, "v1\n", "main moves on")
    git(root, "merge", "-q", "--no-ff", "-m", "merge side", "side")

    assert_history_aborts(
        git(root, "rev-parse", "HEAD"), root, side, Detail.STAGE_A_NOT_ON_FIRST_PARENT
    )


def test_prereg_history_aborts_when_a_later_commit_lacks_the_file(history):
    root, stage_a = history
    commit_prereg(root, None, "delete")
    head = commit_prereg(root, "v2\n", "restore")

    assert_history_aborts(head, root, stage_a, Detail.PREREG_MISSING)


def test_prereg_history_aborts_rather_than_fetch_a_missing_blob(history, tmp_path_factory):
    root, stage_a = history
    head = commit_prereg(root, "v2\n", "change")
    git(root, "config", "uploadpack.allowFilter", "true")
    clone = tmp_path_factory.mktemp("blobless")
    git(clone, "clone", "-q", "--filter=blob:none", "--no-checkout", root.as_uri(), ".")

    assert_history_aborts(head, clone, stage_a, Detail.PARTIAL_CLONE)
