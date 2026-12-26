"""The retrieval experiment's measuring side (T3, #134; ADR 0055): the question schema, the
heading-to-section mapping, hit@k, the typed change, the memo and the retrieval fingerprint.
Synthetic corpora and fake embedders only: no model, no network, no demo file."""

from types import MappingProxyType

import pytest
from conftest import assert_no_sentinel

from specwalk.agents import scout_tools
from specwalk.rag import config, diagnostics, retrieve, run, sources
from specwalk.rag.config import (
    Corpus,
    CorpusIdentity,
    Detail,
    RagAborted,
    RagConfig,
)
from specwalk.rag.config import Reason as R
from specwalk.rag.diagnostics import BASELINE, make_bench, measure, typed_change
from specwalk.rag.retrieve import FakeEmbedder, Index

SENTINEL = "SENTINEL-q-4b1d"

DOCS = {
    "docs/usage/a.md": (
        "# A\n\nintro text alpha\n\n## B\n\nbravo text about foo\n\n"
        "## C\n\ncharlie text\n\n### D\n\ndelta text about zebra\n"
    ),
    "docs/usage/rank.md": (
        "# Rank\n\n## Top\n\nquartz quartz quartz\n\n## Second\n\nquartz\n\n## Other\n\nnothing\n"
    ),
    "docs/usage/dup.md": (
        "# Dup\n\n## One\n\n### Example\n\nfirst example\n\n## Two\n\n### Example\n\nsecond one\n"
    ),
}


def corpus(files: dict[str, str] = DOCS) -> Corpus:
    identity = CorpusIdentity(
        source=sources.Source.SYNTHETIC, sha="c" * 64, variant="synthetic", file_count=len(files)
    )
    return Corpus(identity, MappingProxyType(dict(files)))


def rec(n: int, question: str, *expected: tuple[str, str], type: int = 1) -> dict:
    return {
        "id": f"demo-q{n:02d}",
        "demo": True,
        "type": type,
        "question": question,
        "expected": [{"doc": d, "heading": h} for d, h in expected],
    }


A = "docs/usage/a.md"
RANK = "docs/usage/rank.md"
GOOD = rec(1, "where is quartz", (RANK, "Second"))


def bench(*records: dict, files: dict[str, str] = DOCS, baseline: RagConfig = BASELINE):
    return make_bench(corpus(files), list(records), FakeEmbedder(), baseline)


def aborts(call, *args, **kwargs) -> RagAborted:
    with pytest.raises(RagAborted) as caught:
        call(*args, **kwargs)
    return caught.value


# --- the schema ---


def test_a_valid_question_passes_and_its_bench_counts_it():
    made = bench(GOOD, rec(2, "what about foo", (A, "B"), (A, "D"), type=6))
    assert [q.id for q in made.questions] == ["demo-q01", "demo-q02"]
    assert len(made.questions_sha256) == 64


@pytest.mark.parametrize(
    ("change", "detail"),
    [
        ({"extra": 1}, Detail.UNKNOWN_FIELD),
        ({"expected": None}, Detail.MISSING_FIELD),
        ({"expected": []}, Detail.INVALID_VALUE),
        ({"expected": [{"doc": A, "heading": "B"}] * 6}, Detail.INVALID_VALUE),
        ({"type": 7}, Detail.INVALID_VALUE),
        ({"type": 0}, Detail.INVALID_VALUE),
        ({"type": True}, Detail.INVALID_VALUE),
        ({"question": "  "}, Detail.INVALID_VALUE),
        ({"question": "x" * 2001}, Detail.INVALID_VALUE),
        ({"demo": False}, Detail.INVALID_VALUE),
        ({"id": "demo-q1"}, Detail.INVALID_VALUE),
        ({"expected": [{"doc": "other/a.md", "heading": "B"}]}, Detail.INVALID_VALUE),
        ({"expected": [{"doc": "docs/../a.md", "heading": "B"}]}, Detail.INVALID_VALUE),
        ({"expected": [{"doc": "docs/usage/a.txt", "heading": "B"}]}, Detail.INVALID_VALUE),
        ({"expected": [{"doc": A, "heading": ""}]}, Detail.INVALID_VALUE),
        ({"expected": [{"doc": A, "heading": "  "}]}, Detail.INVALID_VALUE),
        ({"expected": [{"doc": A, "heading": "h" * 201}]}, Detail.INVALID_VALUE),
        ({"expected": [{"doc": A, "heading": "B", "x": 1}]}, Detail.UNKNOWN_FIELD),
    ],
)
def test_question_schema(change, detail):
    good = rec(1, "where is foo", (A, "B"))
    assert bench(good)  # the control: the unchanged record passes
    bad = {k: v for k, v in {**good, **change}.items() if v is not None}
    error = aborts(bench, bad)
    assert (error.reason, error.detail) == (R.DEMO_QUESTIONS_INVALID, detail)
    assert error.where == "demo-q01" or change.get("id")  # a schema failure names the question


def test_an_empty_set_and_a_repeated_id_are_invalid():
    for records in ([], [GOOD, GOOD]):
        error = aborts(make_bench, corpus(), records, FakeEmbedder(), BASELINE)
        assert (error.reason, error.detail) == (R.DEMO_QUESTIONS_INVALID, Detail.INVALID_VALUE)


def test_a_bad_record_never_shows_its_text():
    bad = rec(3, SENTINEL, (A, SENTINEL))
    assert bench(bad, files={**DOCS, A: f"# {SENTINEL}\n\nbody\n"})  # the control: it maps
    for broken in ({**bad, "type": 9}, {**bad, "extra": SENTINEL}, bad):
        error = aborts(bench, broken)
        assert_no_sentinel(SENTINEL, exc=error)
        assert error.__context__ is None and error.__cause__ is None


def test_the_question_set_hash_covers_the_records():
    one = bench(GOOD).questions_sha256
    assert bench(GOOD).questions_sha256 == one
    assert bench(rec(1, "where is quartz", (RANK, "Top"))).questions_sha256 != one
    assert bench(GOOD, rec(2, "q", (A, "B"))).questions_sha256 != one


# --- the closed details of the reasons ---


def test_the_two_new_reasons_take_only_their_own_details():
    ok = config.RagAborted(R.EXPECTED_UNMAPPED, Detail.DOC_ABSENT, where="demo-q07")
    assert str(ok) == "expected_unmapped:doc_absent" and ok.where == "demo-q07"
    for reason, detail in (
        (R.EXPECTED_UNMAPPED, Detail.INVALID_VALUE),
        (R.DEMO_QUESTIONS_INVALID, Detail.HEADING_ABSENT),
        (R.EXPECTED_UNMAPPED, None),
    ):
        with pytest.raises(ValueError):
            config.RagAborted(reason, detail)
    with pytest.raises(ValueError):
        config.RagAborted(R.EXPECTED_UNMAPPED, Detail.DOC_ABSENT, where="demo-q7")
    assert config.RagAborted(R.CONFIG_INVALID, Detail.INVALID_VALUE)  # other reasons unchanged


# --- the mapping: (doc, heading) to a section ---


def test_mapping_picks_the_section_and_its_subsections():
    b = bench(rec(1, "q", (A, "B")), rec(2, "q", (A, "C")))
    assert b.questions[0].expected == ((A, ("A", "B")),)
    assert b.questions[1].expected == ((A, ("A", "C")),)


def bm25_only(top_k: int) -> RagConfig:
    return BASELINE.model_copy(update={"retrieval_top_k": top_k, "dense_weight": 0.0})


def test_a_section_includes_its_subsections_in_the_hit_test():
    b = bench(rec(1, "zebra", (A, "C")))  # D is a child of C: a hit on D counts for C
    index = Index.build(b.corpus, bm25_only(5), b.embedder)  # only the zebra block matches
    assert [h.chunk.headings for h in index.search("zebra")][0] == ("A", "C", "D")
    assert diagnostics.hit(index, b.questions[0])
    sibling = bench(rec(1, "zebra", (A, "B")))
    assert not diagnostics.hit(index, sibling.questions[0])  # the control: B is not C


@pytest.mark.parametrize(
    ("doc", "heading", "detail"),
    [
        (A, "Z", Detail.HEADING_ABSENT),
        (A, "b", Detail.HEADING_ABSENT),  # case-sensitive
        ("docs/usage/zz.md", "B", Detail.DOC_ABSENT),
        ("docs/usage/dup.md", "Example", Detail.HEADING_AMBIGUOUS),
    ],
)
def test_mapping_fails_closed(doc, heading, detail):
    assert bench(rec(1, "q", ("docs/usage/dup.md", "One")))  # the control: a unique heading maps
    error = aborts(bench, rec(4, "q", (doc, heading)))
    assert (error.reason, error.detail, error.where) == (R.EXPECTED_UNMAPPED, detail, "demo-q04")
    assert str(error) == f"expected_unmapped:{detail.value}"


def test_the_abort_names_the_question_but_not_its_text():
    files = {"docs/usage/h.md": f"# {SENTINEL}\n\nbody\n"}
    error = aborts(bench, rec(5, SENTINEL, ("docs/usage/h.md", SENTINEL + "x")), files=files)
    assert error.where == "demo-q05"
    assert_no_sentinel(SENTINEL, exc=error)


def test_the_real_chunker_keeps_headings_as_it_stores_them():
    files = {
        "docs/usage/h.md": (
            "# Top\n\n## `quoted` option\n\nbody one\n\n## Foo ##\n\nbody two\n\n"
            "## Bare\n\n```\n# not a heading\n```\n\n## Empty\n\n## After\n\nbody\n"
        )
    }
    doc = "docs/usage/h.md"
    assert bench(rec(1, "q", (doc, "`quoted` option")), files=files)  # backticks kept verbatim
    assert bench(rec(1, "q", (doc, "Foo")), files=files)  # the closing hashes are not the text
    assert aborts(bench, rec(1, "q", (doc, "Foo ##")), files=files).detail is Detail.HEADING_ABSENT
    in_fence = aborts(bench, rec(1, "q", (doc, "not a heading")), files=files)
    assert in_fence.detail is Detail.HEADING_ABSENT  # a `#` line inside a fence is no heading
    # the chunker keeps a heading line in its own section, so a heading with no body still maps
    assert bench(rec(1, "q", (doc, "Empty")), files=files)
    assert bench(rec(1, "q", (doc, "After")), files=files)  # the control


def test_a_target_does_not_depend_on_the_chunk_size():
    b = bench(rec(1, "zebra", (A, "C")))
    small = BASELINE.model_copy(update={"max_chars": 20})
    index = Index.build(b.corpus, small, b.embedder)
    assert len(index.chunks) > len(Index.build(b.corpus, BASELINE, b.embedder).chunks)
    assert diagnostics.hit(index, b.questions[0])  # the same target, finer blocks


# --- hit@k ---


def test_hit_at_k_rank_boundary():
    b = bench(GOOD, baseline=bm25_only(2))
    ranked = [
        h.chunk.headings[-1]
        for h in Index.build(b.corpus, bm25_only(5), b.embedder).search("where is quartz")
    ]
    assert ranked[:2] == ["Top", "Second"]  # the target ranks exactly 2nd
    assert measure(b, bm25_only(2)).hits == 1
    assert measure(b, bm25_only(1)).hits == 0


def test_measure_names_the_questions_that_hit():
    records = [  # not in ID order: the file's order is what is kept
        rec(3, "where is quartz", (RANK, "Second")),
        rec(1, "where is quartz", (RANK, "Other")),  # unretrieved: the miss
        rec(2, "where is quartz", (RANK, "Top")),
    ]
    found = measure(bench(*records, baseline=bm25_only(2)), bm25_only(2))
    assert found.hit_ids == ("demo-q03", "demo-q02") and found.hits == len(found.hit_ids) == 2
    assert "demo-q01" not in found.hit_ids  # the control: a missed question is not named


def test_a_hit_needs_the_expected_section():
    b = bench(GOOD, rec(2, "where is quartz", (RANK, "Other")), baseline=bm25_only(2))
    assert measure(b, bm25_only(2)).hits == 1  # the control: q1 hits, q2 (unretrieved) misses
    assert measure(b, bm25_only(2)).total == 2


def test_any_target_counts():
    two = rec(1, "where is quartz", (RANK, "Second"), (RANK, "Other"))
    b = bench(two, baseline=bm25_only(2))
    assert measure(b, bm25_only(2)).hits == 1  # one of two targets retrieved
    only_missed = rec(1, "where is quartz", (RANK, "Other"), (A, "B"))
    assert measure(bench(only_missed, baseline=bm25_only(2)), bm25_only(2)).hits == 0


def test_larger_top_k_hits_are_a_superset():
    records = [
        rec(1, "quartz", (RANK, "Second")),
        rec(2, "zebra", (A, "D")),
        rec(3, "foo text", (A, "B")),
        rec(4, "example", ("docs/usage/dup.md", "One")),
    ]
    b = bench(*records)
    base = Index.build(b.corpus, BASELINE, b.embedder)
    more = Index.build(b.corpus, BASELINE.model_copy(update={"retrieval_top_k": 9}), b.embedder)
    for q in b.questions:
        assert not diagnostics.hit(base, q) or diagnostics.hit(more, q)


# --- measure ---


def test_measure_records_counts_and_an_independent_fingerprint():
    b = bench(GOOD, rec(2, "zebra", (A, "D")))
    m = measure(b, BASELINE)
    assert m.total == 2 and 0 <= m.hits <= m.total
    index = Index.build(b.corpus, BASELINE, FakeEmbedder())
    identity = diagnostics.RetrievalIdentity(
        kind="retrieval-v1",
        corpus=index.corpus,
        parser=index.parser,
        chunker=index.chunker,
        index=index.index_identity,
        embedder=index.embedder_identity,
        reranker=BASELINE.reranker,
        config=BASELINE,
    )
    assert m.fingerprint == run.fingerprint(identity)
    wider = BASELINE.model_copy(update={"retrieval_top_k": 8})
    assert measure(b, wider).fingerprint != m.fingerprint
    other = make_bench(corpus(), [GOOD, rec(2, "zebra", (A, "D"))], FakeEmbedder(128), BASELINE)
    assert measure(other, BASELINE).fingerprint != m.fingerprint


def test_measure_creates_no_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "RUNS_DIR", tmp_path / "runs")
    measure(bench(GOOD), BASELINE)
    assert not (tmp_path / "runs").exists()


def test_the_baseline_chunker_is_the_scouts():
    assert BASELINE.max_chars == scout_tools.SCOUT_CONFIG.max_chars  # one chunker, one locator set


def test_the_identity_covers_the_definitions(monkeypatch):
    before = diagnostics.identity(BASELINE)
    assert before["config"] == BASELINE.model_dump(mode="json")
    assert before["caps"] == config.CAPS and before["runnable"] == config.RUNNABLE
    monkeypatch.setattr(retrieve, "INDEX", retrieve.INDEX + "-changed")
    assert diagnostics.identity(BASELINE) != before
    monkeypatch.undo()
    monkeypatch.setattr(diagnostics, "DEFINITION", "something-else")
    assert diagnostics.identity(BASELINE) != before
    monkeypatch.undo()
    monkeypatch.setattr(config, "CAPS", {**config.CAPS, "retrieval_top_k": 30})
    assert diagnostics.identity(BASELINE) != before


# --- the typed change ---


@pytest.mark.parametrize(
    ("intervention", "value", "detail"),
    [
        ("larger_top_k", 8, None),
        ("larger_top_k", 20, None),  # exactly at the cap
        ("larger_top_k", 5, "not_a_rise"),
        ("larger_top_k", 4, "not_a_rise"),
        ("larger_top_k", 21, "out_of_range"),
        ("reweight_fusion", 1.5, None),
        ("reweight_fusion", 4.0, None),  # exactly at the cap
        ("reweight_fusion", 4, None),  # a whole number is a valid weight
        ("reweight_fusion", 4.000001, "out_of_range"),
        ("reweight_fusion", 1.0, "not_a_rise"),
    ],
)
def test_typed_change(intervention, value, detail):
    change = typed_change(BASELINE, intervention, value)
    assert change.detail == detail
    assert (change.config is not None) == (detail is None)
    if change.config is not None:
        assert config.RUNNABLE[intervention] in {
            k for k, v in change.config.model_dump().items() if v != BASELINE.model_dump()[k]
        }


def test_a_baseline_at_its_cap_refuses_any_value():
    top = BASELINE.model_copy(update={"retrieval_top_k": 20})
    for value in (20, 21, 100):
        assert typed_change(top, "larger_top_k", value).config is None


def test_the_one_difference_check_bites(monkeypatch):
    assert typed_change(BASELINE, "larger_top_k", 8).config is not None  # the control
    monkeypatch.setattr(diagnostics, "differing_leaves", lambda a, b: 2)
    change = typed_change(BASELINE, "larger_top_k", 8)
    assert (change.config, change.detail) == (None, "not_one_difference")


# --- the memo ---


class Counting:
    identity = "counting-v1"

    def __init__(self, fail_on: int | None = None, drop: int = 0):
        self.calls: list[list[str]] = []
        self.fail_on, self.drop = fail_on, drop
        self.inner = FakeEmbedder()

    def embed(self, texts):
        self.calls.append(list(texts))
        if self.fail_on == len(self.calls):
            raise KeyboardInterrupt
        out = self.inner.embed(texts)
        return out[: len(out) - self.drop]


def test_the_memo_embeds_each_text_once_across_both_configs():
    counting = Counting()
    b = make_bench(corpus(), [GOOD, rec(2, "zebra", (A, "D"))], counting, BASELINE)
    measure(b, BASELINE)
    measure(b, BASELINE.model_copy(update={"retrieval_top_k": 8}))
    sent = [t for call in counting.calls for t in call]
    assert len(sent) == len(set(sent)) and len(sent) > 3  # each chunk text and query, once
    assert b.embedder.identity == "counting-v1"


def test_duplicate_texts_are_sent_once_in_order():
    counting = Counting()
    memo = diagnostics._Memo(counting)
    out = memo.embed(["b", "a", "b"])
    assert counting.calls == [["b", "a"]] and out[0] == out[2] and out[0] != out[1]
    memo.embed(["a", "c"])
    assert counting.calls[-1] == ["c"]


def test_a_failed_batch_leaves_no_partial_memo():
    texts = [f"text {n}" for n in range(70)]  # two groups of up to 64
    memo = diagnostics._Memo(Counting(fail_on=2))
    with pytest.raises(KeyboardInterrupt):
        memo.embed(texts)
    again = Counting()
    memo.embedder = again  # the same memo, a working embedder
    memo.embed(texts)
    assert [t for call in again.calls for t in call] == texts  # nothing was kept from the failure


def test_a_wrong_length_result_fills_nothing():
    memo = diagnostics._Memo(Counting(drop=1))
    assert aborts(memo.embed, ["a", "b", "c"]).reason is R.EMBEDDING_MALFORMED
    working = Counting()
    memo.embedder = working
    memo.embed(["a", "b", "c"])
    assert working.calls == [["a", "b", "c"]]


def test_a_non_list_result_aborts():
    class Odd:
        identity = "odd"

        def embed(self, texts):
            return tuple([0.0] for _ in texts)

    memo = diagnostics._Memo(Odd())  # type: ignore[arg-type]
    assert aborts(memo.embed, ["a"]).reason is R.EMBEDDING_MALFORMED


def test_progress_reports_integers_for_big_calls_only():
    seen: list[tuple[int, int]] = []
    memo = diagnostics._Memo(Counting(), lambda done, total: seen.append((done, total)))
    memo.embed([f"t{n}" for n in range(130)])
    memo.embed(["one query"])
    assert seen == [(64, 130), (128, 130), (130, 130)]
    assert all(type(x) is int for pair in seen for x in pair)
