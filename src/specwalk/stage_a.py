"""`specwalk stage-a setup`: checks the corpus commit and records the stage A identities.

Every check runs before replacing either result manifest, so a failed check leaves both
unchanged.
"""

import json
from collections.abc import Callable
from pathlib import Path

from specwalk import paths
from specwalk.attempts import Command, attempt
from specwalk.clock import Clock, utc_now
from specwalk.corpus import check_corpus_commit, read_at_pinned
from specwalk.github import GitHub
from specwalk.identities import fetch_repository_and_category, parse_roster, resolve_roster
from specwalk.manifests import shared_fields, write_atomic
from specwalk.protocol_timestamps import (
    Timestamp,
    check_history,
    counted_timestamps,
    fetch_comments,
    protocol_timestamps,
)
from specwalk.worktree import clean_head, prereg_history

ROSTER_FILE = "docs/usage/about-us.md"


def _summary(shared: dict, timestamps: list[Timestamp]) -> str:
    rows = [
        f"| `{t.commit}`{' (stage A)' if i == 0 else ''} | {t.run_url} | {t.started} "
        f"| {t.created_at} | `{t.prereg_sha256}` |"
        for i, t in enumerate(timestamps)
    ]
    return "\n".join(
        [
            "# Stage A summary",
            "",
            "Written by `specwalk stage-a setup`.",
            "Derived facts only: no corpus or discussion text.",
            "",
            f"- Extracted at (UTC): {shared['extracted_at']}",
            f"- gh version: {shared['gh_version']}",
            f"- Specwalk commit: `{shared['specwalk_commit']}`",
            f"- Corpus SHA: `{shared['corpus_sha']}`",
            "",
            "## Protocol timestamps",
            "",
            "The protocol-timestamp workflow's comments on issue #1, oldest first, at each change",
            "of the `docs/pre-registration.md` SHA-256. The first row is the stage A commit.",
            "Each row is one protocol state: that file's hash on first-parent history (ADR-0018).",
            "",
            "| Commit | Workflow run | Runner time at hash step (UTC) | Comment created (UTC) "
            "| `docs/pre-registration.md` SHA-256 |",
            "|---|---|---|---|---|",
            *rows,
            "",
            "The runner time is the runner's clock inside the workflow's hash step; the comments",
            'label it "Run started". The comment creation time is set by GitHub.',
            "",
        ]
    )


def setup(
    gh: GitHub,
    clock: Clock = utc_now,
    manifests_dir: Path | None = None,
    code_state: Callable[[], str] = clean_head,
    history: Callable[[str], list[tuple[str, str]]] = prereg_history,
) -> int:
    manifests_dir = paths.MANIFESTS_DIR if manifests_dir is None else manifests_dir
    with attempt(manifests_dir / "attempts.jsonl", clock, Command.STAGE_A_SETUP):
        specwalk_commit = code_state()
        corpus_sha = check_corpus_commit(gh)
        repository_id, category_id = fetch_repository_and_category(gh)
        text = read_at_pinned(gh, ROSTER_FILE)
        if not isinstance(text, str):
            raise ValueError("the roster file is a directory")
        roster = resolve_roster(gh, parse_roster(text))
        comments = fetch_comments(gh)
        timestamps = protocol_timestamps(comments)
        check_history(counted_timestamps(comments), history(specwalk_commit))
        shared = shared_fields(clock, gh, specwalk_commit, corpus_sha)
        identities = shared | {
            "repository_node_id": repository_id,
            "category_node_id": category_id,
            "roster": roster,
        }
        write_atomic(
            manifests_dir / "identities.json",
            json.dumps(identities, indent=2, sort_keys=True) + "\n",
        )
        write_atomic(manifests_dir / "stage-a.md", _summary(shared, timestamps))
    return 0
