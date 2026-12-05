import os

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
