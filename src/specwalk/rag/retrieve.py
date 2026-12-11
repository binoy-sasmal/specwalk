"""Hybrid retrieval (ADR 0046): stdlib BM25 and exact cosine search over chunk vectors, fused by
weighted reciprocal rank fusion, with a reranker slot that offers `none` only."""

import hashlib
import math
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from specwalk.rag import chunk
from specwalk.rag.chunk import Chunk, chunk_markdown, chunker_identity
from specwalk.rag.config import Corpus, CorpusIdentity, RagAborted, RagConfig, Reason

INDEX = (
    "exact-memory-v1:bm25(k1=1.5,b=0.75,idf=lucene,tokens=lower-\\w+);dense=cosine;"
    "fusion=weighted-rrf"
)
_K1, _B = 1.5, 0.75


def tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


class Embedder(Protocol):
    """Plain Python lists in and out. Track A's real embedder implements this protocol."""

    identity: str

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class FakeEmbedder:
    """Hashed term counts: deterministic, never the zero vector, independent of PYTHONHASHSEED."""

    def __init__(self, dim: int = 256):
        self.dim = dim
        self.identity = f"fake-hashed-tf-v1:dim={dim}"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vector = [0.0] * self.dim
            for token in tokens(text) or [""]:
                vector[int.from_bytes(hashlib.sha256(token.encode()).digest()[:4]) % self.dim] += 1
            vectors.append(vector)
        return vectors


def _plain(vector: object) -> bool:
    """A non-empty list of finite floats or ints (not bools, strings or numpy scalars)."""
    try:
        return (
            isinstance(vector, list)
            and len(vector) > 0
            and all(type(x) in (float, int) and math.isfinite(x) for x in vector)
        )
    except OverflowError:  # an int too large for a float
        return False


def _checked(vectors: object, count: int, dim: int | None = None) -> list[list[float]]:
    """L2-normalised vectors, or an abort: the embedder's output is untrusted."""
    if not (isinstance(vectors, list) and len(vectors) == count and all(map(_plain, vectors))):
        raise RagAborted(Reason.EMBEDDING_MALFORMED)
    widths = {len(v) for v in vectors}
    norms = [math.hypot(*v) for v in vectors]
    if len(widths) != 1 or (dim is not None and widths != {dim}):
        raise RagAborted(Reason.EMBEDDING_MALFORMED)
    if not all(n > 0 and math.isfinite(n) for n in norms):
        raise RagAborted(Reason.EMBEDDING_MALFORMED)
    return [[x / n for x in v] for v, n in zip(vectors, norms, strict=True)]


def _ranked(scores: Sequence[float], keep: Callable[[float], bool]) -> list[int]:
    """Positions passing `keep`, best first; equal scores keep index order."""
    return sorted((i for i, s in enumerate(scores) if keep(s)), key=lambda i: (-scores[i], i))


def fuse(rankings: Sequence[tuple[float, list[int]]], k: int) -> list[tuple[int, float]]:
    """Weighted RRF: the sum of weight / (k + rank), rank from 1. Absent from a list means 0."""
    total: dict[int, float] = {}
    for weight, ranking in rankings:
        for rank, position in enumerate(ranking, 1):
            total[position] = total.get(position, 0.0) + weight / (k + rank)
    return sorted(((p, s) for p, s in total.items() if s > 0), key=lambda ps: (-ps[1], ps[0]))


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


RERANKERS: dict[str, Callable[[str, list[Hit]], list[Hit]]] = {"none": lambda query, hits: hits}


class Index:
    """An in-memory exact index over the chunks of one corpus."""

    def __init__(self, corpus: CorpusIdentity, config: RagConfig, embedder: Embedder):
        self.corpus = corpus
        self.config = config
        self.parser = chunk.PARSER
        self.chunker = chunker_identity(config.max_chars)
        self.index_identity = INDEX
        self.embedder = embedder
        self.embedder_identity = embedder.identity  # fixed here; a later change can't move it
        self.chunks: tuple[Chunk, ...] = ()
        self.vectors: tuple[tuple[float, ...], ...] = ()
        self._tf: list[Counter[str]] = []
        self._df: Counter[str] = (
            Counter()
        )  # shortcut: _tf, _df and the embedder object stay mutable inside, freeze them if anything
        # outside search ever touches them (#109 seals the attributes, not what they hold)
        self._built = False

    def __setattr__(self, name: str, value: object) -> None:
        if self.__dict__.get("_built"):  # a fingerprint must always describe these chunks (#109)
            raise AttributeError("index is read-only")
        super().__setattr__(name, value)

    def __delattr__(self, name: str) -> None:
        if self.__dict__.get("_built"):
            raise AttributeError("index is read-only")
        super().__delattr__(name)

    @classmethod
    def build(cls, corpus: Corpus, config: RagConfig, embedder: Embedder) -> "Index":
        if corpus.identity.file_count != len(corpus.files):
            raise RagAborted(Reason.CORPUS_COUNT_MISMATCH)
        index = cls(corpus.identity, config, embedder)
        chunks: list[Chunk] = []
        for path in sorted(corpus.files):
            chunks += chunk_markdown(path, corpus.files[path], config.max_chars)
        if not chunks:
            raise RagAborted(Reason.INDEX_EMPTY)
        index.chunks = tuple(chunks)
        index._tf = [Counter(tokens(c.text)) for c in chunks]
        for counts in index._tf:
            index._df.update(counts.keys())
        vectors = _checked(embedder.embed([c.text for c in chunks]), len(chunks))
        index.vectors = tuple(tuple(v) for v in vectors)
        index._built = True  # last: nothing is assigned after this
        return index

    def bm25_scores(self, query: str) -> list[float]:
        n = len(self.chunks)
        lengths = [sum(tf.values()) for tf in self._tf]
        average = sum(lengths) / n or 1.0
        scores = [0.0] * n
        for term in dict.fromkeys(tokens(query)):  # fixed order: float sums depend on it
            df = self._df.get(term, 0)
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            for i, tf in enumerate(self._tf):
                if count := tf.get(term, 0):
                    norm = count + _K1 * (1 - _B + _B * lengths[i] / average)
                    scores[i] += idf * count * (_K1 + 1) / norm
        return scores

    def search(self, query: str) -> list[Hit]:
        sparse = _ranked(self.bm25_scores(query), lambda s: s > 0)
        (vector,) = _checked(self.embedder.embed([query]), 1, len(self.vectors[0]))
        dots = [sum(a * b for a, b in zip(vector, v, strict=True)) for v in self.vectors]
        dense = _ranked(dots, lambda s: True)
        config = self.config
        fused = fuse([(config.bm25_weight, sparse), (config.dense_weight, dense)], config.rrf_k)
        hits = RERANKERS[config.reranker](query, [Hit(self.chunks[p], s) for p, s in fused])
        return hits[: config.retrieval_top_k]
