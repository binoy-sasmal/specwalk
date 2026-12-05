"""The test harness itself: no real services, ignored data folders, CLI entry point."""

import os
import subprocess
from pathlib import Path

import pytest

from specwalk.cli import main
from specwalk.github import GhTransport
from specwalk.hub import HubDownloader
from specwalk.paths import MANIFESTS_DIR, MODELS_DIR, RAW_DIR, REPO_ROOT


def test_real_gh_transport_is_blocked(tmp_path):
    with pytest.raises(AssertionError, match="real external service"):
        GhTransport(raw_dir=tmp_path).rest_get("rate_limit")


def test_real_model_download_is_blocked(tmp_path):
    with pytest.raises(AssertionError, match="real external service"):
        HubDownloader().download("org/model", "main", tmp_path)


def test_hugging_face_offline_mode_is_set():
    from huggingface_hub import constants

    assert os.environ["HF_HUB_OFFLINE"] == "1"
    assert constants.is_offline_mode()


@pytest.mark.parametrize(
    ("folder", "ignored"), [(RAW_DIR, True), (MODELS_DIR, True), (MANIFESTS_DIR, False)]
)
def test_data_folders_are_repo_rooted_and_gitignored_except_manifests(folder, ignored):
    assert REPO_ROOT == Path(__file__).resolve().parents[1]  # independent of the working dir
    probe = (folder / "probe.bin").relative_to(REPO_ROOT).as_posix()
    result = subprocess.run(["git", "-C", str(REPO_ROOT), "check-ignore", "-q", probe], check=False)
    assert result.returncode == (0 if ignored else 1)


def test_cli_help_exits_cleanly(capsys):
    with pytest.raises(SystemExit) as info:
        main(["--help"])
    assert info.value.code == 0
    assert "specwalk" in capsys.readouterr().out
