"""Shared synthetic helpers for the engagement tests: a scripted fake model and a scripted
stakeholder. Invented text only (an imaginary tool called Lanternfile); no discussion text."""

import json
import sqlite3
from types import MappingProxyType

import pytest
from support_llm import registry_data

from specwalk import embedding
from specwalk.agents.gateway import Gateway
from specwalk.llm import registry
from specwalk.llm.adapters.fake import FakeAdapter
from specwalk.llm.base import Completion
from specwalk.rag import sources
from specwalk.rag.config import Corpus, CorpusIdentity, synthetic_corpus
from specwalk.rag.diagnostics import BASELINE, make_bench
from specwalk.rag.retrieve import FakeEmbedder

REQUEST = "We want Lanternfile to suggest sensible defaults for new teams."
ASK = '{"action": "ask", "question": "Which teams will use it first?", "topic": "other"}'
DONE = '{"action": "done"}'
BAD = "not json at all"
REPORT = '{"action": "report", "findings": []}'
EXPERIMENT = '{"intervention": "larger_top_k", "value": 8}'  # a valid change
# what that change measures on BENCH: (intervention, old, new, base hits, hits, total, gained,
# lost, verdict)
MEASURED = ("larger_top_k", 5, 8, 3, 3, 3, 0, 0, "unchanged")


def draft(*cites: str, stated=(), goal: str = "Suggest sensible defaults for new teams.") -> str:
    """A valid spec draft (no digits) whose first requirement cites the given finding IDs, and
    names where the stakeholder stated it (`request` or `qN`)."""
    return json.dumps(
        {
            "goal": goal,
            "requirements": [
                {
                    "text": "Offer a starter set of options.",
                    "findings": list(cites),
                    "stated_in": list(stated),
                }
            ],
            "open_questions": ["Which teams come first?"],
        }
    )


DRAFT = draft()  # a valid draft that cites nothing: the default for a run that gets that far
LIST = '{"action": "list_documents"}'
# the Lanternfile fixture docs: a small corpus under the synthetic root, read through the gate
CORPUS = synthetic_corpus(sorted((sources.SYNTHETIC_DIR / "docs").glob("*.md")))


def question(n: int, text: str, doc: str, heading: str) -> dict:
    return {
        "id": f"demo-q{n:02d}",
        "demo": True,
        "type": 1,
        "question": text,
        "expected": [{"doc": doc, "heading": heading}],
    }


# the owner's question set, invented over the Lanternfile docs
QUESTIONS = [
    question(1, "which range blocks a job from starting", "docs/options.md", "quietHours"),
    question(2, "how often is a failed run retried", "docs/options.md", "maxRetries"),
    question(3, "when do nightly jobs start", "docs/getting-started.md", "Cadence words"),
]
BENCH = make_bench(CORPUS, QUESTIONS, FakeEmbedder(), BASELINE)


@pytest.fixture
def no_real_embedder(monkeypatch):
    """The real ONNX session is never built: a test that reached it would load model files."""

    def refuse(data):
        raise AssertionError("a test reached the real ONNX session")

    monkeypatch.setattr(embedding, "_onnx_session", refuse)


def hostile_corpus(files: dict[str, str]) -> Corpus:
    """A corpus built in memory, for headings and bodies no fixture file should hold."""
    identity = CorpusIdentity(
        source=sources.Source.SYNTHETIC, sha="b" * 64, variant="synthetic", file_count=len(files)
    )
    return Corpus(identity, MappingProxyType(dict(files)))


def search(query: str) -> str:
    return json.dumps({"action": "search", "query": query})


def read_block(locator: str) -> str:
    return json.dumps({"action": "read_block", "locator": locator})


def report(*findings: dict) -> str:
    return json.dumps({"action": "report", "findings": list(findings)})


@pytest.fixture
def connections(monkeypatch):
    """Every sqlite3 connection of the test, closed at the end (Windows holds the files)."""
    real, made = sqlite3.connect, []

    def recording(*args, **kwargs):
        made.append(real(*args, **kwargs))
        return made[-1]

    monkeypatch.setattr(sqlite3, "connect", recording)
    yield made
    for connection in made:
        connection.close()


def finished(result):
    """A run's result without its file hashes and head, which the test has checked are there."""
    assert (result.spec_sha256 is None) == (result.phase != "done")
    assert (result.stopped_sha256 is None) == (result.phase != "stopped")
    assert result.head_seq > 0 and len(result.head_hash) == 64
    return result._replace(spec_sha256=None, stopped_sha256=None, head_seq=0, head_hash="")


def completion(item: str | BaseException, finish: str | None = "stop"):
    """A scripted reply. `finish` is the provider's finish reason (None only to plant one)."""
    return Completion(item, finish) if isinstance(item, str) else item  # type: ignore[arg-type]


def scripted(*items: str | BaseException) -> FakeAdapter:
    return FakeAdapter([completion(i) for i in items])


def fake_registry():
    return registry.parse_registry(
        registry_data(
            roles={
                role: {"provider": "fake", "model": "fake-model"}
                for role in ("interviewer", "scout", "experiment", "generator")
            }
        )
    )


def make_gateway(monkeypatch, adapter: FakeAdapter) -> Gateway:
    """A gateway whose roles are the given adapter; nothing else answers."""
    monkeypatch.setitem(registry.ADAPTERS, "fake", lambda provider: adapter)
    return Gateway(fake_registry())


class Stakeholder:
    """The `ask` callback: pops one scripted answer (or exception) per question."""

    def __init__(self, *answers: str | BaseException):
        self.answers = list(answers)
        self.shown: list[tuple[int, int, str]] = []

    def __call__(self, n: int, total: int, question: str) -> str:
        self.shown.append((n, total, question))
        item = self.answers.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item
