"""The Specwalk commit a manifest records, from a worktree whose code matches it."""

import subprocess
from pathlib import Path

from specwalk.attempts import Reason, Refused
from specwalk.paths import REPO_ROOT


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, check=True)
    return result.stdout.decode("utf-8").strip()


def clean_head(root: Path = REPO_ROOT) -> str:
    """HEAD's SHA; refuses if a tracked file outside `manifests/` differs from it.

    `manifests/` is excluded because every run appends to the attempt log there (ADR-0014).
    """
    # shortcut: untracked files are not checked, so a new uncommitted module goes unnoticed;
    # upgrade if setup ever runs unattended.
    status = _git(
        root, "status", "--porcelain", "--untracked-files=no", "--", ".", ":(exclude)manifests"
    )
    if status:
        raise Refused(Reason.WORKTREE_DIRTY)
    return _git(root, "rev-parse", "HEAD")
