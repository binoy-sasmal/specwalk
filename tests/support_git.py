"""Local git for tests (ADR 0057): a temporary repository, created on first use. No remote and no
network; the environment carries no inherited GIT_* variable."""

import os
import subprocess
from pathlib import Path

_CONFIG = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")


def run(root: Path, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    return subprocess.run(
        ["git", *_CONFIG, *args], cwd=root, env=env, input=stdin, capture_output=True, check=False
    )


def git(root: Path, *args: str, stdin: bytes | None = None) -> str:
    done = run(root, *args, stdin=stdin)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    return done.stdout.decode("utf-8", "replace").strip()


def commit(root: Path, *paths: Path | str) -> None:
    """Commit the given files (as they are on disk now) in the repository at `root`, creating
    it first. Only the named files are added, so a link a test made is never followed."""
    if not (root / ".git").exists():
        git(root, "init", "-q", "--template=")  # no sample hooks to copy: faster
        git(root, "config", "core.autocrlf", "false")
    git(root, "add", "-f", "--", *(str(p) for p in paths))
    git(root, "commit", "-q", "--allow-empty", "-m", "x")  # even if nothing changed: no probe
