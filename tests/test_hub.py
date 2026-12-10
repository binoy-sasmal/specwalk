import hashlib

import huggingface_hub
import pytest
from huggingface_hub import utils as hf_utils

import specwalk.hub
from specwalk.hub import FakeDownloader, HubFile


def test_fake_writes_synthetic_files_with_known_digests(tmp_path):
    fake = FakeDownloader({"config.json": b"{}", "onnx/model.onnx": b""}, commit="c" * 40)

    commit = fake.download("org/model", "main", tmp_path / "models")

    assert commit == "c" * 40
    digests = {
        p.relative_to(tmp_path / "models").as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (tmp_path / "models").rglob("*")
        if p.is_file()
    }
    assert digests == {
        "config.json": "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
        "onnx/model.onnx": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    }


def test_fake_metadata_gives_lfs_sha256_or_the_git_blob_id():
    fake = FakeDownloader(
        {"config.json": b"{}", "model.bin": b"w"},
        lfs={"model.bin"},
        served={"config.json": b"{}", "model.bin": b"", "extra.txt": b"{}"},  # what the Hub has
    )

    blob_id = "9e26dfeeb6e641a33dae4961196235bdb965b21b"  # `git hash-object` of b"{}"
    assert fake.file_metadata("org/model", "c" * 40) == {
        "config.json": HubFile(lfs_sha256=None, blob_id=blob_id),
        "model.bin": HubFile(
            lfs_sha256="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            blob_id=None,
        ),
        "extra.txt": HubFile(lfs_sha256=None, blob_id=blob_id),
    }


# The Hub adapter keeps third-party progress bars and logging off the console (#56, ADR 0039).
REAL_DOWNLOAD = specwalk.hub._hf_download  # captured before the autouse guard replaces them
REAL_FILES = specwalk.hub._hf_files
NOISE = "SENTINEL-hub-noise-56"


def _noise() -> None:
    for _ in hf_utils.tqdm(range(3), desc=NOISE):  # Hugging Face's own progress bar
        pass
    hf_utils.logging.get_logger("huggingface_hub.synthetic").warning(NOISE)


class _Info:
    sha = "a" * 40
    siblings = []


class _FakeApi:
    def model_info(self, *args, **kwargs):
        _noise()
        return _Info()


def _fake_snapshot(*args, **kwargs):
    _noise()


@pytest.fixture
def noisy_hub(monkeypatch):
    """A Hub whose calls draw a bar and log a warning, starting from library defaults."""
    hf_utils.enable_progress_bars()
    hf_utils.logging.set_verbosity_warning()
    monkeypatch.setattr(huggingface_hub, "HfApi", _FakeApi)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", _fake_snapshot)
    yield
    hf_utils.enable_progress_bars()
    hf_utils.logging.set_verbosity_warning()


def test_the_fake_hub_is_noisy_without_the_adapter(noisy_hub, capsys, caplog):
    _noise()  # negative control: the noise reaches the console unless the adapter quiets it
    assert NOISE in capsys.readouterr().err + caplog.text


@pytest.mark.parametrize(
    "call",
    [
        lambda tmp: REAL_DOWNLOAD("org/model", "main", tmp / "m"),
        lambda tmp: REAL_FILES("org/model", "a" * 40),
    ],
    ids=["download", "file-metadata"],
)
def test_the_adapter_shows_no_hub_progress_or_logging(noisy_hub, capsys, caplog, tmp_path, call):
    call(tmp_path)
    captured = capsys.readouterr()
    assert NOISE not in captured.out + captured.err + caplog.text
