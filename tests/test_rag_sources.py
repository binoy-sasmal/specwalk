"""The source gate (ADR 0041): agent and RAG loaders admit only synthetic fixtures and the frozen
corpus, and refuse everything else before any file is opened."""

import ast
import builtins
import json
import os
import pathlib
import sys
from pathlib import Path

import pytest
from conftest import assert_no_sentinel

from specwalk.paths import REPO_ROOT
from specwalk.rag import sources
from specwalk.rag.sources import (
    Reason,
    Source,
    SourceAborted,
    SourceRefused,
    admit,
    read_demo_text,
    read_records,
    read_text,
)

PINNED = "a" * 40
RECORD = {"id": "syn-q900", "synthetic": True, "question": "An invented question?"}


def write_jsonl(path: Path, *records: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


@pytest.fixture
def roots(tmp_path, monkeypatch):
    """Every gate root inside the test folder; the real repo roots stay untouched."""
    root = tmp_path / "repo"
    for name in ("data", "sealed", "holdout", "synthetic", "corpus", "elsewhere", "demo"):
        (root / name).mkdir(parents=True)
    monkeypatch.setattr(sources, "DATA_DIR", root / "data")
    monkeypatch.setattr(sources, "FORBIDDEN_DIRS", (root / "sealed", root / "holdout"))
    monkeypatch.setattr(sources, "SYNTHETIC_DIR", root / "synthetic")
    monkeypatch.setattr(sources, "DEMO_DIR", root / "demo")
    monkeypatch.setattr(sources, "CORPUS_DIR", root / "corpus")
    monkeypatch.setattr(sources, "CORPUS_SHA", PINNED)
    return root


@pytest.fixture
def no_reads(monkeypatch):
    """Any file read fails the test, so a refusal provably comes before the file is opened."""

    def opened(*args, **kwargs):
        raise AssertionError("the gate opened a file before refusing")

    monkeypatch.setattr(builtins, "open", opened)
    monkeypatch.setattr(pathlib.Path, "read_text", opened)
    monkeypatch.setattr(pathlib.Path, "read_bytes", opened)


def refused(call, *args) -> Reason:
    with pytest.raises(SourceRefused) as caught:
        call(*args)
    return caught.value.reason


# --- the real repository's data/ folder, checked lexically (nothing there is touched) ---


@pytest.mark.parametrize("parts", [("data", "x.jsonl"), ("data", "raw", "syn-none.json")])
def test_real_data_folder_is_refused_without_reading(no_reads, parts):
    assert refused(admit, REPO_ROOT.joinpath(*parts)) is Reason.FORBIDDEN
    assert refused(read_records, REPO_ROOT.joinpath(*parts)) is Reason.FORBIDDEN


def test_real_data_folder_in_other_letter_case_is_refused(no_reads):
    path = Path(str(REPO_ROOT).upper()) / "DATA" / "RAW" / "x.json"
    expected = Reason.FORBIDDEN if sys.platform == "win32" else Reason.UNKNOWN
    assert refused(admit, path) is expected


# --- the gate's rules, on roots inside the test folder ---


@pytest.mark.parametrize("sub", [("data", "x.jsonl"), ("data", "raw", "x.jsonl")])
def test_marked_records_under_data_are_refused_before_reading(roots, sub):
    path = write_jsonl(roots.joinpath(*sub), RECORD)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(builtins, "open", lambda *a, **k: pytest.fail("opened"))
        m.setattr(pathlib.Path, "read_text", lambda *a, **k: pytest.fail("opened"))
        assert refused(read_records, path) is Reason.FORBIDDEN


@pytest.mark.parametrize("name", ["sealed", "holdout"])
def test_sealed_and_holdout_are_refused(roots, no_reads, name):
    assert refused(admit, roots / name / "q.jsonl") is Reason.FORBIDDEN


@pytest.mark.parametrize("name", ["q.age", "q.key", "Q.KEY"])
def test_key_and_age_files_are_refused_even_inside_an_allowed_root(roots, no_reads, name):
    assert refused(admit, roots / "synthetic" / name) is Reason.FORBIDDEN


def test_unknown_source_is_refused_even_when_marked(roots):
    path = write_jsonl(roots / "elsewhere" / "q.jsonl", RECORD)
    assert refused(admit, path) is Reason.UNKNOWN
    assert refused(read_records, path) is Reason.UNKNOWN


def test_corpus_at_another_commit_is_unknown(roots):
    assert refused(admit, roots / "corpus" / ("b" * 40) / "x.md") is Reason.UNKNOWN
    assert refused(admit, roots / "corpus" / "x.md") is Reason.UNKNOWN


def test_traversal_out_of_an_allowed_root_is_refused(roots, no_reads):
    synthetic = roots / "synthetic"
    assert refused(admit, synthetic / ".." / "elsewhere" / "q.jsonl") is Reason.UNKNOWN
    assert refused(admit, synthetic / ".." / "data" / "raw" / "q.jsonl") is Reason.FORBIDDEN


def _link(link: Path, target: Path) -> None:
    if sys.platform == "win32":
        import _winapi  # a junction needs no admin rights, unlike a symlink

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def test_link_from_an_allowed_root_into_data_is_refused(roots):
    write_jsonl(roots / "data" / "raw" / "q.jsonl", RECORD)
    _link(roots / "synthetic" / "link", roots / "data" / "raw")
    assert refused(admit, roots / "synthetic" / "link" / "q.jsonl") is Reason.FORBIDDEN
    assert refused(read_records, roots / "synthetic" / "link" / "q.jsonl") is Reason.FORBIDDEN


@pytest.mark.parametrize(
    "record",
    [
        {"id": "syn-q1", "question": "no marker"},
        {"id": "syn-q1", "synthetic": "true"},
        {"id": "syn-q1", "synthetic": 1},
        {"id": "D_kwDOAbc", "synthetic": True},
        {"id": 7, "synthetic": True},
        {"synthetic": True},
        ["not", "an", "object"],
    ],
)
def test_synthetic_records_need_the_marker_and_a_syn_id(roots, record):
    path = write_jsonl(roots / "synthetic" / "q.jsonl", RECORD, record)
    assert refused(read_records, path) is Reason.NOT_SYNTHETIC


def test_malformed_record_aborts_without_quoting_it(roots):
    sentinel = "SENTINEL-9f2a"
    path = write_jsonl(roots / "synthetic" / "q.jsonl", RECORD)
    path.write_text(path.read_text(encoding="utf-8") + "{" + sentinel + "\n", encoding="utf-8")
    with pytest.raises(SourceAborted) as caught:
        read_records(path)
    assert caught.value.reason is Reason.MALFORMED_RECORD
    assert_no_sentinel(sentinel, exc=caught.value)


def test_frozen_corpus_files_are_not_records(roots):
    path = write_jsonl(roots / "corpus" / PINNED / "q.jsonl", RECORD)
    assert admit(path) is Source.FROZEN_CORPUS
    assert refused(read_records, path) is Reason.CORPUS_VIA_GIT_ONLY


def test_corpus_text_is_read_from_git_objects_never_from_files(roots, no_reads):
    for name in ("docs/usage/x.md", ".git/config"):
        path = roots / "corpus" / PINNED / name
        assert refused(read_text, path) is Reason.CORPUS_VIA_GIT_ONLY


def test_the_same_corpus_path_is_still_admitted(roots):  # negative control: the gate itself
    assert admit(roots / "corpus" / PINNED / "docs" / "usage" / "x.md") is Source.FROZEN_CORPUS


def test_a_hard_link_from_an_allowed_root_to_a_data_file_is_refused(roots):
    target = write_jsonl(roots / "data" / "raw" / "q.jsonl", RECORD)
    link = roots / "synthetic" / "q.jsonl"
    os.link(target, link)
    assert refused(admit, link) is Reason.HARD_LINKED
    assert refused(read_records, link) is Reason.HARD_LINKED
    assert refused(read_text, link) is Reason.HARD_LINKED
    target.unlink()  # one name left: the same file is admitted
    assert read_records(link) == [RECORD]


def test_a_missing_synthetic_file_aborts_with_a_fixed_code(roots):
    path = roots / "synthetic" / "missing.md"
    with pytest.raises(SourceAborted) as caught:
        read_text(path)
    assert caught.value.reason is Reason.SOURCE_UNREADABLE
    path.write_text("x", encoding="utf-8")
    assert read_text(path) == "x"  # the control


def test_a_file_that_is_not_utf8_aborts_with_a_reason(roots):
    path = roots / "synthetic" / "bad.md"
    path.write_bytes(b"\xff\xfe")
    for call in (read_text, read_records):
        with pytest.raises(SourceAborted) as caught:
            call(path)
        assert caught.value.reason is Reason.NOT_UTF8


def test_refusal_never_shows_the_path(roots):
    sentinel = "SENTINEL-c7e1"
    with pytest.raises(SourceRefused) as caught:
        admit(roots / "data" / f"{sentinel}.jsonl")
    assert_no_sentinel(sentinel, exc=caught.value)


# --- negative control: the same reads succeed inside the allowed roots ---


def test_the_committed_synthetic_fixtures_are_admitted():
    questions = REPO_ROOT / "tests" / "fixtures" / "synthetic" / "questions.jsonl"
    assert admit(questions) is Source.SYNTHETIC
    records = read_records(questions)
    assert [r["id"] for r in records] == ["syn-q001", "syn-q002", "syn-q003", "syn-q004"]
    options = REPO_ROOT / "tests" / "fixtures" / "synthetic" / "docs" / "options.md"
    assert read_text(options).startswith("# Job options")


def test_the_same_file_inside_the_roots_is_admitted(roots):
    path = write_jsonl(roots / "synthetic" / "q.jsonl", RECORD)
    assert read_records(path) == [RECORD]
    assert admit(roots / "corpus" / PINNED / "docs" / "x.md") is Source.FROZEN_CORPUS


# --- every RAG module reads files only through the gate ---

# Any call that opens, lists or loads: by exact name, or a read*, load* or copy* prefix.
_READS = {
    "open", "listdir", "scandir", "walk", "iterdir", "glob", "rglob", "connect", "system", "popen",
}  # fmt: skip
_READ_PREFIXES = ("read", "load", "copy")
_GATE_API = {
    "read_text",
    "read_records",
    "read_corpus",
    "read_demo_text",
}  # allowed only as `sources.<name>(...)`


def _reads(func: ast.expr) -> bool:
    name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
    if name in _GATE_API:
        return not (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "sources"
        )
    return name in _READS or (name.startswith(_READ_PREFIXES) and name != "loads")  # json.loads


_GATED = {"sources.py"}  # the only RAG modules allowed to open files or run subprocesses
_SUBPROCESS = {"sources.py", "corpus_build.py"}


def gate_violations(package: Path) -> list[str]:
    """File reads outside the gate, and subprocess imports outside the allowed modules."""
    problems = []
    for module in sorted(package.rglob("*.py")):
        name = module.relative_to(package).as_posix()  # subpackages count too
        tree = ast.parse(module.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if name not in _GATED and isinstance(node, ast.Call):
                if _reads(node.func):
                    problems.append(f"{name}:{node.lineno} reads a file")
            if name not in _SUBPROCESS and isinstance(node, ast.Import | ast.ImportFrom):
                names = [a.name for a in node.names] + [getattr(node, "module", None) or ""]
                if "subprocess" in names:
                    problems.append(f"{name}:{node.lineno} imports subprocess")
    return problems


def test_rag_modules_read_files_only_through_the_gate():
    assert gate_violations(REPO_ROOT / "src" / "specwalk" / "rag") == []


def test_the_architecture_check_bites(tmp_path):
    (tmp_path / "loader.py").write_text(
        "import subprocess\nfrom pathlib import Path\nPath('x').read_text()\nopen('y')\n",
        encoding="utf-8",
    )
    assert len(gate_violations(tmp_path)) == 3


def test_the_architecture_check_reaches_subpackages(tmp_path):
    (tmp_path / "index").mkdir()
    (tmp_path / "index" / "sources.py").write_text("open('y')\n", encoding="utf-8")
    assert gate_violations(tmp_path) == ["index/sources.py:1 reads a file"]


def test_the_architecture_check_catches_listings_and_library_loaders(tmp_path):
    (tmp_path / "loader.py").write_text(
        "import os, json\n"
        "os.listdir('d')\nPath('d').rglob('*')\npd.read_json('x')\nnp.load('y')\n"
        "sqlite3.connect('z')\nshutil.copyfile('a', 'b')\nos.popen('c')\n",
        encoding="utf-8",
    )
    assert len(gate_violations(tmp_path)) == 7
    (tmp_path / "loader.py").write_text("import json\njson.loads('{}')\n", encoding="utf-8")
    assert gate_violations(tmp_path) == []  # negative control


def test_gate_functions_are_allowed_only_on_sources(tmp_path):
    (tmp_path / "m.py").write_text(
        "sources.read_text(p)\nsources.read_records(p)\nsources.read_corpus()\n"
        "sources.read_demo_text(p)\njson.loads('{}')\n",
        encoding="utf-8",
    )
    assert gate_violations(tmp_path) == []  # negative control
    (tmp_path / "m.py").write_text(
        "Path(p).read_text()\nx.read_text()\nother.read_corpus()\nread_records(p)\n"
        "other.read_demo_text(p)\nread_demo_text(p)\n",
        encoding="utf-8",
    )
    assert len(gate_violations(tmp_path)) == 6


def test_a_forbidden_path_is_refused_before_it_is_resolved(roots, monkeypatch):
    def resolving(path):
        raise AssertionError("the gate resolved a forbidden path")

    monkeypatch.setattr(os.path, "realpath", resolving)
    assert refused(admit, roots / "data" / "raw" / "x.jsonl") is Reason.FORBIDDEN
    assert refused(admit, roots / "sealed" / "x") is Reason.FORBIDDEN
    assert refused(admit, roots / "synthetic" / "k.key") is Reason.FORBIDDEN


def test_a_file_that_cannot_be_checked_for_links_aborts(roots, monkeypatch):
    path = write_jsonl(roots / "synthetic" / "q.jsonl", RECORD)
    real_stat = os.stat

    def stat(p, *args, **kwargs):
        if str(p) == str(path):
            raise PermissionError
        return real_stat(p, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    with pytest.raises(SourceAborted) as caught:
        admit(path)
    assert caught.value.reason is Reason.SOURCE_UNREADABLE


# --- the demo root: the owner's request, read by `read_demo_text` and nothing else ---


def demo_file(roots, name="x.md", text="An invented request.\n") -> Path:
    path = roots / "demo" / name
    path.write_text(text, encoding="utf-8")
    return path


def test_a_demo_markdown_file_is_read_and_other_suffixes_are_not(roots):
    assert read_demo_text(demo_file(roots)) == "An invented request.\n"  # the control
    assert refused(read_demo_text, demo_file(roots, "x.txt")) is Reason.UNKNOWN


def test_read_demo_text_refuses_every_other_root_before_opening(roots):
    demo_file(roots)
    assert read_demo_text(roots / "demo" / "x.md")  # the control, before reads are blocked
    with pytest.MonkeyPatch.context() as m:
        m.setattr(builtins, "open", lambda *a, **k: pytest.fail("opened"))
        m.setattr(pathlib.Path, "read_text", lambda *a, **k: pytest.fail("opened"))
        assert refused(read_demo_text, roots / "synthetic" / "x.md") is Reason.UNKNOWN
        assert refused(read_demo_text, roots / "corpus" / PINNED / "x.md") is Reason.UNKNOWN
        assert refused(read_demo_text, roots / "elsewhere" / "x.md") is Reason.UNKNOWN
        assert refused(read_demo_text, roots / "data" / "x.md") is Reason.FORBIDDEN
        assert refused(read_demo_text, roots / "sealed" / "x.md") is Reason.FORBIDDEN
        assert refused(read_demo_text, roots / "demo" / "x.key") is Reason.FORBIDDEN
        assert refused(read_demo_text, roots / "demo" / ".." / "data" / "x.md") is Reason.FORBIDDEN
        assert (
            refused(read_demo_text, roots / "demo" / ".." / "elsewhere" / "x.md") is Reason.UNKNOWN
        )


def test_other_readers_and_the_gate_do_not_see_the_demo_root(roots):
    path = demo_file(roots)
    assert read_demo_text(path)  # the control: the same file reads through its own reader
    assert refused(read_text, path) is Reason.UNKNOWN
    assert refused(read_records, path) is Reason.UNKNOWN
    assert refused(admit, path) is Reason.UNKNOWN
    assert set(Source) == {Source.SYNTHETIC, Source.FROZEN_CORPUS}


def test_a_link_from_the_demo_root_to_data_is_refused(roots):
    (roots / "data" / "raw").mkdir()
    (roots / "data" / "raw" / "q.md").write_text("x", encoding="utf-8")
    (roots / "elsewhere" / "y.md").write_text("x", encoding="utf-8")
    _link(roots / "demo" / "link", roots / "data" / "raw")
    _link(roots / "demo" / "out", roots / "elsewhere")
    assert refused(read_demo_text, roots / "demo" / "link" / "q.md") is Reason.FORBIDDEN
    assert refused(read_demo_text, roots / "demo" / "out" / "y.md") is Reason.UNKNOWN


def test_a_hard_link_from_the_demo_root_to_a_data_file_is_refused(roots):
    target = roots / "data" / "q.md"
    target.write_text("x", encoding="utf-8")
    link = roots / "demo" / "q.md"
    os.link(target, link)
    assert refused(read_demo_text, link) is Reason.HARD_LINKED
    target.unlink()  # one name left: the same file is admitted
    assert read_demo_text(link) == "x"


def test_demo_errors_never_show_the_path(roots):
    sentinel = "SENTINEL-d41c"
    (roots / "demo" / f"{sentinel}.md").write_bytes(b"\xff\xfe")
    with pytest.raises(SourceAborted) as caught:
        read_demo_text(roots / "demo" / f"{sentinel}.md")
    assert caught.value.reason is Reason.NOT_UTF8
    assert_no_sentinel(sentinel, exc=caught.value)
    for where in ("elsewhere", "demo/sub"):
        with pytest.raises(SourceRefused) as refusal:
            read_demo_text(roots / where / f"{sentinel}.txt")
        assert_no_sentinel(sentinel, exc=refusal.value)


def test_a_missing_demo_file_aborts_with_a_fixed_code(roots):
    (roots / "demo" / "dir.md").mkdir()
    for path in (roots / "demo" / "missing.md", roots / "demo" / "dir.md"):
        with pytest.raises(SourceAborted) as caught:
            read_demo_text(path)
        assert caught.value.reason is Reason.SOURCE_UNREADABLE
    assert read_demo_text(demo_file(roots))  # the control


def test_read_demo_text_is_called_only_from_the_cli():
    src = REPO_ROOT / "src"
    callers = {
        path.relative_to(src).as_posix()
        for path in src.rglob("*.py")
        if "read_demo_text(" in path.read_text(encoding="utf-8") and path.name != "sources.py"
    }
    assert callers == {"specwalk/cli.py"}
