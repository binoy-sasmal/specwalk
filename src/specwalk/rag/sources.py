"""The source gate (ADR 0041): before the seal, agent and RAG runs read synthetic fixtures, the
frozen corpus and the owner's `demo/` folder, which two readers share: `read_demo_text` (a `.md`
request) and `read_demo_records` (exactly `questions.jsonl`), both called only from `cli.py`
(ADR 0052, ADR 0055). Every agent and RAG loader reads through this module; anything else is
refused before a file is opened."""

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
DEMO_REPO = REPO_ROOT  # the repository whose HEAD must hold every demo file (ADR 0057)
CORPUS_DIR = REPO_ROOT / "corpus"  # gitignored: the docs are fetched, never vendored (ADR 0006)
CORPUS_SHA = PINNED_SHA
# shortcut: the lean variant holds the hand-written usage docs only; the generated reference
# docs of pre-registration section 4 are #96, due before the P0.5 gate.
CORPUS_PREFIX = "docs/usage/"
CORPUS_VARIANT = "usage-md"
DEMO_QUESTIONS = "questions.jsonl"  # the one file `read_demo_records` can read
_SYNTHETIC_ID = re.compile(r"syn-[a-z0-9-]+")
_DEMO_ID = re.compile(r"demo-q[0-9]{2}")
# A partial clone's settings: a promisor remote, a remote's partial-clone filter (git 2.44 makes
# that a promisor on its own), or the older repository extension. Duplicated from `worktree.py`,
# which would pull the attempt log into `rag/` (ADR 0061).
_PARTIAL_CLONE = r"^remote\..*\.(promisor|partialclonefilter)$|^extensions\.partialclone$"
_FALSE = (b"false", b"no", b"off", b"0")  # git's spellings of a false boolean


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
    NOT_SYNTHETIC = "record_not_synthetic"  # a marker that is false, or an ID not of syn- form
    NOT_DEMO = "record_not_demo"  # a marker that is false, or an ID not of demo-qNN form
    MALFORMED_RECORD = (
        "record_malformed"  # not JSON, not a dict, or a marker or ID missing/mistyped
    )
    # an existing demo file HEAD doesn't hold as is at this exact path: not tracked there, edited
    # beyond a CRLF save, or reached through a link
    DEMO_NOT_COMMITTED = "demo_not_committed"
    DEMO_GIT_FAILED = "demo_git_failed"  # `config`, `ls-tree` or `cat-file` of the check failed
    # the demo repository is a partial clone or has a promisor remote: its object store can't
    # vouch for HEAD offline, and git before 2.45 would fetch a missing object (ADR 0061)
    DEMO_PARTIAL_CLONE = "demo_partial_clone"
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
            info, unreadable = None, False
            try:
                info = os.stat(real)
            except FileNotFoundError:
                pass  # nothing to link; a read fails on its own
            except OSError:
                unreadable = True
            if unreadable:  # raised outside the handler: the OSError would sit in `__context__`
                raise SourceAborted(Reason.SOURCE_UNREADABLE)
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
    text, failed = "", None
    try:
        text = real.read_text(encoding="utf-8")
    except UnicodeDecodeError:  # `.object` holds the whole file
        failed = Reason.NOT_UTF8
    except OSError:  # missing, a folder, no permission: the message would name the path
        failed = Reason.SOURCE_UNREADABLE
    if failed is not None:  # raised outside the handler, so no `__context__` keeps the original
        raise SourceAborted(failed)
    return text


def _run_git(git_dir: Path, *args: str, stdin: bytes | None = None) -> tuple[bytes, int]:
    """`(stdout, return code)` of `git_offline`; a git that can't run is code -1. Nothing raised
    here, so the caller raises its own code outside any handler."""
    out, code = b"", 0
    try:
        out = git_offline(git_dir, *args, stdin=stdin)
    except subprocess.CalledProcessError as error:
        code = error.returncode or -1
    except OSError:
        code = -1
    return out, code


def _unedited(worktree: bytes, blob: bytes) -> bool:
    """Whether the working tree's bytes are HEAD's blob or only a CRLF save of it (ADR 0060).
    A blob without a CR may come back with every CRLF; a lone CR, a BOM or any other byte may not.
    A blob with a CR must match exactly. This only decides whether the file counts as an edit:
    the text returned is always the blob."""
    return worktree == blob or (b"\r" not in blob and worktree.replace(b"\r\n", b"\n") == blob)


def _linked(info: os.stat_result) -> bool:
    """A symlink, or a Windows junction or other name-surrogate reparse point (not a cloud
    placeholder, which names no other place)."""
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_reparse_tag", 0) & 0x20000000)


def _partial(settings: bytes) -> bool:
    """Whether `git config -z --get-regexp` output (`key\\nvalue\\0` entries) names a partial clone.
    `extensions.partialclone` and any `remote.*.partialclonefilter` count whatever their value; a
    promisor remote counts unless its value is one of git's false spellings, so a bare key (no
    value) and an empty one count too. Alternates don't make a promisor: only the repository's own
    configuration does."""
    for entry in filter(None, settings.split(b"\0")):
        key, _, value = entry.partition(b"\n")
        if not key.endswith(b".promisor") or value.strip().lower() not in _FALSE:
            return True
    return False


def _committed_text(lexical: Path, real: Path) -> str:
    """The text of an existing demo file as HEAD holds it (ADR 0057, ADR 0060): a regular file
    tracked at this exact lexical path, with no link on the way from the repository root, whose
    working-tree bytes are HEAD's blob or a CRLF save of it. The bytes returned are HEAD's blob,
    checked against its ID, never the working tree's. Only `config`, `ls-tree` and `cat-file` run:
    none converts a file, reads the index or runs a command the repository configures. `config`
    comes first and refuses a partial clone, whose `cat-file` could fetch (ADR 0061). A path that is
    missing or not a file stays `source_unreadable`; an existing file HEAD doesn't hold as it is
    is `demo_not_committed`. `real` is the resolved path `_admit` checked: it proves the file
    exists, and never names the HEAD entry."""
    info = None
    try:
        info = os.stat(real)
    except OSError:
        pass
    if info is None or not stat.S_ISREG(info.st_mode):
        raise SourceAborted(Reason.SOURCE_UNREADABLE)
    repo = Path(os.path.abspath(DEMO_REPO))  # not resolved: HEAD is asked about the path chosen
    if not lexical.is_relative_to(repo):
        raise SourceRefused(Reason.DEMO_NOT_COMMITTED)
    relative = lexical.relative_to(repo)
    linked, unreadable = False, False
    for depth in range(1, len(relative.parts) + 1):  # each folder below the root, then the file
        try:
            linked = linked or _linked(os.lstat(repo.joinpath(*relative.parts[:depth])))
        except OSError:  # the message would name the path
            unreadable = True
    if unreadable:
        raise SourceAborted(Reason.SOURCE_UNREADABLE)
    if linked:  # a link could point at another committed file: HEAD would vouch for that one
        raise SourceRefused(Reason.DEMO_NOT_COMMITTED)
    rel, git_dir = relative.as_posix(), repo / ".git"
    # shortcut: the settings could change between this read and `cat-file`; that needs a second
    # writer to the owner's own repository, which is outside the threat model (ADR 0061)
    settings, code = _run_git(git_dir, "config", "-z", "--get-regexp", _PARTIAL_CLONE)
    if code not in (0, 1):  # 1 is "no such key": the usual, healthy answer
        raise SourceAborted(Reason.DEMO_GIT_FAILED)
    if _partial(settings):
        raise SourceAborted(Reason.DEMO_PARTIAL_CLONE)
    # `--literal-pathspecs`: a `*` or `[` in the owner's file name is a name, not a pattern
    listing, code = _run_git(
        git_dir, "--literal-pathspecs", "ls-tree", "-z", "--full-tree", "HEAD", "--", rel
    )
    entries = [entry for entry in listing.split(b"\0") if entry]
    if code or len(entries) > 1:
        raise SourceAborted(Reason.DEMO_GIT_FAILED)
    if not entries:
        raise SourceRefused(Reason.DEMO_NOT_COMMITTED)
    parsed = None
    try:
        meta, tracked = entries[0].decode("utf-8").split("\t", 1)
        parsed = (*meta.split(), tracked)
    except ValueError:  # includes UnicodeDecodeError, whose message may quote the path
        pass
    if parsed is None or len(parsed) != 4 or not re.fullmatch(r"[0-9a-f]{40}", parsed[2]):
        raise SourceAborted(Reason.DEMO_GIT_FAILED)
    mode, kind, oid, tracked = parsed
    if mode not in ("100644", "100755") or kind != "blob" or tracked != rel:
        raise SourceRefused(Reason.DEMO_NOT_COMMITTED)  # a symlink, a folder or another path
    blob, code = _run_git(git_dir, "cat-file", "blob", oid)
    if code or hashlib.sha1(b"blob %d\0" % len(blob) + blob).hexdigest() != oid:  # noqa: S324
        raise SourceAborted(Reason.DEMO_GIT_FAILED)  # the ID binds the bytes
    worktree, unreadable = b"", False
    try:
        worktree = lexical.read_bytes()
    except OSError:  # the message would name the path
        unreadable = True
    if unreadable:
        raise SourceAborted(Reason.SOURCE_UNREADABLE)
    if not _unedited(worktree, blob):
        raise SourceRefused(Reason.DEMO_NOT_COMMITTED)
    text = None
    try:
        text = blob.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if text is None:
        raise SourceAborted(Reason.NOT_UTF8)
    return text


def read_text(path: str | os.PathLike) -> str:
    """A synthetic file's text. Corpus text comes from `read_corpus`, never from the folder."""
    source, real = _admit(path)
    if source is not Source.SYNTHETIC:
        raise SourceRefused(Reason.CORPUS_VIA_GIT_ONLY)
    return _text(real)


def read_demo_text(path: str | os.PathLike) -> str:
    """The owner's request: a markdown file under `demo/`, through the same forbidden-folder,
    key-file and hard-link checks, and only as HEAD holds it (ADR 0057). Any other path is
    `source_unknown`; `demo/` is not a `Source`."""
    _, real = _admit(path, ((None, DEMO_DIR),))
    if real.suffix.lower() != ".md":
        raise SourceRefused(Reason.UNKNOWN)
    return _committed_text(Path(os.path.abspath(path)), real)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate key")  # never shown: the caller maps it to a fixed code
    return dict(pairs)


def _jsonl(text: str, marker: str, id_pattern: re.Pattern[str], refusal: Reason) -> list[dict]:
    """One JSON object per non-blank line, split on LF only (a JSON string may hold U+2028). Each
    must be a dict with `marker: true` and an `id` that fully matches `id_pattern`. A line that
    doesn't parse, nests too deeply or repeats a key, and a record that isn't a dict or whose
    marker isn't a bool or whose `id` isn't a string, is `record_malformed` (the data is
    incomplete: abort). Only a well-typed `false` marker or a wrong-pattern ID is `refusal`. The
    code is raised outside any `except`, so no context could quote the line."""
    records: list[dict] = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        record, bad = None, False
        try:
            record = json.loads(line, object_pairs_hook=_unique_keys)
        except (ValueError, RecursionError):  # JSONDecodeError quotes the text
            bad = True
        if bad:
            raise SourceAborted(Reason.MALFORMED_RECORD)
        if not (
            isinstance(record, dict)
            and isinstance(record.get(marker), bool)
            and isinstance(record.get("id"), str)
        ):
            raise SourceAborted(Reason.MALFORMED_RECORD)  # types first: `false` with `id: 7` aborts
        if record[marker] is not True or not id_pattern.fullmatch(record["id"]):
            raise SourceRefused(refusal)
        records.append(record)
    return records


def read_records(path: str | os.PathLike) -> list[dict]:
    """Synthetic JSONL records; each must carry `"synthetic": true` and a `syn-` ID."""
    source, real = _admit(path)
    if source is not Source.SYNTHETIC:
        raise SourceRefused(Reason.CORPUS_VIA_GIT_ONLY)
    return _jsonl(read_text(real), "synthetic", _SYNTHETIC_ID, Reason.NOT_SYNTHETIC)


def read_demo_records() -> list[dict]:
    """The owner's question set: `demo/questions.jsonl`, each record marked `"demo": true` with a
    `demo-qNN` ID. No path argument, so no other demo file can be read this way; it goes through
    the same forbidden-folder, key-file, hard-link, committed-at-HEAD and UTF-8 checks as
    `read_demo_text`."""
    path = DEMO_DIR / DEMO_QUESTIONS
    _, real = _admit(path, ((None, DEMO_DIR),))
    return _jsonl(
        _committed_text(Path(os.path.abspath(path)), real), "demo", _DEMO_ID, Reason.NOT_DEMO
    )


def git_env() -> dict[str, str]:
    """The environment without inherited GIT_* variables (GIT_DIR, GIT_WORK_TREE and the like)."""
    kept = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    return {**kept, "GIT_NO_REPLACE_OBJECTS": "1"}  # a replace ref would rebind the pinned ID


def git_offline(git_dir: Path, *args: str, stdin: bytes | None = None) -> bytes:
    """Raw stdout of git on exactly `git_dir`, never a parent repository, and never fetching.

    Git before 2.45 ignores GIT_NO_LAZY_FETCH, so `read_corpus` also refuses any remote, and
    `_committed_text` refuses a partial clone.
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
        out, code = _run_git(git_dir, *args, stdin=stdin)
        if code:
            raise SourceAborted(Reason.CORPUS_GIT_FAILED)
        return out

    if git("remote").strip():  # first: a lookup of a missing object could lazy-fetch
        raise SourceRefused(Reason.CORPUS_HAS_REMOTE)
    _, code = _run_git(git_dir, "cat-file", "-e", f"{CORPUS_SHA}^{{commit}}")
    if code:  # -1: git could not run; otherwise it answered that the commit is absent
        raise SourceAborted(Reason.CORPUS_GIT_FAILED if code < 0 else Reason.CORPUS_COMMIT_ABSENT)
    listing = git("ls-tree", "-r", "-z", "--full-tree", CORPUS_SHA)
    wanted = []  # (path, blob id)
    malformed = False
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
        malformed = True
    if malformed:  # raised outside the handler, so `__context__` can't hold the bytes
        raise SourceAborted(Reason.CORPUS_MALFORMED)
    if not wanted:
        raise SourceAborted(Reason.CORPUS_EMPTY)  # no independent expected count exists (ADR 0044)
    batch = git("cat-file", "--batch", stdin=b"".join(f"{oid}\n".encode() for _, oid in wanted))
    files, at = {}, 0
    malformed = False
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
            text = None
            try:
                text = content.decode("utf-8")
            except UnicodeDecodeError:
                pass
            if text is None:
                raise SourceAborted(Reason.CORPUS_NOT_UTF8)
            files[path] = text
            at = end + 1 + size + 1
    except (ValueError, IndexError):
        malformed = True
    # a path listed twice overwrites `files[path]`, so the counts differ (audit A07)
    if malformed or at != len(batch) or len(files) != len(wanted):
        raise SourceAborted(Reason.CORPUS_MALFORMED)
    return files
