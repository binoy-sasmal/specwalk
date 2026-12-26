"""The retrieval experiment's measuring side (ADR 0055): the owner's question set, the mapping of
an expected (document, heading) to a section, hit@k, the typed change and the retrieval identity.

Everything is in memory: no index is saved and no run folder is made. Nothing here calls a model.
The embedder may be real, so `_Memo` sends each distinct text to it once. Errors carry fixed codes
and, at most, a validated `demo-qNN` ID: never a question, a heading or a chunk."""

import hashlib
from collections.abc import Callable, Sequence
from typing import Annotated, Literal, NamedTuple

from pydantic import BaseModel, Field, field_validator

from specwalk.rag import config, retrieve
from specwalk.rag.chunk import chunk_markdown
from specwalk.rag.config import (
    STRICT,
    Corpus,
    CorpusIdentity,
    Detail,
    RagAborted,
    RagConfig,
    Reason,
    canonical_json,
    parse_config,
    validated,
)
from specwalk.rag.retrieve import Embedder, Index
from specwalk.rag.run import fingerprint
from specwalk.rag.runner import differing_leaves

# One chunker with the scout (a test holds the two equal), so the locators the owner sees while
# scouting are the blocks the experiment retrieves.
BASELINE = RagConfig(max_chars=800, retrieval_top_k=5, bm25_weight=1.0, dense_weight=1.0)
DEFINITION = "section-hit-at-k-v1"  # what a hit is; part of the fingerprint
GROUP = 64  # texts sent to the embedder in one call


class Expected(BaseModel):
    model_config = STRICT

    # any `.md` under docs/: that the corpus holds it is checked by the mapping (`doc_absent`)
    doc: Annotated[str, Field(pattern=r"^docs/[A-Za-z0-9._/-]+\.md$")]
    heading: Annotated[str, Field(min_length=1, max_length=200)]

    @field_validator("doc")
    @classmethod
    def _plain_path(cls, value: str) -> str:
        if any(part in ("", ".", "..") for part in value.split("/")):
            raise ValueError("not a plain path")
        return value

    @field_validator("heading")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("blank")
        return value


class DemoQuestion(BaseModel):
    """One record of `demo/questions.jsonl`. The question's text is the owner's, written from the
    docs; it is embedded in memory and never logged."""

    model_config = STRICT

    id: Annotated[str, Field(pattern=r"^demo-q[0-9]{2}$")]
    demo: Literal[True]
    type: Annotated[int, Field(ge=1, le=6)]
    question: Annotated[str, Field(min_length=1, max_length=2000)]
    expected: Annotated[list[Expected], Field(min_length=1, max_length=5)]

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("blank")
        return value


class Target(NamedTuple):
    """A question and the sections that answer it: (document, heading trail) pairs. A retrieved
    block is a hit when its document matches and its trail starts with the pair's."""

    id: str
    text: str
    expected: tuple[tuple[str, tuple[str, ...]], ...]


class _Memo:
    """An embedder that sends each distinct text to the real one once, in groups. Both configs
    of the experiment share a chunk size, so without it the corpus would be embedded twice.
    Nothing is kept from a call that failed.

    shortcut: the memo is per process, so a resume embeds the corpus once to measure again
    (ADR 0061). Persisting it would make that re-measure trust stored vectors: not without a
    new ADR."""

    def __init__(self, embedder: Embedder, on_progress: Callable[[int, int], None] | None = None):
        self.embedder = embedder
        self.identity = embedder.identity
        self._seen: dict[str, list[float]] = {}
        self._progress = on_progress

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        unseen = list(dict.fromkeys(t for t in texts if t not in self._seen))
        fresh: dict[str, list[float]] = {}
        for start in range(0, len(unseen), GROUP):
            group = unseen[start : start + GROUP]
            vectors = self.embedder.embed(group)
            if not (isinstance(vectors, list) and len(vectors) == len(group)):
                raise RagAborted(Reason.EMBEDDING_MALFORMED)
            fresh.update(zip(group, vectors, strict=True))
            if self._progress is not None and len(unseen) > 1:  # a lone query is not progress
                self._progress(start + len(group), len(unseen))
        self._seen.update(fresh)  # only now: values are still checked by `retrieve._checked`
        return [self._seen[t] for t in texts]


class Bench(NamedTuple):
    corpus: Corpus
    baseline: RagConfig
    embedder: Embedder  # memoised
    questions: tuple[Target, ...]
    questions_sha256: str  # of the validated records: the owner's file is the population


def _where(record: object) -> str | None:
    found = record.get("id") if isinstance(record, dict) else None
    return found if isinstance(found, str) and config.WHERE.fullmatch(found) else None


def _question(record: object) -> DemoQuestion:
    failed = None
    try:
        return validated(DemoQuestion, record, Reason.DEMO_QUESTIONS_INVALID)
    except RagAborted as error:
        failed = error.detail
    raise RagAborted(Reason.DEMO_QUESTIONS_INVALID, failed, where=_where(record))


def _target(corpus: Corpus, baseline: RagConfig, qid: str, expected: Expected):
    """(doc, heading trail) of the one section `expected` names. The heading must equal the
    chunker's heading text exactly. Trails are distinct prefixes, so a heading that occurs under
    two parents is ambiguous.

    shortcut: two sibling sections with an identical trail can't be told apart and are merged;
    a target is the whole section including its subsections (not a single block). Split them if
    a real heading collides."""
    text = corpus.files.get(expected.doc)
    if text is None:
        raise RagAborted(Reason.EXPECTED_UNMAPPED, Detail.DOC_ABSENT, where=qid)
    trails = {
        chunk.headings[: i + 1]
        for chunk in chunk_markdown(expected.doc, text, baseline.max_chars)
        for i, heading in enumerate(chunk.headings)
        if heading == expected.heading
    }
    if not trails:
        raise RagAborted(Reason.EXPECTED_UNMAPPED, Detail.HEADING_ABSENT, where=qid)
    if len(trails) > 1:
        raise RagAborted(Reason.EXPECTED_UNMAPPED, Detail.HEADING_AMBIGUOUS, where=qid)
    return expected.doc, next(iter(trails))


def make_bench(
    corpus: Corpus,
    records: Sequence[object],
    embedder: Embedder,
    baseline: RagConfig,
    on_progress: Callable[[int, int], None] | None = None,
) -> Bench:
    """Validate the question set and map every expected target to a section. Needs no embedding
    and no model: a typo in a heading aborts here, before anything is asked or called."""
    if not records:
        raise RagAborted(Reason.DEMO_QUESTIONS_INVALID, Detail.INVALID_VALUE)
    questions: list[DemoQuestion] = []
    for record in records:
        question = _question(record)
        if question.id in {q.id for q in questions}:
            raise RagAborted(Reason.DEMO_QUESTIONS_INVALID, Detail.INVALID_VALUE, where=question.id)
        questions.append(question)
    targets = tuple(
        Target(
            q.id,
            q.question,
            tuple(_target(corpus, baseline, q.id, e) for e in q.expected),
        )
        for q in questions
    )
    digest = hashlib.sha256(canonical_json([q.model_dump(mode="json") for q in questions]))
    return Bench(corpus, baseline, _Memo(embedder, on_progress), targets, digest.hexdigest())


class Change(NamedTuple):
    config: RagConfig | None
    detail: str | None  # not_a_rise, out_of_range or not_one_difference


def typed_change(baseline: RagConfig, intervention: str, value: int | float) -> Change:
    """The candidate for a catalogue row that can run (`intervention in RUNNABLE`), or the reason
    it fails the rule: a rise in that row's setting, inside its cap, exactly one leaf different."""
    field = config.RUNNABLE[intervention]
    if not value > getattr(baseline, field):
        return Change(None, "not_a_rise")
    if value > config.CAPS[field]:
        return Change(None, "out_of_range")
    setting = value if field == "retrieval_top_k" else float(value)
    candidate = parse_config({**baseline.model_dump(), field: setting})
    if differing_leaves(baseline, candidate) != 1:
        return Change(None, "not_one_difference")
    return Change(candidate, None)


def identity(baseline: RagConfig) -> dict[str, object]:
    """The definitions behind a measurement, read at call time so a change to any moves the
    engagement's fingerprint: the baseline, the caps and rows, the index and what a hit is."""
    return {
        "config": baseline.model_dump(mode="json"),
        "caps": dict(config.CAPS),
        "runnable": dict(config.RUNNABLE),
        "index": retrieve.INDEX,
        "definition": DEFINITION,
    }


class RetrievalIdentity(BaseModel):
    """What a retrieval measurement was made with. No generator fields: nothing is generated."""

    model_config = STRICT

    kind: Literal["retrieval-v1"]
    corpus: CorpusIdentity
    parser: Annotated[str, Field(min_length=1)]
    chunker: Annotated[str, Field(min_length=1)]
    index: Annotated[str, Field(min_length=1)]
    embedder: Annotated[str, Field(min_length=1)]
    reranker: Annotated[str, Field(min_length=1)]
    config: RagConfig


class Measurement(NamedTuple):
    hits: int
    total: int  # the questions in the file; the rate is hits / total, never stored as a float
    fingerprint: str
    hit_ids: tuple[str, ...]  # the questions that hit, in the file's order; `hits` of them


def hit(index: Index, target: Target) -> bool:
    """1 iff a block retrieved at the index's own k lies in any expected section."""
    results = [result.chunk for result in index.search(target.text)]
    return any(
        chunk.doc == doc and chunk.headings[: len(trail)] == trail
        for chunk in results
        for doc, trail in target.expected
    )


def measure(bench: Bench, run_config: RagConfig) -> Measurement:
    """Build the index for `run_config` in memory and count the questions it answers."""
    index = Index.build(bench.corpus, run_config, bench.embedder)
    found = validated(
        RetrievalIdentity,
        {
            "kind": "retrieval-v1",
            "corpus": index.corpus,
            "parser": index.parser,
            "chunker": index.chunker,
            "index": index.index_identity,
            "embedder": index.embedder_identity,
            "reranker": run_config.reranker,
            "config": run_config,
        },
        Reason.RUN_IDENTITY_INVALID,
    )
    hit_ids = tuple(target.id for target in bench.questions if hit(index, target))
    return Measurement(len(hit_ids), len(bench.questions), fingerprint(found), hit_ids)
