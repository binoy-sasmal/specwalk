"""Fetch the frozen corpus: one commit by its SHA, no history, usage docs only (ADR 0006).

The owner runs this: it contacts renovatebot/renovate. A shallow fetch of the pinned commit
never receives a later commit, so no post-cutoff commit message reaches the workspace.
"""

import contextlib
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

from specwalk.corpus import COMMIT_ID
from specwalk.rag import sources
from specwalk.rag.sources import Reason, SourceAborted, SourceRefused

RENOVATE = "https://github.com/renovatebot/renovate.git"
REMOTE = RENOVATE  # tests replace this with a blocked URL


def _git(work: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(work), *args],
        env={**sources.git_env(), "GIT_TERMINAL_PROMPT": "0"},
        capture_output=True,
        check=True,
    )
    return result.stdout.decode("utf-8").strip()


def _remove(work: Path) -> None:
    """Delete a partial build; git's object files are read-only, which Windows won't delete."""

    def writable(func, path, error):
        os.chmod(path, stat.S_IWRITE)
        func(path)

    if work.exists():
        shutil.rmtree(work, onexc=writable)
    if work.exists():
        raise SourceAborted(Reason.CORPUS_CLEANUP_FAILED)


def build_corpus(remote: str | None = None) -> Path:
    """`corpus/<sha>/`: a sparse, shallow checkout of the pinned commit with no remote left."""
    remote = REMOTE if remote is None else remote  # read at call time: tests block it
    sha = sources.CORPUS_SHA
    if not re.fullmatch(COMMIT_ID, sha):
        raise SourceRefused(Reason.NOT_A_COMMIT_ID)
    dest = sources.CORPUS_DIR / sha
    if dest.exists():
        raise SourceRefused(Reason.CORPUS_EXISTS)
    work = sources.CORPUS_DIR / f".{sha}.partial"
    _remove(work)  # our own leftover from an interrupted build
    work.mkdir(parents=True)
    failed = False
    try:
        _git(work, "init", "-q")
        _git(work, "remote", "add", "origin", remote)
        _git(work, "sparse-checkout", "set", sources.CORPUS_PREFIX.rstrip("/"))
        _git(work, "fetch", "-q", "--depth=1", "--no-tags", "--filter=blob:none", "origin", sha)
        if _git(work, "rev-parse", "FETCH_HEAD") != sha:
            raise SourceAborted(Reason.CORPUS_SHA_MISMATCH)
        _git(work, "-c", "core.autocrlf=false", "checkout", "-q", "--detach", "FETCH_HEAD")
        _git(work, "remote", "remove", "origin")  # no promisor: a missing blob can't be fetched
        work.rename(dest)
    except subprocess.CalledProcessError:  # its stderr may hold the URL
        failed = True
    finally:
        # on success `work` was renamed away; on failure the reason in flight wins, and the
        # next build removes the leftover first
        with contextlib.suppress(SourceAborted):
            _remove(work)
    if failed:  # raised outside the handler, so `__context__` can't hold the stderr
        raise SourceAborted(Reason.CORPUS_BUILD_GIT_FAILED)
    return dest
