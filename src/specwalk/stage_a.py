"""`specwalk stage-a setup`: checks the authoritative corpus commit (ticket #7)."""

from pathlib import Path

from specwalk.attempts import attempt
from specwalk.clock import Clock, utc_now
from specwalk.corpus import check_corpus_commit
from specwalk.github import GitHub
from specwalk.paths import MANIFESTS_DIR


def setup(gh: GitHub, clock: Clock = utc_now, manifests_dir: Path = MANIFESTS_DIR) -> int:
    with attempt(manifests_dir / "attempts.jsonl", clock, "stage-a-setup"):
        check_corpus_commit(gh)
    return 0
