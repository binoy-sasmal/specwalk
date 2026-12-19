"""The source gate (ADR 0041): agent and RAG loaders admit only synthetic fixtures and the frozen
corpus, and refuse everything else before any file is opened."""

import ast
import builtins
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import types
from pathlib import Path

import pytest
from conftest import assert_no_sentinel
from support_git import commit, git, run

from specwalk.paths import REPO_ROOT
from specwalk.rag import sources
from specwalk.rag.sources import (
    Reason,
    Source,
    SourceAborted,
    SourceRefused,
    admit,
    read_demo_records,
    read_demo_text,
    read_records,
    read_text,
)

PINNED = "a" * 40
RECORD = {"id": "syn-q900", "synthetic": True, "question": "An invented question?"}


def write_jsonl(path: Path, *records: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        "".join(json.dumps(r) + "\n" for r in records).encode("utf-8")
    )  # LF, as committed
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
    monkeypatch.setattr(sources, "DEMO_REPO", root)  # a repository is made on the first commit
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
        {"id": "syn-q1", "synthetic": False},
        {"id": "D_kwDOAbc", "synthetic": True},
        {"id": "syn-Q1", "synthetic": True},
        {"id": "syn-q1\n", "synthetic": True},
    ],
)
def test_a_synthetic_record_judged_complete_and_wrong_is_refused(roots, record):
    path = write_jsonl(roots / "synthetic" / "q.jsonl", RECORD, record)
    assert refused(read_records, path) is Reason.NOT_SYNTHETIC
    ok = write_jsonl(roots / "synthetic" / "r.jsonl", RECORD, {**RECORD, "id": "syn-q901"})
    assert len(read_records(ok)) == 2  # the control: the same shape with marker and ID passes


@pytest.mark.parametrize(
    "record",
    [
        {"id": "syn-q1", "question": "no marker"},
        {"id": "syn-q1", "synthetic": "true"},
        {"id": "syn-q1", "synthetic": 1},
        {"id": 7, "synthetic": True},
        {"id": 7, "synthetic": False},  # the type check comes before the value check
        {"synthetic": True},
        {"synthetic": True, "id": None},
        ["not", "an", "object"],
        None,
        {},
    ],
)
def test_a_synthetic_record_with_a_missing_or_mistyped_marker_or_id_aborts(roots, record):
    path = write_jsonl(roots / "synthetic" / "q.jsonl", RECORD, record)
    with pytest.raises(SourceAborted) as caught:
        read_records(path)
    assert caught.value.reason is Reason.MALFORMED_RECORD
    assert caught.value.__context__ is None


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
    "read_demo_records",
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
        "sources.read_demo_text(p)\nsources.read_demo_records()\njson.loads('{}')\n",
        encoding="utf-8",
    )
    assert gate_violations(tmp_path) == []  # negative control
    (tmp_path / "m.py").write_text(
        "Path(p).read_text()\nx.read_text()\nother.read_corpus()\nread_records(p)\n"
        "other.read_demo_text(p)\nread_demo_text(p)\nread_demo_records()\n"
        "other.read_demo_records()\n",
        encoding="utf-8",
    )
    assert len(gate_violations(tmp_path)) == 8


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


def demo_file(roots, name="x.md", text="An invented request.\n", *, committed=True) -> Path:
    path = roots / "demo" / name
    path.write_bytes(text.encode("utf-8"))  # LF on every platform: the committed bytes are read
    if committed:  # a demo file reads only as committed (ADR 0057)
        commit(roots, path)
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
    commit(roots, link)
    assert read_demo_text(link) == "x"


def test_demo_errors_never_show_the_path(roots):
    sentinel = "SENTINEL-d41c"
    (roots / "demo" / f"{sentinel}.md").write_bytes(b"\xff\xfe")
    commit(roots, roots / "demo" / f"{sentinel}.md")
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


def demo_reader_references(src: Path, name: str) -> set[str]:
    """Every module but sources.py that names the reader: an import (an alias keeps the original
    name), an attribute, a name, a string (`getattr(sources, "...")`) or a star import."""
    found = set()
    for path in src.rglob("*.py"):
        if path.name == "sources.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            named = (
                (isinstance(node, ast.alias) and node.name == name)
                or (isinstance(node, ast.Attribute) and node.attr == name)
                or (isinstance(node, ast.Name) and node.id == name)
                or (isinstance(node, ast.Constant) and node.value == name)
                or (
                    isinstance(node, ast.ImportFrom)
                    and (node.module or "").endswith("sources")
                    and any(a.name == "*" for a in node.names)
                )
            )
            if named:
                found.add(path.relative_to(src).as_posix())
    return found


def test_read_demo_text_is_called_only_from_the_cli():
    assert demo_reader_references(REPO_ROOT / "src", "read_demo_text") == {"specwalk/cli.py"}


def test_the_demo_reader_check_sees_aliases(tmp_path):
    (tmp_path / "specwalk").mkdir()
    (tmp_path / "specwalk" / "cli.py").write_text(
        "from specwalk.rag import sources\nsources.read_demo_text(p)\n", encoding="utf-8"
    )
    find = demo_reader_references
    assert find(tmp_path, "read_demo_text") == {"specwalk/cli.py"}  # the control: the real shape
    assert find(tmp_path, "read_demo_records") == set()
    plants = {
        "from specwalk.rag.sources import read_demo_text as r\n": "read_demo_text",
        "from specwalk.rag import sources as s\ns.read_demo_records()\n": "read_demo_records",
        "import specwalk.rag.sources as g\ng.read_demo_text(p)\n": "read_demo_text",
        "from specwalk.rag import sources\ngetattr(sources, 'read_demo_text')\n": "read_demo_text",
        "from specwalk.rag.sources import *\n": "read_demo_text",
        "from .sources import *\n": "read_demo_records",
    }
    for source, name in plants.items():
        (tmp_path / "specwalk" / "other.py").write_text(source, encoding="utf-8")
        assert find(tmp_path, name) >= {"specwalk/other.py"}, source
    (tmp_path / "specwalk" / "other.py").write_text("x = 1\n", encoding="utf-8")
    assert find(tmp_path, "read_demo_text") == {"specwalk/cli.py"}  # the control: a clean module


# --- the demo question set: `read_demo_records` reads `demo/questions.jsonl` and nothing else ---

DEMO = {"id": "demo-q01", "demo": True, "question": "An invented question?"}
SENTINEL = "SENTINEL-3c7e"


def demo_questions(roots, *records: dict) -> Path:
    path = write_jsonl(roots / "demo" / "questions.jsonl", *records)
    commit(roots, path)
    return path


def test_read_demo_records_reads_the_fixed_file(roots):
    demo_questions(roots, DEMO, {**DEMO, "id": "demo-q02"})  # the control for the tests below
    assert [r["id"] for r in read_demo_records()] == ["demo-q01", "demo-q02"]


@pytest.mark.parametrize(
    "record",
    [
        {**DEMO, "demo": False},
        {**DEMO, "id": "demo-q1"},
        {**DEMO, "id": "demo-q001"},
        {**DEMO, "id": "demo-q01\n"},
        {**DEMO, "id": "syn-x"},
    ],
)
def test_a_demo_record_judged_complete_and_wrong_is_refused(roots, record):
    demo_questions(roots, DEMO, {**DEMO, "id": "demo-q02"})
    assert len(read_demo_records()) == 2  # the control: the same shape with marker and ID passes
    demo_questions(roots, DEMO, record)
    with pytest.raises(SourceRefused) as caught:
        read_demo_records()
    assert caught.value.reason is Reason.NOT_DEMO


@pytest.mark.parametrize(
    "record",
    [
        {"id": "demo-q02", "question": "no marker"},
        {**DEMO, "demo": "true"},
        {**DEMO, "demo": 1},
        {**DEMO, "id": 7},
        {**DEMO, "demo": False, "id": 7},  # the type check comes before the value check
        {"demo": True},
        {"demo": True, "id": None},
        ["not", "an", "object"],
        None,
        {},
    ],
)
def test_a_demo_record_with_a_missing_or_mistyped_marker_or_id_aborts(roots, record):
    demo_questions(roots, DEMO, {**DEMO, "id": "demo-q02"})
    assert len(read_demo_records()) == 2  # the control
    demo_questions(roots, DEMO, record)
    with pytest.raises(SourceAborted) as caught:
        read_demo_records()
    assert caught.value.reason is Reason.MALFORMED_RECORD
    assert caught.value.__context__ is None


def _aborts(roots, text: str) -> SourceAborted:
    (roots / "demo" / "questions.jsonl").write_bytes(text.encode("utf-8"))
    commit(roots, roots / "demo" / "questions.jsonl")
    with pytest.raises(SourceAborted) as caught:
        read_demo_records()
    return caught.value


@pytest.mark.parametrize(
    "bad",
    [
        SENTINEL + "{\n",
        '{"id": "demo-q02", "demo": true, "e": [], "e": [], "' + SENTINEL + '": 1}\n',
        "[" * 100_000 + SENTINEL + "\n",  # the parser's RecursionError
    ],
)
def test_a_malformed_demo_line_aborts_without_showing_it(roots, bad):
    good = json.dumps(DEMO) + "\n"
    demo_questions(roots, DEMO)
    assert read_demo_records() == [DEMO]  # the control
    error = _aborts(roots, good + bad)
    assert error.reason is Reason.MALFORMED_RECORD
    assert error.__context__ is None and error.__cause__ is None
    assert_no_sentinel(SENTINEL, exc=error)


def test_a_duplicate_key_is_malformed_and_the_same_line_without_it_reads(roots):
    one = '{"id": "demo-q01", "demo": true, "expected": [1]}\n'
    (roots / "demo" / "questions.jsonl").write_text(one, encoding="utf-8")
    commit(roots, roots / "demo" / "questions.jsonl")
    assert read_demo_records()[0]["expected"] == [1]  # the control
    twice = '{"id": "demo-q01", "demo": true, "expected": [1], "expected": [2]}\n'
    assert _aborts(roots, twice).reason is Reason.MALFORMED_RECORD


def test_only_a_newline_splits_a_demo_line(roots):
    text = json.dumps({**DEMO, "question": "a b"}, ensure_ascii=False) + "\n"
    assert " " in text
    (roots / "demo" / "questions.jsonl").write_bytes(text.encode("utf-8"))
    commit(roots, roots / "demo" / "questions.jsonl")
    assert read_demo_records()[0]["question"] == "a b"


def test_demo_records_missing_hard_linked_symlinked_and_not_utf8(roots):
    path = roots / "demo" / "questions.jsonl"
    with pytest.raises(SourceAborted) as missing:
        read_demo_records()
    assert missing.value.reason is Reason.SOURCE_UNREADABLE
    target = roots / "data" / "q.jsonl"
    target.write_text(json.dumps(DEMO) + "\n", encoding="utf-8")
    os.link(target, path)
    with pytest.raises(SourceRefused) as linked:
        read_demo_records()
    assert linked.value.reason is Reason.HARD_LINKED
    target.unlink()  # one name left: the control reads
    commit(roots, path)
    assert read_demo_records() == [DEMO]
    path.unlink()
    path.write_bytes(b"\xff\xfe")
    commit(roots, path)
    with pytest.raises(SourceAborted) as bad:
        read_demo_records()
    assert bad.value.reason is Reason.NOT_UTF8


def test_a_demo_folder_that_links_into_data_is_refused(roots, monkeypatch):
    (roots / "data" / "raw").mkdir()
    (roots / "data" / "raw" / "questions.jsonl").write_text(
        json.dumps(DEMO) + "\n", encoding="utf-8"
    )
    demo_questions(roots, DEMO)
    assert read_demo_records() == [DEMO]  # the control: a plain demo folder reads
    _link(roots / "linked", roots / "data" / "raw")
    monkeypatch.setattr(sources, "DEMO_DIR", roots / "linked")
    with pytest.raises(SourceRefused) as caught:
        read_demo_records()
    assert caught.value.reason is Reason.FORBIDDEN


def test_the_demo_readers_do_not_cross(roots):
    questions = demo_questions(roots, DEMO)
    request = demo_file(roots, "request.md")
    assert read_demo_records() == [DEMO] and read_demo_text(request)  # each through its own
    assert refused(read_demo_text, questions) is Reason.UNKNOWN
    assert refused(read_records, questions) is Reason.UNKNOWN
    assert refused(admit, questions) is Reason.UNKNOWN
    # no path argument: request.md can't be read through the records reader
    assert read_demo_records.__code__.co_argcount == 0


def test_read_demo_records_is_called_only_from_the_cli():
    assert demo_reader_references(REPO_ROOT / "src", "read_demo_records") == {"specwalk/cli.py"}


def test_read_records_keeps_its_refusals_and_aborts(roots):
    ok = write_jsonl(roots / "synthetic" / "q.jsonl", RECORD)
    assert read_records(ok) == [RECORD]
    bad = write_jsonl(roots / "synthetic" / "r.jsonl", {**RECORD, "synthetic": False})
    assert refused(read_records, bad) is Reason.NOT_SYNTHETIC
    deep = roots / "synthetic" / "s.jsonl"
    deep.write_text("[" * 100_000 + "\n", encoding="utf-8")
    with pytest.raises(SourceAborted) as caught:  # a RecursionError is malformed, not a crash
        read_records(deep)
    assert caught.value.reason is Reason.MALFORMED_RECORD
    assert caught.value.__context__ is None


# --- the owner's files are trusted only as committed (ADR 0057, audit A05) ---


class Demo:
    """One demo reader and a file it accepts: `read_demo_text` or `read_demo_records`."""

    def __init__(self, kind: str, roots: Path):
        self.kind, self.roots = kind, roots
        self.path = roots / "demo" / ("x.md" if kind == "text" else sources.DEMO_QUESTIONS)

    def content(self, n: int = 1) -> str:
        if self.kind == "text":
            return f"An invented request {n}.\n"
        return json.dumps({**DEMO, "question": f"An invented question {n}?"}) + "\n"

    def expected(self, n: int = 1):
        text = self.content(n)
        return text if self.kind == "text" else [json.loads(text)]

    def write(self, n: int = 1, *, commit_it: bool = True) -> Path:
        self.path.write_bytes(self.content(n).encode("utf-8"))
        if commit_it:
            commit(self.roots, self.path)
        return self.path

    def read(self):
        return read_demo_text(self.path) if self.kind == "text" else read_demo_records()


@pytest.fixture(params=["text", "records"])
def demo(request, roots) -> Demo:
    return Demo(request.param, roots)


def test_a_committed_demo_file_reads(demo):
    demo.write()
    assert demo.read() == demo.expected()


def test_an_untracked_demo_file_is_refused(demo, roots):
    other = roots / "demo" / "other.md"
    other.write_bytes(b"x\n")
    commit(roots, other)  # a repository with a commit, so only this file is unknown to it
    demo.write(commit_it=False)
    with pytest.raises(SourceRefused) as caught:
        demo.read()
    assert caught.value.reason is Reason.DEMO_NOT_COMMITTED
    assert caught.value.__context__ is None
    commit(roots, demo.path)  # the control: the same file, committed
    assert demo.read() == demo.expected()


def test_a_modified_demo_file_is_refused_until_it_is_committed(demo, roots):
    demo.write(1)
    assert demo.read() == demo.expected(1)
    demo.write(2, commit_it=False)  # the owner edits it
    with pytest.raises(SourceRefused) as caught:
        demo.read()
    assert caught.value.reason is Reason.DEMO_NOT_COMMITTED
    git(roots, "add", "--", str(demo.path))  # staged is not committed
    with pytest.raises(SourceRefused):
        demo.read()
    commit(roots, demo.path)
    assert demo.read() == demo.expected(2)  # the new text, once committed


def test_a_demo_file_missing_from_disk_stays_aborted_even_if_it_was_committed(demo):
    demo.write()
    demo.path.unlink()
    with pytest.raises(SourceAborted) as caught:
        demo.read()
    assert caught.value.reason is Reason.SOURCE_UNREADABLE  # incomplete input, not a rule
    demo.write()
    assert demo.read() == demo.expected()  # the control


def test_a_crlf_save_of_a_committed_lf_file_reads_the_committed_bytes(demo, roots):
    attributes = roots / ".gitattributes"
    attributes.write_bytes(b"* text=auto eol=lf\n")
    demo.path.write_bytes(demo.content().encode("utf-8"))
    commit(roots, attributes, demo.path)
    demo.path.write_bytes(demo.content().replace("\n", "\r\n").encode("utf-8"))  # an editor's save
    assert demo.read() == demo.expected()  # unmodified by git's own comparison, read from HEAD
    demo.path.write_bytes(demo.content(2).replace("\n", "\r\n").encode("utf-8"))  # a real edit
    with pytest.raises(SourceRefused):
        demo.read()


def test_a_crlf_save_needs_no_attributes_and_no_git_configuration(demo, roots):
    demo.write()  # no `.gitattributes`, and `core.autocrlf` is false: the rule is not git's
    demo.path.write_bytes(demo.content().replace("\n", "\r\n").encode("utf-8"))
    assert demo.read() == demo.expected()  # the audit A15 rule: CRLF for LF, in code (ADR 0060)
    demo.path.write_bytes(demo.content(2).replace("\n", "\r\n").encode("utf-8"))
    with pytest.raises(SourceRefused) as caught:
        demo.read()
    assert caught.value.reason is Reason.DEMO_NOT_COMMITTED


# (working tree, blob, unedited): the rule is CRLF to LF when the blob holds no CR, else equality
LINE_ENDINGS = [
    (b"a\nb\n", b"a\nb\n", True),  # byte-equal
    (b"a\r\nb\r\n", b"a\nb\n", True),  # a CRLF save
    (b"a\r\nb\n", b"a\nb\n", True),  # mixed endings
    (b"a\r\nb", b"a\nb", True),  # no final newline
    (b"", b"", True),
    (b"a\r\nb\r\n", b"a\r\nb\r\n", True),  # a CRLF blob, byte-equal
    (b"a\rb\n", b"a\nb\n", False),  # a lone CR
    (b"a\n\r", b"a\n", False),  # a trailing lone CR
    (b"a\r\r\nb\n", b"a\nb\n", False),  # a CR before CRLF
    (b"a\nb\n", b"a\r\nb\r\n", False),  # a CRLF blob saved as LF
    (b"a\r\nb\r\n", b"a\r\nb\n", False),  # the blob holds a CR: no normalising
    (b"\xef\xbb\xbfa\n", b"a\n", False),  # a BOM
    (b"a\nb\n", b"a\nb", False),  # a newline added
]


@pytest.mark.parametrize(("worktree", "blob", "expected"), LINE_ENDINGS)
def test_the_line_ending_rule(worktree, blob, expected):
    assert sources._unedited(worktree, blob) is expected


def test_the_returned_bytes_are_heads_not_the_working_trees(demo, monkeypatch):
    demo.write()
    demo.path.write_bytes(demo.content().replace("\n", "\r\n").encode("utf-8"))  # CRLF: still HEAD
    reads, real_read_bytes = [], pathlib.Path.read_bytes

    def read_bytes(self, *a, **k):
        reads.append(self)
        return real_read_bytes(self, *a, **k)

    def read_text(self, *a, **k):
        raise AssertionError("the demo text was read from a file")

    monkeypatch.setattr(pathlib.Path, "read_bytes", read_bytes)
    monkeypatch.setattr(pathlib.Path, "read_text", read_text)
    assert demo.read() == demo.expected()  # the LF text, though the file holds CRLF
    assert reads == [demo.path]  # the working tree is read once, only to compare with the blob


def test_an_unreadable_working_tree_aborts_without_context(demo, monkeypatch):
    demo.write()
    assert demo.read() == demo.expected()  # the control: the unpatched read passes
    real = pathlib.Path.read_bytes

    def read_bytes(self, *a, **k):
        if self == demo.path:
            raise PermissionError("SENTINEL-a15-read")
        return real(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "read_bytes", read_bytes)
    with pytest.raises(SourceAborted) as caught:
        demo.read()
    error = caught.value
    assert error.reason is Reason.SOURCE_UNREADABLE
    assert error.__context__ is None and error.__cause__ is None
    assert_no_sentinel("SENTINEL-a15-read", exc=error)


def test_a_glob_like_demo_path_matches_literally(roots):
    star, plain = roots / "demo" / "[ab].md", roots / "demo" / "a.md"
    for path in (star, plain):
        path.write_bytes(b"one\n")
    commit(roots, star, plain)
    assert read_demo_text(star) == read_demo_text(plain) == "one\n"
    star.write_bytes(b"two\n")  # only the glob-named file is edited
    assert refused(read_demo_text, star) is Reason.DEMO_NOT_COMMITTED
    assert read_demo_text(plain) == "one\n"
    star.write_bytes(b"one\n")
    plain.write_bytes(b"three\n")  # now only `a.md` is edited, which `[ab].md` would match
    assert read_demo_text(star) == "one\n"  # the pattern does not see the edit
    assert refused(read_demo_text, plain) is Reason.DEMO_NOT_COMMITTED


def test_a_tree_entry_that_is_not_a_regular_file_is_refused(roots):
    ok = demo_file(roots, "ok.md")  # a repository with a commit
    blob = git(roots, "hash-object", "-w", "--stdin", stdin=b"target.md")
    for mode, name in (("120000", "link.md"), ("100644", "same.md"), ("100755", "exec.md")):
        git(roots, "update-index", "--add", "--cacheinfo", f"{mode},{blob},demo/{name}")
    git(roots, "commit", "-q", "-m", "entries")  # a symlink entry, built without a filesystem link
    for name in ("link.md", "same.md", "exec.md"):
        (roots / "demo" / name).write_bytes(b"target.md")  # a regular file in the working tree
    (roots / "demo" / "exec.md").chmod(0o755)  # git compares the mode where the platform has one
    assert read_demo_text(roots / "demo" / "same.md") == "target.md"  # the control
    assert read_demo_text(roots / "demo" / "exec.md") == "target.md"
    assert read_demo_text(ok)
    assert refused(read_demo_text, roots / "demo" / "link.md") is Reason.DEMO_NOT_COMMITTED


def _plant_filter(roots, driver, key, marker):
    # a command with an effect, in the repository's own configuration (ADR 0060, audit A15)
    git(roots, "config", key.format(driver=driver), f"echo hit > '{marker.as_posix()}'")
    (roots / ".gitattributes").write_bytes(f"* filter={driver} diff={driver}\n".encode())


def _control_hash_object(roots, rel):
    return run(roots, "hash-object", "--", rel)


def _control_textconv(roots, rel):
    return run(roots, "cat-file", "--textconv", f"HEAD:{rel}")


def _control_status(roots, rel):
    return run(roots, "status", "--porcelain")


# each vector has its own marker and a control that must create it, or the plant isn't live
VECTORS = {
    "clean": ("filter.{driver}.clean", _control_hash_object),
    "process": ("filter.{driver}.process", _control_hash_object),
    "textconv": ("diff.{driver}.textconv", _control_textconv),
    "fsmonitor": ("core.fsmonitor", _control_status),
}


@pytest.mark.parametrize("driver", ["x", "unspecified", "unset"])
@pytest.mark.parametrize("vector", VECTORS)
def test_a_configured_command_never_runs_even_with_the_attribute_set(
    demo, roots, tmp_path, vector, driver
):
    demo.write()
    rel, (key, control) = f"demo/{demo.path.name}", VECTORS[vector]
    marker = tmp_path / f"marker-{vector}"
    _plant_filter(roots, driver, key, marker)
    control(roots, rel)
    assert marker.exists(), "the plant is not live on this platform: drop the vector"  # the control
    marker.unlink()
    # the read used to abort `demo_git_failed`; it now reads HEAD's blob and never runs a command
    assert demo.read() == demo.expected()
    assert not marker.exists()


def test_a_linked_worktree_reads_through_its_git_file(demo, roots, monkeypatch, tmp_path):
    demo.write()
    linked = tmp_path / "linked"
    git(roots, "worktree", "add", "-q", "-b", "other", str(linked))
    assert (linked / ".git").is_file()  # a worktree's `.git` is a file that names the real one
    monkeypatch.setattr(sources, "DEMO_REPO", linked)
    monkeypatch.setattr(sources, "DEMO_DIR", linked / "demo")
    monkeypatch.setattr(sources, "DATA_DIR", linked / "data")
    monkeypatch.setattr(sources, "FORBIDDEN_DIRS", (linked / "sealed", linked / "holdout"))
    demo.path = linked / "demo" / demo.path.name
    assert demo.read() == demo.expected()
    demo.path.write_bytes(demo.content(2).encode("utf-8"))  # an edit in the linked checkout
    with pytest.raises(SourceRefused):
        demo.read()


def test_a_demo_file_outside_the_repository_is_refused(roots, monkeypatch):
    elsewhere = roots / "elsewhere"
    monkeypatch.setattr(sources, "DEMO_REPO", elsewhere)
    git(elsewhere, "init", "-q")
    path = roots / "demo" / "x.md"
    path.write_bytes(b"x\n")
    assert refused(read_demo_text, path) is Reason.DEMO_NOT_COMMITTED


@pytest.mark.parametrize("step", ["config", "ls-tree", "cat-file"])
@pytest.mark.parametrize("failure", ["status", "missing git"])
def test_a_git_failure_aborts_demo_git_failed_without_text(demo, monkeypatch, step, failure):
    sentinel = "SENTINEL-a05"
    demo.write()
    real = sources.git_offline

    def failing(git_dir, *args, **kwargs):
        if step in args:
            if failure == "missing git":
                raise FileNotFoundError(sentinel)
            raise subprocess.CalledProcessError(128, ["git"], stderr=sentinel.encode())
        return real(git_dir, *args, **kwargs)

    assert demo.read() == demo.expected()  # the control: the same read passes unpatched
    monkeypatch.setattr(sources, "git_offline", failing)
    with pytest.raises(SourceAborted) as caught:
        demo.read()
    error = caught.value
    assert error.reason is Reason.DEMO_GIT_FAILED
    assert error.__context__ is None and error.__cause__ is None
    assert error.args == (Reason.DEMO_GIT_FAILED.value,)
    assert_no_sentinel(sentinel, exc=error)


def test_a_repository_without_a_commit_aborts_demo_git_failed(demo, roots):
    git(roots, "init", "-q")
    demo.write(commit_it=False)
    with pytest.raises(SourceAborted) as caught:
        demo.read()
    assert caught.value.reason is Reason.DEMO_GIT_FAILED


def test_a_folder_that_is_not_a_repository_aborts_demo_git_failed(demo):
    demo.write(commit_it=False)  # no repository was made
    with pytest.raises(SourceAborted) as caught:
        demo.read()
    assert caught.value.reason is Reason.DEMO_GIT_FAILED


def test_a_listing_of_the_wrong_shape_aborts_demo_git_failed(demo, monkeypatch):
    demo.write()
    real = sources.git_offline
    oid = "a" * 40
    served = []

    def listing(git_dir, *args, **kwargs):
        if "ls-tree" in args:
            return served[0]
        return real(git_dir, *args, **kwargs)

    monkeypatch.setattr(sources, "git_offline", listing)
    for wrong in (
        b"garbage\0",  # no tab
        f"100644 blob {oid}\tx\x00100644 blob {oid}\ty\x00".encode(),  # two entries for one path
        b"100644 blob " + oid.encode() + b"\t\xff\0",  # a path that is not UTF-8
    ):
        served[:] = [wrong]
        with pytest.raises(SourceAborted) as caught:
            demo.read()
        assert caught.value.reason is Reason.DEMO_GIT_FAILED
        assert caught.value.__context__ is None
    monkeypatch.setattr(sources, "git_offline", real)
    assert demo.read() == demo.expected()  # the control


def test_a_blob_that_does_not_match_its_id_aborts(demo, monkeypatch):
    demo.write()
    real = sources.git_offline

    def wrong(git_dir, *args, **kwargs):
        return b"forged text\n" if "cat-file" in args else real(git_dir, *args, **kwargs)

    monkeypatch.setattr(sources, "git_offline", wrong)
    with pytest.raises(SourceAborted) as caught:
        demo.read()
    assert caught.value.reason is Reason.DEMO_GIT_FAILED
    monkeypatch.setattr(sources, "git_offline", real)
    assert demo.read() == demo.expected()  # the control


def test_the_check_runs_three_plumbing_commands_and_never_writes_the_owners_index(
    demo, monkeypatch
):
    demo.write()
    os.utime(demo.path, (1_000_000_000, 1_000_000_000))  # stale stat data: `git diff` would refresh
    index = demo.roots / ".git" / "index"
    before = index.read_bytes()
    seen = []
    real = sources.git_offline

    def spy(git_dir, *args, **kwargs):
        seen.append(args)
        return real(git_dir, *args, **kwargs)

    monkeypatch.setattr(sources, "git_offline", spy)
    assert demo.read() == demo.expected()
    assert index.read_bytes() == before  # the gate left the owner's index alone

    # a whitelist (ADR 0060, ADR 0061): no command converts, reads the index or runs a configured
    # command; `config` only reads the settings that would make `cat-file` fetch
    def subcommands(calls):
        return [next(a for a in args if a != "--literal-pathspecs") for args in calls]

    assert subcommands(seen) == ["config", "ls-tree", "cat-file"]
    assert seen[0] == ("config", "-z", "--get-regexp", sources._PARTIAL_CLONE)
    # the control: one more command, as the old gate ran, would fail the same assertion
    more = [*seen, ("hash-object", "--", "x")]
    assert subcommands(more) != ["config", "ls-tree", "cat-file"]
    assert not any("--filters" in args or "--textconv" in args for args in seen)


# --- audit A23 (ADR 0061): a partial clone can fetch a missing blob, so it is refused first ---


def abort_reason(error_of_read):
    """The reason of the abort a read raised, after checking it is clean."""
    assert isinstance(error_of_read, SourceAborted)
    assert error_of_read.__context__ is None and error_of_read.args == (error_of_read.reason.value,)
    return error_of_read.reason


def missing_objects(repo) -> int:
    done = run(repo, "rev-list", "--objects", "--missing=print", "--all")
    assert done.returncode == 0
    return sum(1 for line in done.stdout.decode().splitlines() if line.startswith("?"))


# What the partial clone's config keeps after the edit: `clone` made `promisor=true` and
# `partialclonefilter=blob:none`. Audit A24: git 2.44 treats the filter alone as a promisor.
_LIVE_EDITS = {
    "as cloned": [],
    "promisor unset": [("--unset", "remote.origin.promisor")],
    "promisor false": [("remote.origin.promisor", "false")],
    "filter 0": [("--unset", "remote.origin.promisor"), ("remote.origin.partialclonefilter", "0")],
}


@pytest.mark.parametrize("edit", _LIVE_EDITS)
def test_a_partial_clone_is_refused_before_any_object_is_read(roots, tmp_path, monkeypatch, edit):
    source = tmp_path / "source"
    (source / "demo").mkdir(parents=True)
    text = b"An invented request.\n"
    (source / "demo" / "x.md").write_bytes(text)
    commit(source, source / "demo" / "x.md")
    git(source, "config", "uploadpack.allowFilter", "true")
    git(source, "config", "uploadpack.allowAnySHA1InWant", "true")
    clone = tmp_path / "clone"
    allow = ("-c", "protocol.file.allow=always")  # file transport only: nothing leaves the machine
    git(
        tmp_path,
        *allow,
        "clone",
        "-q",
        "--filter=blob:none",
        "--no-checkout",
        source.as_uri(),
        "clone",
    )
    (clone / "demo").mkdir()
    (clone / "demo" / "x.md").write_bytes(text)  # the working tree holds the blob's bytes
    monkeypatch.setattr(sources, "DEMO_REPO", clone)
    monkeypatch.setattr(sources, "DEMO_DIR", clone / "demo")
    for args in _LIVE_EDITS[edit]:
        git(clone, "config", *args)
    before = missing_objects(clone)
    assert before > 0  # the committed blob is not in the clone
    assert missing_objects(clone) == before  # counting fetches nothing
    seen = []
    real = sources.git_offline

    def spy(git_dir, *args, **kwargs):
        seen.append(args)
        return real(git_dir, *args, **kwargs)

    monkeypatch.setattr(sources, "git_offline", spy)
    with pytest.raises(SourceAborted) as caught:
        read_demo_text(clone / "demo" / "x.md")
    assert abort_reason(caught.value) is Reason.DEMO_PARTIAL_CLONE
    # the primary assertion: only `config` ran. Git from 2.45 would also fail `cat-file` here, with
    # the count unchanged; git before 2.45 would fetch, so the count matters on the installed one
    assert [args[0] for args in seen] == ["config"]
    assert missing_objects(clone) == before
    # the liveness control, last: a raw `cat-file` without the guard fetches the blob, so the
    # plant above could have fetched
    monkeypatch.setattr(sources, "git_offline", real)
    oid = git(clone, "ls-tree", "HEAD", "--", "demo/x.md").split()[2]
    assert git(clone, *allow, "cat-file", "blob", oid) == text.decode().strip()
    assert missing_objects(clone) == before - 1


def plant_setting(roots, name):
    if name == "promisor":
        git(roots, "config", "remote.origin.promisor", "true")
    elif name == "extension":
        git(roots, "config", "core.repositoryformatversion", "1")
        git(roots, "config", "extensions.partialClone", "origin")
    elif name == "bare":  # a key with no value is a boolean true to git
        with open(roots / ".git" / "config", "ab") as handle:
            handle.write(b'[remote "origin"]\n\tpromisor\n')
    elif name == "empty value":  # git reads an empty value as false: refused all the same
        git(roots, "config", "remote.origin.promisor", "")
    else:  # any remote's name, and git's "yes"
        git(roots, "config", "remote.a.b.promisor", "yes")


@pytest.mark.parametrize("name", ["promisor", "extension", "bare", "empty value", "other remote"])
def test_a_partial_clone_setting_alone_is_refused(demo, roots, name):
    demo.write()
    assert demo.read() == demo.expected()  # the control: before the setting
    plant_setting(roots, name)
    with pytest.raises(SourceAborted) as caught:
        demo.read()
    assert abort_reason(caught.value) is Reason.DEMO_PARTIAL_CLONE


@pytest.mark.parametrize("value", ["false", "no", "off", "0", "FALSE", " off "])
def test_a_promisor_remote_set_false_reads(demo, roots, value):
    demo.write()
    git(roots, "config", "remote.origin.promisor", value)
    assert demo.read() == demo.expected()  # git's false spellings are honoured
    git(roots, "config", "remote.origin.promisor", "true")
    with pytest.raises(SourceAborted):
        demo.read()  # the control: the same key, true


@pytest.mark.parametrize("value", ["blob:none", "0", "", "false"])
@pytest.mark.parametrize("promisor", [None, "false"])
def test_a_partial_clone_filter_alone_is_refused(demo, roots, promisor, value):
    demo.write()
    if promisor:
        git(roots, "config", "remote.origin.promisor", promisor)
    git(roots, "config", "remote.origin.partialclonefilter", value)
    with pytest.raises(SourceAborted) as caught:
        demo.read()
    assert abort_reason(caught.value) is Reason.DEMO_PARTIAL_CLONE
    # the control: promisor=false with the filter gone is the existing behaviour, a plain read
    git(roots, "config", "--unset", "remote.origin.partialclonefilter")
    assert demo.read() == demo.expected()


def test_a_partial_clone_setting_in_any_scope_is_refused(demo, roots, tmp_path, monkeypatch):
    demo.write()
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_bytes(b'[remote "origin"]\n\tpromisor = true\n')
    with monkeypatch.context() as home_set:
        for key in ("HOME", "USERPROFILE"):
            home_set.setenv(key, str(home))
        with pytest.raises(SourceAborted) as caught:
            demo.read()
    assert caught.value.reason is Reason.DEMO_PARTIAL_CLONE
    assert demo.read() == demo.expected()  # the control: the real global configuration reads


def test_a_commit_check_refusal_never_shows_the_path(roots):
    sentinel = "SENTINEL-a05-path"
    demo_file(roots, "other.md")
    path = demo_file(roots, f"{sentinel}.md", committed=False)
    with pytest.raises(SourceRefused) as caught:
        read_demo_text(path)
    assert caught.value.reason is Reason.DEMO_NOT_COMMITTED
    assert_no_sentinel(sentinel, exc=caught.value)


# --- audit A06: a code is raised after the handler that saw the failure, so no context holds it ---


def test_the_stat_failure_of_the_link_check_leaves_no_context(roots, monkeypatch):
    path = write_jsonl(roots / "synthetic" / "q.jsonl", RECORD)
    real_stat = os.stat

    def stat(p, *args, **kwargs):
        if str(p) == str(path):
            raise PermissionError("SENTINEL-a06-stat")
        return real_stat(p, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    with pytest.raises(SourceAborted) as caught:
        admit(path)
    error = caught.value
    assert error.__context__ is None and error.__cause__ is None
    assert error.args == (Reason.SOURCE_UNREADABLE.value,)
    assert_no_sentinel("SENTINEL-a06-stat", exc=error)


def test_a_file_that_cannot_be_read_or_decoded_leaves_no_context(roots):
    sentinel = "SENTINEL-a06-text"
    bad = roots / "synthetic" / f"{sentinel}.md"
    bad.write_bytes(b"\xff" + sentinel.encode())  # UnicodeDecodeError.object would hold all of it
    gone = bad.with_name("gone.md")
    for path, reason in ((bad, Reason.NOT_UTF8), (gone, Reason.SOURCE_UNREADABLE)):
        with pytest.raises(SourceAborted) as caught:
            read_text(path)
        error = caught.value
        assert error.reason is reason
        assert error.__context__ is None and error.__cause__ is None
        assert error.args == (reason.value,)
        assert_no_sentinel(sentinel, exc=error)
    ok = roots / "synthetic" / "ok.md"
    ok.write_bytes(b"fine\n")
    assert read_text(ok) == "fine\n"  # the control


# --- audit A18 (#156, ADR 0060): HEAD is asked about the lexical path, and a link is refused ---


def _two_siblings(roots, a_text=b"A\n", b_text=b"B\n"):
    a, b = roots / "demo" / "a" / "x.md", roots / "demo" / "b" / "x.md"
    for path, text in ((a, a_text), (b, b_text)):
        path.parent.mkdir(parents=True)
        path.write_bytes(text)
    commit(roots, a, b)
    return a, b


# The two redirect tests below prove the lexical lookup (HEAD is asked about the chosen path, whose
# committed bytes differ from the target's) and the byte check. Only the same-bytes test isolates
# the link rule: there the lookup and the bytes both accept, and the link alone refuses.


def test_a_linked_folder_cannot_redirect_to_a_committed_sibling(roots):
    a, b = _two_siblings(roots)
    assert read_demo_text(a) == "A\n"  # the control: the plain folder reads its own file
    shutil.rmtree(a.parent)
    _link(a.parent, b.parent)  # demo/a is now a link to demo/b
    # on main the read resolved to demo/b/x.md and returned "B\n" for the path the owner chose
    assert refused(read_demo_text, a) is Reason.DEMO_NOT_COMMITTED
    assert read_demo_text(b) == "B\n"  # the target itself still reads


def test_a_link_is_refused_even_when_the_bytes_match(roots):
    a, b = _two_siblings(roots, b"same\n", b"same\n")
    assert read_demo_text(a) == "same\n"
    shutil.rmtree(a.parent)
    _link(a.parent, b.parent)  # the lexical lookup alone accepts: HEAD holds demo/a/x.md, equal
    assert refused(read_demo_text, a) is Reason.DEMO_NOT_COMMITTED  # only the link rule bites


def test_the_question_set_cannot_be_redirected_through_a_linked_demo_folder(roots):
    alt = write_jsonl(roots / "alt" / "questions.jsonl", DEMO)
    demo_questions(roots, {**DEMO, "question": "Another invented question?"})
    commit(roots, alt)
    assert read_demo_records()[0]["question"] == "Another invented question?"  # the control
    shutil.rmtree(roots / "demo")
    _link(roots / "demo", roots / "alt")
    assert refused(read_demo_records) is Reason.DEMO_NOT_COMMITTED  # not alt's committed record


@pytest.mark.parametrize(
    ("mode", "tag", "linked"),
    [
        (stat.S_IFLNK, 0, True),  # a symlink by mode
        (stat.S_IFDIR, 0xA0000003, True),  # a junction (IO_REPARSE_TAG_MOUNT_POINT)
        (stat.S_IFLNK, 0xA000000C, True),  # a Windows symlink
        (stat.S_IFREG, 0, False),  # a regular file, and no tag at all (POSIX has none)
        (stat.S_IFREG, 0x9000001A, False),  # a cloud placeholder: a reparse point, not a link
    ],
)
def test_the_link_rule_is_the_symlink_mode_or_the_name_surrogate_bit(mode, tag, linked):
    info = types.SimpleNamespace(st_mode=mode, st_reparse_tag=tag)
    assert sources._linked(info) is linked  # pyright: ignore[reportArgumentType]
    notag = types.SimpleNamespace(st_mode=mode)  # POSIX stats have no reparse tag at all
    assert sources._linked(notag) is (mode == stat.S_IFLNK)  # pyright: ignore[reportArgumentType]


def test_a_failed_lstat_aborts_without_context(demo, monkeypatch):
    demo.write()
    assert demo.read() == demo.expected()  # the control: the unpatched read passes
    real = os.lstat

    def lstat(path, *args, **kwargs):
        if os.path.normcase(str(path)) == os.path.normcase(str(demo.path)):
            raise PermissionError("SENTINEL-a18")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", lstat)
    with pytest.raises(SourceAborted) as caught:
        demo.read()
    error = caught.value
    assert error.reason is Reason.SOURCE_UNREADABLE
    assert error.__context__ is None and error.__cause__ is None
    assert_no_sentinel("SENTINEL-a18", exc=error)


@pytest.mark.skipif(sys.platform == "win32", reason="a file symlink needs a privilege on Windows")
def test_a_file_symlink_to_a_committed_sibling_is_refused(roots):
    sibling = roots / "demo" / "sibling.md"
    link = roots / "demo" / "x.md"
    sibling.write_bytes(b"same\n")
    link.write_bytes(b"same\n")
    commit(roots, sibling, link)
    assert read_demo_text(sibling) == read_demo_text(link) == "same\n"  # the control
    link.unlink()
    os.symlink(sibling, link)
    assert refused(read_demo_text, link) is Reason.DEMO_NOT_COMMITTED
    assert read_demo_text(sibling) == "same\n"
