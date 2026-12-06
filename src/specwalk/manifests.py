"""Writing committed manifests: shared provenance fields and atomic replacement."""

import os
import tempfile
from pathlib import Path

from specwalk.clock import Clock, iso_z
from specwalk.github import GitHub


def shared_fields(clock: Clock, gh: GitHub, specwalk_commit: str, corpus_sha: str) -> dict:
    """The provenance every manifest carries."""
    return {
        "extracted_at": iso_z(clock()),
        "gh_version": gh.version(),
        "specwalk_commit": specwalk_commit,
        "corpus_sha": corpus_sha,
    }


def write_atomic(path: Path, text: str) -> None:
    """Replace `path` with `text` (UTF-8, LF) so a reader never sees a partial manifest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
