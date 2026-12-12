"""The source gate (ADR 0041): before the seal, agent and RAG runs read synthetic fixtures, the
frozen corpus and, through `read_demo_text` alone, the owner's `demo/` folder (ADR 0052). Every
agent and RAG loader reads through this module; anything else is refused before a file is
opened."""

import hashlib
import json
import os
import re
import stat
import subprocess
from enum import StrEnum
from pathlib import Path

from specwalk.corpus import COMMIT_ID, PINNED_SHA
from specwalk.paths import REPO_ROOT

# Module attributes, read at call time so tests can point them into a temporary folder.
DATA_DIR = REPO_ROOT / "data"
FORBIDDEN_DIRS = (REPO_ROOT / "sealed", REPO_ROOT / "holdout")
FORBIDDEN_SUFFIXES = frozenset({".age", ".key"})
SYNTHETIC_DIR = REPO_ROOT / "tests" / "fixtures" / "synthetic"
DEMO_DIR = REPO_ROOT / "demo"  # the owner's request, written from the docs; `read_demo_text` only
CORPUS_DIR = REPO_ROOT / "corpus"  # gitignored: the docs are fetched, never vendored (ADR 0006)
CORPUS_SHA = PINNED_SHA
# shortcut: the lean variant holds the hand-written usage docs only; the generated reference
# docs of pre-registration section 4 are #96, due before the P0.5 gate.
CORPUS_PREFIX = "docs/usage/"
CORPUS_VARIANT = "usage-md"
_SYNTHETIC_ID = re.compile(r"syn-[a-z0-9-]+")


class Source(StrEnum):
    SYNTHETIC = "synthetic"
    FROZEN_CORPUS = "frozen_corpus"


class Reason(StrEnum):
    FORBIDDEN = "source_forbidden"  # data/, sealed/, holdout/, a key or an encrypted file
    UNKNOWN = "source_unknown"  # outside both allowed roots
    SOURCE_UNREADABLE = (
        "source_unreadable"  # can't be checked or read: missing, a folder, no access
    )
    HARD_LINKED = "source_hard_linked"  # a file with a second name, maybe one under data/
    CORPUS_VIA_GIT_ONLY = "corpus_read_via_git_only"  # corpus text comes from read_corpus alone
    NOT_SYNTHETIC = "record_not_synthetic"  # a record without the marker or a syn- ID
    MALFORMED_RECORD = "record_malformed"
    NOT_UTF8 = "source_not_utf8"  # a synthetic file; a corpus blob is CORPUS_NOT_UTF8
    NOT_A_COMMIT_ID = "corpus_not_a_commit_id"
    CORPUS_EXISTS = "corpus_exists"
    CORPUS_BUILD_GIT_FAILED = "corpus_build_git_failed"  # a git step of the build failed
    CORPUS_SHA_MISMATCH = "corpus_sha_mismatch"  # the fetch returned another commit
    CORPUS_OBJECT_MISMATCH = "corpus_object_mismatch"  # the object store returned another blob
    CORPUS_CLEANUP_FAILED = "corpus_cleanup_failed"  # a leftover partial build can't be removed
    CORPUS_MISSING = "corpus_missing"  # no repository folder
    CORPUS_COMMIT_ABSENT = "corpus_commit_absent"  # a repository without the pinned commit
    CORPUS_UNSUPPORTED_ENTRY = "corpus_unsupported_entry"  # a markdown path that is not a file
    CORPUS_EMPTY = "corpus_empty"  # no markdown blob under the prefix
    CORPUS_GIT_FAILED = "corpus_git_failed"  # a git call on an existing corpus failed
    CORPUS_MALFORMED = "corpus_malformed"  # git output of an unexpected shape
    CORPUS_HAS_REMOTE = "corpus_has_remote"  # a remote could serve a lazy fetch
    CORPUS_BLOB_MISSING = "corpus_blob_missing"  # git answered "missing"
    CORPUS_NOT_UTF8 = "corpus_not_utf8"


class _GateError(Exception):
    """The message is the fixed reason code, never the path or the text."""

    def __init__(self, reason: Reason):
        super().__init__(reason.value)
        self.reason = reason


class SourceRefused(_GateError):
    """A gate rule judged the source and said no."""


class SourceAborted(_GateError):
    """The source was incomplete or malformed, so no rule could be applied (decision rule 1)."""


def _inside(path: Path, roots: tuple[Path, ...]) -> bool:
    return any(path.is_relative_to(root) for root in roots)  # case-insensitive on Windows


def _real(path: Path) -> Path:
    return Path(os.path.realpath(path))  # follows symlinks and junctions; opens no file


def _admit(
    path: str | os.PathLike, roots: tuple[tuple[Source | None, Path], ...] | None = None
) -> tuple[Source | None, Path]:
    """The source and the resolved path to read; checked lexically first, then resolved.
    `roots` defaults to the synthetic and corpus roots; the demo reader passes its own."""
    lexical = Path(os.path.abspath(path))
    forbidden = (DATA_DIR, *FORBIDDEN_DIRS)

    def check(candidate: Path, roots: tuple[Path, ...]) -> None:
        if candidate.suffix.lower() in FORBIDDEN_SUFFIXES or _inside(candidate, roots):
            raise SourceRefused(Reason.FORBIDDEN)

    check(lexical, forbidden)  # before any resolving: a path naming data/ is never touched
    real = _real(lexical)
    check(real, tuple(map(_real, forbidden)))
    for source, root in roots or (
        (Source.SYNTHETIC, SYNTHETIC_DIR),
        (Source.FROZEN_CORPUS, CORPUS_DIR / CORPUS_SHA),
    ):
        if _inside(lexical, (root,)) and _inside(real, (_real(root),)):
            try:
                info = os.stat(real)
            except FileNotFoundError:
                info = None  # nothing to link; a read fails on its own
            except OSError:
                raise SourceAborted(Reason.SOURCE_UNREADABLE) from None
            # realpath doesn't resolve hard links; a second name may sit under data/
            if info is not None and stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                raise SourceRefused(Reason.HARD_LINKED)
            return source, real
    raise SourceRefused(Reason.UNKNOWN)


def admit(path: str | os.PathLike) -> Source:
    """Which allowed source `path` belongs to; refuses anything else without opening it."""
    source = _admit(path)[0]
    assert source is not None
    return source


def _text(real: Path) -> str:
    try:
        return real.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise SourceAborted(Reason.NOT_UTF8) from None
    except OSError:  # missing, a folder, no permission: the message would name the path
        raise SourceAborted(Reason.SOURCE_UNREADABLE) from None


def read_text(path: str | os.PathLike) -> str:
    """A synthetic file's text. Corpus text comes from `read_corpus`, never from the folder."""
    source, real = _admit(path)
    if source is not Source.SYNTHETIC:
        raise SourceRefused(Reason.CORPUS_VIA_GIT_ONLY)
    return _text(real)


def read_demo_text(path: str | os.PathLike) -> str:
    """The owner's request: a markdown file under `demo/`, through the same forbidden-folder,
    key-file and hard-link checks. Any other path is `source_unknown`; `demo/` is not a `Source`."""
    _, real = _admit(path, ((None, DEMO_DIR),))
    if real.suffix.lower() != ".md":
        raise SourceRefused(Reason.UNKNOWN)
    return _text(real)


def read_records(path: str | os.PathLike) -> list[dict]:
    """Synthetic JSONL records; each must carry `"synthetic": true` and a `syn-` ID."""
    source, real = _admit(path)
    if source is not Source.SYNTHETIC:
        raise SourceRefused(Reason.CORPUS_VIA_GIT_ONLY)
    records = []
    for line in read_text(real).splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            raise SourceAborted(Reason.MALFORMED_RECORD) from None  # the error quotes the text
        if not (
            isinstance(record, dict)
            and record.get("synthetic") is True
            and isinstance(record.get("id"), str)
            and _SYNTHETIC_ID.fullmatch(record["id"])
        ):
            raise SourceRefused(Reason.NOT_SYNTHETIC)
        records.append(record)
    return records


def git_env() -> dict[str, str]:
    """The environment without inherited GIT_* variables (GIT_DIR, GIT_WORK_TREE and the like)."""
    kept = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    return {**kept, "GIT_NO_REPLACE_OBJECTS": "1"}  # a replace ref would rebind the pinned ID


def git_offline(git_dir: Path, *args: str, stdin: bytes | None = None) -> bytes:
    """Raw stdout of git on exactly `git_dir`, never a parent repository, and never fetching.

    Git before 2.45 ignores GIT_NO_LAZY_FETCH, so `read_corpus` also refuses any remote.
    """
    env = {**git_env(), "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"}  # no lazy fetch
    result = subprocess.run(
        ["git", f"--git-dir={git_dir}", *args],
        input=stdin,
        env=env,
        capture_output=True,
        check=True,
    )
    return result.stdout


def read_corpus() -> dict[str, str]:
    """Markdown under CORPUS_PREFIX at CORPUS_SHA, by path, read from git objects only.

    The commit ID binds every blob, so nothing later than the pinned commit can enter, and an
    edit to the working tree is never read.
    """
    if not re.fullmatch(COMMIT_ID, CORPUS_SHA):
        raise SourceRefused(Reason.NOT_A_COMMIT_ID)
    _, root = _admit(CORPUS_DIR / CORPUS_SHA)
    git_dir = root / ".git"
    if not git_dir.is_dir():
        raise SourceAborted(Reason.CORPUS_MISSING)

    def git(*args: str, stdin: bytes | None = None) -> bytes:
        try:
            return git_offline(git_dir, *args, stdin=stdin)
        except (subprocess.CalledProcessError, OSError):
            raise SourceAborted(Reason.CORPUS_GIT_FAILED) from None

    if git("remote").strip():  # first: a lookup of a missing object could lazy-fetch
        raise SourceRefused(Reason.CORPUS_HAS_REMOTE)
    try:
        git_offline(git_dir, "cat-file", "-e", f"{CORPUS_SHA}^{{commit}}")
    except subprocess.CalledProcessError:
        raise SourceAborted(Reason.CORPUS_COMMIT_ABSENT) from None
    except OSError:
        raise SourceAborted(Reason.CORPUS_GIT_FAILED) from None
    listing = git("ls-tree", "-r", "-z", "--full-tree", CORPUS_SHA)
    wanted = []  # (path, blob id)
    try:
        for entry in listing.split(b"\0"):
            if not entry:
                continue
            meta, path = entry.decode("utf-8").split("\t", 1)
            mode, kind, oid = meta.split()
            if kind == "blob" and path.startswith(CORPUS_PREFIX) and path.endswith(".md"):
                if mode not in ("100644", "100755"):  # a symlink would be read as markdown
                    raise SourceAborted(Reason.CORPUS_UNSUPPORTED_ENTRY)
                wanted.append((path, oid))
    except ValueError:  # includes UnicodeDecodeError; the message may quote a path
        raise SourceAborted(Reason.CORPUS_MALFORMED) from None
    if not wanted:
        raise SourceAborted(Reason.CORPUS_EMPTY)  # no independent expected count exists (ADR 0044)
    batch = git("cat-file", "--batch", stdin=b"".join(f"{oid}\n".encode() for _, oid in wanted))
    files, at = {}, 0
    try:
        for path, oid in wanted:
            end = batch.index(b"\n", at)
            header = batch[at:end].split()
            if header[1:] == [b"missing"]:  # a blob the build never fetched
                raise SourceAborted(Reason.CORPUS_BLOB_MISSING)
            if len(header) != 3 or header[1] != b"blob":
                raise SourceAborted(Reason.CORPUS_MALFORMED)
            size = int(header[2])
            content = batch[end + 1 : end + 1 + size]
            if len(content) != size or batch[end + 1 + size : end + 2 + size] != b"\n":
                raise SourceAborted(Reason.CORPUS_MALFORMED)  # truncated or misframed output
            digest = hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()  # noqa: S324
            if header[0] != oid.encode() or digest != oid:
                raise SourceAborted(Reason.CORPUS_OBJECT_MISMATCH)  # the ID binds the bytes
            try:
                files[path] = content.decode("utf-8")
            except UnicodeDecodeError:
                raise SourceAborted(Reason.CORPUS_NOT_UTF8) from None
            at = end + 1 + size + 1
    except (ValueError, IndexError):
        raise SourceAborted(Reason.CORPUS_MALFORMED) from None
    if at != len(batch):
        raise SourceAborted(Reason.CORPUS_MALFORMED)
    return files
