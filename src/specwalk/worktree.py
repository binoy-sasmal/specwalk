"""The Specwalk commit a manifest records, and the local history it is checked against."""

import hashlib
import os
import subprocess
from pathlib import Path

from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.paths import REPO_ROOT
from specwalk.protocol_timestamps import STAGE_A_COMMIT

PREREG = "docs/pre-registration.md"
# A partial clone's settings: a promisor remote, or the older repository extension.
_PARTIAL_CLONE = r"^remote\..*\.promisor$|^extensions\.partialclone$"
_FALSE = {"false", "no", "off", "0"}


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


def prereg_history(
    head: str, root: Path = REPO_ROOT, stage_a: str = STAGE_A_COMMIT
) -> list[tuple[str, str]]:
    """(commit, SHA-256 of the pre-registration blob) for each first-parent commit from stage A
    to `head`, oldest first (ADR-0018). Aborts if the local history can't give all of them.
    """
    if _offline_git(root, "rev-parse", "--is-shallow-repository").strip() == b"true":
        raise Aborted(Reason.LOCAL_HISTORY_INCOMPLETE, Detail.SHALLOW_REPOSITORY)
    # Git before 2.45 ignores GIT_NO_LAZY_FETCH, so a partial clone is refused outright.
    promisors = _offline_git(root, "config", "--get-regexp", _PARTIAL_CLONE, check=False)
    if any(line.split()[-1] not in _FALSE for line in promisors.decode().lower().splitlines()):
        raise Aborted(Reason.LOCAL_HISTORY_INCOMPLETE, Detail.PARTIAL_CLONE)
    commits = _offline_git(root, "rev-list", "--first-parent", "--reverse", head).decode().split()
    if stage_a not in commits:
        raise Aborted(Reason.LOCAL_HISTORY_INCOMPLETE, Detail.STAGE_A_NOT_ON_FIRST_PARENT)
    commits = commits[commits.index(stage_a) :]
    query = "".join(f"{commit}:{PREREG}\n" for commit in commits).encode("utf-8")
    found = _offline_git(root, "cat-file", "--batch-check", stdin=query).decode("utf-8")
    fields = [line.split() for line in found.splitlines()]
    if len(fields) != len(commits) or any(len(f) != 3 or f[1] != "blob" for f in fields):
        raise Aborted(Reason.LOCAL_HISTORY_INCOMPLETE, Detail.PREREG_MISSING)
    digests = {
        oid: hashlib.sha256(_offline_git(root, "cat-file", "blob", oid)).hexdigest()
        for oid in {f[0] for f in fields}
    }
    return [(commit, digests[f[0]]) for commit, f in zip(commits, fields, strict=True)]


def _offline_git(root: Path, *args: str, stdin: bytes | None = None, check: bool = True) -> bytes:
    """Raw stdout, unstripped so blob hashes are exact; a partial clone never fetches (ADR-0018)."""
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1"}
    result = subprocess.run(
        ["git", *args], cwd=root, input=stdin, env=env, capture_output=True, check=check
    )
    return result.stdout
