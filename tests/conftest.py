import os
import re
import sys
import traceback
from datetime import UTC, datetime
from pathlib import Path

# huggingface_hub reads this when first imported, so set it before anything imports it.
os.environ["HF_HUB_OFFLINE"] = "1"

import onnxruntime  # noqa: E402
import pytest  # noqa: E402

import specwalk.github  # noqa: E402
import specwalk.hub  # noqa: E402
import specwalk.listing  # noqa: E402
import specwalk.llm.adapters.openai_compat  # noqa: E402
import specwalk.paths  # noqa: E402
import specwalk.rag.corpus_build  # noqa: E402
import specwalk.rag.run  # noqa: E402
import specwalk.rag.runner  # noqa: E402
import specwalk.search  # noqa: E402
from specwalk.paths import REPO_ROOT  # noqa: E402

# The repo's real data folders, fixed before any test redirects specwalk.paths.
GUARDED = [REPO_ROOT / "data", REPO_ROOT / "manifests", REPO_ROOT / "runs"]
WRITES: list[str] = []  # guarded paths a test wrote to, even if the code swallowed the error
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
# The path arguments of each guarded audit event (ADR 0039): os.replace raises "os.rename",
# links are checked at their destination, and shutil.rmtree is caught by its own event because
# it deletes through dir_fd with relative names.
_PATH_EVENTS = {
    "os.mkdir": (0,),
    "os.rename": (0, 1),
    "os.remove": (0,),
    "os.rmdir": (0,),
    "os.truncate": (0,),
    "os.link": (1,),
    "os.symlink": (1,),
    "shutil.rmtree": (0,),
}


def _guarded(path: object) -> bool:
    if not isinstance(path, (str, bytes, os.PathLike)):  # an int file descriptor
        return False
    # Pure path arithmetic: no I/O inside an audit hook, and no commonpath across drives.
    full = Path(os.path.abspath(os.fsdecode(path)))
    return any(full.is_relative_to(folder) for folder in GUARDED)


def _write_guard(event: str, args: tuple) -> None:
    """Fails any write under the repo's data/, manifests/ or runs/, without listing any of them.

    shortcut: sees this process's Python file APIs only, not subprocesses; widen it if a test
    ever spawns a writer.
    """
    if event == "open":
        targets = [args[0]] if isinstance(args[2], int) and args[2] & _WRITE_FLAGS else []
    else:
        targets = [args[i] for i in _PATH_EVENTS.get(event, ())]
    hits = [os.fsdecode(t) for t in targets if _guarded(t)]
    if hits:
        WRITES.extend(hits)
        raise AssertionError("a test wrote under the repo's data/, manifests/ or runs/")


sys.addaudithook(_write_guard)  # once per session: an audit hook can't be removed

# Two more guards (ADR 0057, audit A11), registered after `_write_guard`: the first exception wins,
# so a write probe under data/ still gets the write guard's message and `READS` stays empty.
NETWORK: list[str] = []  # network events a test caused, even if the code swallowed the error
READS: list[str] = []  # protected paths a test opened or listed, likewise
_NETWORK_EVENTS = frozenset(
    {
        "socket.getaddrinfo",
        "socket.connect",
        "socket.gethostbyname",
        "socket.sendto",  # an unconnected datagram socket sends without `connect`
        "socket.sendmsg",
        "socket.gethostbyaddr",
        "socket.getnameinfo",
    }
)
_PROTECTED_DIRS = ("data", "models", "sealed", "holdout")


def _checkouts(root: Path) -> tuple[Path, ...]:
    """`root` and every folder above it with a `.git`: a worktree and the main checkout both
    count. `root` always counts, even if its `.git` were not found: the guard must not fail open."""
    return tuple(c for c in (root, *root.parents) if c == root or (c / ".git").exists())


_CHECKOUTS = _checkouts(REPO_ROOT)
# lowercased by hand: POSIX `normcase` is the identity, and a key or env file may be named `X.KEY`
_PROTECTED_PREFIXES = tuple(
    os.path.normcase(str(root / name)).lower() + os.sep
    for root in _CHECKOUTS
    for name in _PROTECTED_DIRS
)


def _protected(path: object) -> bool:
    """A path under a protected folder of any checkout, or named like a key, an age file or by the
    case-folded prefix `.env` (so a backup or a suffix counts too: audit A19, ADR 0060). Pure
    string arithmetic on the path as given (no I/O inside an audit hook).

    shortcut: lexical, so a symlink or junction can get past it; it sees this process's Python
    `open`, `listdir` and `scandir` only (not git or other subprocesses, not `stat` or `exists`,
    not C-level opens such as sqlite3, onnxruntime or tokenizers); `.venv` is not inspected.
    """
    if not isinstance(path, (str, bytes, os.PathLike)):  # an int file descriptor, or None
        return False
    full = os.path.normcase(os.path.abspath(os.fsdecode(path))).lower()  # folded on every platform
    name = os.path.basename(full)
    if name.endswith((".key", ".age")) or name.startswith(".env"):  # the whole `.env*` prefix
        return True
    return (full + os.sep).startswith(_PROTECTED_PREFIXES)


def _isolation_guard(event: str, args: tuple) -> None:
    """Fails any network use and any read of a protected path, before the system call.

    shortcut: asyncio's loopback `socketpair` on Windows connects, so it would trip the network
    guard; nothing uses asyncio today, so let loopback pass if that changes. `socket.bind` and
    `socket.sendfile` are not listed: bind is not outbound, and sendfile needs a connected socket.
    """
    if event in _NETWORK_EVENTS:
        NETWORK.append(event)
        raise AssertionError("network in a test")
    if event in ("open", "os.listdir", "os.scandir") and args and _protected(args[0]):
        READS.append(os.fsdecode(args[0]))
        raise AssertionError("a test read a protected path")


sys.addaudithook(_isolation_guard)


def _assert_no_writes() -> None:
    assert not WRITES, "a test wrote under the repo's data/, manifests/ or runs/"


def _assert_no_isolation_breaks() -> None:
    assert not NETWORK, "network in a test"
    assert not READS, "a test read a protected path"


@pytest.fixture(autouse=True)
def network_and_protected_reads_untouched():
    """Fails a test that used the network or read a protected path, even if the code swallowed
    the guard's error."""
    NETWORK.clear()
    READS.clear()
    yield
    _assert_no_isolation_breaks()


@pytest.fixture(autouse=True)
def repo_data_untouched():
    """Fails a test that wrote under the repo's data folders, even if the code caught the error."""
    WRITES.clear()
    yield
    _assert_no_writes()


@pytest.fixture(autouse=True)
def isolated_data_paths(monkeypatch, tmp_path):
    """Every data folder points into the test's folder; code reads specwalk.paths at call time."""
    root = tmp_path / "isolated"
    monkeypatch.setattr(specwalk.paths, "RAW_DIR", root / "data" / "raw")
    monkeypatch.setattr(specwalk.paths, "ERRORS_DIR", root / "data" / "raw" / "errors")
    monkeypatch.setattr(specwalk.paths, "MODELS_DIR", root / "models")
    monkeypatch.setattr(specwalk.paths, "MANIFESTS_DIR", root / "manifests")
    monkeypatch.setattr(specwalk.rag.run, "RUNS_DIR", root / "runs")


CUTOFF = datetime(2026, 6, 1, tzinfo=UTC)
_CREATED = re.compile(r"created:(\S+)\.\.(\S+)")


def search_bounds(query: str) -> tuple[datetime, datetime]:
    """The one inclusive `created:` range of a search string, as aware datetimes."""
    ranges = _CREATED.findall(query)
    assert len(ranges) == 1, "a search must carry exactly one created: range"
    start, last = (datetime.fromisoformat(bound) for bound in ranges[0])
    assert start.utcoffset() is not None and last.utcoffset() is not None, "naive search bound"
    return start, last


def assert_search_before_cutoff(query: str) -> None:
    start, last = search_bounds(query)
    assert start < CUTOFF and last < CUTOFF, "a search bound reaches the cutoff"


@pytest.fixture(autouse=True)
def no_search_reaches_the_cutoff(monkeypatch):
    """After every test, no recorded search request has a date bound at or after the cutoff."""
    fakes: list[specwalk.github.FakeGitHub] = []
    init = specwalk.github.FakeGitHub.__init__

    def recording(self, *args, **kwargs):
        init(self, *args, **kwargs)
        fakes.append(self)

    monkeypatch.setattr(specwalk.github.FakeGitHub, "__init__", recording)
    yield
    for fake in fakes:
        for request in fake.requests:
            if request.target == specwalk.search._SEARCH_QUERY:
                assert request.variables is not None
                assert_search_before_cutoff(request.variables["query"])


def _post_cutoff(nodes: object) -> int:
    """Nodes in an array whose createdAt parses to an instant at or after the cutoff."""
    count = 0
    for node in nodes if isinstance(nodes, list) else []:
        created = node.get("createdAt") if isinstance(node, dict) else None
        try:
            moment = datetime.fromisoformat(created) if isinstance(created, str) else None
        except ValueError:
            moment = None
        if moment is not None and moment.utcoffset() is not None and moment >= CUTOFF:
            count += 1
    return count


def _discussion_nodes(response: object) -> object:
    try:
        return response["data"]["repository"]["discussions"]["nodes"]  # type: ignore[index]
    except (KeyError, TypeError):
        return None


def _search_nodes(response: object) -> object:
    try:
        return response["data"]["search"]["nodes"]  # type: ignore[index]
    except (KeyError, TypeError):
        return None


def _nodes(request, response) -> object:
    if request.target == specwalk.search._SEARCH_QUERY:
        return _search_nodes(response)
    return _discussion_nodes(response)


def served_at_or_after_cutoff(fake: specwalk.github.FakeGitHub) -> int:
    """Discussions at or after the cutoff the fake served to a listing, probe or search query."""
    queries = (
        specwalk.listing._LISTING_QUERY,
        specwalk.listing._PROBE_QUERY,
        specwalk.search._SEARCH_QUERY,
    )
    return sum(
        _post_cutoff(_nodes(request, response))
        for request, response in getattr(fake, "served", [])
        if request.target in queries
    )


LISTING_PAGE_LIMIT = 10  # ADR 0034; fixed here so a planted PAGE change is caught


def listing_violations(fake: specwalk.github.FakeGitHub, *, crossing: bool = False) -> list[str]:
    """What the fake's boundary-sensitive traffic broke (ADR 0034), as fixed messages.

    By query kind: listing, probe and search requests are marked `single_attempt`, so they are
    retried only after a failure that carried no data (ADR 0035); a listing or search
    page asks for at most 10; a probe receives createdAt alone, and probes receive at most one
    post-cutoff time per run; a listing or search page receives no post-cutoff discussion unless
    the test crosses on purpose, and never more than 10 in one response.
    """
    listing, probe = specwalk.listing._LISTING_QUERY, specwalk.listing._PROBE_QUERY
    search = specwalk.search._SEARCH_QUERY
    sensitive = (listing, probe, search)
    problems, probed = [], 0
    for request, response in getattr(fake, "served", []):
        if request.target in sensitive and not request.single_attempt:
            problems.append("a boundary-sensitive request is not marked single_attempt")
        nodes = _discussion_nodes(response)
        if request.target == probe:
            fields = (
                [set(n) for n in nodes if isinstance(n, dict)] if isinstance(nodes, list) else []
            )
            if any(f - {"createdAt"} for f in fields):
                problems.append("a probe received more than createdAt")
            probed += _post_cutoff(nodes)
        if request.target == listing:
            if (request.variables or {}).get("first") not in (1, LISTING_PAGE_LIMIT):
                problems.append("a listing page asked for more than allowed")
            post = _post_cutoff(nodes)
            if post > LISTING_PAGE_LIMIT:
                problems.append("a listing response held more than 10 post-cutoff discussions")
            if post and not crossing:
                problems.append("a listing fetch received a post-cutoff discussion")
        if request.target == search:
            if (request.variables or {}).get("first") != LISTING_PAGE_LIMIT:
                problems.append("a search page asked for more than allowed")
            post = _post_cutoff(_search_nodes(response))
            if post > LISTING_PAGE_LIMIT:
                problems.append("a search response held more than 10 post-cutoff discussions")
            if post and not crossing:
                problems.append("a search page received a post-cutoff discussion")
    if probed > 1:
        problems.append("probes received more than one post-cutoff time")
    return problems


@pytest.fixture(autouse=True)
def listing_guard(request, monkeypatch):
    """After every test, no fake's listing traffic broke the ADR 0034 bounds.

    `crosses_cutoff` tests may receive a crossing page (still at most 10); tests marked
    `plants_guard_violation` break the guard on purpose and assert `listing_violations` themselves.
    """
    fakes: list[specwalk.github.FakeGitHub] = []
    serve = specwalk.github.FakeGitHub._serve

    def recording(self, served_request):
        response = serve(self, served_request)
        if all(fake is not self for fake in fakes):  # first use in this test, even if reused
            self.served = []
            fakes.append(self)
        self.served.append((served_request, response))
        return response

    monkeypatch.setattr(specwalk.github.FakeGitHub, "_serve", recording)
    yield
    if request.node.get_closest_marker("plants_guard_violation") is not None:
        return
    crossing = request.node.get_closest_marker("crosses_cutoff") is not None
    for fake in fakes:
        assert listing_violations(fake, crossing=crossing) == []


def _blocked(*args, **kwargs):
    raise AssertionError("real external service called in a test; use the fake")


def _native_blocked(*args, **kwargs):
    # a BaseException: the embedder's `except Exception` around creation must not translate it
    pytest.fail("a test created a native ONNX session")


@pytest.fixture(autouse=True)
def no_real_services(monkeypatch):
    """Real gh, Hugging Face, model API and Renovate git calls fail in every test."""
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(specwalk.github, "_run_gh", _blocked)
    monkeypatch.setattr(specwalk.github, "_sleep", lambda seconds: None)  # no real retry backoff
    monkeypatch.setattr(specwalk.hub, "_hf_download", _blocked)
    monkeypatch.setattr(specwalk.hub, "_hf_files", _blocked)
    monkeypatch.setattr(specwalk.llm.adapters.openai_compat, "_post", _blocked)  # no model API
    monkeypatch.setattr(specwalk.rag.runner, "_sleep", lambda seconds: None)  # no retry backoff
    monkeypatch.setattr(specwalk.rag.corpus_build, "REMOTE", "blocked://renovatebot/renovate")
    # below `embedding._onnx_session`, so a path that skips that wrapper is stopped too
    monkeypatch.setattr(onnxruntime, "InferenceSession", _native_blocked)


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
