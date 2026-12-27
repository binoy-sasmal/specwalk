"""The three-arm runner (C1.4, #95). Synthetic Lanternfile data, the fake provider, no network."""

import json
from datetime import date

import pytest
from conftest import assert_no_sentinel
from support_llm import binding, fake_generator, registry_data, with_field

from specwalk.llm import registry
from specwalk.llm.adapters.fake import FakeAdapter
from specwalk.llm.base import (
    Completion,
    LlmAborted,
    LlmRefused,
    ProviderUnavailable,
    Reason,
)
from specwalk.llm.registry import ResolvedRole, parse_registry, resolve
from specwalk.paths import REPO_ROOT
from specwalk.rag import prompts, run, runner, sources
from specwalk.rag.config import Detail, RagAborted, RagConfig, parse_config, synthetic_corpus
from specwalk.rag.config import Reason as RagReason
from specwalk.rag.retrieve import FakeEmbedder, Index
from specwalk.rag.run import fingerprint, run_identity
from specwalk.rag.runner import Arm, Prediction, check_terminal, run_arms
from specwalk.rag.sources import SourceRefused

SYN = REPO_ROOT / "tests" / "fixtures" / "synthetic"
QUESTIONS = SYN / "questions.jsonl"
BOTH = [SYN / "docs" / "getting-started.md", SYN / "docs" / "options.md"]
CASE_IDS = ["syn-q001", "syn-q002", "syn-q003", "syn-q004"]


def cfg(**change) -> RagConfig:
    base = {"max_chars": 800, "retrieval_top_k": 3, "bm25_weight": 1, "dense_weight": 1}
    return parse_config(base | change)


def go(generator=None, questions=QUESTIONS, default=None, informed=None, run_id="run-t1"):
    return run_arms(
        questions,
        synthetic_corpus(BOTH),
        default or cfg(),
        informed or cfg(bm25_weight=2),
        FakeEmbedder(),
        generator or fake_generator(),
        run_id,
    )


def refused(**kwargs) -> Reason:
    with pytest.raises(LlmRefused) as caught:
        go(**kwargs)
    return caught.value.reason


def aborted(**kwargs) -> Reason:
    with pytest.raises(LlmAborted) as caught:
        go(**kwargs)
    return caught.value.reason


def no_run_folder() -> bool:
    return not run.RUNS_DIR.exists()


def write_questions(path, *records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


# --- B1: the guard runs again inside the runner ---


def test_a_non_generator_role_is_refused_before_anything_runs():
    fake = FakeAdapter()
    judge = resolve(
        parse_registry(
            registry_data(
                models={"fake-model": {"training_cutoff": "2027-01"}},
                roles={"judge": {"provider": "fake", "model": "fake-model"}},
            )
        ),
        "judge",
    )
    assert refused(generator=ResolvedRole(judge.binding, fake)) is Reason.ROLE_NOT_GENERATOR
    assert fake.calls == [] and no_run_folder()


def test_a_directly_built_contaminated_generator_is_refused():
    fake = FakeAdapter()
    late = fake_generator(fake, cutoff=date(2026, 6, 1))
    assert refused(generator=late) is Reason.GENERATOR_CONTAMINATED
    assert aborted(generator=fake_generator(fake, cutoff=None)) is Reason.GENERATOR_CUTOFF_MISSING
    assert fake.calls == [] and no_run_folder()


def test_a_datetime_cutoff_aborts_the_run_before_any_call():
    from datetime import datetime

    fake = FakeAdapter()
    bad = with_field(binding(), training_cutoff=datetime(2026, 5, 31, 12))
    with pytest.raises(LlmAborted) as caught:
        go(generator=ResolvedRole(bad, fake))
    assert (caught.value.reason, caught.value.detail) == (
        Reason.REGISTRY_INVALID,
        Detail.INVALID_VALUE,
    )
    assert fake.calls == [] and no_run_folder()


def test_a_resolved_generator_runs():  # negative control
    role = resolve(parse_registry(registry_data()), "generator")
    result = go(generator=role)
    assert len(result.predictions[Arm.CLOSED_BOOK]) == 4
    assert len(role.adapter.calls) == 12  # type: ignore[attr-defined]
    # section 11 requests carry no output schema, so ADR 0069 doesn't change them
    assert role.adapter.schemas == [None] * 12  # type: ignore[attr-defined]


# --- the one difference ---


def test_rag_arms_differing_in_zero_or_two_leaves_are_refused():
    fake = FakeAdapter()
    gen = fake_generator(fake)
    for default, informed in (
        (cfg(), cfg()),
        (cfg(), cfg(bm25_weight=2, retrieval_top_k=5)),
        (cfg(), cfg(bm25_weight=2, dense_weight=3)),  # the ratio: two leaves
    ):
        assert (
            refused(generator=gen, default=default, informed=informed)
            is Reason.ARMS_NOT_ONE_DIFFERENCE
        )
    assert fake.calls == [] and no_run_folder()
    assert go(generator=gen, informed=cfg(bm25_weight=2)).fingerprints  # negative control


def test_one_difference_in_max_chars_is_accepted():
    assert go(informed=cfg(max_chars=900)).fingerprints[Arm.DEFAULT_RAG]


# --- terminal results ---


def test_every_case_gets_one_terminal_result_per_arm():
    result = go()
    for arm in Arm:
        preds = result.predictions[arm]
        assert [p.case_id for p in preds] == CASE_IDS
        assert all(p.status == "answered" and p.attempts == 1 for p in preds)
    assert len(set(result.fingerprints.values())) == 3
    assert set(result.fingerprints) == set(Arm)


def pred(case_id, arm=Arm.CLOSED_BOOK):
    return Prediction(case_id, arm, "answered", "x", "stop", 1, ())


def full(ids=("a", "b")):
    return {arm: tuple(pred(i, arm) for i in ids) for arm in Arm}


def test_check_terminal_bites():
    check_terminal(full(), ["a", "b"])  # negative control: the complete set passes
    with pytest.raises(LlmAborted) as caught:
        check_terminal(full(("a",)), ["a", "b"])  # a missing case
    assert caught.value.reason is Reason.TERMINAL_RESULTS_MISMATCH
    for bad, ids in (
        (full(("a", "b", "c")), ["a", "b"]),  # an extra case
        (full(("a", "a")), ["a", "b"]),  # a duplicated case
        (full(("a", "a", "b")), ["a", "b"]),
        (
            {a: p for a, p in full().items() if a is not Arm.DEFAULT_RAG},
            ["a", "b"],
        ),  # an arm absent
    ):
        with pytest.raises(LlmAborted) as caught:
            check_terminal(bad, ids)
        assert caught.value.reason is Reason.TERMINAL_RESULTS_MISMATCH


def test_the_arms_are_interleaved_per_case():
    fake = FakeAdapter()
    go(generator=fake_generator(fake))
    questions = [json.loads(line)["question"] for line in QUESTIONS.read_text().splitlines()]
    assert len(fake.calls) == 12
    for i, question in enumerate(questions):
        closed, default, informed = fake.calls[3 * i : 3 * i + 3]
        assert all(question in call[1]["content"] for call in (closed, default, informed))
        assert "<doc" not in closed[1]["content"]
        assert "<doc" in default[1]["content"] and "<doc" in informed[1]["content"]


def service_error():
    return ProviderUnavailable()


def test_one_service_error_then_success_answers_on_attempt_2():
    fake = FakeAdapter([service_error(), Completion("late", "stop")])
    first = go(generator=fake_generator(fake)).predictions[Arm.CLOSED_BOOK][0]
    assert (first.status, first.text, first.attempts) == ("answered", "late", 2)


def test_three_service_errors_then_success_answers_on_attempt_4():
    fake = FakeAdapter([service_error()] * 3 + [Completion("late", "stop")])
    first = go(generator=fake_generator(fake)).predictions[Arm.CLOSED_BOOK][0]
    assert (first.status, first.attempts) == ("answered", 4)


def test_four_service_errors_give_terminal_no_output(monkeypatch):
    sleeps = []
    monkeypatch.setattr(runner, "_sleep", sleeps.append)
    fake = FakeAdapter([service_error()] * 4)
    result = go(generator=fake_generator(fake))
    first = result.predictions[Arm.CLOSED_BOOK][0]
    assert (first.status, first.text, first.finish_reason, first.attempts) == (
        "no_output",
        "",
        None,
        4,
    )
    assert sleeps == [2, 4, 8]
    assert [p.case_id for p in result.predictions[Arm.CLOSED_BOOK]] == CASE_IDS  # the run finished
    assert len(fake.calls) == 4 + 11


def test_a_non_service_error_aborts_the_run():
    fake = FakeAdapter([LlmAborted(Reason.PROVIDER_REQUEST_REJECTED)])
    with pytest.raises(LlmAborted) as caught:
        go(generator=fake_generator(fake))
    assert caught.value.reason is Reason.PROVIDER_REQUEST_REJECTED
    assert len(fake.calls) == 1


# --- what each arm receives ---


def test_all_arms_share_the_system_message_byte_for_byte():
    fake = FakeAdapter()
    go(generator=fake_generator(fake))
    closed, default, informed = fake.calls[:3]
    assert closed[0] == default[0] == informed[0]
    assert closed[0]["content"] == prompts.SYSTEM
    closed_user, rag_user = closed[1]["content"], default[1]["content"]
    assert "<doc" not in closed_user
    assert rag_user.endswith(closed_user)
    assert rag_user[: -len(closed_user)].startswith(
        "Documents:\n<doc locator="
    )  # CONTEXT, rendered


def test_rag_arms_receive_at_most_top_k_chunks():
    fake = FakeAdapter()
    result = go(
        generator=fake_generator(fake),
        default=cfg(retrieval_top_k=2),
        informed=cfg(retrieval_top_k=1),
    )
    for i in range(4):
        for slot, arm, top_k in ((1, Arm.DEFAULT_RAG, 2), (2, Arm.DISCOVERY_INFORMED_RAG, 1)):
            text = fake.calls[3 * i + slot][1]["content"]
            locators = result.predictions[arm][i].locators
            assert 0 < len(locators) <= top_k
            assert text.count("<doc locator=") == len(locators)
            assert all(f'<doc locator="{loc}">' in text for loc in locators)
    assert all(p.locators == () for p in result.predictions[Arm.CLOSED_BOOK])


def test_each_arm_receives_the_same_question_in_a_fresh_session():
    fake = FakeAdapter()
    result = go(generator=fake_generator(fake))
    assert all([m["role"] for m in call] == ["system", "user"] for call in fake.calls)
    outputs = [p.text for preds in result.predictions.values() for p in preds]
    assert not any(text in m["content"] for call in fake.calls for m in call for text in outputs)


def test_the_hashed_template_is_the_sent_template(monkeypatch):
    base_fake = FakeAdapter()
    base = go(generator=fake_generator(base_fake), run_id="run-base")
    variant = (prompts.SYSTEM, "VARIANT\n" + prompts.RAG[1])
    monkeypatch.setattr(prompts, "RAG", variant)
    fake = FakeAdapter()
    patched = go(generator=fake_generator(fake), run_id="run-patched")
    assert all(call[1]["content"].startswith("VARIANT") for call in fake.calls[1::3])
    assert all(call[1]["content"].startswith("VARIANT") for call in fake.calls[2::3])
    for arm, config in ((Arm.DEFAULT_RAG, cfg()), (Arm.DISCOVERY_INFORMED_RAG, cfg(bm25_weight=2))):
        assert patched.fingerprints[arm] != base.fingerprints[arm]
        index = Index.build(synthetic_corpus(BOTH), config, FakeEmbedder())
        assert patched.fingerprints[arm] == fingerprint(
            run_identity(index, fake_generator(), variant)
        )
    assert patched.fingerprints[Arm.CLOSED_BOOK] == base.fingerprints[Arm.CLOSED_BOOK]


# --- the source gate and hygiene ---


def test_questions_outside_the_gate_are_refused_before_any_call(tmp_path, monkeypatch):
    fake = FakeAdapter()
    corpus = synthetic_corpus(BOTH)
    data, syn = tmp_path / "data", tmp_path / "syn"
    monkeypatch.setattr(sources, "DATA_DIR", data)
    monkeypatch.setattr(sources, "SYNTHETIC_DIR", syn)
    forbidden = write_questions(
        data / "q.jsonl", {"id": "syn-q900", "synthetic": True, "question": "?"}
    )
    unmarked = write_questions(
        syn / "q.jsonl", {"id": "syn-q900", "synthetic": False, "question": "?"}
    )  # judged complete, and not synthetic
    for path, reason in (
        (forbidden, sources.Reason.FORBIDDEN),
        (unmarked, sources.Reason.NOT_SYNTHETIC),
    ):
        with pytest.raises(SourceRefused) as caught:
            run_arms(
                path,
                corpus,
                cfg(),
                cfg(bm25_weight=2),
                FakeEmbedder(),
                fake_generator(fake),
                "run-t1",
            )
        assert caught.value.reason is reason
    assert fake.calls == [] and no_run_folder()
    marked = write_questions(
        syn / "ok.jsonl", {"id": "syn-q900", "synthetic": True, "question": "?"}
    )
    run_arms(
        marked, corpus, cfg(), cfg(bm25_weight=2), FakeEmbedder(), fake_generator(fake), "run-t1"
    )
    assert len(fake.calls) == 3  # negative control: a gated record runs


def test_duplicate_ids_malformed_and_empty_question_files_abort(tmp_path, monkeypatch):
    corpus = synthetic_corpus(BOTH)
    syn = tmp_path / "syn"
    monkeypatch.setattr(sources, "SYNTHETIC_DIR", syn)
    fake = FakeAdapter()

    def attempt(*records):
        path = write_questions(syn / "q.jsonl", *records)
        with pytest.raises(LlmAborted) as caught:
            run_arms(
                path,
                corpus,
                cfg(),
                cfg(bm25_weight=2),
                FakeEmbedder(),
                fake_generator(fake),
                "run-t1",
            )
        return caught.value

    one = {"id": "syn-q001", "synthetic": True, "question": "A question?"}
    assert attempt(one, one).reason is Reason.CASE_ID_DUPLICATE
    assert attempt({**one, "question": ""}).reason is Reason.QUESTION_MALFORMED
    assert (
        attempt({k: v for k, v in one.items() if k != "question"}).reason
        is Reason.QUESTION_MALFORMED
    )
    assert attempt().reason is Reason.QUESTIONS_EMPTY
    assert fake.calls == [] and no_run_folder()


def test_question_text_reaches_no_file_stream_or_exception(tmp_path, monkeypatch, capsys, caplog):
    corpus = synthetic_corpus(BOTH)
    syn = tmp_path / "syn"
    monkeypatch.setattr(sources, "SYNTHETIC_DIR", syn)  # outside the conftest's tmp_path/isolated
    record = {
        "id": "syn-q001",
        "synthetic": True,
        "question": "SENTINEL-question about wickLength?",
    }
    path = write_questions(syn / "q.jsonl", record, {**record, "id": "syn-q002"})
    run_arms(path, corpus, cfg(), cfg(bm25_weight=2), FakeEmbedder(), fake_generator(), "run-t1")
    isolated = tmp_path / "isolated"
    assert_no_sentinel("SENTINEL-question", folder=isolated, capsys=capsys, caplog=caplog)
    files = sorted(p.relative_to(isolated).as_posix() for p in isolated.rglob("*") if p.is_file())
    assert files == [
        "runs/run-t1-default-rag/index/index.json",
        "runs/run-t1-informed-rag/index/index.json",
    ]
    path = write_questions(syn / "q.jsonl", record, record)
    with pytest.raises(LlmAborted) as caught:
        run_arms(
            path, corpus, cfg(), cfg(bm25_weight=2), FakeEmbedder(), fake_generator(), "run-t2"
        )
    assert caught.value.reason is Reason.CASE_ID_DUPLICATE
    assert_no_sentinel("SENTINEL-question", exc=caught.value)
    path = write_questions(syn / "q.jsonl", {**record, "question": ["SENTINEL-question"]})
    with pytest.raises(LlmAborted) as caught:
        run_arms(
            path, corpus, cfg(), cfg(bm25_weight=2), FakeEmbedder(), fake_generator(), "run-t3"
        )
    assert caught.value.reason is Reason.QUESTION_MALFORMED
    assert_no_sentinel("SENTINEL-question", exc=caught.value)


def test_a_too_long_run_id_is_refused_before_any_folder():
    fake = FakeAdapter()
    with pytest.raises(RagAborted) as caught:
        go(generator=fake_generator(fake), run_id="run-" + "a" * 56)
    assert caught.value.reason is RagReason.RUN_ID_MALFORMED
    assert fake.calls == [] and no_run_folder()
    assert go(run_id="run-" + "a" * 40).fingerprints  # negative control
    assert registry  # the module under test is importable


# --- a 429's Retry-After: a bounded wait, or a clean abort (ADR 0057) ---

MESSAGES = [{"role": "user", "content": "q"}]


@pytest.fixture
def sleeps(monkeypatch):
    waited: list[float] = []
    monkeypatch.setattr(runner, "_sleep", waited.append)  # nothing ever sleeps for real
    return waited


def call(*script):
    fake = FakeAdapter(list(script))
    return runner.call_with_retries(fake_generator(fake), MESSAGES), fake


def test_retry_after_is_honoured_up_to_the_cap(sleeps, capsys):
    ((completion, attempts), fake) = call(ProviderUnavailable(30), Completion("ok", "stop"))
    assert (completion, attempts) == (Completion("ok", "stop"), 2) and len(fake.calls) == 2
    assert sleeps == [30]
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == "rate limited; waiting 30 s\n"
    call(ProviderUnavailable(runner.MAX_WAIT), Completion("ok", "stop"))
    assert sleeps == [30, runner.MAX_WAIT]  # the cap itself is waited out
    assert capsys.readouterr().err == f"rate limited; waiting {runner.MAX_WAIT} s\n"


def test_a_hint_below_the_backoff_keeps_the_backoff(sleeps, capsys):
    call(
        ProviderUnavailable(1),
        ProviderUnavailable(0),
        ProviderUnavailable(3),
        Completion("x", "stop"),
    )
    assert sleeps == [2, 4, 8]  # max(hint, backoff) each time
    assert capsys.readouterr().err.splitlines() == [
        f"rate limited; waiting {d} s" for d in (2, 4, 8)
    ]


def test_no_hint_is_the_unchanged_backoff_and_prints_nothing(sleeps, capsys):
    ((completion, attempts), _) = call(*[ProviderUnavailable()] * 4)
    assert (completion, attempts) == (None, 4)
    assert sleeps == [2, 4, 8]
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("hint", [91, 3600, 86400, 999_999_999])
def test_a_hint_above_the_cap_aborts_provider_rate_limited_without_waiting(sleeps, capsys, hint):
    fake = FakeAdapter([ProviderUnavailable(hint), Completion("x", "stop")])
    with pytest.raises(LlmAborted) as caught:
        runner.call_with_retries(fake_generator(fake), MESSAGES)
    assert caught.value.reason is Reason.PROVIDER_RATE_LIMITED
    assert str(caught.value) == "provider_rate_limited" and caught.value.__context__ is None
    assert sleeps == [] and len(fake.calls) == 1  # no wait, and no second call
    captured = capsys.readouterr()  # the owner is told how long to wait, on stderr only (B01)
    assert captured.out == ""
    assert captured.err == f"rate limited; the provider asks for a wait of {hint} s\n"


def test_a_hint_above_the_cap_on_the_last_attempt_still_aborts_not_no_output(sleeps):
    fake = FakeAdapter([ProviderUnavailable()] * 3 + [ProviderUnavailable(86400)])
    with pytest.raises(LlmAborted) as caught:
        runner.call_with_retries(fake_generator(fake), MESSAGES)
    assert caught.value.reason is Reason.PROVIDER_RATE_LIMITED
    assert sleeps == [2, 4, 8] and len(fake.calls) == 4
    fake = FakeAdapter([ProviderUnavailable()] * 3 + [ProviderUnavailable(runner.MAX_WAIT)])
    assert runner.call_with_retries(fake_generator(fake), MESSAGES) == (None, 4)  # the control


def test_a_hint_from_an_earlier_attempt_does_not_leak_into_the_next(sleeps, capsys):
    call(ProviderUnavailable(30), ProviderUnavailable(), Completion("x", "stop"))
    assert sleeps == [30, 4]  # the second error carried none: the plain backoff
    assert capsys.readouterr().err == "rate limited; waiting 30 s\n"


def test_the_attempt_count_and_the_backoff_are_unchanged():
    assert runner.MAX_ATTEMPTS == 4 and runner.BACKOFF == (2, 4, 8) and runner.MAX_WAIT == 90


def test_a_rate_limit_abort_stops_the_run_with_its_code(sleeps):
    fake = FakeAdapter([ProviderUnavailable(3600)])
    assert aborted(generator=fake_generator(fake)) is Reason.PROVIDER_RATE_LIMITED
    assert sleeps == []
