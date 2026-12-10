"""Merge one pull request, only if every orchestration gate passes (docs/orchestration/PLAYBOOK.md).

Usage: uv run python scripts/merge_pr.py <pr-number>

Gates: the PR is open, not a draft and based on main; every check the main ruleset requires
reported success; the latest reviewer verdict comment from the owner's account approves the
current head commit; and no changed file (old or new path) is protected. The merge is pinned to
the checked head commit.

Exit 0: merged. Exit 1: refused (complete data, and a gate said no). Exit 2: aborted (gh failed,
or its data was missing, malformed or incomplete). Output is fixed text, check names and paths.
"""

import json
import re
import subprocess
import sys
from collections.abc import Callable

REPO = "binoy-sasmal/specwalk"
BASE = "main"
# This script and its tests are protected too, so no merge can loosen the gates it enforces.
PROTECTED_FILES = (
    "docs/pre-registration.md",
    "docs/plan.md",
    "scripts/merge_pr.py",
    "tests/test_merge_pr.py",
)
PROTECTED_DIRS = ("manifests/", ".claude/", ".github/", "docs/orchestration/", "docs/audit/")
# At any depth: every CLAUDE.md instructs agents, and a nested .gitignore can re-include data/raw/.
PROTECTED_NAMES = ("claude.md", ".gitignore")
# The orchestrator posts the read-only reviewer's verdict as the first line of a PR comment,
# from the owner's account. The repo is public: a verdict from any other account is ignored.
VERDICT_AUTHOR = REPO.split("/")[0]
VERDICT = re.compile(r"Reviewer verdict: (APPROVE|REQUEST_CHANGES) for ([0-9a-f]{40})")
SHA = re.compile(r"[0-9a-f]{40}")
PR_NUMBER = re.compile(r"[1-9][0-9]*")


class GhError(Exception):
    """gh exited non-zero."""


class Refused(Exception):
    """Complete data, and a gate said no."""


class Aborted(Exception):
    """gh failed, or its data was missing, malformed or incomplete."""


Run = Callable[[list[str]], str]


def gh(args: list[str]) -> str:
    """Run gh and return its stdout. Its output is never echoed: it may carry repository text."""
    result = subprocess.run(
        ["gh", *args], capture_output=True, text=True, encoding="utf-8", check=False
    )
    if result.returncode != 0:
        raise GhError
    return result.stdout


def _field(obj: object, key: str, kind: type):
    if not isinstance(obj, dict) or not isinstance(obj.get(key), kind):
        raise Aborted("malformed")
    return obj[key]


def _call(run: Run, args: list[str]) -> str:
    try:
        return run(args)
    except GhError:
        raise Aborted("gh_failed") from None


def _json(text: str) -> object:
    try:
        return json.loads(text)
    except ValueError:
        raise Aborted("malformed") from None


def protected(path: str) -> bool:
    p = path.lower()  # the owner works on Windows, where case doesn't separate paths
    return (
        p in PROTECTED_FILES or p.startswith(PROTECTED_DIRS) or p.split("/")[-1] in PROTECTED_NAMES
    )


def required_checks(ruleset: object) -> list[str]:
    if not isinstance(ruleset, list):
        raise Aborted("malformed")
    names = [
        _field(check, "context", str)
        for rule in ruleset
        if _field(rule, "type", str) == "required_status_checks"
        for check in _field(_field(rule, "parameters", dict), "required_status_checks", list)
    ]
    if not names:
        raise Aborted("no_required_checks")
    return names


def check_results(rollup: list) -> dict[str, list[bool]]:
    results: dict[str, list[bool]] = {}
    for item in rollup:
        kind = _field(item, "__typename", str)
        if kind == "CheckRun":
            name, green = _field(item, "name", str), item.get("conclusion") == "SUCCESS"
        elif kind == "StatusContext":
            name, green = _field(item, "context", str), _field(item, "state", str) == "SUCCESS"
        else:
            raise Aborted("malformed")
        results.setdefault(name, []).append(green)
    return results


def changed_paths(text: str, expected: int) -> list[str]:
    entries = [_json(line) for line in text.splitlines() if line.strip()]
    if len(entries) != expected:
        raise Aborted("file_count_mismatch")
    paths = []
    for entry in entries:
        paths.append(_field(entry, "filename", str))
        previous = entry.get("previous_filename") if isinstance(entry, dict) else None
        if previous is not None:
            if not isinstance(previous, str):
                raise Aborted("malformed")
            paths.append(previous)
    return paths


def latest_verdict(comments: list) -> tuple[str, str] | None:
    for comment in reversed(comments):
        author = _field(_field(comment, "author", dict), "login", str)
        lines = _field(comment, "body", str).strip().splitlines()
        if author != VERDICT_AUTHOR:
            continue
        match = VERDICT.fullmatch(lines[0].strip()) if lines else None
        if match:
            return match[1], match[2]
    return None


def gate(run: Run, number: str) -> str:
    """Return the head commit to merge, or raise Refused or Aborted."""
    fields = "state,isDraft,baseRefName,headRefOid,changedFiles,statusCheckRollup,comments"
    view = _json(_call(run, ["pr", "view", number, "--repo", REPO, "--json", fields]))
    state = _field(view, "state", str)
    draft = _field(view, "isDraft", bool)
    base = _field(view, "baseRefName", str)
    head = _field(view, "headRefOid", str)
    count = _field(view, "changedFiles", int)
    rollup = _field(view, "statusCheckRollup", list)
    comments = _field(view, "comments", list)
    if not SHA.fullmatch(head):
        raise Aborted("malformed")
    results = check_results(rollup)
    verdict = latest_verdict(comments)

    required = required_checks(_json(_call(run, ["api", f"repos/{REPO}/rules/branches/{BASE}"])))
    files_url = f"repos/{REPO}/pulls/{number}/files"
    jq = ".[] | {filename, previous_filename}"
    paths = changed_paths(_call(run, ["api", "--paginate", "--jq", jq, files_url]), count)

    if state != "OPEN":
        raise Refused("not_open")
    if draft:
        raise Refused("draft")
    if base != BASE:
        raise Refused("wrong_base")
    for path in paths:
        if protected(path):
            raise Refused(f"protected_path: {path}")
    for name in required:
        if not results.get(name) or not all(results[name]):
            raise Refused(f"check_not_green: {name}")
    if verdict is None:
        raise Refused("no_approval")
    word, sha = verdict
    if word != "APPROVE":
        raise Refused("changes_requested")
    if sha != head:
        raise Refused("stale_approval")
    return head


def main(argv: list[str], run: Run = gh) -> int:
    try:
        if len(argv) != 1 or not PR_NUMBER.fullmatch(argv[0]):
            raise Aborted("bad_argument")
        number = argv[0]
        head = gate(run, number)
        try:
            run(["pr", "merge", number, "--repo", REPO, "--merge", "--match-head-commit", head])
        except GhError:
            raise Aborted("merge_failed") from None
    except Refused as refusal:
        print(f"refused: {refusal}")
        return 1
    except Aborted as abort:
        print(f"aborted: {abort}")
        return 2
    print(f"merged: {number}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
