"""The test harness itself: no real services, ignored data folders, CLI entry point."""

import os
import shutil
import subprocess
from pathlib import Path

import conftest
import pytest

from specwalk import cli, paths
from specwalk.attempts import Reason, Refused
from specwalk.cli import main
from specwalk.github import FakeGitHub, GhTransport
from specwalk.hub import HubDownloader
from specwalk.paths import MANIFESTS_DIR, MODELS_DIR, RAW_DIR, REPO_ROOT
from specwalk.stage_a import setup


def test_real_gh_transport_is_blocked():
    with pytest.raises(AssertionError, match="real external service"):
        GhTransport().rest_get("rate_limit")


def test_real_model_download_is_blocked(tmp_path):
    with pytest.raises(AssertionError, match="real external service"):
        HubDownloader().download("org/model", "main", tmp_path)


def test_real_model_metadata_call_is_blocked():
    with pytest.raises(AssertionError, match="real external service"):
        HubDownloader().file_metadata("org/model", "c" * 40)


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


@pytest.mark.parametrize("name", ["RAW_DIR", "ERRORS_DIR", "MODELS_DIR", "MANIFESTS_DIR"])
def test_data_paths_point_into_the_test_folder(tmp_path, name):
    assert getattr(paths, name).is_relative_to(tmp_path)


def test_a_cli_abort_writes_its_record_under_the_test_folder(monkeypatch, tmp_path, capsys):
    def fail(*args):
        raise ValueError("synthetic")

    monkeypatch.setattr(cli, "setup", fail)

    assert cli.main(["stage-a", "setup"]) == 1
    (record,) = paths.ERRORS_DIR.iterdir()
    assert record.is_relative_to(tmp_path)


def test_stage_a_setup_logs_under_the_test_folder(tmp_path):
    def dirty():
        raise Refused(Reason.WORKTREE_DIRTY)

    with pytest.raises(Refused):
        setup(FakeGitHub(lambda request: None), code_state=dirty)
    assert (paths.MANIFESTS_DIR / "attempts.jsonl").is_relative_to(tmp_path)
    assert (paths.MANIFESTS_DIR / "attempts.jsonl").is_file()


@pytest.mark.parametrize("folder", ["data", "manifests"])
def test_a_test_that_writes_under_the_repo_data_folders_fails(folder):
    # The parent doesn't exist, so without the guard this raises FileNotFoundError, writing nothing.
    probe = REPO_ROOT / folder / "__guard_probe__" / "x"
    try:
        with pytest.raises(AssertionError, match="repo's data/, manifests/ or runs/"):
            probe.open("xb")
        # Recorded too, so the autouse fixture fails a test even if the code swallowed the raise.
        assert conftest.WRITES == [str(probe)]
    finally:
        conftest.WRITES.clear()  # the guard recorded it; this test expected that


def test_cli_help_exits_cleanly(capsys):
    with pytest.raises(SystemExit) as info:
        main(["--help"])
    assert info.value.code == 0
    assert "specwalk" in capsys.readouterr().out


# J01 (#56): every guarded operation, against a temporary stand-in root; the real repo folders
# are never touched. Files are made before the root is guarded.
@pytest.fixture
def standin(tmp_path, monkeypatch):
    root, outside = tmp_path / "standin", tmp_path / "outside"
    (root / "dir").mkdir(parents=True)
    (root / "tree" / "sub").mkdir(parents=True)
    (root / "file").write_bytes(b"x")
    outside.mkdir()
    (outside / "file").write_bytes(b"x")
    (outside / "dir").mkdir()
    (outside / "tree" / "sub").mkdir(parents=True)
    (outside / "src").mkdir()
    (outside / "src" / "file").write_bytes(b"x")  # a real source for the outside control
    monkeypatch.setattr(conftest, "GUARDED", [root])
    yield root, outside
    conftest.WRITES.clear()  # these tests expect the guard to record; the fixture's own check
    # is exercised by test_a_swallowed_guard_error_still_fails_teardown


OPERATIONS = {
    "open-write": lambda r, o: (r / "file").open("ab").close(),
    "mkdir": lambda r, o: os.mkdir(r / "new"),
    "rename-into": lambda r, o: os.rename(o / "file", r / "moved"),
    "rename-out-of": lambda r, o: os.rename(r / "file", o / "moved"),
    "replace-into": lambda r, o: os.replace(o / "file", r / "moved"),  # the os.rename event
    "remove": lambda r, o: os.remove(r / "file"),
    "rmdir": lambda r, o: os.rmdir(r / "dir"),
    "rmtree": lambda r, o: shutil.rmtree(r / "tree"),
    "truncate": lambda r, o: os.truncate(r / "file", 0),
    "link": lambda r, o: os.link(o / "file", r / "hard"),
    "symlink": lambda r, o: os.symlink(o / "file", r / "soft"),  # audited before the OS call
}


@pytest.mark.parametrize("operation", sorted(OPERATIONS))
def test_every_guarded_operation_under_a_guarded_root_fails_and_is_recorded(standin, operation):
    root, outside = standin
    with pytest.raises(AssertionError, match="repo's data/, manifests/ or runs/"):
        OPERATIONS[operation](root, outside)
    assert conftest.WRITES and all(Path(w).is_relative_to(root) for w in conftest.WRITES)
    assert (root / "file").read_bytes() == b"x" and (root / "dir").is_dir()  # nothing changed


@pytest.mark.parametrize("operation", sorted(OPERATIONS))
def test_the_same_operation_outside_the_guarded_root_passes(standin, operation):
    root, outside = standin
    try:
        OPERATIONS[operation](outside, outside / "src")
    except OSError:  # symlinks need a privilege on Windows; the guard did not fire
        if operation != "symlink":
            raise
    assert conftest.WRITES == []


def test_a_swallowed_guard_error_still_fails_teardown(standin):
    root, _ = standin
    try:
        os.mkdir(root / "new")
    except AssertionError:
        pass  # code under test swallowed the guard's error
    with pytest.raises(AssertionError, match="repo's data/, manifests/ or runs/"):
        conftest._assert_no_writes()


# Agent deny rules (#56, ADR 0039). Shell rules match command text only: a convenience barrier,
# not an OS boundary. This checks the configuration, not its enforcement.
SETTINGS = REPO_ROOT / ".claude" / "settings.json"
DENIED = [
    "Read(./.env)",
    "Read(./.env.*)",
    "Read(./**/.env)",
    "Read(./**/.env.*)",
    "Read(./models/**)",
    "Read(./data/raw/**)",
    *(
        f"{tool}({pattern})"
        for tool in ("Bash", "PowerShell")
        for pattern in ("*/.env*", "* .env*", "*\\.env*", "*models/*", "*models\\*")
    ),
]


@pytest.mark.parametrize("rule", DENIED)
def test_the_agent_settings_deny_environment_files_models_and_raw_data(rule):
    import json

    assert rule in json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]["deny"]
