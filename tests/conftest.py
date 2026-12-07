import os
import traceback
from pathlib import Path

# huggingface_hub reads this when first imported, so set it before anything imports it.
os.environ["HF_HUB_OFFLINE"] = "1"

import pytest  # noqa: E402

import specwalk.github  # noqa: E402
import specwalk.hub  # noqa: E402


def _blocked(*args, **kwargs):
    raise AssertionError("real external service called in a test; use the fake")


@pytest.fixture(autouse=True)
def no_real_services(monkeypatch):
    """Real gh and Hugging Face calls fail in every test; tests use the fakes."""
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(specwalk.github, "_run_gh", _blocked)
    monkeypatch.setattr(specwalk.hub, "_hf_download", _blocked)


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
