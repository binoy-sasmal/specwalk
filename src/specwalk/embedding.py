"""The embedding record: the model's resolved revision and file digests (pre-registration
section 10, ADR 0026)."""

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path

from specwalk import paths
from specwalk.attempts import Aborted, Command, Reason, Refused, attempt
from specwalk.clock import Clock, utc_now
from specwalk.corpus import COMMIT_ID, check_corpus_commit
from specwalk.github import GitHub
from specwalk.hub import FileMetadata, HubDownloader
from specwalk.manifests import shared_fields, write_atomic
from specwalk.worktree import clean_head

MODEL = "BAAI/bge-base-en-v1.5"
REQUESTED_REVISION = "main"
WEIGHT_SUFFIXES = frozenset(
    {".safetensors", ".bin", ".onnx", ".onnx_data", ".pt", ".pth", ".h5", ".msgpack", ".gguf"}
)


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def file_digests(folder: Path) -> dict[str, dict]:
    """Each file's SHA-256 and weight mark, by POSIX path; skips huggingface_hub's `.cache/`."""
    files = {}
    for path in folder.rglob("*"):
        name = path.relative_to(folder)
        if path.is_file() and name.parts[0] != ".cache":
            files[name.as_posix()] = {
                "sha256": _sha256(path),
                "weights": path.suffix in WEIGHT_SUFFIXES,
            }
    return files


def _git_blob_id(path: Path) -> str:
    seeded = hashlib.sha1(b"blob %d\0" % path.stat().st_size)  # git's blob header
    with path.open("rb") as f:
        return hashlib.file_digest(f, lambda: seeded).hexdigest()


def matches_hub(folder: Path, files: dict[str, dict], metadata: FileMetadata) -> bool:
    """The same file set as the Hub, each LFS file matching its SHA-256 and every other file
    its git blob ID."""
    if set(files) != set(metadata):
        return False
    for name, (lfs_sha256, blob_id) in metadata.items():
        if lfs_sha256 is not None:
            expected, ours = lfs_sha256, files[name]["sha256"]
        else:
            expected, ours = blob_id, _git_blob_id(folder / name)
        if ours != expected:
            return False
    return True


def setup_embedding(
    gh: GitHub,
    downloader: HubDownloader,
    clock: Clock = utc_now,
    manifests_dir: Path | None = None,
    code_state: Callable[[], str] = clean_head,
) -> int:
    """`specwalk stage-a embedding`: writes embedding.json only once every check has passed."""
    manifests_dir = paths.MANIFESTS_DIR if manifests_dir is None else manifests_dir
    dest = paths.MODELS_DIR / MODEL  # read at call time: tests redirect it
    with attempt(manifests_dir / "attempts.jsonl", clock, Command.STAGE_A_EMBEDDING):
        specwalk_commit = code_state()
        if dest.exists() and any(dest.iterdir()):  # "on first download": no stale files hashed
            raise Refused(Reason.MODEL_DIR_NOT_EMPTY)
        corpus_sha = check_corpus_commit(gh)
        commit = downloader.download(MODEL, REQUESTED_REVISION, dest)
        if not (type(commit) is str and re.fullmatch(COMMIT_ID, commit)):
            raise Aborted(Reason.COMMIT_ID_MALFORMED)
        files = file_digests(dest)
        if not any(f["weights"] for f in files.values()):  # section 10 records weight digests
            raise Refused(Reason.EMBEDDING_NO_WEIGHTS)
        if not matches_hub(dest, files, downloader.file_metadata(MODEL, commit)):
            raise Refused(Reason.EMBEDDING_DIGEST_MISMATCH)
        manifest = shared_fields(clock, gh, specwalk_commit, corpus_sha) | {
            "model": MODEL,
            "requested_revision": REQUESTED_REVISION,
            "revision": commit,
            "files": files,
        }
        write_atomic(
            manifests_dir / "embedding.json",
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        )
    return 0
