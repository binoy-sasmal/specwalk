"""Hybrid retrieval over the synthetic fixtures (C1.3, #94); no real embedder."""

import math
from types import MappingProxyType

import pytest
from support_llm import fake_generator

from specwalk.paths import REPO_ROOT
from specwalk.rag import prompts, sources
from specwalk.rag.config import RagAborted, Reason, parse_config, synthetic_corpus
from specwalk.rag.retrieve import FakeEmbedder, Index, fuse
from specwalk.rag.run import fingerprint, run_identity

DOCS = REPO_ROOT / "tests" / "fixtures" / "synthetic" / "docs"
ARGS = (fake_generator(), prompts.RAG)
BOTH = [DOCS / "getting-started.md", DOCS / "options.md"]
TABLE = "docs/options.md#Job options#b0:L1-L9"
FIRST_CADENCE = (
    "docs/getting-started.md#Getting started with Lanternfile > Your first job#b2:L14-L16"
)


def config(**change):
    base = {"max_chars": 2000, "retrieval_top_k": 50, "bm25_weight": 1, "dense_weight": 1}
    return parse_config(base | change)


def build(paths=BOTH, embedder=None, **change) -> Index:
    return Index.build(synthetic_corpus(paths), config(**change), embedder or FakeEmbedder())


def locators(index: Index, query: str) -> list[str]:
    return [hit.chunk.locator for hit in index.search(query)]


class CadenceEmbedder:
    """Test-only: cadence texts and the query share one direction, all other texts another."""

    identity = "test-cadence"

    def embed(self, texts):
        return [
            [1.0, 0.0] if "cadence" in t.lower() or t == "wickLength" else [0.0, 1.0] for t in texts
        ]


def test_bm25_finds_an_exact_term():
    index = build(bm25_weight=1, dense_weight=0)
    assert locators(index, "wickLength")[0] == TABLE
    assert "Deprecated options" in index.search("flameColour")[0].chunk.locator
    assert locators(index, "nonexistentterm") == []  # negative control: no match, no hit


def test_a_term_absent_from_the_corpus_gives_no_bm25_hit():
    only_getting_started = build([DOCS / "getting-started.md"], bm25_weight=1, dense_weight=0)
    assert locators(only_getting_started, "wickLength") == []


def test_bm25_score_matches_okapi(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "SYNTHETIC_DIR", tmp_path)
    (tmp_path / "a.md").write_text("alpha beta beta\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("beta gamma\n", encoding="utf-8")
    index = build([tmp_path / "a.md", tmp_path / "b.md"])
    k1, b, n, avg = 1.5, 0.75, 2, 2.5
    idf = math.log(1 + (n - 1 + 0.5) / (1 + 0.5))  # "alpha" occurs in one document
    first = idf * (1 * (k1 + 1)) / (1 + k1 * (1 - b + b * 3 / avg))
    scores = index.bm25_scores("alpha")
    assert scores[0] == pytest.approx(first)
    assert scores[1] == 0


def test_fusion_weights_change_the_order():
    assert [p for p, _ in fuse([(2, [0, 1]), (1, [1, 0])], 60)] == [0, 1]
    assert [p for p, _ in fuse([(1, [0, 1]), (2, [1, 0])], 60)] == [1, 0]
    assert [p for p, _ in fuse([(1, [0, 1]), (1, [1, 0])], 60)] == [0, 1]  # tie: lower position


def test_fusion_scores_are_weighted_reciprocal_ranks():
    assert fuse([(2, [3, 1])], 60) == [(3, 2 / 61), (1, 2 / 62)]
    assert fuse([(1, [3]), (0, [1])], 60) == [(3, 1 / 61)]  # a zero weight adds nothing


class _Flat:
    identity = "test-flat"

    def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]


def test_equal_scores_keep_index_order(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "SYNTHETIC_DIR", tmp_path)
    for name in ("b.md", "a.md", "c.md"):
        (tmp_path / name).write_text("alpha\n", encoding="utf-8")
    paths = [tmp_path / "c.md", tmp_path / "a.md", tmp_path / "b.md"]
    index = build(paths, embedder=_Flat(), bm25_weight=1, dense_weight=0)
    assert locators(index, "alpha") == [f"{n}.md##b0:L1-L1" for n in "abc"]  # BM25 ties
    dense = build(paths, embedder=_Flat(), bm25_weight=0, dense_weight=1)
    assert locators(dense, "zzzz") == [f"{n}.md##b0:L1-L1" for n in "abc"]  # dense ties


def test_fusion_weights_change_the_search_order():
    bm25 = build(embedder=CadenceEmbedder(), bm25_weight=1, dense_weight=0)
    dense = build(embedder=CadenceEmbedder(), bm25_weight=0, dense_weight=1)
    first_cadence = next(c for c in dense.chunks if "cadence" in c.text.lower()).locator
    assert locators(bm25, "wickLength")[0] == TABLE
    assert first_cadence == FIRST_CADENCE
    assert locators(dense, "wickLength")[0] == first_cadence
    assert first_cadence != TABLE
    again = build(embedder=CadenceEmbedder(), bm25_weight=1, dense_weight=0)  # negative control
    assert locators(again, "wickLength") == locators(bm25, "wickLength")


def test_a_zero_weight_list_contributes_nothing():
    index = build(bm25_weight=1, dense_weight=0)
    assert len(index.search("wickLength")) == 1  # only the BM25 hit; dense would rank all chunks


def test_retrieval_top_k_cuts_the_list():
    assert len(build(retrieval_top_k=2).search("options")) == 2
    assert len(build(retrieval_top_k=50).search("options")) > 2


def test_search_is_deterministic():
    one, two = build(), build()
    assert one.search("retries quietHours") == two.search("retries quietHours")


def test_the_fake_embedder_is_deterministic_and_never_zero():
    one, two = FakeEmbedder(), FakeEmbedder()
    assert one.embed(["a b", ""]) == two.embed(["a b", ""])
    assert any(one.embed([""])[0])
    assert FakeEmbedder(dim=8).identity != FakeEmbedder(dim=16).identity


class Stub:
    identity = "stub"

    def __init__(self, make):
        self.make = make

    def embed(self, texts):
        return self.make(texts)


def ones(texts, dim=3):
    return [[1.0] * dim for _ in texts]


def single(good, bad):
    """Good vectors for a batch, `bad` for the one-text query call."""
    return lambda texts: bad(texts) if len(texts) == 1 else good(texts)


@pytest.mark.parametrize(
    "make",
    [
        lambda texts: ones(texts)[:-1],
        lambda texts: [[1.0] * (2 + i % 2) for i, _ in enumerate(texts)],
        lambda texts: [[math.nan, 1.0] for _ in texts],
        lambda texts: [[0.0, 0.0] for _ in texts],
        lambda texts: [[] for _ in texts],
        lambda texts: [["0.5", 1.0] for _ in texts],
        lambda texts: [[True, 1.0] for _ in texts],
        lambda texts: [(1.0, 1.0) for _ in texts],
        lambda texts: tuple(ones(texts)),
        lambda texts: [[10**400, 1.0] for _ in texts],
    ],
    ids=[
        "short",
        "ragged",
        "nan",
        "zero",
        "empty",
        "str",
        "bool",
        "tuple-vector",
        "tuple-list",
        "huge-int",
    ],
)
def test_a_malformed_embedding_aborts(make):
    with pytest.raises(RagAborted) as caught:
        build(embedder=Stub(make))
    assert caught.value.reason is Reason.EMBEDDING_MALFORMED


def test_large_but_finite_vectors_are_normalised_not_overflowed():
    index = build(embedder=Stub(lambda texts: [[10**200, 1.0] for _ in texts]))
    assert all(math.isclose(math.hypot(*v), 1.0) for v in index.vectors)


def test_a_query_vector_of_the_wrong_dimension_aborts():
    index = build(embedder=Stub(single(ones, lambda texts: ones(texts, 5))))
    with pytest.raises(RagAborted) as caught:
        index.search("options")
    assert caught.value.reason is Reason.EMBEDDING_MALFORMED


def test_a_well_formed_embedder_builds_and_searches():  # negative control
    assert build(embedder=Stub(ones)).search("options")


def test_an_empty_index_aborts(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "SYNTHETIC_DIR", tmp_path)
    (tmp_path / "blank.md").write_text("\n\n\n", encoding="utf-8")
    with pytest.raises(RagAborted) as caught:
        build([tmp_path / "blank.md"])
    assert caught.value.reason is Reason.INDEX_EMPTY


def test_a_corpus_count_that_differs_from_its_files_aborts():
    corpus = synthetic_corpus(BOTH)
    Index.build(corpus, config(), FakeEmbedder())  # negative control: the unchanged corpus builds
    planted = [
        corpus._replace(identity=corpus.identity.model_copy(update={"file_count": 3})),
        corpus._replace(files=MappingProxyType({**corpus.files, "docs/extra.md": "# Extra\n"})),
    ]
    for bad in planted:
        with pytest.raises(RagAborted) as caught:
            Index.build(bad, config(), FakeEmbedder())
        assert caught.value.reason is Reason.CORPUS_COUNT_MISMATCH


@pytest.mark.parametrize(
    "name",
    [
        "config",
        "corpus",
        "chunker",
        "parser",
        "index_identity",
        "embedder_identity",
        "chunks",
        "vectors",
        "embedder",
        "_tf",
        "_df",
        "_built",
    ],
)
def test_index_is_read_only_after_build(name):
    index = build()
    before = fingerprint(run_identity(index, *ARGS))
    with pytest.raises(AttributeError, match="read-only"):
        setattr(index, name, getattr(index, name))
    with pytest.raises(AttributeError, match="read-only"):
        delattr(index, name)
    with pytest.raises(AttributeError):
        index.chunks.append(index.chunks[0])  # type: ignore[attr-defined]
    with pytest.raises(TypeError):
        index.vectors[0][0] = 0.0  # type: ignore[index]
    assert fingerprint(run_identity(index, *ARGS)) == before
    assert index.search("wickLength")  # negative control: the built index still searches


def test_a_new_index_is_writable_until_built():
    index = Index(synthetic_corpus(BOTH).identity, config(), FakeEmbedder())
    index.chunks = ()  # build assigns its attributes before it seals the index
    assert index.chunks == ()
