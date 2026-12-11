"""The run fingerprint, the run folder and the saved index (ADR 0046).

A run's identity is validated, canonicalised and hashed. Its index goes into a fresh
`runs/<run_id>/index/`, which is gitignored and never lies under data/, sealed/ or holdout/."""

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator

from specwalk.llm.base import GenerationParameters
from specwalk.llm.registry import ResolvedRole
from specwalk.paths import REPO_ROOT
from specwalk.rag import sources
from specwalk.rag.config import (
    HEX64,
    STRICT,
    CorpusIdentity,
    RagAborted,
    RagConfig,
    RagRefused,
    Reason,
    canonical_json,
    validated,
)
from specwalk.rag.prompts import template_sha256
from specwalk.rag.retrieve import Index

RUNS_DIR = REPO_ROOT / "runs"  # read at call time so tests can point it into a temporary folder
RUN_ID = re.compile(r"run-[0-9a-z-]{1,60}")

_Name = Annotated[str, Field(min_length=1)]


def _full_sha256(value: str) -> str:
    if not HEX64.fullmatch(value):  # not pydantic's pattern: it needn't match the whole string
        raise ValueError("not a SHA-256")
    return value


class RunIdentity(BaseModel):
    model_config = STRICT

    corpus: CorpusIdentity
    parser: _Name
    chunker: _Name
    index: _Name
    embedder: _Name
    reranker: _Name
    config: RagConfig
    provider: _Name
    model: _Name
    prompt_template_sha256: str
    parameters: GenerationParameters

    @field_validator("prompt_template_sha256")
    @classmethod
    def _full_hex(cls, value: str) -> str:
        return _full_sha256(value)


class ClosedBookIdentity(BaseModel):
    """The closed-book arm has no corpus, index or config: retrieval is off (ADR 0048)."""

    model_config = STRICT

    provider: _Name
    model: _Name
    parameters: GenerationParameters
    prompt_template_sha256: str
    retrieval: Literal["off"]

    @field_validator("prompt_template_sha256")
    @classmethod
    def _full_hex(cls, value: str) -> str:
        return _full_sha256(value)


def run_identity(index: Index, generator: ResolvedRole, template: tuple[str, str]) -> RunIdentity:
    """Provider, model and parameters come from the resolved role, and the template hash from the
    template the runner actually sends."""
    binding = generator.binding
    return validated(
        RunIdentity,
        {
            "corpus": index.corpus,
            "parser": index.parser,
            "chunker": index.chunker,
            "index": index.index_identity,
            "embedder": index.embedder_identity,
            "reranker": index.config.reranker,
            "config": index.config,
            "provider": binding.provider,
            "model": binding.model,
            "prompt_template_sha256": template_sha256(template),
            "parameters": binding.parameters,
        },
        Reason.RUN_IDENTITY_INVALID,
    )


def closed_book_identity(generator: ResolvedRole, template: tuple[str, str]) -> ClosedBookIdentity:
    binding = generator.binding
    return validated(
        ClosedBookIdentity,
        {
            "provider": binding.provider,
            "model": binding.model,
            "parameters": binding.parameters,
            "prompt_template_sha256": template_sha256(template),
            "retrieval": "off",
        },
        Reason.RUN_IDENTITY_INVALID,
    )


def fingerprint(identity: BaseModel) -> str:
    return hashlib.sha256(canonical_json(identity.model_dump(mode="json"))).hexdigest()


def run_folder(run_id: str) -> Path:
    """`runs/<run_id>`, once the id is well formed and `runs/` lies outside data/, sealed/ and
    holdout/. Creates nothing; every refusal is a fixed code, so no path reaches an error."""
    if not RUN_ID.fullmatch(run_id):
        raise RagAborted(Reason.RUN_ID_MALFORMED)
    forbidden = (sources.DATA_DIR, *sources.FORBIDDEN_DIRS)
    if sources._inside(Path(os.path.abspath(RUNS_DIR)), forbidden) or sources._inside(
        sources._real(RUNS_DIR), tuple(map(sources._real, forbidden))
    ):
        raise RagRefused(Reason.RUN_DIR_FORBIDDEN)
    return RUNS_DIR / run_id


def create_run_dir(run_id: str, index: bool = True) -> Path:
    """A new `runs/<run_id>/`, with its `index/` unless `index` is false (an event log has none).
    Every refusal is a fixed code: no path reaches an error."""
    folder = run_folder(run_id)  # before anything is created
    failed = False
    try:
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        failed = True
    if failed:
        raise RagAborted(Reason.RUN_DIR_FAILED)
    exists = False
    try:
        folder.mkdir()  # one atomic call: no exists() check beforehand
    except FileExistsError:
        exists = True
    except OSError:
        failed = True
    if exists:
        raise RagRefused(Reason.RUN_EXISTS)
    try:
        if index and not failed:
            (folder / "index").mkdir()
    except OSError:
        failed = True
    if failed:
        raise RagAborted(Reason.RUN_DIR_FAILED)
    return folder


def save_index(
    index: Index, run_id: str, generator: ResolvedRole, template: tuple[str, str]
) -> tuple[Path, str]:
    """Save the index under a fresh run folder; returns the folder and the run fingerprint.

    The identity is built here from the index itself, so a saved fingerprint always describes
    the index beside it. No chunk text is stored, and nothing in rag/ reads the file back.
    """
    identity = run_identity(index, generator, template)
    document = {
        "fingerprint": fingerprint(identity),
        "chunks": [
            {
                "locator": chunk.locator,
                "sha256": hashlib.sha256(chunk.text.encode("utf-8")).hexdigest(),
                "vector": vector,
            }
            for chunk, vector in zip(index.chunks, index.vectors, strict=True)
        ],
    }
    folder = create_run_dir(run_id)  # after everything that can fail without touching disk
    failed = False
    try:
        (folder / "index" / "index.json").write_text(json.dumps(document), encoding="utf-8")
    except OSError:
        failed = True
    if failed:
        raise RagAborted(Reason.INDEX_WRITE_FAILED)
    return folder, document["fingerprint"]
