"""The run fingerprint, the run folder and the saved index (ADR 0046).

A run's identity is validated, canonicalised and hashed. Its index goes into a fresh
`runs/<run_id>/index/`, which is gitignored and never lies under data/, sealed/ or holdout/."""

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, Field, field_validator

from specwalk.paths import REPO_ROOT
from specwalk.rag import sources
from specwalk.rag.config import (
    _HEX64,
    STRICT,
    CorpusIdentity,
    RagAborted,
    RagConfig,
    RagRefused,
    Reason,
    canonical_json,
    validated,
)
from specwalk.rag.retrieve import Index

RUNS_DIR = REPO_ROOT / "runs"  # read at call time so tests can point it into a temporary folder
RUN_ID = re.compile(r"run-[0-9a-z-]{1,60}")

_Name = Annotated[str, Field(min_length=1)]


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
    parameters: dict[str, str | int | float | bool | None]

    @field_validator("prompt_template_sha256")
    @classmethod
    def _full_hex(cls, value: str) -> str:
        if not _HEX64.fullmatch(value):  # not pydantic's pattern: it needn't match the whole string
            raise ValueError("not a SHA-256")
        return value


def run_identity(
    index: Index,
    *,
    prompt_template_sha256: str,
    provider: str,
    model: str,
    parameters: dict[str, str | int | float | bool | None],
) -> RunIdentity:
    # shortcut: provider, model, parameters and prompt_template_sha256 come from the caller;
    # C1.4 (#95) takes them from the resolved registry role and the loaded template.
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
            "provider": provider,
            "model": model,
            "prompt_template_sha256": prompt_template_sha256,
            "parameters": parameters,
        },
        Reason.RUN_IDENTITY_INVALID,
    )


def fingerprint(identity: RunIdentity) -> str:
    return hashlib.sha256(canonical_json(identity.model_dump(mode="json"))).hexdigest()


def create_run_dir(run_id: str) -> Path:
    """A new `runs/<run_id>/index/`. Every refusal is a fixed code: no path reaches an error."""
    if not RUN_ID.fullmatch(run_id):
        raise RagAborted(Reason.RUN_ID_MALFORMED)
    forbidden = (sources.DATA_DIR, *sources.FORBIDDEN_DIRS)
    if sources._inside(Path(os.path.abspath(RUNS_DIR)), forbidden) or sources._inside(
        sources._real(RUNS_DIR), tuple(map(sources._real, forbidden))
    ):
        raise RagRefused(Reason.RUN_DIR_FORBIDDEN)  # before anything is created
    failed = False
    try:
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        failed = True
    if failed:
        raise RagAborted(Reason.RUN_DIR_FAILED)
    folder, exists = RUNS_DIR / run_id, False
    try:
        folder.mkdir()  # one atomic call: no exists() check beforehand
    except FileExistsError:
        exists = True
    except OSError:
        failed = True
    if exists:
        raise RagRefused(Reason.RUN_EXISTS)
    try:
        if not failed:
            (folder / "index").mkdir()
    except OSError:
        failed = True
    if failed:
        raise RagAborted(Reason.RUN_DIR_FAILED)
    return folder


def save_index(
    index: Index,
    run_id: str,
    *,
    prompt_template_sha256: str,
    provider: str,
    model: str,
    parameters: dict[str, str | int | float | bool | None],
) -> tuple[Path, str]:
    """Save the index under a fresh run folder; returns the folder and the run fingerprint.

    The identity is built here from the index itself, so a saved fingerprint always describes
    the index beside it. No chunk text is stored, and nothing in rag/ reads the file back.
    """
    identity = run_identity(
        index,
        prompt_template_sha256=prompt_template_sha256,
        provider=provider,
        model=model,
        parameters=parameters,
    )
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
