"""The RAG config contract, corpus identity and reason codes (ADR 0046).

Every identity and config is validated strictly: unknown shapes, missing keys and wrong types
abort (decision rule 3), and the error carries a fixed code and detail, never the input."""

import hashlib
import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, Literal, NamedTuple, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    ValidationError,
    field_validator,
    model_validator,
)

from specwalk.rag import sources
from specwalk.rag.sources import Reason as SourceReason
from specwalk.rag.sources import Source, SourceRefused


class Reason(StrEnum):
    CONFIG_INVALID = "config_invalid"  # the RAG config breaks the contract
    RUN_IDENTITY_INVALID = "run_identity_invalid"  # an identity built by code breaks its schema
    EMBEDDING_MALFORMED = "embedding_malformed"  # wrong count, dimension, type or value
    INDEX_EMPTY = "index_empty"  # the corpus produced no chunk
    CORPUS_COUNT_MISMATCH = "corpus_count_mismatch"  # recorded file count differs from the files
    SYNTHETIC_PATH_DUPLICATE = "synthetic_path_duplicate"  # one synthetic file given twice
    RUN_ID_MALFORMED = "run_id_malformed"
    RUN_EXISTS = "run_exists"  # runs/<run_id> is already there
    RUN_DIR_FORBIDDEN = "run_dir_forbidden"  # runs/ lies in data/, sealed/ or holdout/
    RUN_DIR_FAILED = "run_dir_failed"  # the run folder couldn't be created
    INDEX_WRITE_FAILED = "index_write_failed"  # the folder exists, index.json couldn't be written
    # aborted, not refused: no rule judged complete data; the owner's file is incomplete or wrong
    DEMO_QUESTIONS_INVALID = "demo_questions_invalid"  # the question set breaks its schema
    EXPECTED_UNMAPPED = "expected_unmapped"  # an expected (doc, heading) isn't exactly one section


class Detail(StrEnum):
    UNKNOWN_FIELD = "unknown_field"
    MISSING_FIELD = "missing_field"
    INVALID_VALUE = "invalid_value"
    DOC_ABSENT = "doc_absent"
    HEADING_ABSENT = "heading_absent"
    HEADING_AMBIGUOUS = "heading_ambiguous"


# The closed details of the two question-set reasons (ADR 0055). Other reasons keep taking any
# detail, as before.
DETAILS: Mapping[Reason, frozenset[Detail]] = {
    Reason.DEMO_QUESTIONS_INVALID: frozenset(
        {Detail.UNKNOWN_FIELD, Detail.MISSING_FIELD, Detail.INVALID_VALUE}
    ),
    Reason.EXPECTED_UNMAPPED: frozenset(
        {Detail.DOC_ABSENT, Detail.HEADING_ABSENT, Detail.HEADING_AMBIGUOUS}
    ),
}
WHERE = re.compile(r"demo-q[0-9]{2}")  # the only thing an error may name: a validated question ID


class _RagError(Exception):
    """The message is the fixed code, plus `:detail` where one applies; never a path or value.
    `where` is a validated `demo-qNN` ID, shown beside the code and never in the message."""

    def __init__(self, reason: Reason, detail: Detail | None = None, where: str | None = None):
        allowed = DETAILS.get(reason)
        if allowed is not None and detail not in allowed:
            raise ValueError("a reason code and its detail disagree")  # a bug, never data
        if where is not None and not WHERE.fullmatch(where):
            raise ValueError("where is not a question ID")
        super().__init__(reason.value if detail is None else f"{reason.value}:{detail.value}")
        self.reason = reason
        self.detail = detail
        self.where = where


class RagRefused(_RagError):
    """A rule judged complete data and said no."""


class RagAborted(_RagError):
    """The data or environment was incomplete or malformed (decision rule 1)."""


def canonical_json(obj: object) -> bytes:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def validated[M: BaseModel](
    model: type[M],
    data: object,
    reason: StrEnum,
    error: Callable[[Any, Detail], Exception] = RagAborted,  # the caller's family of abort
) -> M:
    """`model` from `data`, or an abort with a fixed code. Raised outside the `except`, so the
    exception has no `__context__`: pydantic's message echoes field names and values.
    `error` is the abort class of the caller's family (rag, or llm with its own reason codes)."""
    try:
        return model.model_validate(data)
    except ValidationError as invalid:
        kinds = {e["type"] for e in invalid.errors()}
    if "extra_forbidden" in kinds:
        detail = Detail.UNKNOWN_FIELD
    elif "missing" in kinds:
        detail = Detail.MISSING_FIELD
    else:
        detail = Detail.INVALID_VALUE
    raise error(reason, detail)


STRICT = ConfigDict(
    extra="forbid", strict=True, frozen=True, allow_inf_nan=False, revalidate_instances="always"
)
HEX40, HEX64 = re.compile(r"[0-9a-f]{40}"), re.compile(r"[0-9a-f]{64}")


class RagConfig(BaseModel):
    model_config = STRICT

    max_chars: PositiveInt
    retrieval_top_k: PositiveInt  # chunks returned; not the generator's sampling top-k
    bm25_weight: Annotated[float, Field(ge=0)]
    dense_weight: Annotated[float, Field(ge=0)]
    rrf_k: PositiveInt = 60
    reranker: Literal["none"] = "none"

    @field_validator("bm25_weight", "dense_weight")
    @classmethod
    def _no_negative_zero(cls, value: float) -> float:
        return value + 0.0  # -0.0 would fingerprint differently from 0.0

    @model_validator(mode="after")
    def _some_weight(self) -> Self:
        if self.bm25_weight == 0 and self.dense_weight == 0:
            raise ValueError("both weights are zero")
        return self


# The catalogue rows that can run in v0.1 (ADR 0050, ADR 0055): intervention -> the one config
# field it raises, and that field's cap. A cap keeps a top-k as large as the corpus from "winning".
RUNNABLE = {"larger_top_k": "retrieval_top_k", "reweight_fusion": "bm25_weight"}
CAPS: dict[str, int | float] = {"retrieval_top_k": 20, "bm25_weight": 4.0}


def parse_config(data: object) -> RagConfig:
    return validated(RagConfig, data, Reason.CONFIG_INVALID)


class CorpusIdentity(BaseModel):
    model_config = STRICT

    source: Source
    sha: str
    variant: Literal["usage-md", "synthetic"]
    file_count: NonNegativeInt

    @model_validator(mode="after")
    def _tied(self) -> Self:
        frozen = self.source is Source.FROZEN_CORPUS
        sha, variant = (HEX40, "usage-md") if frozen else (HEX64, "synthetic")
        if not sha.fullmatch(self.sha) or self.variant != variant:
            raise ValueError("source, sha and variant disagree")
        return self


class Corpus(NamedTuple):
    identity: CorpusIdentity
    files: Mapping[str, str]  # read-only: no file can be added or replaced after the build


def frozen_corpus() -> Corpus:
    files = sources.read_corpus()
    identity = validated(
        CorpusIdentity,
        {
            "source": Source.FROZEN_CORPUS,
            "sha": sources.CORPUS_SHA,
            "variant": sources.CORPUS_VARIANT,
            "file_count": len(files),
        },
        Reason.RUN_IDENTITY_INVALID,
    )
    return Corpus(identity, MappingProxyType(files))


def synthetic_corpus(paths: Sequence[str | os.PathLike]) -> Corpus:
    """Synthetic docs by path; each is read through the gate, then keyed by its real location
    under the synthetic root, so `..`, other letter case and links give one key per file."""
    files: dict[str, str] = {}
    root = Path(os.path.realpath(sources.SYNTHETIC_DIR))
    for path in paths:
        text = sources.read_text(path)  # refuses anything outside the roots, before any key
        try:
            key = Path(os.path.realpath(path)).relative_to(root).as_posix()
        except ValueError:
            key = None
        if key is None:
            raise SourceRefused(SourceReason.UNKNOWN)
        if key in files:
            raise RagAborted(Reason.SYNTHETIC_PATH_DUPLICATE)
        files[key] = text
    identity = validated(
        CorpusIdentity,
        {
            "source": Source.SYNTHETIC,
            "sha": hashlib.sha256(canonical_json(files)).hexdigest(),
            "variant": "synthetic",
            "file_count": len(files),
        },
        Reason.RUN_IDENTITY_INVALID,
    )
    return Corpus(identity, MappingProxyType(files))
