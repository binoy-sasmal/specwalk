"""The test harness itself: no real services, ignored data folders, CLI entry point."""

import os
import shutil
import socket
import subprocess
from pathlib import Path

import conftest
import pytest
from support_agents import no_real_embedder  # noqa: F401  (a fixture)
from test_embedder import ModelFolder

from specwalk import cli, embedding, paths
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
        assert conftest.READS == []  # the write guard fired first: the read guard never saw it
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


# Audit A11 (ADR 0057): the network and protected-read guards, and the native ONNX block. Each
# control runs against a stand-in root, so no control ever touches the real sealed/ or data/.
@pytest.fixture
def isolation_standin(tmp_path, monkeypatch):
    root, outside = tmp_path / "checkout", tmp_path / "outside"
    for name in ("data", "models", "sealed", "holdout", "sealedx"):
        (root / name).mkdir(parents=True)
        (root / name / "file.txt").write_bytes(b"x")
    outside.mkdir()
    (outside / "file.txt").write_bytes(b"x")
    (root / "src").mkdir()
    (root / "src" / "file.txt").write_bytes(b"x")
    prefixes = tuple(
        str(root / name).lower() + os.sep for name in ("data", "models", "sealed", "holdout")
    )
    monkeypatch.setattr(conftest, "_PROTECTED_PREFIXES", prefixes)
    yield root, outside
    conftest.NETWORK.clear()  # these tests expect the guards to record; the fixture's own check
    conftest.READS.clear()  # is exercised by the swallowed-error tests below


def test_dns_and_connect_are_blocked_before_any_io(isolation_standin):
    with pytest.raises(AssertionError, match="network in a test"):
        socket.getaddrinfo("x.invalid", 443)
    with pytest.raises(AssertionError, match="network in a test"):
        socket.gethostbyname("x.invalid")
    client = socket.socket()
    try:
        with pytest.raises(AssertionError, match="network in a test"):
            client.connect(("192.0.2.1", 9))
    finally:
        client.close()
    assert conftest.NETWORK == ["socket.getaddrinfo", "socket.gethostbyname", "socket.connect"]


def test_datagram_sends_and_reverse_lookups_are_blocked_before_any_io(isolation_standin):
    # audit A19 (#156): an unconnected UDP socket sends without `connect`
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        with pytest.raises(AssertionError, match="network in a test"):
            udp.sendto(b"x", ("192.0.2.1", 9))
    finally:
        udp.close()
    with pytest.raises(AssertionError, match="network in a test"):
        socket.gethostbyaddr("192.0.2.1")
    with pytest.raises(AssertionError, match="network in a test"):
        socket.getnameinfo(("192.0.2.1", 9), 0)
    assert conftest.NETWORK == ["socket.sendto", "socket.gethostbyaddr", "socket.getnameinfo"]


@pytest.mark.skipif(not hasattr(socket.socket, "sendmsg"), reason="no sendmsg on this platform")
def test_sendmsg_is_blocked(isolation_standin):
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        with pytest.raises(AssertionError, match="network in a test"):
            # an address: the event names it; pyright's Windows stubs have no `sendmsg`
            udp.sendmsg([b"x"], [], 0, ("192.0.2.1", 9))  # pyright: ignore[reportAttributeAccessIssue]
    finally:
        udp.close()
    assert conftest.NETWORK == ["socket.sendmsg"]


def test_a_socket_that_never_connects_is_not_a_network_event(isolation_standin):
    socket.socket().close()  # creating and closing one does no network I/O
    socket.socket(socket.AF_INET, socket.SOCK_DGRAM).close()  # a datagram socket that sends nothing
    assert conftest.NETWORK == []


@pytest.mark.parametrize("name", ["data", "models", "sealed", "holdout"])
def test_a_protected_read_is_blocked_and_recorded(isolation_standin, name):
    root, _ = isolation_standin
    target = root / name / "file.txt"
    with pytest.raises(AssertionError, match="protected path"):
        target.open("rb")
    with pytest.raises(AssertionError, match="protected path"):
        target.read_text(encoding="utf-8")
    with pytest.raises(AssertionError, match="protected path"):
        os.listdir(root / name)
    with pytest.raises(AssertionError, match="protected path"):
        os.scandir(root / name)
    with pytest.raises(AssertionError, match="protected path"):
        list((root / name).glob("*"))
    assert len(conftest.READS) == 5 and all(
        Path(r).is_relative_to(root / name) for r in conftest.READS
    )


def test_the_same_read_outside_is_allowed(isolation_standin):
    root, outside = isolation_standin
    for path in (outside / "file.txt", root / "sealedx" / "file.txt", root / "src" / "file.txt"):
        assert path.read_bytes() == b"x"  # the control: the same call on an unprotected path
    assert os.listdir(outside) == ["file.txt"] and list((root / "sealedx").glob("*"))
    assert conftest.READS == []


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        ".env.local",
        ".ENVbackup",
        ".envrc",
        ".env_old",
        "x.key",
        "x.KEY",
        "y.age",
        "a/b/z.age",
    ],
)
def test_key_age_and_env_files_are_protected_wherever_they_are(isolation_standin, name):
    _, outside = isolation_standin
    target = outside / name
    assert conftest._protected(target)
    with pytest.raises(AssertionError, match="protected path"):
        target.open("rb")  # blocked before the file is looked up: it does not exist
    assert [Path(r).name for r in conftest.READS] == [Path(name).name]


@pytest.mark.parametrize(
    ("relative", "expected"),
    [
        ("sealed/a", True),
        ("sealed", True),
        ("sealedx/a", False),
        ("holdout/q/r.jsonl", True),
        ("data/raw/x", True),
        ("models/m.onnx", True),
        ("src/specwalk/x.py", False),
        ("tests/fixtures/synthetic/q.jsonl", False),
        ("datax/a", False),
        ("envfile", False),
        ("env.local", False),
        ("a.keyring", False),
        ("a.environment", False),
    ],
)
def test_the_protected_path_check_on_the_real_checkout(relative, expected):
    assert conftest._protected(REPO_ROOT / relative) is expected  # pure arithmetic: no I/O


def test_the_protected_path_check_ignores_what_it_cannot_judge():
    assert conftest._protected(None) is False and conftest._protected(3) is False
    assert conftest._protected(str(REPO_ROOT / "sealed" / "a").encode()) is True


@pytest.mark.parametrize(
    "relative",
    [
        "x.KEY",
        "Y.Age",
        ".ENV",
        ".Env.Local",
        ".ENVbackup",
        "SEALED/a",
        "Sealed/a",
        "HOLDOUT",
        "Data/raw/x",
        "MODELS/m",
    ],
)
def test_the_protected_path_check_folds_case_on_every_platform(monkeypatch, relative):
    # POSIX `normcase` is the identity: simulate it, so a Linux CI run is not the first to see this
    monkeypatch.setattr(os.path, "normcase", lambda p: p)
    assert conftest._protected(REPO_ROOT / relative)
    assert not conftest._protected(
        REPO_ROOT / "SEALEDX" / "a"
    )  # the control: folding is not a prefix


def test_the_checkouts_include_the_root_even_without_a_git_entry(tmp_path):
    bare = tmp_path / "a" / "b"
    bare.mkdir(parents=True)
    assert bare in conftest._checkouts(bare)  # the control would drop it if `.git` were required
    (tmp_path / "a" / ".git").mkdir()
    assert conftest._checkouts(bare)[:2] == (bare, tmp_path / "a")  # a parent with `.git` counts
    assert all(c == bare or (c / ".git").exists() for c in conftest._checkouts(bare))


def test_the_guard_always_covers_this_checkout():
    assert REPO_ROOT in conftest._CHECKOUTS  # even if its `.git` is somehow not found
    assert any(
        str(REPO_ROOT / "data").lower() + os.sep == p for p in conftest._PROTECTED_PREFIXES
    ), "the guard's own checkout is missing from its prefixes"


def test_a_swallowed_network_error_still_fails_teardown(isolation_standin):
    try:
        socket.getaddrinfo("x.invalid", 443)
    except AssertionError:
        pass  # code under test swallowed the guard's error
    with pytest.raises(AssertionError, match="network in a test"):
        conftest._assert_no_isolation_breaks()


def test_a_swallowed_protected_read_error_still_fails_teardown(isolation_standin):
    root, _ = isolation_standin
    try:
        (root / "sealed" / "file.txt").open("rb")
    except AssertionError:
        pass
    with pytest.raises(AssertionError, match="protected path"):
        conftest._assert_no_isolation_breaks()


def test_entering_onnx_session_stops_at_native_creation():
    # the real wrapper runs; the bytes never reach the runtime
    with pytest.raises(pytest.fail.Exception, match="created a native ONNX session"):
        embedding._onnx_session(b"not a model")


def test_the_runtime_translation_does_not_swallow_the_native_block():
    folder = ModelFolder()
    with pytest.raises(pytest.fail.Exception, match="created a native ONNX session"):
        embedding.load_embedder(folder.bytes())


def test_the_opt_in_embedder_block_stops_at_entry_with_its_own_message(no_real_embedder):  # noqa: F811
    with pytest.raises(pytest.fail.Exception, match="reached the real ONNX") as caught:
        embedding._onnx_session(b"not a model")
    assert "native" not in str(caught.value)
