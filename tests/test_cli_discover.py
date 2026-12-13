"""`specwalk discover` (T1, #132): the terminal check, the request gate, the console and the
exit paths. The shipped registry is used, with its provider adapter replaced by a scripted fake,
and no key is set: no model is ever called. Synthetic text only."""

import os
import re
import sys

import pytest
from conftest import assert_no_sentinel
from support_agents import (
    ASK,
    CORPUS,
    DONE,
    REPORT,
    REQUEST,
    completion,
    connections,  # noqa: F401  (a fixture)
    hostile_corpus,
    read_block,
    report,
    scripted,
    search,
)

from specwalk import cli, paths
from specwalk.agents import engine
from specwalk.agents.errors import AgentAborted, AgentRefused
from specwalk.agents.errors import Reason as AgentReason
from specwalk.agents.scout_tools import ScoutTools
from specwalk.llm import registry
from specwalk.llm.base import LlmAborted, LlmRefused
from specwalk.llm.base import Reason as LlmReason
from specwalk.rag import config, run, sources
from specwalk.rag.config import RagAborted, RagRefused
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
        self.capsys, self.demo = capsys, tmp_path / "demo"
        self.demo.mkdir()
        self.fake_sys = FakeSys()
        self._out = ""
        self._err = ""
        self.keys: list = []
        self.adapter = scripted()
        monkeypatch.setattr(sources, "DEMO_DIR", self.demo)
        monkeypatch.setattr(sources, "DATA_DIR", tmp_path / "data")
        self.monkeypatch = monkeypatch
        self.use_corpus(CORPUS)  # the real corpus is fetched, never read by a test
        monkeypatch.setattr(cli, "sys", self.fake_sys)
        monkeypatch.setattr("builtins.input", self.read)
        monkeypatch.setitem(registry.ADAPTERS, "openai_compat", lambda provider: self.adapter)

    def use_corpus(self, corpus):
        self.monkeypatch.setattr(config, "frozen_corpus", lambda: corpus)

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

    def request(self, text: str = REQUEST, name: str = "request.md") -> str:
        (self.demo / name).write_text(text, encoding="utf-8")
        return str(self.demo / name)

    def play(self, model: list, keys: list) -> None:
        self.adapter.script.extend(completion(i) for i in model)
        self.keys.extend(keys)

    def engagement(self) -> str:
        found = ID.search(self.text())
        assert found
        return found.group(0)


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)  # even if set, the adapter is replaced


@pytest.fixture
def term(capsys, monkeypatch, tmp_path, connections):  # noqa: F811
    return Terminal(capsys, monkeypatch, tmp_path)


def test_discover_runs_an_interview_to_the_end(term):
    term.play([ASK, DONE, REPORT], ["unknown"])
    assert cli.main(["discover", term.request()]) == 0
    assert term.err() == ""
    lines = term.text().splitlines()
    assert ID.fullmatch(lines[0].removeprefix("engagement: "))
    assert lines[1:] == [
        "[1/8] Which teams will use it first?",
        "result: done (scout_reported), questions asked: 1, tool calls: 0, findings: 0",
    ]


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
    term.play(['{"action": "ask", "question": "Use \\u001b[31mred?"}', DONE, REPORT], ["a"])
    assert cli.main(["discover", term.request()]) == 0
    text = term.text()
    assert "\\u001b[31mred?" in text and "\x1b" not in text


def test_empty_and_overlong_answers_are_prompted_again_not_recorded(term):
    term.play([ASK, DONE, REPORT], ["", "   ", "x" * 2001, "x" * 2000])
    assert cli.main(["discover", term.request()]) == 0
    assert term.text().count("answer must be 1 to 2000 characters") == 3
    reader = engine.open_log(term.engagement(), "ro")
    answers = [e.payload["text"] for e in reader.events() if e.kind == "answer_recorded"]
    reader.close()
    assert answers == ["x" * 2000]  # the control: the cap itself passes


def test_end_of_input_aborts_and_the_engagement_stays_resumable(term):
    term.play([ASK, DONE, REPORT], [EOFError()])
    assert cli.main(["discover", term.request()]) == 1
    assert term.err() == "aborted: answer_input_closed\n"
    term.keys.append("fine")
    assert cli.main(["discover", "--resume", term.engagement()]) == 0
    assert "result: done (scout_reported)" in term.text()


def test_ctrl_c_prints_the_resume_hint_and_the_resume_completes(term):
    term.play([ASK, DONE, REPORT], [KeyboardInterrupt()])
    assert cli.main(["discover", term.request()]) == 1
    err = term.err()
    assert err == f"interrupted; resume with: specwalk discover --resume {term.engagement()}\n"
    term.keys.append("fine")
    assert cli.main(["discover", "--resume", term.engagement()]) == 0
    assert term.text().count("[1/8] Which teams will use it first?") == 2  # shown again


def test_request_and_resume_are_exclusive(term):
    for argv in (["discover"], ["discover", "r.md", "--resume", "run-eng-x"]):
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
    term.use_corpus(hostile_corpus(files))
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
    term.use_corpus(hostile_corpus({"docs/a.md": f"# {HEAD}{'h' * 1000}\n\nalpha {BODY}\n"}))
    assert cli.main(["discover", term.request()]) == 1  # to an abort from the corpus itself
    stderr.append(term.err())
    assert stderr[-1] == "aborted: scout_index_invalid:locator_too_long\n"
    shown = term.text() + "".join(stderr)
    assert not [s for s in (HEAD, BODY, CLAIM) if s in shown]
    assert_no_sentinel(BODY, folder=run.RUNS_DIR)  # not even the log holds a block body
    assert logged(HEAD) and logged(CLAIM)  # the controls: locators and claims are in the log
