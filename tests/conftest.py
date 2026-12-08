import os
import traceback
from pathlib import Path

# huggingface_hub reads this when first imported, so set it before anything imports it.
os.environ["HF_HUB_OFFLINE"] = "1"

import pytest  # noqa: E402

import specwalk.github  # noqa: E402
import specwalk.hub  # noqa: E402
import specwalk.paths  # noqa: E402
from specwalk.paths import REPO_ROOT  # noqa: E402

# The repo's real data folders, fixed before any test redirects specwalk.paths.
GUARDED = [REPO_ROOT / "data", REPO_ROOT / "manifests"]


def _snapshot():
    return {
        str(path): (path.stat().st_size, path.stat().st_mtime_ns) if path.is_file() else None
        for folder in GUARDED
        for path in ([folder, *folder.rglob("*")] if folder.exists() else [])
    }


@pytest.fixture(scope="session", autouse=True)
def repo_data_untouched():
    """Fails the run if any test created, changed or removed anything in the repo's data folders."""
    before = _snapshot()
    yield
    assert _snapshot() == before, "a test touched the repo's data/ or manifests/"


@pytest.fixture(autouse=True)
def isolated_data_paths(monkeypatch, tmp_path):
    """Every data folder points into the test's folder; code reads specwalk.paths at call time."""
    root = tmp_path / "isolated"
    monkeypatch.setattr(specwalk.paths, "RAW_DIR", root / "data" / "raw")
    monkeypatch.setattr(specwalk.paths, "ERRORS_DIR", root / "data" / "raw" / "errors")
    monkeypatch.setattr(specwalk.paths, "MODELS_DIR", root / "models")
    monkeypatch.setattr(specwalk.paths, "MANIFESTS_DIR", root / "manifests")


def _blocked(*args, **kwargs):
    raise AssertionError("real external service called in a test; use the fake")


@pytest.fixture(autouse=True)
def no_real_services(monkeypatch):
    """Real gh and Hugging Face calls fail in every test; tests use the fakes."""
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(specwalk.github, "_run_gh", _blocked)
    monkeypatch.setattr(specwalk.hub, "_hf_download", _blocked)
    monkeypatch.setattr(specwalk.hub, "_hf_files", _blocked)


def exception_texts(exc):
    """Every way an exception can be shown: traceback, str, repr and args, along its chain."""
    texts = ["".join(traceback.format_exception(exc))]
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        texts += [str(exc), repr(exc), repr(exc.args)]
        exc = exc.__cause__ or exc.__context__
    return texts


def assert_no_sentinel(sentinel, *, exc=None, caplog=None, capsys=None, folder: Path | None = None):
    """The sentinel is in no exception text, log record, console stream or file under folder."""
    for text in exception_texts(exc) if exc is not None else []:
        assert sentinel not in text
    if caplog is not None:
        assert sentinel not in caplog.text
    if capsys is not None:
        captured = capsys.readouterr()
        assert sentinel not in captured.out + captured.err
    for path in folder.rglob("*") if folder is not None else []:
        if path.is_file():
            assert sentinel.encode() not in path.read_bytes(), path.name
