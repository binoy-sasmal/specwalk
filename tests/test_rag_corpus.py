"""The frozen corpus: fetched as one commit by its SHA, then read offline from git objects only."""

import hashlib
import os
import stat
import subprocess
from pathlib import Path

import pytest
from conftest import assert_no_sentinel
from support_llm import fake_generator

from specwalk.rag import __main__ as entry
from specwalk.rag import corpus_build, prompts, sources
from specwalk.rag.config import frozen_corpus, parse_config
from specwalk.rag.corpus_build import build_corpus
from specwalk.rag.retrieve import FakeEmbedder, Index
from specwalk.rag.run import fingerprint, run_identity
from specwalk.rag.sources import Reason, SourceAborted, SourceRefused, read_corpus


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=root,
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()


def commit(root: Path, files: dict[str, str], message: str) -> str:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(text.encode("utf-8"))
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def remote(tmp_path):
    """A synthetic upstream: the pinned commit, then a later commit that must never arrive."""
    root = tmp_path / "upstream"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "core.autocrlf", "false")
    git(root, "config", "uploadpack.allowFilter", "true")
    git(root, "config", "uploadpack.allowAnySHA1InWant", "true")
    earlier = commit(root, {"docs/usage/a.md": "# Older\n"}, "earlier")
    pinned = commit(
        root,
        {
            "docs/usage/a.md": "# Alpha\n\nInvented text.\n",
            "docs/usage/sub/b.md": "# Beta\n",
            "docs/usage/notes.txt": "not markdown\n",
            "docs/other/c.md": "# Outside the usage docs\n",
            "lib/readme.md": "# A module readme\n",
        },
        "pinned",
    )
    later = commit(root, {"docs/usage/later.md": "# Written after the cutoff\n"}, "later")
    return root, pinned, later, earlier


@pytest.fixture
def corpus_dir(tmp_path, monkeypatch, remote):
    folder = tmp_path / "corpus"
    monkeypatch.setattr(sources, "CORPUS_DIR", folder)
    monkeypatch.setattr(sources, "CORPUS_SHA", remote[1])
    return folder


def test_build_fetches_only_the_pinned_commit(remote, corpus_dir):
    upstream, pinned, later, earlier = remote
    dest = build_corpus(upstream.as_uri())

    assert dest == corpus_dir / pinned
    assert read_corpus() == {
        "docs/usage/a.md": "# Alpha\n\nInvented text.\n",
        "docs/usage/sub/b.md": "# Beta\n",
    }
    assert git(dest, "rev-list", "--all").split() == [pinned]  # no history
    assert (
        subprocess.run(["git", "cat-file", "-e", earlier], cwd=dest, capture_output=True).returncode
        != 0
    )  # the parent commit never arrived
    assert git(dest, "remote") == ""  # no promisor left to fetch from later
    for missing in (later, git(upstream, "rev-parse", f"{pinned}:lib/readme.md")):
        result = subprocess.run(["git", "cat-file", "-e", missing], cwd=dest, capture_output=True)
        assert result.returncode != 0
    assert not list(corpus_dir.glob(".*"))  # no partial folder left behind


def test_an_existing_corpus_is_refused(remote, corpus_dir):
    (corpus_dir / remote[1]).mkdir(parents=True)
    with pytest.raises(SourceRefused) as caught:
        build_corpus(remote[0].as_uri())
    assert caught.value.reason is Reason.CORPUS_EXISTS


def test_a_commit_absent_upstream_aborts_and_leaves_nothing(remote, corpus_dir, monkeypatch):
    monkeypatch.setattr(sources, "CORPUS_SHA", "0" * 40)
    with pytest.raises(SourceAborted) as caught:
        build_corpus(remote[0].as_uri())
    assert caught.value.reason is Reason.CORPUS_BUILD_GIT_FAILED
    assert not corpus_dir.exists() or not any(corpus_dir.iterdir())


@pytest.mark.parametrize("sha", ["main", "6f9411c", "A" * 40])
def test_only_a_full_commit_id_is_fetched(remote, corpus_dir, monkeypatch, sha):
    monkeypatch.setattr(sources, "CORPUS_SHA", sha)
    with pytest.raises(SourceRefused) as caught:
        build_corpus(remote[0].as_uri())
    assert caught.value.reason is Reason.NOT_A_COMMIT_ID


def test_the_build_targets_the_pinned_renovate_commit():
    assert corpus_build.RENOVATE == "https://github.com/renovatebot/renovate.git"
    assert sources.CORPUS_SHA == "6f9411c7d48238544861baca9b6b484d73899b39"
    assert sources.CORPUS_PREFIX == "docs/usage/"


def test_the_reader_never_fetches_a_missing_blob(remote, corpus_dir, monkeypatch):
    build_corpus(remote[0].as_uri())
    monkeypatch.setattr(sources, "CORPUS_PREFIX", "")  # now lib/readme.md is wanted, never fetched
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_BLOB_MISSING


def test_the_reader_refuses_a_corpus_with_a_remote(remote, corpus_dir):
    dest = build_corpus(remote[0].as_uri())
    git(dest, "remote", "add", "origin", remote[0].as_uri())
    with pytest.raises(SourceRefused) as caught:  # a rule judged complete data
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_HAS_REMOTE


def test_a_missing_corpus_aborts(corpus_dir):
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_MISSING


def test_a_commit_absent_from_the_corpus_has_its_own_reason(remote, corpus_dir, monkeypatch):
    build_corpus(remote[0].as_uri())
    (corpus_dir / remote[1]).rename(corpus_dir / remote[2])  # a repository without that commit
    monkeypatch.setattr(sources, "CORPUS_SHA", remote[2])
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_COMMIT_ABSENT


def test_a_corpus_folder_without_its_own_repository_never_reads_the_parent(
    remote, corpus_dir, tmp_path
):
    git(tmp_path, "init", "-q")  # a parent repository the reader must not fall back to
    (corpus_dir / remote[1]).mkdir(parents=True)
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_MISSING


def test_the_reader_reads_git_objects_not_the_working_tree(remote, corpus_dir):
    dest = build_corpus(remote[0].as_uri())
    (dest / "docs" / "usage" / "a.md").write_text("# Edited after the build\n", encoding="utf-8")
    assert read_corpus()["docs/usage/a.md"] == "# Alpha\n\nInvented text.\n"


def test_tests_can_never_reach_the_real_remote(corpus_dir):
    with pytest.raises(SourceAborted) as caught:
        build_corpus()
    assert caught.value.reason is Reason.CORPUS_BUILD_GIT_FAILED


def test_the_entry_point_prints_the_commit_and_a_count(remote, corpus_dir, monkeypatch, capsys):
    monkeypatch.setattr(corpus_build, "REMOTE", remote[0].as_uri())
    assert entry.main(["corpus-build"]) == 0
    assert capsys.readouterr().out == f"corpus {remote[1]} variant usage-md markdown files 2\n"
    assert entry.main(["corpus-build"]) == 1
    assert capsys.readouterr().err == "refused: corpus_exists\n"


def test_a_stale_read_only_partial_build_is_cleaned_up(remote, corpus_dir):
    stale = corpus_dir / f".{remote[1]}.partial" / ".git" / "objects" / "pack"
    stale.mkdir(parents=True)
    pack = stale / "pack-x.pack"
    pack.write_bytes(b"x")
    pack.chmod(stat.S_IREAD)  # git's object files are read-only; rmtree skips them on Windows
    dest = build_corpus(remote[0].as_uri())
    assert dest.is_dir()
    assert not list(corpus_dir.glob(".*"))


def test_a_leftover_that_cannot_be_removed_aborts_with_a_reason(remote, corpus_dir, monkeypatch):
    (corpus_dir / f".{remote[1]}.partial").mkdir(parents=True)
    monkeypatch.setattr(corpus_build.shutil, "rmtree", lambda *a, **k: None)
    with pytest.raises(SourceAborted) as caught:
        build_corpus(remote[0].as_uri())
    assert caught.value.reason is Reason.CORPUS_CLEANUP_FAILED


def test_an_empty_corpus_aborts_instead_of_returning_nothing(remote, corpus_dir, monkeypatch):
    build_corpus(remote[0].as_uri())
    monkeypatch.setattr(sources, "CORPUS_PREFIX", "docs/nothing-here/")
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_EMPTY


def test_the_entry_point_fails_when_the_corpus_is_empty(remote, corpus_dir, monkeypatch, capsys):
    monkeypatch.setattr(corpus_build, "REMOTE", remote[0].as_uri())
    monkeypatch.setattr(sources, "CORPUS_PREFIX", "docs/nothing-here/")
    assert entry.main(["corpus-build"]) == 1
    assert capsys.readouterr().err == "aborted: corpus_empty\n"


def test_a_failing_later_git_call_is_an_abort_not_a_raw_error(remote, corpus_dir, monkeypatch):
    build_corpus(remote[0].as_uri())
    real = sources.git_offline

    def failing(git_dir, *args, **kwargs):
        if args[0] == "ls-tree":
            raise subprocess.CalledProcessError(128, "git")
        return real(git_dir, *args, **kwargs)

    monkeypatch.setattr(sources, "git_offline", failing)
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_GIT_FAILED


@pytest.mark.parametrize("command, output", [("ls-tree", b"no-tab-here\0"), ("cat-file", b"")])
def test_a_malformed_listing_or_batch_is_an_abort(remote, corpus_dir, monkeypatch, command, output):
    build_corpus(remote[0].as_uri())
    real = sources.git_offline

    def broken(git_dir, *args, **kwargs):
        if args[0] == command and (command == "ls-tree" or "--batch" in args):
            return output
        return real(git_dir, *args, **kwargs)

    monkeypatch.setattr(sources, "git_offline", broken)
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_MALFORMED


def test_a_path_that_is_not_utf8_is_an_abort(remote, corpus_dir, monkeypatch):
    build_corpus(remote[0].as_uri())
    real = sources.git_offline

    def broken(git_dir, *args, **kwargs):
        if args[0] == "ls-tree":
            return b"100644 blob " + b"a" * 40 + b"\tdocs/usage/\xff.md\0"
        return real(git_dir, *args, **kwargs)

    monkeypatch.setattr(sources, "git_offline", broken)
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_MALFORMED


def test_inherited_git_variables_never_redirect_the_build(
    remote, corpus_dir, monkeypatch, tmp_path
):
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    git(decoy, "init", "-q")
    monkeypatch.setenv("GIT_DIR", str(decoy / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(decoy))
    monkeypatch.setenv("GIT_INDEX_FILE", str(decoy / ".git" / "index"))
    dest = build_corpus(remote[0].as_uri())
    assert sorted(read_corpus()) == ["docs/usage/a.md", "docs/usage/sub/b.md"]
    assert (dest / ".git").is_dir()
    assert git(decoy, "remote") == ""  # the decoy kept no remote and no sparse settings
    assert not (decoy / ".git" / "FETCH_HEAD").exists()


def blob_oid(content: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()  # noqa: S324


def fake_tree(monkeypatch, entries, *, trailing: bytes = b""):
    """Serve a made-up listing and batch. Each entry: (path, mode, oid content, served content)."""
    real = sources.git_offline
    listing = b"".join(
        f"{mode} blob {blob_oid(oid_of)}\t{path}\0".encode() for path, mode, oid_of, _ in entries
    )
    batch = b"".join(
        f"{blob_oid(oid_of)} blob {len(served)}\n".encode() + served + b"\n"
        for _, _, oid_of, served in entries
    )

    def fake(git_dir, *args, **kwargs):
        if args[0] == "ls-tree":
            return listing
        if args[0] == "cat-file" and "--batch" in args:
            return batch + trailing
        return real(git_dir, *args, **kwargs)

    monkeypatch.setattr(sources, "git_offline", fake)


GOOD = b"# Fine\n"
PATH = "docs/usage/x.md"


def test_a_faked_good_batch_is_read(remote, corpus_dir, monkeypatch):  # negative control
    build_corpus(remote[0].as_uri())
    fake_tree(monkeypatch, [(PATH, "100644", GOOD, GOOD)])
    assert read_corpus() == {PATH: GOOD.decode()}


def test_a_blob_that_does_not_hash_to_its_id_is_an_object_mismatch(remote, corpus_dir, monkeypatch):
    build_corpus(remote[0].as_uri())
    fake_tree(monkeypatch, [(PATH, "100644", GOOD, b"# Fine?\n")])  # same header oid, other bytes
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_OBJECT_MISMATCH


def test_the_fingerprint_records_the_corpus_file_count(remote, corpus_dir, monkeypatch):
    _, pinned, later, _ = remote
    build_corpus(remote[0].as_uri())
    corpus = frozen_corpus()
    assert corpus.identity.file_count == 2 == len(read_corpus())
    assert (corpus.identity.sha, corpus.identity.variant) == (pinned, "usage-md")
    cfg = parse_config(
        {"max_chars": 800, "retrieval_top_k": 3, "bm25_weight": 1, "dense_weight": 1}
    )
    args = (fake_generator(), prompts.RAG)
    first = fingerprint(run_identity(Index.build(corpus, cfg, FakeEmbedder()), *args))
    monkeypatch.setattr(sources, "CORPUS_SHA", later)  # negative control: a third file
    build_corpus(remote[0].as_uri())
    newer = frozen_corpus()
    assert newer.identity.file_count == 3
    second = fingerprint(run_identity(Index.build(newer, cfg, FakeEmbedder()), *args))
    assert first != second


@pytest.mark.parametrize("two", [False, True])
def test_a_truncated_blob_is_malformed_not_a_mismatch(remote, corpus_dir, monkeypatch, two):
    build_corpus(remote[0].as_uri())
    second = b"# Next\n"
    entries = [("docs/usage/x.md", GOOD)] + ([("docs/usage/y.md", second)] if two else [])
    listing = b"".join(f"100644 blob {blob_oid(c)}\t{p}\0".encode() for p, c in entries)
    # the first header claims 7 bytes (GOOD's length) but the blob is served truncated to 4
    batch = f"{blob_oid(GOOD)} blob {len(GOOD)}\n".encode() + GOOD[:4] + b"\n"
    if two:
        batch += f"{blob_oid(second)} blob {len(second)}\n".encode() + second + b"\n"
    real = sources.git_offline

    def fake(git_dir, *args, **kwargs):
        if args[0] == "ls-tree":
            return listing
        if args[0] == "cat-file" and "--batch" in args:
            return batch
        return real(git_dir, *args, **kwargs)

    monkeypatch.setattr(sources, "git_offline", fake)
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_MALFORMED


def test_a_non_utf8_blob_aborts_with_its_own_code(remote, corpus_dir, monkeypatch):
    build_corpus(remote[0].as_uri())
    bad = b"\xff\xfe\n"
    fake_tree(monkeypatch, [(PATH, "100644", bad, bad)])
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_NOT_UTF8


def test_trailing_bytes_after_the_last_blob_are_malformed(remote, corpus_dir, monkeypatch):
    build_corpus(remote[0].as_uri())
    fake_tree(monkeypatch, [(PATH, "100644", GOOD, GOOD)], trailing=b"extra")
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_MALFORMED


def test_a_symlink_entry_is_not_read_as_markdown(remote, corpus_dir, monkeypatch):
    build_corpus(remote[0].as_uri())
    fake_tree(monkeypatch, [(PATH, "120000", b"../../x", b"../../x")])
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_UNSUPPORTED_ENTRY


def test_a_reply_that_is_not_a_blob_is_malformed_not_missing(remote, corpus_dir, monkeypatch):
    build_corpus(remote[0].as_uri())
    real = sources.git_offline

    def fake(git_dir, *args, **kwargs):
        out = real(git_dir, *args, **kwargs)
        if args[0] == "cat-file" and "--batch" in args:
            return out.replace(b" blob ", b" tree ", 1)
        return out

    monkeypatch.setattr(sources, "git_offline", fake)
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_MALFORMED


def test_a_sha_mismatch_after_fetch_aborts_and_leaves_no_partial(remote, corpus_dir, monkeypatch):
    real = corpus_build._git

    def fake(work, *args):
        return "f" * 40 if args == ("rev-parse", "FETCH_HEAD") else real(work, *args)

    monkeypatch.setattr(corpus_build, "_git", fake)
    with pytest.raises(SourceAborted) as caught:
        build_corpus(remote[0].as_uri())
    assert caught.value.reason is Reason.CORPUS_SHA_MISMATCH
    assert not list(corpus_dir.glob(".*"))
    assert not (corpus_dir / remote[1]).exists()


def test_a_cleanup_failure_does_not_hide_the_original_reason(remote, corpus_dir, monkeypatch):
    monkeypatch.setattr(corpus_build.shutil, "rmtree", lambda *a, **k: None)  # cleanup can't work
    with pytest.raises(SourceAborted) as caught:
        build_corpus("blocked://nowhere")  # the fetch fails
    assert caught.value.reason is Reason.CORPUS_BUILD_GIT_FAILED


def test_the_remote_is_checked_before_any_object_lookup(remote, corpus_dir, monkeypatch):
    dest = build_corpus(remote[0].as_uri())
    git(dest, "remote", "add", "origin", remote[0].as_uri())
    dest.rename(corpus_dir / remote[2])
    monkeypatch.setattr(sources, "CORPUS_SHA", remote[2])  # a commit this corpus lacks
    with pytest.raises(SourceRefused) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_HAS_REMOTE


def test_replace_refs_never_change_what_is_read(remote, corpus_dir):
    dest = build_corpus(remote[0].as_uri())
    a = git(dest, "rev-parse", f"{remote[1]}:docs/usage/a.md")
    b = git(dest, "rev-parse", f"{remote[1]}:docs/usage/sub/b.md")
    git(dest, "replace", a, b)
    assert read_corpus()["docs/usage/a.md"] == "# Alpha\n\nInvented text.\n"


def test_read_corpus_takes_a_commit_id_only(remote, corpus_dir, monkeypatch):
    monkeypatch.setattr(sources, "CORPUS_SHA", "main")
    with pytest.raises(SourceRefused) as caught:
        read_corpus()
    assert caught.value.reason is Reason.NOT_A_COMMIT_ID


# --- audit A06: each code is raised after its handler, so no `__context__` holds the original ---

SENTINEL = "SENTINEL-a06"


def _plant_status(monkeypatch, command: str):
    real = sources.git_offline

    def failing(git_dir, *args, **kwargs):
        if command in args:
            raise subprocess.CalledProcessError(128, ["git"], stderr=SENTINEL.encode())
        return real(git_dir, *args, **kwargs)

    monkeypatch.setattr(sources, "git_offline", failing)


def _plant_missing_git(monkeypatch, command: str):
    real = sources.git_offline

    def failing(git_dir, *args, **kwargs):
        if command in args:
            raise FileNotFoundError(SENTINEL)
        return real(git_dir, *args, **kwargs)

    monkeypatch.setattr(sources, "git_offline", failing)


def _plant_bad_path(monkeypatch):
    real = sources.git_offline
    bad = b"100644 blob " + b"a" * 40 + b"\tdocs/usage/\xff" + SENTINEL.encode() + b".md\0"

    def broken(git_dir, *args, **kwargs):
        return bad if args[0] == "ls-tree" else real(git_dir, *args, **kwargs)

    monkeypatch.setattr(sources, "git_offline", broken)


_BAD_BLOB = b"\xff" + SENTINEL.encode()
PLANTS = {
    "git remote fails": (lambda m: _plant_status(m, "remote"), Reason.CORPUS_GIT_FAILED),
    "git remote cannot run": (lambda m: _plant_missing_git(m, "remote"), Reason.CORPUS_GIT_FAILED),
    "commit absent": (lambda m: _plant_status(m, "-e"), Reason.CORPUS_COMMIT_ABSENT),
    "commit lookup cannot run": (lambda m: _plant_missing_git(m, "-e"), Reason.CORPUS_GIT_FAILED),
    "path not utf-8": (_plant_bad_path, Reason.CORPUS_MALFORMED),
    "blob not utf-8": (
        lambda m: fake_tree(m, [(PATH, "100644", _BAD_BLOB, _BAD_BLOB)]),
        Reason.CORPUS_NOT_UTF8,
    ),
    "batch misframed": (
        lambda m: fake_tree(m, [(PATH, "100644", GOOD, GOOD)], trailing=b"x"),
        Reason.CORPUS_MALFORMED,
    ),
}


@pytest.mark.parametrize("plant", PLANTS)
def test_a_corpus_abort_leaves_no_context_holding_the_original(
    remote, corpus_dir, monkeypatch, plant
):
    build_corpus(remote[0].as_uri())
    assert read_corpus()  # the control: the same corpus reads when nothing is planted
    install, reason = PLANTS[plant]
    install(monkeypatch)
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    error = caught.value
    assert error.reason is reason
    assert error.__context__ is None and error.__cause__ is None
    assert error.args == (reason.value,)
    assert_no_sentinel(SENTINEL, exc=error)


def test_a_batch_that_cannot_be_framed_leaves_no_context(remote, corpus_dir, monkeypatch):
    build_corpus(remote[0].as_uri())
    real = sources.git_offline

    def empty(git_dir, *args, **kwargs):
        return b"" if "--batch" in args else real(git_dir, *args, **kwargs)

    monkeypatch.setattr(sources, "git_offline", empty)  # `batch.index` raises ValueError
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_MALFORMED
    assert caught.value.__context__ is None and caught.value.__cause__ is None


def test_a_failed_build_leaves_no_context_holding_the_stderr(remote, corpus_dir, monkeypatch):
    real = corpus_build._git

    def failing(work, *args):
        raise subprocess.CalledProcessError(128, ["git"], stderr=SENTINEL.encode())

    monkeypatch.setattr(corpus_build, "_git", failing)
    with pytest.raises(SourceAborted) as caught:
        build_corpus(remote[0].as_uri())
    error = caught.value
    assert error.reason is Reason.CORPUS_BUILD_GIT_FAILED
    assert error.__context__ is None and error.__cause__ is None
    assert_no_sentinel(SENTINEL, exc=error)
    assert not list(corpus_dir.glob(".*"))  # the cleanup still ran
    monkeypatch.setattr(corpus_build, "_git", real)
    assert build_corpus(remote[0].as_uri()).is_dir()  # the control: unplanted, it builds


# --- audit A07: a path listed twice is not one file ---


def test_a_duplicate_listing_path_aborts(remote, corpus_dir, monkeypatch):
    build_corpus(remote[0].as_uri())
    real = sources.git_offline
    assert sorted(read_corpus()) == ["docs/usage/a.md", "docs/usage/sub/b.md"]  # the control

    def twice(git_dir, *args, **kwargs):
        out = real(git_dir, *args, **kwargs)
        if args[0] == "ls-tree":
            row = next(r for r in out.split(b"\0") if r.endswith(b"docs/usage/a.md"))
            return out + row + b"\0"  # that row again: two rows, one path
        return out

    monkeypatch.setattr(sources, "git_offline", twice)
    with pytest.raises(SourceAborted) as caught:
        read_corpus()
    assert caught.value.reason is Reason.CORPUS_MALFORMED
