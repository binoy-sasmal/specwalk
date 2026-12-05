"""Model download seam: fetch a Hugging Face model at a resolved commit revision."""

from pathlib import Path


def _hf_download(repo_id: str, revision: str, dest: Path) -> str:
    # Imported here so huggingface_hub reads HF_HUB_OFFLINE only when a download is attempted.
    from huggingface_hub import HfApi, snapshot_download

    commit = HfApi().model_info(repo_id, revision=revision).sha
    if commit is None:
        raise RuntimeError("revision did not resolve to a commit")
    snapshot_download(repo_id, revision=commit, local_dir=dest)
    return commit


class HubDownloader:
    def download(self, repo_id: str, revision: str, dest: Path) -> str:
        """Download `repo_id` at `revision` into `dest`; return the resolved commit SHA."""
        return _hf_download(repo_id, revision, dest)  # module lookup at call time: tests patch it


class FakeDownloader:
    """Writes the given synthetic files into `dest` and returns a fixed commit."""

    def __init__(self, files: dict[str, bytes], commit: str = "0" * 40):
        self._files = files
        self._commit = commit

    def download(self, repo_id: str, revision: str, dest: Path) -> str:
        for name, content in self._files.items():
            path = Path(dest) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        return self._commit
