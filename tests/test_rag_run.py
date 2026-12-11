"""Run fingerprint, run folder and saved index (C1.3, #94). Synthetic data and invented IDs only."""

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest
from conftest import assert_no_sentinel
from test_rag_sources import _link

from specwalk.paths import REPO_ROOT
from specwalk.rag import run, sources
from specwalk.rag.config import (
    CorpusIdentity,
    Detail,
    RagAborted,
    RagConfig,
    RagRefused,
    Reason,
    parse_config,
    synthetic_corpus,
)
from specwalk.rag.retrieve import FakeEmbedder, Index
from specwalk.rag.run import (
    RunIdentity,
    create_run_dir,
    fingerprint,
    run_identity,
    save_index,
)

ORIGINAL_RUNS_DIR = run.RUNS_DIR  # captured at import, before the conftest redirect
DOCS = REPO_ROOT / "tests" / "fixtures" / "synthetic" / "docs"
BOTH = [DOCS / "getting-started.md", DOCS / "options.md"]
TEMPLATE = "c" * 64
ARGS = {
    "prompt_template_sha256": TEMPLATE,
    "provider": "fake-provider",
    "model": "fake-model",
    "parameters": {"temperature": 0.0, "seed": 7},
}


def config(**change) -> RagConfig:
    base = {"max_chars": 800, "retrieval_top_k": 5, "bm25_weight": 1, "dense_weight": 1}
    return parse_config(base | change)


def build(embedder=None, **change) -> Index:
    return Index.build(synthetic_corpus(BOTH), config(**change), embedder or FakeEmbedder())


def fp(index: Index, **change) -> str:
    return fingerprint(run_identity(index, **(ARGS | change)))


def test_identical_configs_give_the_same_fingerprint():  # negative control for the next tests
    one = Index.build(
        synthetic_corpus(BOTH),
        parse_config({"max_chars": 800, "retrieval_top_k": 5, "bm25_weight": 1, "dense_weight": 1}),
        FakeEmbedder(),
    )
    two = Index.build(
        synthetic_corpus(BOTH),
        parse_config(
            {"dense_weight": 1.0, "bm25_weight": 1.0, "retrieval_top_k": 5, "max_chars": 800}
        ),
        FakeEmbedder(),
    )
    assert fp(one) == fp(two)


def test_a_chunker_change_gives_a_new_fingerprint():
    assert fp(build(max_chars=800)) != fp(build(max_chars=1200))


def test_each_identity_field_changes_the_fingerprint():
    identity = run_identity(build(), **ARGS)

    def with_corpus(**c):
        return identity.model_copy(update={"corpus": identity.corpus.model_copy(update=c)})

    def with_config(**c):
        return identity.model_copy(update={"config": identity.config.model_copy(update=c)})

    def top(**c):
        return identity.model_copy(update=c)

    cases = {
        "corpus.source": with_corpus(source=sources.Source.FROZEN_CORPUS),
        "corpus.sha": with_corpus(sha="d" * 64),
        "corpus.variant": with_corpus(variant="usage-md"),
        "corpus.file_count": with_corpus(file_count=9),
        "config.max_chars": with_config(max_chars=801),
        "config.retrieval_top_k": with_config(retrieval_top_k=6),
        "config.bm25_weight": with_config(bm25_weight=2.0),
        "config.dense_weight": with_config(dense_weight=2.0),
        "config.rrf_k": with_config(rrf_k=61),
        "config.reranker": with_config(reranker="other"),
        "parser": top(parser="p2"),
        "chunker": top(chunker="c2"),
        "index": top(index="i2"),
        "embedder": top(embedder="e2"),
        "reranker": top(reranker="r2"),
        "provider": top(provider="p2"),
        "model": top(model="m2"),
        "prompt_template_sha256": top(prompt_template_sha256="e" * 64),
        "parameters": top(parameters={"temperature": 0.5}),
    }
    expected = (
        (set(RunIdentity.model_fields) - {"corpus", "config"})
        | {f"corpus.{f}" for f in CorpusIdentity.model_fields}
        | {f"config.{f}" for f in RagConfig.model_fields}
    )
    assert set(cases) == expected  # a new field needs its own case
    prints = {fingerprint(case) for case in cases.values()}
    assert len(prints) == len(cases)
    assert fingerprint(identity) not in prints


def test_the_fingerprint_is_sha256_of_canonical_json():
    identity = run_identity(build(), **ARGS)
    text = json.dumps(
        identity.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    assert fingerprint(identity) == hashlib.sha256(text.encode("ascii")).hexdigest()


class NamedEmbedder(FakeEmbedder):
    def __init__(self, identity):
        super().__init__()
        self.identity = identity


@pytest.mark.parametrize(
    "change",
    [
        {"prompt_template_sha256": "SENTINEL-hash"},
        {"prompt_template_sha256": "a" * 64 + "x"},
        {"prompt_template_sha256": "x" + "a" * 64},
        {"prompt_template_sha256": "a" * 65},
        {"prompt_template_sha256": "a" * 64 + "\n"},
        {"parameters": {"t": float("nan")}},
        {"parameters": {"t": float("inf")}},
        {"provider": ""},
        {"model": ""},
        {"embedder": ""},
        {"embedder": None},
    ],
)
def test_an_invalid_run_identity_aborts(change):
    change = dict(change)  # the parametrize dict is shared between runs
    embedder = NamedEmbedder(change.pop("embedder")) if "embedder" in change else FakeEmbedder()
    index = build(embedder)
    with pytest.raises(RagAborted) as caught:
        run_identity(index, **(ARGS | change))
    assert (caught.value.reason, caught.value.detail) == (
        Reason.RUN_IDENTITY_INVALID,
        Detail.INVALID_VALUE,
    )
    assert_no_sentinel("SENTINEL-hash", exc=caught.value)


def test_a_valid_run_identity_builds():  # negative control
    assert run_identity(build(), **ARGS).embedder == FakeEmbedder().identity


def test_a_config_never_validated_is_checked_by_run_identity():
    # a change after build is now impossible: see test_index_is_read_only_after_build
    assert run_identity(build(), **ARGS)  # negative control
    unchecked = config().model_copy(update={"reranker": "other"})  # model_copy skips validation
    index = Index.build(synthetic_corpus(BOTH), unchecked, FakeEmbedder())
    with pytest.raises(RagAborted) as caught:
        run_identity(index, **ARGS)
    assert caught.value.reason is Reason.RUN_IDENTITY_INVALID


def test_the_embedder_identity_is_fixed_at_build():
    embedder = NamedEmbedder("one")
    index = build(embedder)
    before = fp(index)
    embedder.identity = "two"
    assert fp(index) == before
    assert fp(build(NamedEmbedder("two"))) != before


def test_an_existing_run_folder_is_refused():
    first = create_run_dir("run-001")
    assert (first / "index").is_dir()  # negative control
    with pytest.raises(RagRefused) as caught:
        create_run_dir("run-001")
    assert caught.value.reason is Reason.RUN_EXISTS
    (run.RUNS_DIR / "run-002").write_text("a file", encoding="utf-8")
    with pytest.raises(RagRefused) as caught:
        create_run_dir("run-002")
    assert caught.value.reason is Reason.RUN_EXISTS


def test_saving_twice_with_one_run_id_is_refused():
    index = build()
    folder, _ = save_index(index, "run-001", **ARGS)
    saved = (folder / "index" / "index.json").read_bytes()
    document = json.loads(saved)
    assert len(document["chunks"]) == len(index.chunks)
    with pytest.raises(RagRefused) as caught:
        save_index(index, "run-001", **ARGS)
    assert caught.value.reason is Reason.RUN_EXISTS
    assert (folder / "index" / "index.json").read_bytes() == saved


def test_the_saved_fingerprint_is_the_index_s_own():
    one, other = build(), build(bm25_weight=3)
    folder, returned = save_index(one, "run-001", **ARGS)
    document = json.loads((folder / "index" / "index.json").read_text(encoding="utf-8"))
    assert document["fingerprint"] == returned == fp(one)
    folder2, returned2 = save_index(other, "run-002", **ARGS)
    document2 = json.loads((folder2 / "index" / "index.json").read_text(encoding="utf-8"))
    assert document2["fingerprint"] == returned2 == fp(other) != returned


def test_a_failed_index_write_aborts_without_a_path(monkeypatch):
    sentinel = "SENTINEL-write-path"

    def failing(self, *args, **kwargs):
        raise OSError(sentinel)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", failing)
        with pytest.raises(RagAborted) as caught:
            save_index(build(), "run-001", **ARGS)
    assert caught.value.reason is Reason.INDEX_WRITE_FAILED
    assert_no_sentinel(sentinel, exc=caught.value)
    assert save_index(build(), "run-002", **ARGS)[0].is_dir()  # negative control


def test_the_saved_index_holds_no_chunk_text(tmp_path, monkeypatch):
    sentinel = "SENTINEL-chunk-body"
    monkeypatch.setattr(sources, "SYNTHETIC_DIR", tmp_path / "syn")
    (tmp_path / "syn").mkdir()
    doc = tmp_path / "syn" / "d.md"
    doc.write_text(f"# Title\n\n{sentinel} body text\n", encoding="utf-8")
    index = Index.build(synthetic_corpus([doc]), config(), FakeEmbedder())
    assert sentinel in index.chunks[0].text
    folder, _ = save_index(index, "run-001", **ARGS)
    assert (folder / "index" / "index.json").is_file()
    assert_no_sentinel(sentinel, folder=folder)


@pytest.mark.parametrize(
    "run_id",
    ["../data/x", "run-001/../../x", "run-a\\b", "C:run-1", "RUN-001", "", "con", "run-",
     "run-" + "a" * 77, "run-001\n"],
)  # fmt: skip
def test_run_ids_are_validated(run_id):
    with pytest.raises(RagAborted) as caught:
        create_run_dir(run_id)
    assert caught.value.reason is Reason.RUN_ID_MALFORMED
    assert not run.RUNS_DIR.exists()  # nothing created
    sentinel_id = "run-SENTINEL/x"
    with pytest.raises(RagAborted) as caught:
        create_run_dir(sentinel_id)
    assert_no_sentinel("SENTINEL", exc=caught.value)


def test_a_well_formed_run_id_is_accepted():  # negative control
    assert create_run_dir("run-001").name == "run-001"


def test_runs_inside_data_are_refused(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(sources, "DATA_DIR", data)
    monkeypatch.setattr(run, "RUNS_DIR", data / "runs")  # lexical
    with pytest.raises(RagRefused) as caught:
        create_run_dir("run-001")
    assert caught.value.reason is Reason.RUN_DIR_FORBIDDEN
    link = tmp_path / "elsewhere"
    _link(link, data)  # resolved: a junction or symlink into data/
    monkeypatch.setattr(run, "RUNS_DIR", link)
    with pytest.raises(RagRefused) as caught:
        create_run_dir("run-001")
    assert caught.value.reason is Reason.RUN_DIR_FORBIDDEN
    assert list(data.iterdir()) == []  # nothing written under data/
    monkeypatch.setattr(run, "RUNS_DIR", tmp_path / "plain")  # negative control
    assert create_run_dir("run-001").is_dir()


@pytest.mark.parametrize("folder", ["data", "sealed"])
def test_the_forbidden_check_is_lexical_before_it_resolves(tmp_path, monkeypatch, folder):
    monkeypatch.setattr(sources, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(sources, "FORBIDDEN_DIRS", (tmp_path / "sealed", tmp_path / "holdout"))
    monkeypatch.setattr(run, "RUNS_DIR", tmp_path / folder / "runs")

    def resolving(path):
        raise AssertionError("resolved a path that was lexically forbidden")

    monkeypatch.setattr(os.path, "realpath", resolving)
    with pytest.raises(RagRefused) as caught:
        create_run_dir("run-001")
    assert caught.value.reason is Reason.RUN_DIR_FORBIDDEN


def test_a_run_folder_that_cannot_be_created_aborts(tmp_path, monkeypatch):
    sentinel = "SENTINEL-runs-file"
    blocker = tmp_path / sentinel
    blocker.write_text("a file, not a folder", encoding="utf-8")
    monkeypatch.setattr(run, "RUNS_DIR", blocker)
    with pytest.raises(RagAborted) as caught:
        create_run_dir("run-001")
    assert caught.value.reason is Reason.RUN_DIR_FAILED
    assert_no_sentinel(sentinel, exc=caught.value)
    monkeypatch.setattr(run, "RUNS_DIR", tmp_path / "missing")  # negative control
    assert create_run_dir("run-001").is_dir()


def test_runs_live_outside_data():
    assert ORIGINAL_RUNS_DIR == REPO_ROOT / "runs"
    assert not ORIGINAL_RUNS_DIR.is_relative_to(REPO_ROOT / "data")


def _check_ignore(path: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "check-ignore", "-v", "--no-index", path],
        cwd=REPO_ROOT,
        env=sources.git_env(),
        capture_output=True,
        text=True,
    )


def test_the_runs_folder_is_gitignored():
    ignored = _check_ignore("runs/run-probe/index/index.json")
    assert ignored.returncode == 0
    assert ignored.stdout.startswith(".gitignore:")  # the repo's rule, not a global one
    other = _check_ignore("runsx/run-probe/index/index.json")  # negative control
    assert other.returncode == 1  # exactly 1: 128 would mean git itself failed


def test_an_end_to_end_synthetic_run():
    corpus = synthetic_corpus(BOTH)
    index = Index.build(corpus, parse_config({
        "max_chars": 800, "retrieval_top_k": 3, "bm25_weight": 1, "dense_weight": 1,
    }), FakeEmbedder())  # fmt: skip
    folder, printed = save_index(index, "run-end-to-end", **ARGS)
    assert index.search("wickLength")
    assert run_identity(index, **ARGS).corpus.source is sources.Source.SYNTHETIC
    assert (folder / "index" / "index.json").is_file()
    assert len(printed) == 64
