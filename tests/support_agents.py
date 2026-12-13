"""Shared synthetic helpers for the engagement tests: a scripted fake model and a scripted
stakeholder. Invented text only (an imaginary tool called Lanternfile); no discussion text."""

import json
import sqlite3
from types import MappingProxyType

import pytest
from support_llm import registry_data

from specwalk.agents.gateway import Gateway
from specwalk.llm import registry
from specwalk.llm.adapters.fake import FakeAdapter
from specwalk.llm.base import Completion
from specwalk.rag import sources
from specwalk.rag.config import Corpus, CorpusIdentity, synthetic_corpus

REQUEST = "We want Lanternfile to suggest sensible defaults for new teams."
ASK = '{"action": "ask", "question": "Which teams will use it first?"}'
DONE = '{"action": "done"}'
BAD = "not json at all"
REPORT = '{"action": "report", "findings": []}'
LIST = '{"action": "list_documents"}'
# the Lanternfile fixture docs: a small corpus under the synthetic root, read through the gate
CORPUS = synthetic_corpus(sorted((sources.SYNTHETIC_DIR / "docs").glob("*.md")))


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


def completion(item: str | BaseException) -> Completion | BaseException:
    return Completion(item, "stop") if isinstance(item, str) else item


def scripted(*items: str | BaseException) -> FakeAdapter:
    return FakeAdapter([completion(i) for i in items])


def fake_registry():
    return registry.parse_registry(
        registry_data(
            roles={
                role: {"provider": "fake", "model": "fake-model"}
                for role in ("interviewer", "scout")
            }
        )
    )


def make_gateway(monkeypatch, adapter: FakeAdapter) -> Gateway:
    """A gateway whose interviewer and scout roles are the given adapter; nothing else answers."""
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
