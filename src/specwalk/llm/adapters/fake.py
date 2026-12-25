"""The fake provider: deterministic, offline, scriptable. Unit tests use it and never a real API."""

import hashlib
from collections.abc import Sequence
from typing import Any

from specwalk.llm.base import Completion, GenerationParameters
from specwalk.rag.config import canonical_json


class FakeAdapter:
    """Without a script, answers `fake answer <hash of the messages>`. With one, pops a
    `Completion` to return or an exception to raise per call, then falls back to the default.
    The exception may be a `BaseException`, so a test can simulate Ctrl-C."""

    def __init__(self, script: Sequence[Completion | BaseException] | None = None):
        self.script = list(script or [])
        self.calls: list[list[dict[str, str]]] = []  # the messages of each call
        self.schemas: list[dict[str, Any] | None] = []  # the output schema of each call
        self.tools: list[list[dict[str, Any]] | None] = []  # the tools of each call

    def complete(
        self,
        model: str,
        parameters: GenerationParameters,
        messages: list[dict[str, str]],
        schema: dict[str, Any] | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> Completion:
        self.calls.append([dict(m) for m in messages])
        self.schemas.append(schema)
        self.tools.append(tools)
        if self.script:
            item = self.script.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item
        digest = hashlib.sha256(canonical_json(messages)).hexdigest()[:12]
        return Completion(f"fake answer {digest}", "stop")
