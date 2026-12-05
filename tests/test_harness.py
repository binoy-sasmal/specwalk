"""The test harness itself: no real services, ignored data folders, CLI entry point."""

import os
import subprocess
from pathlib import Path

import pytest

from specwalk.cli import main
from specwalk.github import GhTransport
from specwalk.hub import HubDownloader

REPO = Path(__file__).resolve().parents[1]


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


@pytest.mark.parametrize("path", ["data/raw/probe.json", "models/probe.bin"])
def test_raw_data_and_models_folders_are_gitignored(path):
    result = subprocess.run(["git", "-C", str(REPO), "check-ignore", "-q", path], check=False)
    assert result.returncode == 0


def test_manifests_folder_is_not_gitignored():
    result = subprocess.run(
        ["git", "-C", str(REPO), "check-ignore", "-q", "manifests/attempts.jsonl"], check=False
    )
    assert result.returncode == 1


def test_cli_help_exits_cleanly(capsys):
    with pytest.raises(SystemExit) as info:
        main(["--help"])
    assert info.value.code == 0
    assert "specwalk" in capsys.readouterr().out
