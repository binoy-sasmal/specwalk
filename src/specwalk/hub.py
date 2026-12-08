"""Model download seam: fetch a Hugging Face model at a resolved commit revision."""

import hashlib
from collections.abc import Iterable
from pathlib import Path

# Per file: (LFS SHA-256 or None, git blob ID); the blob ID is only compared for non-LFS files.
FileMetadata = dict[str, tuple[str | None, str | None]]


def _hf_download(repo_id: str, revision: str, dest: Path) -> str:
    # Imported here so huggingface_hub reads HF_HUB_OFFLINE only when a download is attempted.
    from huggingface_hub import HfApi, snapshot_download

    commit = HfApi().model_info(repo_id, revision=revision).sha
    if commit is None:
        raise RuntimeError("revision did not resolve to a commit")
    snapshot_download(repo_id, revision=commit, local_dir=dest)
    return commit


def _hf_files(repo_id: str, commit: str) -> FileMetadata:
    from huggingface_hub import HfApi

    info = HfApi().model_info(repo_id, revision=commit, files_metadata=True)
    return {s.rfilename: (s.lfs.sha256 if s.lfs else None, s.blob_id) for s in info.siblings or []}


class HubDownloader:
    def download(self, repo_id: str, revision: str, dest: Path) -> str:
        """Download `repo_id` at `revision` into `dest`; return the resolved commit SHA."""
        return _hf_download(repo_id, revision, dest)  # module lookup at call time: tests patch it

    def file_metadata(self, repo_id: str, commit: str) -> FileMetadata:
        """The Hub's own digests of every file in `repo_id` at `commit`."""
        return _hf_files(repo_id, commit)


def git_blob_id(data: bytes) -> str:
    """Git's object ID for a blob with these bytes."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class FakeDownloader:
    """Writes the given synthetic files into `dest` and returns a fixed commit.

    Its metadata describes `served` (default: the written files), with `lfs` names stored as LFS.
    """

    def __init__(
        self,
        files: dict[str, bytes],
        commit: str = "0" * 40,
        lfs: Iterable[str] = (),
        served: dict[str, bytes] | None = None,
    ):
        self._files = files
        self._commit = commit
        self._lfs = set(lfs)
        self._served = files if served is None else served
        self.calls = 0

    def download(self, repo_id: str, revision: str, dest: Path) -> str:
        self.calls += 1
        for name, content in self._files.items():
            path = Path(dest) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        return self._commit

    def file_metadata(self, repo_id: str, commit: str) -> FileMetadata:
        return {
            name: (hashlib.sha256(data).hexdigest(), None)
            if name in self._lfs
            else (None, git_blob_id(data))
            for name, data in self._served.items()
        }
