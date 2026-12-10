"""The RAG config contract, corpus identity and synthetic corpus (C1.3, #94); synthetic data."""

import math
import os
import sys
from pathlib import Path
from types import MappingProxyType

import pytest
from conftest import assert_no_sentinel
from test_rag_sources import _link

from specwalk.paths import REPO_ROOT
from specwalk.rag import sources
from specwalk.rag.config import (
    CorpusIdentity,
    Detail,
    RagAborted,
    RagConfig,
    Reason,
    parse_config,
    synthetic_corpus,
    validated,
)
from specwalk.rag.sources import Source, SourceRefused

FIXTURES = REPO_ROOT / "tests" / "fixtures" / "synthetic" / "docs"
GOOD = {
    "max_chars": 800,
    "retrieval_top_k": 5,
    "bm25_weight": 1.0,
    "dense_weight": 1.0,
}


def aborted(call, *args) -> RagAborted:
    with pytest.raises(RagAborted) as caught:
        call(*args)
    return caught.value


def test_a_good_config_is_accepted():  # negative control for every test below
    config = parse_config(GOOD)
    assert isinstance(config, RagConfig)
    assert (config.rrf_k, config.reranker) == (60, "none")


def test_an_unknown_config_field_is_rejected():
    error = aborted(parse_config, GOOD | {"rerankr": "x"})
    assert (error.reason, error.detail) == (Reason.CONFIG_INVALID, Detail.UNKNOWN_FIELD)
    assert str(error) == "config_invalid:unknown_field"


@pytest.mark.parametrize(
    ("change", "detail"),
    [
        ({"retrieval_top_k": None}, Detail.MISSING_FIELD),
        ({"retrieval_top_k": 0}, Detail.INVALID_VALUE),
        ({"retrieval_top_k": True}, Detail.INVALID_VALUE),
        ({"retrieval_top_k": "5"}, Detail.INVALID_VALUE),
        ({"max_chars": True}, Detail.INVALID_VALUE),
        ({"rrf_k": True}, Detail.INVALID_VALUE),
        ({"bm25_weight": -1}, Detail.INVALID_VALUE),
        ({"bm25_weight": True}, Detail.INVALID_VALUE),
        ({"dense_weight": True}, Detail.INVALID_VALUE),
        ({"bm25_weight": "0.5"}, Detail.INVALID_VALUE),
        ({"bm25_weight": math.nan}, Detail.INVALID_VALUE),
        ({"bm25_weight": math.inf}, Detail.INVALID_VALUE),
        ({"bm25_weight": 0, "dense_weight": 0}, Detail.INVALID_VALUE),
        ({"reranker": "cross-encoder"}, Detail.INVALID_VALUE),
    ],
)
def test_missing_and_invalid_values_are_rejected(change, detail):
    data = {k: v for k, v in (GOOD | change).items() if v is not None}
    error = aborted(parse_config, data)
    assert (error.reason, error.detail) == (Reason.CONFIG_INVALID, detail)


def test_a_negative_zero_weight_gives_the_same_config_as_zero():
    one, other = (
        parse_config(GOOD | {"dense_weight": -0.0}),
        parse_config(GOOD | {"dense_weight": 0}),
    )
    assert one.model_dump_json() == other.model_dump_json()


def test_a_non_dict_config_is_rejected():
    assert aborted(parse_config, []).detail is Detail.INVALID_VALUE


def test_a_rejected_config_never_shows_its_content():
    sentinel = "SENTINEL-c1-3-config"
    error = aborted(parse_config, GOOD | {f"x{sentinel}": sentinel, "retrieval_top_k": sentinel})
    assert_no_sentinel(sentinel, exc=error)
    assert error.__context__ is None


def test_a_whole_number_weight_equals_its_float():
    one, other = parse_config(GOOD | {"bm25_weight": 1}), parse_config(GOOD | {"bm25_weight": 1.0})
    assert one == other
    assert one.model_dump_json() == other.model_dump_json()


SHA40, SHA64 = "a" * 40, "b" * 64


def identity_data(**change):
    base = {"source": Source.FROZEN_CORPUS, "sha": SHA40, "variant": "usage-md", "file_count": 2}
    return base | change


def test_corpus_identity_valid_combinations_are_accepted():  # negative controls
    assert CorpusIdentity.model_validate(identity_data()).file_count == 2
    synthetic = identity_data(source=Source.SYNTHETIC, sha=SHA64, variant="synthetic")
    assert CorpusIdentity.model_validate(synthetic).sha == SHA64


@pytest.mark.parametrize(
    "change",
    [
        {"sha": SHA64},
        {"variant": "synthetic"},
        {"source": Source.SYNTHETIC, "variant": "synthetic"},  # a 40-hex SHA
        {"source": Source.SYNTHETIC, "sha": SHA64},  # the usage-md variant
    ],
)
def test_corpus_identity_ties_sha_and_variant_to_the_source(change):
    error = aborted(validated, CorpusIdentity, identity_data(**change), Reason.RUN_IDENTITY_INVALID)
    assert (error.reason, error.detail) == (Reason.RUN_IDENTITY_INVALID, Detail.INVALID_VALUE)


def test_synthetic_corpus_reads_through_the_gate():
    corpus = synthetic_corpus([FIXTURES / "getting-started.md", FIXTURES / "options.md"])
    assert sorted(corpus.files) == ["docs/getting-started.md", "docs/options.md"]
    assert corpus.identity.file_count == 2
    assert corpus.identity.variant == "synthetic"
    assert corpus.identity.source is Source.SYNTHETIC
    assert len(corpus.identity.sha) == 64
    with pytest.raises(SourceRefused) as caught:  # outside the synthetic root
        synthetic_corpus([REPO_ROOT / "README.md"])
    assert caught.value.reason is sources.Reason.UNKNOWN


def test_corpus_files_cannot_change_after_build():
    corpus = synthetic_corpus([FIXTURES / "options.md"])
    assert isinstance(corpus.files, MappingProxyType)
    assert corpus.files["docs/options.md"].startswith("# Job options")
    with pytest.raises(TypeError):
        corpus.files["x.md"] = "x"  # type: ignore[index]


def test_a_synthetic_corpus_hash_follows_the_content(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "SYNTHETIC_DIR", tmp_path)
    (tmp_path / "a.md").write_text("# A\n", encoding="utf-8")
    first = synthetic_corpus([tmp_path / "a.md"]).identity.sha
    (tmp_path / "a.md").write_text("# B\n", encoding="utf-8")
    assert synthetic_corpus([tmp_path / "a.md"]).identity.sha != first


@pytest.fixture
def twin(tmp_path, monkeypatch):
    """A synthetic root (under tmp_path, never the real fixtures) holding docs/options.md."""
    monkeypatch.setattr(sources, "SYNTHETIC_DIR", tmp_path / "syn")
    docs = tmp_path / "syn" / "docs"
    docs.mkdir(parents=True)
    path = docs / "options.md"
    path.write_text("# Options\n", encoding="utf-8")
    return path


def test_a_single_synthetic_file_counts_once(twin):  # negative control
    assert synthetic_corpus([twin]).identity.file_count == 1


def test_a_synthetic_file_given_twice_aborts(twin):
    spellings = {
        "same": [twin, twin],
        "dotdot": [twin, twin.parent / ".." / twin.parent.name / twin.name],
    }
    if sys.platform == "win32":
        spellings["case"] = [twin, Path(str(twin).upper())]
    for pair in spellings.values():
        assert aborted(synthetic_corpus, pair).reason is Reason.SYNTHETIC_PATH_DUPLICATE


def test_a_directory_link_to_a_synthetic_file_aborts_as_a_duplicate(twin):
    alias = twin.parent.parent / "alias"
    _link(alias, twin.parent)  # a junction on Windows, a symlink elsewhere
    assert os.path.exists(alias / twin.name)
    error = aborted(synthetic_corpus, [twin, alias / twin.name])
    assert error.reason is Reason.SYNTHETIC_PATH_DUPLICATE
