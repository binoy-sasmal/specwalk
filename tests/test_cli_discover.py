"""`specwalk discover` (T1, #132): the terminal check, the request gate, the console and the
exit paths. The shipped registry is used, with its provider adapter replaced by a scripted fake,
and no key is set: no model is ever called. Synthetic text only."""

import hashlib
import json
import os
import re
import sys
from pathlib import Path

import pytest
from conftest import assert_no_sentinel
from support_agents import (
    ASK,
    CORPUS,
    DONE,
    DRAFT,
    EXPERIMENT,
    QUESTIONS,
    REPORT,
    REQUEST,
    completion,
    connections,  # noqa: F401  (a fixture)
    draft,
    hostile_corpus,
    no_real_embedder,  # noqa: F401  (a fixture)
    question,
    read_block,
    report,
    scripted,
    search,
)
from support_git import commit
from test_agents_log import raw

from specwalk import attempts, cli, embedding, paths
from specwalk.agents import engine
from specwalk.agents import gateway as gateway_module
from specwalk.agents.errors import AgentAborted, AgentRefused
from specwalk.agents.errors import Reason as AgentReason
from specwalk.agents.scout_tools import ScoutTools
from specwalk.duplicates import shown
from specwalk.llm import registry
from specwalk.llm.base import LlmAborted, LlmRefused
from specwalk.llm.base import Reason as LlmReason
from specwalk.rag import config, run, sources
from specwalk.rag.config import RagAborted, RagRefused
from specwalk.rag.retrieve import FakeEmbedder
from specwalk.rag.sources import Reason as SourceReason
from specwalk.rag.sources import SourceAborted, SourceRefused

SECRET = "SENTINEL-cli-8e42"
ID = re.compile(r"run-eng-[0-9a-f]{26}")


class Stream:
    def __init__(self, tty: bool = True):
        self.tty = tty

    def isatty(self):
        return self.tty


class FakeSys:
    """What `cli.sys` shows: two streams that say whether they are terminals. Output still goes
    to the real streams, which `capsys` holds (it replaces them again when the test runs)."""

    def __init__(self):
        self.stdin, self.stdout = Stream(), Stream()

    @property
    def stderr(self):
        return sys.stderr


class Terminal:
    """A terminal for one test: scripted keystrokes, the model's script and the demo folder."""

    def __init__(self, capsys, monkeypatch, tmp_path):
        self.capsys, self.demo, self.repo = capsys, tmp_path / "demo", tmp_path
        self.demo.mkdir()
        self.fake_sys = FakeSys()
        self._out = ""
        self._err = ""
        self.keys: list = []
        self.adapter = scripted()
        monkeypatch.setattr(sources, "DEMO_DIR", self.demo)
        monkeypatch.setattr(sources, "DEMO_REPO", tmp_path)  # a demo file reads only as committed
        monkeypatch.setattr(sources, "DATA_DIR", tmp_path / "data")
        self.monkeypatch = monkeypatch
        self.embedder = FakeEmbedder()
        self.records: list[bytes] = []  # what the fake loader was given
        monkeypatch.setattr(cli, "load_embedder", self.load)  # the real one reads model files
        self._waiting: list[Path] = []  # files to commit with the next commit: one commit, not two
        self._booting = True
        self.use_corpus(CORPUS)  # the real corpus is fetched, never read by a test
        self._booting = False
        monkeypatch.setattr(cli, "sys", self.fake_sys)
        monkeypatch.setattr("builtins.input", self.read)
        monkeypatch.setitem(registry.ADAPTERS, "openai_compat", lambda provider: self.adapter)

    def load(self, record: bytes):
        self.records.append(record)
        return self.embedder

    def use_corpus(self, corpus, questions=None):
        """The corpus `frozen_corpus` returns, and the owner's questions about it."""
        self.monkeypatch.setattr(config, "frozen_corpus", lambda: corpus)
        self.use_questions(QUESTIONS if questions is None else questions)

    def write(self, name: str, text: str, *, committed: bool = True) -> Path:
        """A demo file, with LF line ends, committed unless the test says otherwise (ADR 0057).
        The repository is made on the first commit."""
        path = self.demo / name
        path.write_text(text, encoding="utf-8", newline="\n")
        if committed:
            self._waiting.append(path)
        else:  # an edit left uncommitted on purpose must not ride along with a later commit
            self._waiting = [p for p in self._waiting if p != path]
        if not self._booting:  # the first write after the setup commits the questions with it
            self.flush()
        return path

    def flush(self) -> None:
        """Commit what is waiting, in one commit."""
        waiting = [p for p in dict.fromkeys(self._waiting) if p.exists()]
        self._waiting.clear()
        if waiting:
            commit(self.repo, *waiting)

    def use_questions(self, records, *, committed: bool = True):
        text = "".join(json.dumps(r) + "\n" for r in records)
        self.write("questions.jsonl", text, committed=committed)

    def read(self, prompt=""):
        item = self.keys.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def text(self) -> str:
        """Everything printed to stdout so far."""
        captured = self.capsys.readouterr()
        self._out, self._err = self._out + captured.out, self._err + captured.err
        return self._out

    def err(self) -> str:
        """What was printed to stderr since the last call."""
        self.text()
        shown, self._err = self._err, ""
        return shown

    def request(self, text: str = REQUEST, name: str = "request.md", *, committed=True) -> str:
        return str(self.write(name, text, committed=committed))

    def play(self, model: list, keys: list) -> None:
        """Script the model, then one valid experiment, for a run that gets that far."""
        self.adapter.script.extend(completion(i) for i in [*model, EXPERIMENT, DRAFT])
        self.keys.extend(keys)

    def engagement(self) -> str:
        found = ID.search(self.text())
        assert found
        return found.group(0)


@pytest.fixture(autouse=True)
def no_key(monkeypatch, no_real_embedder):  # noqa: F811
    monkeypatch.delenv("GROQ_API_KEY", raising=False)  # even if set, the adapter is replaced


@pytest.fixture
def term(capsys, monkeypatch, tmp_path, connections):  # noqa: F811
    return Terminal(capsys, monkeypatch, tmp_path)


def events_of(eid: str) -> list:
    reader = engine.open_log(eid, "ro")
    try:
        return reader.events()
    finally:
        reader.close()


def head_line(eid: str, at: int = -1) -> str:
    """The `head:` line of one logged event, read from the log itself."""
    event = events_of(eid)[at]
    return f"head: {event.seq}:{event.hash}"


def test_discover_runs_an_interview_to_the_end(term):
    term.play([ASK, DONE, REPORT], ["unknown"])
    assert cli.main(["discover", term.request()]) == 0
    assert term.err() == ""
    lines = term.text().splitlines()
    assert ID.fullmatch(lines[0].removeprefix("engagement: "))
    assert lines[1:] == [
        "[1/8] Which teams will use it first?",
        "embedding: 8/8",  # the corpus's blocks, once: the candidate reuses them
        "result: done (spec_written), questions asked: 1, tool calls: 0, findings: 0",
        head_line(term.engagement()),
        "experiment: larger_top_k 5 -> 8; hits 3/3 -> 3/3, gained 0, lost 0 (unchanged)",
        lines[-1],  # the spec line: its own test checks the hash
    ]
    assert SPEC_LINE.fullmatch(lines[-1])
    assert term.records == [b""]  # the fake loader was the embedder, given the (absent) record


def test_discover_refuses_without_a_terminal(term):
    path = term.request()
    for stdin_tty, stdout_tty in [(False, True), (True, False), (False, False)]:
        term.fake_sys.stdin.tty, term.fake_sys.stdout.tty = stdin_tty, stdout_tty
        assert cli.main(["discover", path]) == 1
        assert term.err() == "refused: stakeholder_not_interactive\n"
        assert term.text() == "" and not run.RUNS_DIR.exists()
    term.fake_sys.stdin.tty = term.fake_sys.stdout.tty = True  # the control
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", path]) == 0


def test_the_request_goes_through_the_gate(term, tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "r.md").write_text("x", encoding="utf-8")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "r.md").write_text("x", encoding="utf-8")
    synthetic = sources.SYNTHETIC_DIR / "docs" / "options.md"
    target = tmp_path / "data" / "r.md"
    os.link(target, term.demo / "linked.md")
    (term.demo / "r.txt").write_text("x", encoding="utf-8")
    cases = {
        str(target): "source_forbidden",
        str(tmp_path / "other" / "r.md"): "source_unknown",
        str(synthetic): "source_unknown",
        str(sources.CORPUS_DIR / sources.CORPUS_SHA / "docs" / "usage" / "x.md"): "source_unknown",
        str(term.demo / "linked.md"): "source_hard_linked",
        str(term.demo / "r.txt"): "source_unknown",
    }
    for path, code in cases.items():
        assert cli.main(["discover", path]) == 1
        assert term.err() == f"refused: {code}\n"
        assert not run.RUNS_DIR.exists()
    term.play([DONE, REPORT], [])  # the control: the same text, in the demo folder
    assert cli.main(["discover", term.request()]) == 0


def test_the_console_holds_fixed_text_ids_counts_and_shown_questions(term):
    term.play([ASK, "junk " + SECRET], ["answer " + SECRET])  # then three bad outputs
    term.adapter.script.extend(completion("junk " + SECRET) for _ in range(2))
    assert cli.main(["discover", term.request(REQUEST + SECRET)]) == 1  # a stop exits 1
    shown = term.text() + term.err()
    assert SECRET not in shown  # neither the request, nor the answer, nor the model's output
    assert "result: stopped (malformed_limit), questions asked: 1" in shown


def test_the_question_display_neutralises_control_characters(term):
    term.play(
        ['{"action": "ask", "question": "Use \\u001b[31mred?", "topic": "other"}', DONE, REPORT],
        ["a"],
    )
    assert cli.main(["discover", term.request()]) == 0
    text = term.text()
    assert "\\u001b[31mred?" in text and "\x1b" not in text


FORGED = (
    "Pick one\nresult: done (spec_written), questions asked: 8\n"
    "spec: runs/x/spec.md sha256=" + "a" * 64 + "\nhead: 1:" + "a" * 64 + "\nstopped: runs/x/"
    "stopped.md sha256=" + "a" * 64 + "\tend"
)


def test_a_question_cannot_forge_the_clis_own_lines(term, monkeypatch):
    # audit A08: `shown` keeps LF and tab, so a question could end a line and start a `result:` one
    monkeypatch.setenv("COLUMNS", "80")
    term.play(
        [json.dumps({"action": "ask", "question": FORGED, "topic": "other"}), DONE, REPORT], ["a"]
    )
    assert cli.main(["discover", term.request()]) == 0
    lines = term.text().splitlines()
    (first,) = [i for i, line in enumerate(lines) if line.startswith("[1/")]  # one question
    end = next(i for i in range(first + 1, len(lines)) if not lines[i].startswith("  "))
    question_lines = lines[first:end]
    assert len(question_lines) > 1 and all(len(line) <= 80 for line in question_lines)
    assert lines[end] == "embedding: 8/8"  # the question ends where the CLI goes on
    assert len([line for line in lines if line.startswith("result:")]) == 1  # the CLI's own
    assert len([line for line in lines if line.startswith("spec:")]) == 1
    assert len([line for line in lines if line.startswith("head:")]) == 1
    assert not [line for line in lines if line.startswith("stopped:")]  # nothing stopped
    joined = "".join(line[2:] for line in question_lines[1:])
    assert "Pick one\\nresult: done" in question_lines[0] and "\\tend" in joined  # LF, tab visible
    assert "\n" in shown(FORGED)  # the negative control: `shown` alone still holds a raw LF


def padded_to_wrap() -> str:
    """The audit's question: spaces push each forged line to the start of an 80-column row."""
    text = "Who will use it?"
    for row, forged in enumerate(["result: done (spec_written)", "spec: runs/x/spec.md"], 1):
        text += " " * (80 * row - len("[1/8] " + text)) + forged
    return text


WIDE = (
    "\u8ab0\u304c\u4f7f\u3044\u307e\u3059\u304b" * 12
    + " result: done (spec_written) "
    + "\u8ab0" * 90
)


@pytest.mark.parametrize(
    ("question", "columns", "width"),
    [(padded_to_wrap(), 80, 80), (WIDE, 80, 40), (padded_to_wrap(), 10, 20)],
    ids=["padded with spaces", "wide characters", "a very narrow terminal"],
)
def test_no_part_of_a_question_starts_a_screen_line(monkeypatch, capsys, question, columns, width):
    """B10: the console wraps the question itself, so the terminal has nothing left to wrap."""
    assert len(question) <= 500
    monkeypatch.setenv("COLUMNS", str(columns))
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    assert cli._answer(1, 8, question) == "yes"
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) > 1 and lines[0].startswith("[1/8] ")
    assert all(line.startswith("  ") for line in lines[1:])
    assert all(len(line) <= width for line in lines)  # a wide character takes two columns
    assert columns >= 20 or max(len(line) for line in lines) > columns  # the floor is used
    assert "result:" in "".join(line[2:] for line in lines[1:])  # the forged text is all shown


def test_empty_and_overlong_answers_are_prompted_again_not_recorded(term):
    term.play([ASK, DONE, REPORT], ["", "   ", "x" * 501, "x" * 500])
    assert cli.main(["discover", term.request()]) == 0
    assert term.text().count("answer must be 1 to 500 characters") == 3
    reader = engine.open_log(term.engagement(), "ro")
    answers = [e.payload["text"] for e in reader.events() if e.kind == "answer_recorded"]
    reader.close()
    assert answers == ["x" * 500]  # the control: the cap itself passes


def test_end_of_input_aborts_and_the_engagement_stays_resumable(term):
    term.play([ASK, DONE, REPORT], [EOFError()])
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == "aborted: answer_input_closed\n"
    term.keys.append("fine")
    assert cli.main(["discover", "--resume", term.engagement()]) == 0
    assert "result: done (spec_written)" in term.text()


def test_ctrl_c_prints_the_resume_hint_and_the_resume_completes(term):
    term.play([ASK, DONE, REPORT], [KeyboardInterrupt()])
    assert cli.main(["discover", term.request()]) == 1
    err = term.err()
    assert err == f"interrupted; resume with: specwalk discover --resume {term.engagement()}\n"
    term.keys.append("fine")
    assert cli.main(["discover", "--resume", term.engagement()]) == 0
    assert term.text().count("[1/8] Which teams will use it first?") == 2  # shown again


def test_request_and_resume_are_exclusive(term):
    for argv in (
        ["discover"],
        ["discover", "r.md", "--resume", "run-eng-x"],
        ["discover", "r.md", "--verify", "run-eng-x"],
        ["discover", "--resume", "run-eng-x", "--verify", "run-eng-x"],
    ):
        with pytest.raises(SystemExit) as caught:
            cli.main(argv)
        assert caught.value.code == 2
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", term.request()]) == 0  # the control


@pytest.mark.parametrize(
    ("handle", "code"),
    [("run-eng-" + "0" * 26, "engagement_unknown"), ("nonsense", "engagement_id_malformed")],
)
def test_resume_of_an_unknown_or_malformed_handle(term, handle, code):
    term.flush()  # a resume names no request file: the question set still has to be committed
    assert cli.main(["discover", "--resume", handle]) == 1
    assert term.err() == f"aborted: {code}\n"
    # a handle is printed only once it is well formed: raw argv never reaches stdout
    assert term.text() == ("" if code == "engagement_id_malformed" else f"engagement: {handle}\n")


def test_an_empty_resume_handle_is_refused_cleanly_and_ctrl_c_hints_a_valid_handle_only(term):
    assert cli.main(["discover", "--resume", ""]) == 1
    assert term.err() == "aborted: engagement_id_malformed\n" and term.text() == ""
    term.play([ASK], [KeyboardInterrupt()])  # the control: a started engagement hints its handle
    assert cli.main(["discover", term.request()]) == 1
    assert term.err().endswith(f"--resume {term.engagement()}\n")


def test_resume_of_a_closed_engagement_is_refused(term):
    term.play([DONE, REPORT], [])
    cli.main(["discover", term.request()])
    assert cli.main(["discover", "--resume", term.engagement()]) == 1
    assert term.err() == "refused: engagement_closed\n"


FAMILIES = [
    (AgentRefused(AgentReason.ENGAGEMENT_CLOSED), "refused: engagement_closed"),
    (AgentAborted(AgentReason.EVENT_LOG_CORRUPT, "chain"), "aborted: event_log_corrupt:chain"),
    (RagRefused(config.Reason.RUN_EXISTS), "refused: run_exists"),
    (
        RagAborted(config.Reason.CONFIG_INVALID, config.Detail.INVALID_VALUE),
        "aborted: config_invalid:invalid_value",
    ),  # fmt: skip
    (SourceRefused(SourceReason.UNKNOWN), "refused: source_unknown"),
    (SourceAborted(SourceReason.NOT_UTF8), "aborted: source_not_utf8"),
    (SourceAborted(SourceReason.DEMO_PARTIAL_CLONE), "aborted: demo_partial_clone"),
    (LlmRefused(LlmReason.PROVIDER_URL_REFUSED), "refused: provider_url_refused"),
    (LlmAborted(LlmReason.PROVIDER_KEY_MISSING), "aborted: provider_key_missing"),
]


@pytest.mark.parametrize(("error", "line"), FAMILIES)
def test_the_error_families_print_their_fixed_code_only(term, monkeypatch, error, line):
    def failing(*args, **kwargs):
        raise error

    monkeypatch.setattr(engine, "run", failing)
    term.play([], [])
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == line + "\n"


def test_anything_else_prints_only_a_fixed_code_and_an_error_record(term, monkeypatch):
    def failing(*args, **kwargs):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(engine, "run", failing)
    assert cli.main(["discover", term.request()]) == 1
    err = term.err()
    assert re.fullmatch(r"aborted: unexpected_error \(error record: [0-9a-f]{32}\.txt\)\n", err)
    assert SECRET not in term.text()
    assert_no_sentinel(SECRET, folder=paths.ERRORS_DIR)  # frames only, never a message


def test_a_model_runtime_error_reaches_the_console_as_a_code(term):
    term.play([RuntimeError(SECRET)], [])
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == "aborted: model_call_unexpected\n"


# --- the corpus: loaded before anything is asked, and never echoed ---

REAL_FROZEN_CORPUS = config.frozen_corpus  # kept before any test patches it
HEAD, BODY, CLAIM = "SENTINEL-h", "SENTINEL-b", "SENTINEL-c"


def test_a_missing_corpus_aborts_before_anything_is_asked_or_created(term, monkeypatch, tmp_path):
    monkeypatch.setattr(sources, "CORPUS_DIR", tmp_path / "no-corpus")  # nothing there
    monkeypatch.setattr(config, "frozen_corpus", REAL_FROZEN_CORPUS)  # the real loader and code
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == "aborted: corpus_missing\n"
    assert term.text() == "" and not run.RUNS_DIR.exists()
    term.use_corpus(CORPUS)  # the control: with a corpus the same request runs
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", term.request()]) == 0


def logged(text: str) -> bool:
    return any(text.encode() in p.read_bytes() for p in run.RUNS_DIR.rglob("*") if p.is_file())


def test_corpus_sentinels_never_reach_the_console_or_the_errors(term):
    files = {"docs/a.md": f"# {HEAD}\n\nalpha {BODY} beta\n"}
    tools = ScoutTools.build(hostile_corpus(files))
    ((raw, _),) = tools.search("alpha")
    rendered = tools.rendered(raw)
    cited = {"kind": "evidence", "claim": CLAIM, "locators": [rendered]}
    stderr = []
    term.use_corpus(hostile_corpus(files), [question(1, "alpha", "docs/a.md", HEAD)])
    term.play([DONE, search("alpha"), read_block(rendered), report(cited)], [])
    assert cli.main(["discover", term.request()]) == 0  # to done
    assert "tool calls: 2, findings: 1" in term.text()
    term.play([DONE, "junk", "junk", "junk"], [])
    assert cli.main(["discover", term.request()]) == 1  # to a stop
    stderr.append(term.err())
    term.play([DONE, RuntimeError(BODY)], [])
    assert cli.main(["discover", term.request()]) == 1  # to an abort from the model call
    stderr.append(term.err())
    assert stderr[-1] == "aborted: model_call_unexpected\n"
    long = {"docs/a.md": f"# ok\n\nfine\n\n## {HEAD}{'h' * 1000}\n\nalpha {BODY}\n"}
    term.use_corpus(hostile_corpus(long), [question(1, "fine", "docs/a.md", "ok")])
    assert cli.main(["discover", term.request()]) == 1  # to an abort from the corpus itself
    stderr.append(term.err())
    assert stderr[-1] == "aborted: scout_index_invalid:locator_too_long\n"
    shown = term.text() + "".join(stderr)
    assert not [s for s in (HEAD, BODY, CLAIM) if s in shown]
    assert_no_sentinel(BODY, folder=run.RUNS_DIR)  # not even the log holds a block body
    assert logged(HEAD) and logged(CLAIM)  # the controls: locators and claims are in the log


# --- the retrieval experiment (T3, #134; ADR 0055) ---

HEADING, QUESTION_TEXT, CHUNK, MODEL = "SENTINEL-eh", "SENTINEL-eq", "SENTINEL-ec", "SENTINEL-em"
FIXED_LINE = re.compile(
    r"engagement: run-eng-[0-9a-f]{26}"
    r"|\[\d+/8\] .*"
    r"|embedding: \d+/\d+"
    r"|result: (done|stopped) \(\w+\), questions asked: \d+, tool calls: \d+, findings: \d+"
    r"|head: [1-9]\d*:[0-9a-f]{64}"
    r"|experiment: (larger_top_k|reweight_fusion) [\d.]+ -> [\d.]+; "
    r"hits \d+/\d+ -> \d+/\d+, gained \d+, lost \d+ \((improved|unchanged|worse)\)"
    r"|spec: runs/run-eng-[0-9a-f]{26}/spec\.md sha256=[0-9a-f]{64}"
    r"|stopped: runs/run-eng-[0-9a-f]{26}/stopped\.md sha256=[0-9a-f]{64}"
)
SPEC_LINE = re.compile(r"spec: runs/run-eng-[0-9a-f]{26}/spec\.md sha256=[0-9a-f]{64}")


def sentinel_set(term):
    files = {"docs/a.md": f"# {HEADING}\n\nalpha {CHUNK} beta\n"}
    term.use_corpus(
        hostile_corpus(files), [question(1, f"{QUESTION_TEXT} alpha", "docs/a.md", HEADING)]
    )


def test_discover_prints_only_counts_and_closed_names(term):
    sentinel_set(term)
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", term.request()]) == 0
    out, err = term.text(), term.err()
    lines = out.splitlines()
    assert err == "" and all(FIXED_LINE.fullmatch(line) for line in lines), lines
    assert lines[-2] == (
        "experiment: larger_top_k 5 -> 8; hits 1/1 -> 1/1, gained 0, lost 0 (unchanged)"
    )
    assert SPEC_LINE.fullmatch(lines[-1])
    # a stop: junk model output holding a sentinel never reaches the console either
    term.play([DONE, REPORT, "junk " + MODEL, "junk " + MODEL, "junk " + MODEL], [])
    assert cli.main(["discover", term.request()]) == 1
    shown = term.text() + term.err()
    assert "result: stopped (malformed_limit)" in shown
    assert not [s for s in (QUESTION_TEXT, HEADING, CHUNK, MODEL) if s in shown]


BAD_SETS = [
    ([question(2, "x", "docs/options.md", "nope")], "expected_unmapped:heading_absent (demo-q02)"),
    ([question(3, "x", "docs/zz.md", "x")], "expected_unmapped:doc_absent (demo-q03)"),
    (
        [{**question(4, "x", "docs/options.md", "quietHours"), "type": 9}],
        "demo_questions_invalid:invalid_value (demo-q04)",
    ),
]


@pytest.mark.parametrize(("questions", "error"), BAD_SETS)
def test_a_bad_question_set_fails_before_any_model_call(term, questions, error):
    term.use_questions([QUESTIONS[0], *questions])
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == f"aborted: {error}\n" and term.text() == ""
    assert not run.RUNS_DIR.exists() and term.adapter.calls == []
    term.use_questions(QUESTIONS)  # the control: the good set runs
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", term.request()]) == 0


def test_a_typo_in_a_heading_never_shows_the_question_or_the_heading(term):
    sentinel_set(term)
    term.use_questions([question(5, QUESTION_TEXT, "docs/a.md", HEADING + "-typo")])
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == "aborted: expected_unmapped:heading_absent (demo-q05)\n"
    assert term.text() == "" and not run.RUNS_DIR.exists()


def test_a_missing_or_foreign_question_file_is_a_gate_error(term):
    questions = term.demo / "questions.jsonl"
    questions.unlink()
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == "aborted: source_unreadable\n"
    term.write("questions.jsonl", '{"id": "demo-q01"}\n')  # no marker: incomplete, so an abort
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == "aborted: record_malformed\n"
    term.write("questions.jsonl", '{"id": "demo-q01", "demo": false}\n')  # judged: a refusal
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == "refused: record_not_demo\n"
    term.write("questions.jsonl", "not json\n")
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == "aborted: record_malformed\n"


def test_an_embedder_abort_prints_its_code(term, monkeypatch):
    def unbound(record):
        raise attempts.Aborted(
            attempts.Reason.EMBEDDING_FILES_UNBOUND, attempts.Detail.MODEL_FILE_MISSING
        )

    monkeypatch.setattr(cli, "load_embedder", unbound)
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == "aborted: embedding_files_unbound:model_file_missing\n"
    assert term.text() == "" and not run.RUNS_DIR.exists() and not paths.ERRORS_DIR.exists()


def test_the_shipped_embedder_reference_is_the_one_the_tests_replace():
    assert cli.load_embedder is embedding.load_embedder  # patching `cli.load_embedder` reaches it


def test_the_embedder_is_loaded_once_and_after_the_early_refusals(term):
    term.fake_sys.stdin.tty = False
    assert cli.main(["discover", term.request()]) == 1  # no terminal
    term.fake_sys.stdin.tty = True
    assert cli.main(["discover", term.request("   \n")]) == 1  # an empty request
    assert term.err().splitlines() == [
        "refused: stakeholder_not_interactive",
        "refused: request_empty",
    ]
    assert term.records == []  # neither loads the embedder
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", term.request()]) == 0
    assert term.records == [b""]  # the control: loaded once, with the (absent) record's bytes


def test_an_oversized_request_is_refused_before_the_embedder_loads(term):
    assert cli.main(["discover", term.request("x" * 2_001)]) == 1
    assert term.err() == "refused: request_too_large\n" and term.text() == ""
    assert term.records == [] and not run.RUNS_DIR.exists()
    term.play([DONE, REPORT], [])  # the control: the cap itself passes and loads the embedder
    assert cli.main(["discover", term.request("x" * 2_000)]) == 0
    assert term.records == [b""]


def test_the_record_is_the_working_tree_manifest(term):
    paths.MANIFESTS_DIR.mkdir(parents=True)
    (paths.MANIFESTS_DIR / "embedding.json").write_bytes(b'{"an": "invented record"}')
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", term.request()]) == 0
    assert term.records == [b'{"an": "invented record"}']


def test_the_corpus_is_loaded_once_per_run(term, monkeypatch):
    loaded = []
    monkeypatch.setattr(config, "frozen_corpus", lambda: loaded.append(1) or CORPUS)
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", term.request()]) == 0
    assert loaded == [1]
    term.play([ASK, DONE, REPORT], [KeyboardInterrupt()])
    assert cli.main(["discover", term.request()]) == 1
    term.keys.append("fine")
    assert cli.main(["discover", "--resume", ID.findall(term.text())[-1]]) == 0
    assert loaded == [1, 1, 1]  # one per run, the resume included


def test_a_resume_rebuilds_the_bench_and_a_changed_question_set_aborts_it(term):
    term.play([ASK, DONE, REPORT], [KeyboardInterrupt()])
    assert cli.main(["discover", term.request()]) == 1
    handle = term.engagement()
    assert len(term.records) == 1
    term.keys.append("fine")
    assert cli.main(["discover", "--resume", handle]) == 0
    assert len(term.records) == 2  # the bench is rebuilt: the fingerprint check needs it
    assert "experiment: larger_top_k" in term.text()
    term.err()
    term.play([ASK, DONE, REPORT], [KeyboardInterrupt()])
    assert cli.main(["discover", term.request()]) == 1
    handle = [m for m in ID.findall(term.text())][-1]
    term.err()
    term.use_questions(QUESTIONS[:2])
    term.keys.append("fine")
    assert cli.main(["discover", "--resume", handle]) == 1
    assert term.err() == "aborted: engagement_fingerprint_mismatch:dev_questions\n"


def test_the_progress_lines_are_fixed_text_and_integers(term):
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", term.request()]) == 0
    progress = [x for x in term.text().splitlines() if x.startswith("embedding")]
    assert progress and all(re.fullmatch(r"embedding: \d+/\d+", x) for x in progress)


# --- the spec (T4, #135; ADR 0056) ---

REQ_S, ANS_S, CLAIM_S, GOAL_S = (
    "SENTINEL-sreq",
    "SENTINEL-sans",
    "SENTINEL-sclaim",
    "SENTINEL-sgoal",
)


def spec_script(term):
    tools = ScoutTools.build(CORPUS)
    raw = tools.search("quietHours")[0][0]
    cited = {"kind": "evidence", "claim": CLAIM_S + " <b>x</b>", "locators": [tools.rendered(raw)]}
    spec = draft("f1", goal=f"{GOAL_S} ![x](https://example.invalid/y)")
    script = [ASK, DONE, search("quietHours"), report(cited), EXPERIMENT, spec]
    term.adapter.script.extend(completion(i) for i in script)
    term.keys.append(ANS_S)


def test_discover_writes_the_spec_and_prints_its_path_and_hash_only(term):
    spec_script(term)
    assert cli.main(["discover", term.request(REQUEST + REQ_S)]) == 0
    out, err = term.text(), term.err()
    eid = term.engagement()
    line = out.splitlines()[-1]
    assert err == "" and SPEC_LINE.fullmatch(line), line
    assert line.startswith(f"spec: runs/{eid}/spec.md sha256=")
    data = (run.RUNS_DIR / eid / "spec.md").read_bytes()
    printed = line.rsplit("=", 1)[1]
    assert hashlib.sha256(data).hexdigest() == printed
    reader = engine.open_log(eid, "ro")
    logged = [e.payload for e in reader.events() if e.kind == "spec_written"]
    reader.close()
    assert logged == [{"name": "spec.md", "sha256": printed, "size": len(data)}]
    assert all(FIXED_LINE.fullmatch(x) or x.startswith("[1/8]") for x in out.splitlines())
    for sentinel in (REQ_S, ANS_S, CLAIM_S, GOAL_S):
        assert sentinel not in out + err  # the console holds none of the text
        assert sentinel.encode() in data  # the control: the file does, escaped
    assert b"![x]" not in data and b"<b>" not in data


def test_a_failed_spec_write_prints_its_code_and_the_resume_completes(term, monkeypatch):
    spec_script(term)
    real = Path.write_bytes

    def failing(self, data):
        raise OSError(SECRET)

    monkeypatch.setattr(Path, "write_bytes", failing)
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == "aborted: spec_write_failed\n"  # no error record, no path, no message
    assert not paths.ERRORS_DIR.exists()
    assert SECRET not in term.text()
    monkeypatch.setattr(Path, "write_bytes", real)
    assert cli.main(["discover", "--resume", term.engagement()]) == 0
    assert SPEC_LINE.search(term.text())


# --- audit A05: the owner's files are read only as committed (ADR 0057) ---


def test_an_uncommitted_request_is_refused_before_anything_loads(term):
    path = term.request(committed=False)
    assert cli.main(["discover", path]) == 1
    assert term.err() == "refused: demo_not_committed\n"
    assert term.text() == "" and not run.RUNS_DIR.exists()
    assert term.records == [] and term.adapter.calls == []  # no embedder, no model, no folder
    commit(term.repo, path)  # the control: the same file, committed
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", path]) == 0


def test_an_edited_request_is_refused_until_it_is_committed(term):
    path = term.request()
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", path]) == 0  # the control
    term.err()
    term.text()
    term.request(REQUEST + " An edit.", committed=False)
    assert cli.main(["discover", path]) == 1
    assert term.err() == "refused: demo_not_committed\n"


def test_an_edited_question_set_is_refused_before_the_embedder_loads(term):
    path = term.request()
    term.use_questions(QUESTIONS[:2], committed=False)  # the owner edited it, and did not commit
    assert cli.main(["discover", path]) == 1
    assert term.err() == "refused: demo_not_committed\n"
    assert term.records == [] and not run.RUNS_DIR.exists() and term.adapter.calls == []
    commit(term.repo, term.demo / "questions.jsonl")
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", path]) == 0  # the control


def test_a_missing_request_is_still_an_abort_not_a_refusal(term):
    assert cli.main(["discover", str(term.demo / "missing.md")]) == 1
    assert term.err() == "aborted: source_unreadable\n"


# --- the rate limit: an abort that names how to resume (ADR 0057) ---


def test_a_rate_limit_abort_prints_its_code_and_how_to_resume(term):
    from specwalk.llm.base import ProviderUnavailable

    term.play([ProviderUnavailable(86400), DONE, REPORT], [])
    assert cli.main(["discover", term.request()]) == 1
    handle = term.engagement()
    assert term.err() == (
        "rate limited; the provider asks for a wait of 86400 s\n"
        f"aborted: provider_rate_limited; resume with: specwalk discover --resume {handle}\n"
    )
    assert cli.main(["discover", "--resume", handle]) == 0  # the resume completes the engagement
    assert term.err() == ""


def test_other_aborts_print_no_resume_hint(term):
    term.play([LlmAborted(LlmReason.PROVIDER_REQUEST_REJECTED), DONE, REPORT], [])
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == "aborted: provider_request_rejected\n"


# --- audit A12: a prompt over its cap is a stop, printed like any other ---


def test_the_cli_prints_the_stop(term, monkeypatch):
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "interviewer", 10)  # no prompt fits
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", term.request()]) == 1  # a stop exits 1
    assert "result: stopped (prompt_too_large), questions asked: 0" in term.text()
    assert term.err() == "" and term.adapter.calls == []  # nothing was sent


# --- verifying an engagement offline (#184) ---


def folder_bytes(eid: str) -> dict:
    folder = run.RUNS_DIR / eid
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()
    }


def verified(term, eid: str, code: int = 0, *extra: str) -> str:
    """Run `--verify`; what it printed to stdout, this command only."""
    before = term.text()
    assert cli.main(["discover", "--verify", eid, *extra]) == code
    return term.text()[len(before) :]


def finished_spec(term) -> str:
    spec_script(term)
    assert cli.main(["discover", term.request(REQUEST + REQ_S)]) == 0
    return term.engagement()


def test_verify_prints_only_fixed_text_and_needs_no_terminal_or_key(term):
    eid = finished_spec(term)
    before, calls = folder_bytes(eid), len(term.adapter.calls)
    reader = engine.open_log(eid, "ro")
    events = reader.events()
    reader.close()
    term.fake_sys.stdin.tty = term.fake_sys.stdout.tty = False
    assert "GROQ_API_KEY" not in os.environ
    out = verified(term, eid)
    spec = hashlib.sha256(before["spec.md"]).hexdigest()
    assert out.splitlines() == [
        f"engagement: {eid}",
        "embedding: 8/8",
        f"verified: done, events: {len(events)}, measured again: baseline and candidate",
        f"head: {events[-1].seq}:{events[-1].hash}",
        f"spec: runs/{eid}/spec.md sha256={spec} (matches the log)",
    ]
    err = term.err()
    assert err == ""
    assert len(term.adapter.calls) == calls and folder_bytes(eid) == before
    for sentinel in (REQ_S, ANS_S, CLAIM_S, GOAL_S):
        assert sentinel not in out + err
        assert sentinel.encode() in before["spec.md"]  # the control: the file does hold it
    assert cli.main(["discover", "--resume", eid]) == 1  # the control: a resume needs a terminal
    assert term.err() == "refused: stakeholder_not_interactive\n"


def test_an_edited_or_deleted_spec_prints_its_code_only(term):
    eid = finished_spec(term)
    path = run.RUNS_DIR / eid / "spec.md"
    data = path.read_bytes()
    term.err()
    path.write_bytes(data + SECRET.encode())
    out = verified(term, eid, 1)
    assert out == f"engagement: {eid}\n"  # nothing embedded: the spec is checked first
    assert term.err() == "aborted: spec_file_unbound:differs\n"
    path.unlink()
    out = verified(term, eid, 1)
    assert out == f"engagement: {eid}\n"
    assert term.err() == "aborted: spec_file_unbound:missing\n"
    assert not paths.ERRORS_DIR.exists() and SECRET not in term.text()
    path.write_bytes(data)
    verified(term, eid)  # the control


def test_verify_of_an_open_and_a_stopped_engagement_says_there_is_no_spec(term):
    term.adapter.script.extend(completion("junk") for _ in range(3))
    assert cli.main(["discover", term.request()]) == 1  # a stop
    stopped = term.engagement()
    out = verified(term, stopped).splitlines()
    assert out[1].startswith("verified: stopped, events: ")
    assert out[1].endswith(", measured again: nothing")
    assert out[-1] == "spec: none recorded in the log"
    term.play([ASK, DONE, REPORT], [KeyboardInterrupt()])
    assert cli.main(["discover", term.request()]) == 1
    opened = ID.findall(term.text())[-1]
    out = verified(term, opened).splitlines()
    assert out[1].startswith("verified: awaiting_answer, events: ")
    assert out[-1] == "spec: none recorded in the log"
    term.keys.append("fine")
    assert cli.main(["discover", "--resume", opened]) == 0  # it is still resumable


def test_ctrl_c_during_verify_prints_no_resume_hint(term):
    eid = finished_spec(term)
    term.err()

    class Dying(FakeEmbedder):
        def embed(self, texts):
            raise KeyboardInterrupt

    term.embedder = Dying()
    verified(term, eid, 1)
    assert term.err() == "interrupted\n"


@pytest.mark.parametrize(
    ("handle", "code"),
    [
        ("run-eng-" + "0" * 26, "engagement_unknown"),
        ("nonsense", "engagement_id_malformed"),
        ("", "engagement_id_malformed"),
    ],
)
def test_verify_of_an_unknown_malformed_or_empty_handle(term, handle, code):
    term.flush()
    assert cli.main(["discover", "--verify", handle]) == 1
    assert term.err() == f"aborted: {code}\n"
    assert term.text() == ("" if code == "engagement_id_malformed" else f"engagement: {handle}\n")
    assert not run.RUNS_DIR.exists()


# --- a head receipt (#185) ---


def printed_head(out: str) -> str:
    (line,) = [x for x in out.splitlines() if x.startswith("head: ")]
    return line.removeprefix("head: ")


def test_the_printed_head_is_a_receipt_that_verifies(term):
    spec_script(term)
    assert cli.main(["discover", term.request()]) == 0
    receipt = printed_head(term.text())
    eid = term.engagement()
    events = events_of(eid)
    assert receipt == f"{events[-1].seq}:{events[-1].hash}"
    before, calls = folder_bytes(eid), len(term.adapter.calls)
    term.fake_sys.stdin.tty = term.fake_sys.stdout.tty = False
    assert "GROQ_API_KEY" not in os.environ
    out = verified(term, eid, 0, "--head", receipt)
    spec = hashlib.sha256(before["spec.md"]).hexdigest()
    assert out.splitlines() == [
        f"engagement: {eid}",
        "embedding: 8/8",
        f"verified: done, events: {len(events)}, measured again: baseline and candidate",
        f"head: {receipt}",
        f"receipt: matches event {len(events)}, later events not covered: 0",
        f"spec: runs/{eid}/spec.md sha256={spec} (matches the log)",
    ]
    assert term.err() == ""
    assert len(term.adapter.calls) == calls and folder_bytes(eid) == before


def test_a_stopped_run_prints_its_head_and_an_interrupted_one_does_not(term):
    term.adapter.script.extend(completion("junk") for _ in range(3))
    assert cli.main(["discover", term.request()]) == 1  # a stop
    lines = term.text().splitlines()
    assert lines[-1].startswith(f"stopped: runs/{term.engagement()}/stopped.md sha256=")
    assert lines[-2] == head_line(term.engagement())
    assert lines[-3].startswith("result: stopped (malformed_limit)")
    before = term.text()
    term.play([ASK], [KeyboardInterrupt()])
    assert cli.main(["discover", term.request()]) == 1
    assert "head:" not in term.text()[len(before) :]


def test_a_receipt_counts_the_events_it_does_not_cover(term):
    term.play([ASK, DONE, REPORT], [KeyboardInterrupt()])
    assert cli.main(["discover", term.request()]) == 1
    eid = term.engagement()
    receipt = printed_head(verified(term, eid))
    seq = len(events_of(eid))
    term.keys.append("fine")
    assert cli.main(["discover", "--resume", eid]) == 0
    added = len(events_of(eid)) - seq
    assert added > 0
    out = verified(term, eid, 0, "--head", receipt).splitlines()
    assert f"receipt: matches event {seq}, later events not covered: {added}" in out


def test_a_truncated_log_prints_the_head_code_and_embeds_nothing(term):
    eid = finished_spec(term)
    receipt = head_line(eid).removeprefix("head: ")
    with raw(eid) as connection:  # only `spec_written`: both measurements remain
        connection.execute("DELETE FROM events WHERE kind = 'spec_written'")
    before, calls = folder_bytes(eid), len(term.adapter.calls)
    term.err()
    out = verified(term, eid)  # the control: the cut log passes without a receipt
    assert "embedding: " in out and "measured again: baseline and candidate" in out
    out = verified(term, eid, 1, "--head", receipt)
    assert out == f"engagement: {eid}\n"
    assert term.err() == "aborted: event_log_corrupt:head\n"
    assert len(term.adapter.calls) == calls and folder_bytes(eid) == before


HEX = "a" * 64
MALFORMED_HEADS = {
    "63 digits": "1:" + "a" * 63,
    "65 digits": "1:" + "a" * 65,
    "no colon": "1" + HEX,
    "sequence 0": "0:" + HEX,
    "leading zero": "01:" + HEX,
    "negative": "-1:" + HEX,
    "ten digits": "1" * 10 + ":" + HEX,
    "5000 digits": "1" * 5000 + ":" + HEX,
    "uppercase": "1:" + "A" * 64,
    "empty": "",
    "trailing newline": "1:" + HEX + "\n",
    "full-width digit": "1\uff11:" + HEX,
    "sentinel sequence": SECRET + ":" + HEX,
    "sentinel hash": "1:" + SECRET,
}


@pytest.mark.parametrize("value", MALFORMED_HEADS.values(), ids=MALFORMED_HEADS.keys())
def test_a_malformed_head_prints_its_code_only(term, value):
    term.flush()
    assert cli.main(["discover", "--verify", "run-eng-" + "0" * 26, f"--head={value}"]) == 1
    assert term.err() == "aborted: head_malformed\n" and term.text() == ""
    assert term.records == [] and not paths.ERRORS_DIR.exists()


def test_a_well_formed_head_passes_the_shape_check(term):  # the control for the cases above
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", term.request()]) == 0
    eid = term.engagement()
    receipt = head_line(eid).removeprefix("head: ")
    verified(term, eid, 0, f"--head={receipt}")
    verified(term, eid, 1, f"--head=999999999:{HEX}")  # nine digits: well formed, not in the log
    assert term.err() == "aborted: event_log_corrupt:head\n"


def test_head_goes_with_verify_only(term):
    value = "1:" + HEX
    term.flush()
    for argv in (
        ["discover", "r.md", "--head", value],
        ["discover", "--resume", "run-eng-x", "--head", value],
        ["discover", "--resume", "run-eng-x", "--head", ""],
    ):
        with pytest.raises(SystemExit) as caught:
            cli.main(argv)
        assert caught.value.code == 2
        err = term.err()
        assert "--head goes with --verify only" in err and HEX not in err
    assert term.records == [] and not run.RUNS_DIR.exists()


# --- a stopped engagement's report (#189) ---

REFUSED_S = "SENTINEL-srefused"


def stopped_line(eid: str) -> str:
    data = (run.RUNS_DIR / eid / "stopped.md").read_bytes()
    return f"stopped: runs/{eid}/stopped.md sha256={hashlib.sha256(data).hexdigest()}"


def test_a_stopped_run_prints_the_path_and_hash_of_stopped_md(term):
    junk = [completion("junk " + REFUSED_S) for _ in range(3)]
    term.adapter.script.extend([completion(ASK), *junk])
    term.keys.append("answer " + ANS_S)
    assert cli.main(["discover", term.request(REQUEST + REQ_S)]) == 1  # a stop still exits 1
    eid = term.engagement()
    out, err = term.text(), term.err()
    lines = out.splitlines()
    assert err == "" and all(FIXED_LINE.fullmatch(line) for line in lines), lines
    assert lines[-1] == stopped_line(eid)
    data = (run.RUNS_DIR / eid / "stopped.md").read_bytes()
    assert not [s for s in (REQ_S, ANS_S, REFUSED_S) if s in out]
    assert REQ_S.encode() in data and ANS_S.encode() in data  # the control: the file holds them
    assert REFUSED_S.encode() not in data  # the log keeps only its hash
    assert not (run.RUNS_DIR / eid / "spec.md").exists()


def test_verify_prints_the_stopped_line_and_an_edited_file_its_code_only(term):
    refused = draft(goal="Node 20 is the target.")
    script = [DONE, REPORT, EXPERIMENT, refused, refused, refused]  # a stop after the baseline
    term.adapter.script.extend(completion(i) for i in script)
    assert cli.main(["discover", term.request()]) == 1
    eid = term.engagement()
    path = run.RUNS_DIR / eid / "stopped.md"
    data = path.read_bytes()
    term.err()
    before, calls = folder_bytes(eid), len(term.adapter.calls)
    out = verified(term, eid).splitlines()
    assert "embedding: 8/8" in out  # the control: this verify does embed
    assert out[-2:] == [f"{stopped_line(eid)} (matches the log)", "spec: none recorded in the log"]
    assert folder_bytes(eid) == before and len(term.adapter.calls) == calls
    path.write_bytes(data + SECRET.encode())
    assert verified(term, eid, 1) == f"engagement: {eid}\n"  # nothing embedded
    assert term.err() == "aborted: stopped_file_unbound:differs\n"
    path.unlink()
    assert verified(term, eid, 1) == f"engagement: {eid}\n"
    assert term.err() == "aborted: stopped_file_unbound:missing\n"
    assert not paths.ERRORS_DIR.exists() and SECRET not in term.text()


# --- audit B12: damage that SQLite reports as bytes that are not UTF-8 ---


@pytest.mark.parametrize("how", ["--verify", "--resume"])
def test_invalid_utf8_in_the_stored_schema_is_an_unreadable_log(term, how):
    term.play([DONE, REPORT], [])
    assert cli.main(["discover", term.request()]) == 0
    eid = term.engagement()
    database = run.RUNS_DIR / eid / "events.sqlite"
    good = database.read_bytes()
    at = good.index(b"TABLE events(")  # in the stored SQL: its parse error quotes the bytes
    database.write_bytes(good[:at] + bytes([good[at] | 0x80]) + good[at + 1 :])
    term.err()
    assert cli.main(["discover", how, eid]) == 1
    assert term.err() == "aborted: event_log_unreadable\n"
    assert not paths.ERRORS_DIR.exists()  # a coded abort: no error record
    database.write_bytes(good)  # the control: the undamaged log
    assert cli.main(["discover", "--verify", eid]) == 0
