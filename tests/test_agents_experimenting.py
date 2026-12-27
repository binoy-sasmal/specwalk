"""The experiment phase of the engagement (T3, #134; ADR 0055): the baseline, one typed change,
its measurement, the budget, resume and the fingerprint, the fold's own checks and what the model
and the log may hold. FakeAdapter and fake embedders only: no model, no network, no model files.
Synthetic text only."""

import json

import pytest
from conftest import assert_no_sentinel
from support_agents import (
    ASK,
    BAD,
    BENCH,
    CORPUS,
    DONE,
    DRAFT,
    EXPERIMENT,
    MEASURED,
    QUESTIONS,
    REPORT,
    REQUEST,
    Stakeholder,
    connections,  # noqa: F401  (a fixture)
    finished,
    hostile_corpus,
    make_gateway,
    no_real_embedder,  # noqa: F401  (a fixture)
    question,
    scripted,
)
from test_agents_engine import (
    STARTED,
    H,
    begun,
    begun_small,
    charge,
    done,
    ev,
    fold,
    forge,
    head_of,
    spent,
    stop,
)
from test_agents_scouting import SCOUT_DONE, found, scharge

from specwalk.agents import (
    engine,
    experiment,
    fingerprint,
    interviewer,
    spec_md,
    spec_writer,
    state,
)
from specwalk.agents.errors import AgentAborted, AgentRefused, Reason
from specwalk.agents.log import open_log
from specwalk.agents.state import Budget, ExperimentMeasured, Measured
from specwalk.rag import config, diagnostics, run
from specwalk.rag.diagnostics import BASELINE, make_bench
from specwalk.rag.retrieve import FakeEmbedder

pytestmark = pytest.mark.usefixtures("connections", "no_real_embedder")
LOW = BASELINE.model_copy(update={"retrieval_top_k": 1})  # a baseline that a larger top-k beats


def events_of(eid: str) -> list:
    reader = open_log(eid, "ro")
    try:
        return reader.events()
    finally:
        reader.close()


def kinds(eid: str) -> list[str]:
    return [e.kind for e in events_of(eid)]


def begin(monkeypatch, *script, bench=BENCH, budget=None, corpus=CORPUS, request=REQUEST):
    adapter = scripted(*script, DRAFT)  # the spec's call, for a run that gets that far
    gateway = make_gateway(monkeypatch, adapter)
    eid = engine.start(gateway, request, budget, corpus=corpus, bench=bench)
    return eid, gateway, adapter


def go(gateway, eid, bench=BENCH, corpus=CORPUS, ask=None):
    return engine.run(gateway, eid, ask or Stakeholder(), corpus=corpus, bench=bench)


def raised(call, *args, **kwargs) -> BaseException:
    with pytest.raises(BaseException) as caught:
        call(*args, **kwargs)
    return caught.value


def proposal(name: str, value) -> str:
    return json.dumps({"intervention": name, "value": value})


# --- the experiment runs ---


def test_the_experiment_runs_after_the_scout_and_counts_what_measure_counts(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT, EXPERIMENT)
    result = go(gateway, eid)
    assert finished(result) == engine.Result("done", "spec_written", 0, 0, 0, MEASURED)
    events = events_of(eid)
    assert [e.kind for e in events][-7:-3] == [
        "baseline_measured",
        "model_call_charged",
        "experiment_proposed",
        "experiment_measured",
    ]
    assert [e.event_id for e in events][-7:-3] == [
        "experimenting:baseline",
        "experiment:experimenting:0:call:0",  # the first experiment step (the counts reset)
        "experiment:experimenting:0:proposal",
        "experimenting:measured",
    ]
    base, measured = events[-7].payload, events[-4].payload
    expected = diagnostics.measure(BENCH, BASELINE)
    assert (base["hits"], base["total"], base["fingerprint"]) == tuple(expected)[:3]
    candidate = diagnostics.typed_change(BASELINE, "larger_top_k", 8).config
    assert candidate is not None
    again = diagnostics.measure(BENCH, candidate)
    assert measured["candidate"]["hits"] == again.hits
    assert measured["candidate"]["fingerprint"] == again.fingerprint != base["fingerprint"]
    assert measured["candidate"]["config"]["retrieval_top_k"] == 8
    assert len(adapter.calls) == 4 and events[-1].actor == "engine"
    assert [e.kind for e in events][-3:] == ["model_call_charged", "spec_drafted", "spec_written"]
    folded = fold(events)
    assert folded.phase == "done" and folded.reason == "spec_written"
    assert fold(events[:-3]).phase == "specifying"  # the measurement ends the experiment


def test_a_change_that_helps_is_improved_and_a_weight_change_runs_too(monkeypatch):
    low = make_bench(CORPUS, QUESTIONS, FakeEmbedder(), LOW)
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT, EXPERIMENT, bench=low)
    result = go(gateway, eid, low)
    assert result.experiment is not None
    name, old, new, before, after, total, _, _, verdict = result.experiment
    assert (name, old, new, total) == ("larger_top_k", 1, 8, 3)
    assert after > before and verdict == "improved"  # the control: the verdict follows the hits
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT, proposal("reweight_fusion", 2.5), bench=low)
    result = go(gateway, eid, low)
    assert result.experiment is not None and result.experiment[:3] == ("reweight_fusion", 1.0, 2.5)
    candidate = events_of(eid)[-4].payload["candidate"]["config"]
    assert candidate["bm25_weight"] == 2.5 and candidate["retrieval_top_k"] == 1


def test_a_refused_change_is_charged_but_not_malformed(monkeypatch):
    script = [DONE, REPORT, proposal("larger_top_k", 5), proposal("graph_rag", 1), EXPERIMENT]
    eid, gateway, adapter = begin(monkeypatch, *script)
    assert go(gateway, eid).experiment is not None
    events = events_of(eid)
    rejected = [e for e in events if e.kind == "proposal_rejected"]
    assert [(e.payload["code"], e.payload["detail"]) for e in rejected] == [
        ("experiment_invalid", "not_a_rise"),
        ("intervention_unsupported", None),
    ]
    assert [e.event_id for e in rejected] == [
        "experiment:experimenting:0:rejected",
        "experiment:experimenting:1:rejected",
    ]
    first = events.index(rejected[0])
    after_first = fold(events[: first + 1])
    assert after_first.rejections == 0 and after_first.last_rejection == "experiment_invalid"
    assert after_first.charges == 1  # charged, though not a malformed output
    charges = [e for e in events if e.kind == "model_call_charged"]
    assert [e.event_id for e in charges][-4:] == [
        "experiment:experimenting:0:call:0",
        "experiment:experimenting:1:call:0",
        "experiment:experimenting:2:call:0",
        "generator:specifying:0:call:0",
    ]
    notes = [c[1]["content"] for c in adapter.calls if c[0]["content"] == experiment.SYSTEM]
    assert experiment.CHANGE_NOTE not in notes[0] and experiment.CHANGE_NOTE in notes[1]
    assert experiment.UNSUPPORTED_NOTE in notes[2] and experiment.CHANGE_NOTE not in notes[2]
    assert experiment.UNSUPPORTED_NOTE not in notes[1]


def test_three_malformed_outputs_in_a_row_stop_the_experiment(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT, BAD, BAD, BAD, EXPERIMENT)
    result = go(gateway, eid)
    assert finished(result) == engine.Result("stopped", "malformed_limit", 0)
    # the control: refusals between malformed outputs reset the streak
    refusal = proposal("graph_rag", 1)
    script = [DONE, REPORT, BAD, BAD, refusal, BAD, BAD, EXPERIMENT]
    eid, gateway, _ = begin(monkeypatch, *script, budget=Budget(experiment_calls=10))
    assert go(gateway, eid).phase == "done"


def test_three_refusals_in_a_row_spend_the_budget_not_the_malformed_limit(monkeypatch):
    refusal = proposal("graph_rag", 1)
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT, refusal, refusal, refusal, EXPERIMENT)
    assert finished(go(gateway, eid)) == engine.Result("stopped", "budget_exhausted", 0)
    assert events_of(eid)[-1].payload["counter"] == "experiment_calls"
    assert fold(events_of(eid)).rejections == 0  # a rule said no: no malformed output was counted


def test_every_runnable_refusal_has_its_own_closed_detail(monkeypatch):
    cases = {
        proposal("larger_top_k", 21): "out_of_range",
        proposal("reweight_fusion", 1.0): "not_a_rise",
        proposal("reweight_fusion", 4.5): "out_of_range",
        proposal("larger_top_k", 4): "not_a_rise",
    }
    eid, gateway, _ = begin(
        monkeypatch, DONE, REPORT, *cases, EXPERIMENT, budget=Budget(experiment_calls=6)
    )
    go(gateway, eid)
    rejected = [e.payload["detail"] for e in events_of(eid) if e.kind == "proposal_rejected"]
    assert rejected == list(cases.values())


def test_the_experiment_budget_is_per_phase(monkeypatch):
    # the interview spends 5 of its 5 calls, and the experiment still makes its own
    script = [ASK, ASK, ASK, ASK, DONE, REPORT, EXPERIMENT]
    eid, gateway, adapter = begin(monkeypatch, *script, budget=Budget(interview_calls=5))
    assert go(gateway, eid, ask=Stakeholder("a", "b", "c", "d")).phase == "done"
    one = Budget(experiment_calls=1)
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT, BAD, EXPERIMENT, budget=one)
    assert finished(go(gateway, eid)) == engine.Result("stopped", "budget_exhausted", 0)
    assert events_of(eid)[-1].payload == {
        "reason": "budget_exhausted",
        "counter": "experiment_calls",
    }
    assert sum(1 for c in adapter.calls if c[0]["content"] == experiment.SYSTEM) == 1


def test_no_output_in_the_experiment_stops_no_output(monkeypatch):
    from specwalk.llm.base import ProviderUnavailable

    down = ProviderUnavailable()
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT, down, down, down, down)
    assert go(gateway, eid).reason == "no_output"
    assert events_of(eid)[-1].payload == {"reason": "no_output", "counter": None}


# --- crashes and resume ---


def test_ctrl_c_during_the_measurement_resumes_without_a_model_call(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT, EXPERIMENT)
    real = diagnostics.measure
    seen = []

    def flaky(bench, run_config):
        seen.append(run_config)
        if len(seen) == 2:  # the candidate's build
            raise KeyboardInterrupt
        return real(bench, run_config)

    monkeypatch.setattr(diagnostics, "measure", flaky)
    assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)
    assert kinds(eid)[-1] == "experiment_proposed"
    calls = len(adapter.calls)
    monkeypatch.setattr(diagnostics, "measure", real)
    assert go(gateway, eid).phase == "done"
    assert len(adapter.calls) == calls + 1  # no model call to measure: only the spec's
    assert (
        kinds(eid).count("experiment_measured") == 1 and kinds(eid).count("baseline_measured") == 1
    )


def test_a_crash_after_the_baseline_resumes_with_a_call_not_a_second_baseline(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT, EXPERIMENT)
    real = engine.record

    def dying(log, event_id, actor, kind, payload, respondent_id=None):
        if event_id == "experimenting:baseline":
            raise KeyboardInterrupt  # before the baseline is written
        return real(log, event_id, actor, kind, payload, respondent_id)

    monkeypatch.setattr(engine, "record", dying)
    assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)
    monkeypatch.setattr(engine, "record", real)
    assert go(gateway, eid).phase == "done" and kinds(eid).count("baseline_measured") == 1


# --- audit A21 (ADR 0061): a resume measures again what the log says was measured ---
# Each plant interrupts a run at the recorded measurement, appends the event the engine would not
# have written (a chain-valid, fold-legal one with a false number), and resumes. The control is the
# same append with the true numbers. The negative control removes the check: the false baseline
# then publishes the audit's false `improved`. There is no `total` plant: the fold already pins it.

PLANT_FINGERPRINT = "b" * 64
CANDIDATE_AT = "experimenting:measured"
BASELINE_AT = "experimenting:baseline"


class CountingFake(FakeEmbedder):
    """A fake embedder that records every text it is sent."""

    def __init__(self):
        super().__init__()
        self.sent: list[str] = []

    def embed(self, texts):
        self.sent.extend(texts)
        return super().embed(texts)


def crash_at(monkeypatch, gateway, eid, event_id, bench):
    """Run until the engine is about to record `event_id`, then Ctrl-C: the log stops before it."""
    real = engine.record

    def dying(log, got, actor, kind, payload, respondent_id=None):
        if got == event_id:
            raise KeyboardInterrupt
        return real(log, got, actor, kind, payload, respondent_id)

    monkeypatch.setattr(engine, "record", dying)
    assert isinstance(raised(go, gateway, eid, bench), KeyboardInterrupt)
    monkeypatch.setattr(engine, "record", real)


def true_measures(bench):
    """What the bench measures for its baseline and for the one change of EXPERIMENT."""
    base = diagnostics.measure(bench, bench.baseline)
    change = diagnostics.typed_change(bench.baseline, "larger_top_k", 8).config
    assert change is not None
    return base, change, diagnostics.measure(bench, change)


def forged(plant: str, bench, *, true: bool) -> tuple:
    """The event of `plant` for `forge`: the true numbers, or if not `true` the one false field."""
    base, change, cand = true_measures(bench)
    lie = not true
    if plant.startswith("baseline"):
        named = list(base.hit_ids)
        if lie and plant == "baseline hits":
            named = named[1:]
        if lie and plant == "baseline order":  # the same IDs, not in the question file's order
            named = named[::-1]
        if lie and plant == "baseline ids":  # the same count: a hit swapped for a missed one
            named = [*named[1:], next(i for i in cand.hit_ids if i not in named)]
        sha = PLANT_FINGERPRINT if lie and plant == "baseline fingerprint" else base.fingerprint
        payload = Measured(
            config=bench.baseline, hits=len(named), total=base.total, fingerprint=sha,
            hit_ids=named,
        )  # fmt: skip
        return BASELINE_AT, "engine", "baseline_measured", payload
    named = list(cand.hit_ids)
    if lie and plant == "candidate hits":  # one the baseline lacks: the fold allows the drop
        named.remove(next(i for i in named if i not in base.hit_ids))
    sha = PLANT_FINGERPRINT if lie and plant == "candidate fingerprint" else cand.fingerprint
    measured = Measured(
        config=change, hits=len(named), total=cand.total, fingerprint=sha, hit_ids=named
    )
    payload = ExperimentMeasured(candidate=measured, verdict=state.verdict(base.hits, len(named)))
    return CANDIDATE_AT, "engine", "experiment_measured", payload


LOW_BENCH = make_bench(CORPUS, QUESTIONS, FakeEmbedder(), LOW)
MEASURE_PLANTS = {  # plant: (the bench, the event the run is interrupted at)
    "baseline hits": (BENCH, BASELINE_AT),
    "baseline order": (BENCH, BASELINE_AT),  # ADR 0076: in order (B07)
    "baseline fingerprint": (BENCH, BASELINE_AT),
    "baseline ids": (LOW_BENCH, BASELINE_AT),
    "candidate hits": (LOW_BENCH, CANDIDATE_AT),
    "candidate fingerprint": (BENCH, CANDIDATE_AT),
}


def interrupted(monkeypatch, plant: str):
    bench, event_id = MEASURE_PLANTS[plant]
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT, EXPERIMENT, bench=bench)
    crash_at(monkeypatch, gateway, eid, event_id, bench)
    return eid, gateway, adapter, bench


@pytest.mark.parametrize("plant", MEASURE_PLANTS)
def test_resume_remeasures_each_logged_measurement(monkeypatch, plant):
    eid, gateway, adapter, bench = interrupted(monkeypatch, plant)
    base, _, cand = true_measures(bench)
    assert base.hits >= 1 and cand.hits >= 1  # so that `true - 1` is a legal count
    if plant == "baseline hits":
        assert (base.hits, cand.hits) == (3, 3)  # the truth is `unchanged`
    forge(eid, forged(plant, bench, true=False))
    before, calls = head_of(eid), len(adapter.calls)
    error = raised(go, gateway, eid, bench)
    assert str(error) == "event_malformed:invalid_value"
    assert len(adapter.calls) == calls and head_of(eid) == before
    assert not (run.run_folder(eid) / "spec.md").exists()


@pytest.mark.parametrize("plant", MEASURE_PLANTS)
def test_the_same_forge_with_the_true_numbers_resumes(monkeypatch, plant):  # the control
    eid, gateway, adapter, bench = interrupted(monkeypatch, plant)
    forge(eid, forged(plant, bench, true=True))
    assert go(gateway, eid, bench).phase == "done"
    assert (run.run_folder(eid) / "spec.md").exists()


def test_without_the_remeasure_a_false_baseline_writes_improved(monkeypatch):
    # the negative control: the audit's reproduction, a baseline of 2 where the bench measures 3
    eid, gateway, _, bench = interrupted(monkeypatch, "baseline hits")
    forge(eid, forged("baseline hits", bench, true=False))
    monkeypatch.setattr(engine, "_check_measurements", lambda state, bench: None)
    result = go(gateway, eid, bench)
    assert result.phase == "done" and result.experiment is not None
    assert result.experiment[3:] == (2, 3, 3, 1, 0, "improved")  # the truth is `unchanged` (3 to 3)


def test_a_closed_engagement_is_refused_without_measuring_again(monkeypatch):
    # closed: nothing runs next and its spec exists, so a false number there is not re-measured
    eid, gateway, _, bench = interrupted(monkeypatch, "baseline fingerprint")
    forge(eid, forged("baseline fingerprint", bench, true=False))
    with monkeypatch.context() as patch:
        patch.setattr(engine, "_check_measurements", lambda state, bench: None)
        assert go(gateway, eid, bench).phase == "done"
    spec = (run.run_folder(eid) / "spec.md").read_bytes()
    counting = CountingFake()
    fresh = make_bench(CORPUS, QUESTIONS, counting, BASELINE)
    error = raised(go, gateway, eid, fresh)
    assert isinstance(error, AgentRefused) and error.reason is Reason.ENGAGEMENT_CLOSED
    assert counting.sent == [] and (run.run_folder(eid) / "spec.md").read_bytes() == spec


@pytest.mark.parametrize("true", [False, True], ids=["false baseline", "true baseline"])
def test_a_repair_measures_again_before_it_writes_a_stopped_report(monkeypatch, true):
    # a forged baseline, then a stop: the control is the same path with the true numbers (#189)
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT, BAD, BAD, BAD)
    crash_at(monkeypatch, gateway, eid, BASELINE_AT, BENCH)
    forge(eid, forged("baseline hits", BENCH, true=true))
    with monkeypatch.context() as patch:  # the run that stops is let past the check
        patch.setattr(engine, "_check_measurements", lambda state, bench: None)
        assert go(gateway, eid).phase == "stopped"
    path = run.run_folder(eid) / "stopped.md"
    data = path.read_bytes()

    def resumed(bench) -> str:
        return str(raised(go, gateway, eid, bench))

    if true:
        assert engine.verify(gateway, eid, corpus=CORPUS, bench=BENCH).phase == "stopped"
        path.unlink()
        assert resumed(BENCH) == "engagement_closed" and path.read_bytes() == data
        return
    with pytest.raises(AgentAborted, match="event_malformed:invalid_value"):
        engine.verify(gateway, eid, corpus=CORPUS, bench=BENCH)  # the file matches the log
    path.unlink()
    assert resumed(BENCH) == "event_malformed:invalid_value" and not path.exists()
    path.write_bytes(b"damaged")
    assert resumed(BENCH) == "event_malformed:invalid_value" and path.read_bytes() == b"damaged"


def test_an_interrupted_candidate_resumes_remeasuring_the_baseline_and_embedding_once(
    monkeypatch,
):
    # the unchanged control (audit A21): a valid resume still reaches `done`, and pays one corpus
    # embedding for it (a fresh bench stands for a new process: its memo is empty)
    first = make_bench(CORPUS, QUESTIONS, CountingFake(), BASELINE)
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT, EXPERIMENT, bench=first)
    crash_at(monkeypatch, gateway, eid, CANDIDATE_AT, first)
    calls = len(adapter.calls)
    counting = CountingFake()
    second = make_bench(CORPUS, QUESTIONS, counting, BASELINE)
    real, seen = diagnostics.measure, []

    def spy(bench, run_config):
        seen.append(run_config)
        return real(bench, run_config)

    monkeypatch.setattr(diagnostics, "measure", spy)
    assert go(gateway, eid, second).phase == "done"
    change = diagnostics.typed_change(BASELINE, "larger_top_k", 8).config
    assert seen == [BASELINE, change]  # the baseline measured again, then the candidate (live)
    assert counting.sent and len(counting.sent) == len(set(counting.sent))  # each text, once
    assert len(adapter.calls) == calls + 1  # the spec's call only
    assert kinds(eid).count("baseline_measured") == 1


def other_bench(**change) -> diagnostics.Bench:
    return make_bench(
        change.get("corpus", CORPUS),
        change.get("questions", QUESTIONS),
        change.get("embedder", FakeEmbedder()),
        change.get("baseline", BASELINE),
    )


def edited_questions() -> list[dict]:
    first, *rest = QUESTIONS
    return [question(1, first["question"], "docs/options.md", "maxRetries"), *rest]


CHANGES = {
    "embedder": lambda m: other_bench(embedder=FakeEmbedder(128)),
    "dev_questions": lambda m: other_bench(questions=edited_questions()),
    "base_config": lambda m: other_bench(
        baseline=BASELINE.model_copy(update={"retrieval_top_k": 6})
    ),
}


@pytest.mark.parametrize("field", CHANGES)
def test_each_experiment_field_aborts_the_resume(monkeypatch, field):
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT, EXPERIMENT)
    changed = CHANGES[field](monkeypatch)
    error = raised(go, gateway, eid, changed)
    assert str(error) == f"engagement_fingerprint_mismatch:{field}"
    assert go(gateway, eid).phase == "done"  # unchanged: the control


def test_the_benchs_corpus_is_bound_into_base_config(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT, EXPERIMENT)
    other = CORPUS._replace(identity=CORPUS.identity.model_copy(update={"sha": "d" * 64}))
    changed = make_bench(other, QUESTIONS, FakeEmbedder(), BASELINE)  # same files, another identity
    assert str(raised(go, gateway, eid, changed)) == "engagement_fingerprint_mismatch:base_config"
    assert go(gateway, eid, BENCH).phase == "done"  # the control: the unchanged bench resumes


def test_the_caps_the_definitions_and_the_experiment_template_are_fingerprinted(monkeypatch):
    for patch in (
        lambda m: m.setattr(config, "CAPS", {**config.CAPS, "retrieval_top_k": 30}),
        lambda m: m.setattr(diagnostics, "DEFINITION", "another-definition"),
    ):
        with pytest.MonkeyPatch.context() as m:
            eid, gateway, _ = begin(m, DONE, REPORT, EXPERIMENT)
            patch(m)
            assert str(raised(go, gateway, eid)) == "engagement_fingerprint_mismatch:base_config"
    tools = engine.ScoutTools.build(CORPUS)
    before = fingerprint.current({}, tools, BENCH)["base_config"]
    with pytest.MonkeyPatch.context() as m:  # the scout's own index identity moves first
        m.setattr(diagnostics.retrieve, "INDEX", diagnostics.retrieve.INDEX + "-x")
        assert fingerprint.current({}, tools, BENCH)["base_config"] != before
    for name in ("SYSTEM", "INVALID_NOTE", "UNSUPPORTED_NOTE", "CHANGE_NOTE"):
        with pytest.MonkeyPatch.context() as m:
            eid, gateway, _ = begin(m, DONE, REPORT, EXPERIMENT)
            if name == "SYSTEM":
                m.setattr(experiment, "TEMPLATE", (experiment.SYSTEM + " ", experiment.USER))
            else:
                m.setattr(experiment, name, getattr(experiment, name) + " Be brief.")
            assert str(raised(go, gateway, eid)) == "engagement_fingerprint_mismatch:templates"


def test_a_changed_corpus_aborts_on_corpus_and_a_t2_shaped_log_aborts_too(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT, EXPERIMENT)
    other = hostile_corpus({"docs/options.md": "# Job options\n\n## quietHours\n\nx\n"})
    assert str(raised(go, gateway, eid, BENCH, other)) == ("engagement_fingerprint_mismatch:corpus")
    current = fingerprint.current(gateway.bindings(), engine.ScoutTools.build(CORPUS), BENCH)
    t2 = {k: v for k, v in current.items() if k not in ("base_config", "embedder", "dev_questions")}
    assert fingerprint.check(current, current) is None  # the control
    assert str(raised(fingerprint.check, t2, current)) == (
        "engagement_fingerprint_mismatch:base_config"
    )  # a T2-era log lacks T3's first field
    assert str(raised(fingerprint.check, {}, current)) == (
        "engagement_fingerprint_mismatch:corpus"
    )  # and a T1-era log lacks the first of all


def test_the_fingerprint_fields_are_in_adr_0050_order():
    assert fingerprint.FIELDS == (
        "corpus",
        "chunker",
        "scout_config",
        "render",
        "tools",
        "roles",
        "templates",
        "base_config",
        "embedder",
        "dev_questions",
    )
    current = fingerprint.current({"x": {}}, engine.ScoutTools.build(CORPUS), BENCH)
    assert set(current) == set(fingerprint.FIELDS)
    assert current["dev_questions"] == {"sha256": BENCH.questions_sha256, "count": 3}
    assert current["embedder"] == BENCH.embedder.identity


# --- audit A22 (ADR 0061): a field is compared as canonical JSON, not with Python's `==` ---

SAME_TO_PYTHON = [  # (recorded, current): equal to `==`, different as JSON
    (3.0, 3),
    (3, 3.0),
    (True, 1),
    (1, True),
    (False, 0),
    ({"count": 3.0}, {"count": 3}),
]


@pytest.mark.parametrize(("recorded", "now"), SAME_TO_PYTHON)
def test_the_fingerprint_check_compares_canonical_json(recorded, now):
    assert recorded == now  # the negative control: `==` calls the pair the same, and passes it
    full = {field: 1 for field in fingerprint.FIELDS}
    error = raised(
        fingerprint.check, {**full, "dev_questions": recorded}, {**full, "dev_questions": now}
    )
    assert str(error) == "engagement_fingerprint_mismatch:dev_questions"


def test_the_fingerprint_check_ignores_key_order_and_accepts_the_same_value():
    one, other = {"a": 1, "b": [1, 2]}, {"b": [1, 2], "a": 1}
    full = {field: 1 for field in fingerprint.FIELDS}
    for value, now in ((one, other), (3, 3)):
        fingerprint.check({**full, "dev_questions": value}, {**full, "dev_questions": now})


def test_the_first_differing_field_is_still_named_first():
    current = {field: 1 for field in fingerprint.FIELDS}
    cases = [  # a type-only difference (1.0 for 1) and a value one (2), in both orders
        ({"corpus": 1.0, "embedder": 2}, "corpus"),
        ({"corpus": 2, "embedder": 1.0}, "corpus"),
        ({"embedder": 1.0}, "embedder"),  # corpus equal: the type-only one is named
    ]
    for recorded, field in cases:
        error = raised(fingerprint.check, {**current, **recorded}, current)
        assert str(error) == f"engagement_fingerprint_mismatch:{field}"


def test_the_fingerprint_check_refuses_a_recorded_field_it_does_not_know():
    """B08: a field nothing compares is a log this code did not write. The known fields are
    compared first, so an older log still reports its mismatch."""
    current = {field: 1 for field in fingerprint.FIELDS}
    fingerprint.check(dict(current), current)  # the control
    error = raised(fingerprint.check, {**current, "extra": 1}, current)
    assert str(error) == "event_malformed:unknown_field"
    error = raised(fingerprint.check, {**current, "extra": 1, "render": 2}, current)
    assert str(error) == "engagement_fingerprint_mismatch:render"


# --- the fold's own checks ---

CONFIG = BASELINE.model_dump(mode="json")


def ids(*numbers: int) -> list[str]:
    return [f"demo-q{n:02d}" for n in numbers]


BASE = {"config": CONFIG, "hits": 2, "total": 3, "fingerprint": H, "hit_ids": ids(1, 2)}


def xstep(n: int = 0) -> str:
    return f"experiment:experimenting:{n}"


def xcharge(n=0, k=0, step=None):
    payload = {"step_id": step or xstep(n), "k": k}
    return ev("experiment", "model_call_charged", payload, f"{xstep(n)}:call:{k}")


def xpropose(n=0, name="larger_top_k", value: int | float = 8, actor="experiment"):
    payload = {"intervention": name, "value": value, "output_sha256": H}
    return ev(actor, "experiment_proposed", payload, f"{xstep(n)}:proposal")


def xreject(n=0, code="experiment_invalid", detail: str | None = "not_a_rise", actor="experiment"):
    payload = {"code": code, "detail": detail, "output_sha256": H}
    return ev(actor, "proposal_rejected", payload, f"{xstep(n)}:rejected")


def candidate(hits=3, total=3, hit_ids: list[str] | None = None, **change):
    named = ids(*range(1, hits + 1)) if hit_ids is None else hit_ids
    config_ = {**CONFIG, **change}
    return {
        "config": config_,
        "hits": hits,
        "total": total,
        "fingerprint": "b" * 64,
        "hit_ids": named,
    }


def measured(cand=None, verdict="improved", actor="engine"):
    payload = {"candidate": cand or candidate(retrieval_top_k=8), "verdict": verdict}
    return ev(actor, "experiment_measured", payload, "experimenting:measured")


BASELINE_EVENT = ev("engine", "baseline_measured", BASE, "experimenting:baseline")
SCOUTED = [begun(), charge(), done(), scharge(0), found(0), SCOUT_DONE]
AT_BASELINE = [*SCOUTED, BASELINE_EVENT]
# the small budget (one experiment call) with the call spent: the legal base of a stop
SCOUTED_SMALL = [begun_small(), charge(), done(), scharge(0), found(0), SCOUT_DONE]
SPENT = [*SCOUTED_SMALL, BASELINE_EVENT, *spent("experiment", xstep(0), 1)]
EXPERIMENT_STOP = stop("budget_exhausted", "experiment_calls")
PROPOSED = [*AT_BASELINE, xcharge(), xpropose()]
VALID = [*PROPOSED, measured()]


def test_a_valid_experiment_log_folds_and_each_phase_has_its_own_counts():
    folded = fold(VALID)
    assert folded.phase == "specifying" and folded.reason is None  # the spec comes next
    assert folded.baseline is not None and folded.baseline.hits == 2
    assert folded.proposed is not None and folded.proposed.value == 8
    assert folded.measured is not None and folded.measured.verdict == "improved"
    at = fold(AT_BASELINE)
    assert (at.phase, at.charges, at.outcomes, at.rejections, at.open_call) == (
        "experimenting",
        0,
        0,
        0,
        False,
    )
    assert fold([*AT_BASELINE, xcharge()]).open_call
    refused = fold([*AT_BASELINE, xcharge(), xreject(), xcharge(1), xpropose(1)])
    assert refused.proposed is not None and refused.charges == 2 and refused.rejections == 0
    unsupported = [xcharge(), xreject(0, "intervention_unsupported", None)]
    assert fold([*AT_BASELINE, *unsupported]).last_rejection == "intervention_unsupported"
    assert fold([*SPENT, EXPERIMENT_STOP]).phase == "stopped"  # a stop the engine would make
    reweight = candidate(bm25_weight=2.5)
    ok = [*AT_BASELINE, xcharge(), xpropose(0, "reweight_fusion", 2.5), measured(reweight)]
    assert fold(ok).phase == "specifying"  # the control: the other runnable row


PLANTS = {
    "an experiment row while interviewing": [begun(), xcharge()],
    "a charge before baseline_measured": [*SCOUTED, xcharge()],
    "a second baseline_measured": [*AT_BASELINE, BASELINE_EVENT],
    "a baseline_measured by the experiment actor": [
        *SCOUTED,
        ev("experiment", "baseline_measured", BASE, "experimenting:baseline"),
    ],
    "a baseline with another event ID": [
        *SCOUTED,
        ev("engine", "baseline_measured", BASE, "experimenting:base"),
    ],
    "a baseline over the wrong number of questions": [
        *SCOUTED,
        ev("engine", "baseline_measured", {**BASE, "total": 4}, "experimenting:baseline"),
    ],
    "a baseline that is not the recorded config": [
        *SCOUTED,
        ev(
            "engine",
            "baseline_measured",
            {**BASE, "config": {**CONFIG, "retrieval_top_k": 6}},
            "experimenting:baseline",
        ),
    ],
    "more hits than questions": [
        *SCOUTED,
        ev(
            "engine",
            "baseline_measured",
            {**BASE, "hits": 4, "hit_ids": ids(1, 2, 3, 4)},  # only the count breaks the rule
            "experimenting:baseline",
        ),
    ],
    "experiment_measured without experiment_proposed": [*AT_BASELINE, measured()],
    "experiment_measured with a call open": [*AT_BASELINE, xcharge(), measured()],
    "experiment_measured from the experiment actor": [*PROPOSED, measured(actor="experiment")],
    "a verdict that contradicts the hits": [*PROPOSED, measured(verdict="worse")],
    "unchanged for more hits": [*PROPOSED, measured(verdict="unchanged")],
    "a candidate over other questions": [
        *PROPOSED,
        measured(candidate(retrieval_top_k=8, total=4)),
    ],
    "a candidate config equal to the baseline's": [*PROPOSED, measured(candidate())],
    "the wrong field changed": [*PROPOSED, measured(candidate(bm25_weight=2.0))],
    "two fields changed": [*PROPOSED, measured(candidate(retrieval_top_k=8, bm25_weight=2.0))],
    "the right field with another value": [*PROPOSED, measured(candidate(retrieval_top_k=9))],
    "an experiment charge under an interviewer step ID": [
        *AT_BASELINE,
        xcharge(step="interviewer:interviewing:0"),
    ],
    "two charges in a row": [*AT_BASELINE, xcharge(), xcharge()],
    "a charge after the proposal": [*PROPOSED, xcharge(1)],
    "an unsupported intervention with a detail": [
        *AT_BASELINE,
        xcharge(),
        xreject(0, "intervention_unsupported", "not_a_rise"),
    ],
    "an invalid change without a detail": [*AT_BASELINE, xcharge(), xreject(0, detail=None)],
    "an invalid change with a malformed detail": [
        *AT_BASELINE,
        xcharge(),
        xreject(0, detail="not_json"),
    ],
    "a scout rejection code in the experiment": [
        *AT_BASELINE,
        xcharge(),
        xreject(0, "provenance_unseen", None),
    ],
    "a proposal that is not a rise": [*AT_BASELINE, xcharge(), xpropose(0, value=5)],
    "a proposal over the cap": [*AT_BASELINE, xcharge(), xpropose(0, value=21)],
    "a proposal of a weight not above the baseline": [
        *AT_BASELINE,
        xcharge(),
        xpropose(0, "reweight_fusion", 1.0),
    ],
    "a top-k that is a float": [*AT_BASELINE, xcharge(), xpropose(0, value=8.0)],
    "an unsupported name proposed": [*AT_BASELINE, xcharge(), xpropose(0, "graph_rag", 1)],
    "a proposal with another event ID": [
        *AT_BASELINE,
        xcharge(),
        ev("experiment", "experiment_proposed", xpropose().payload, "x:proposal"),
    ],
    "an experiment charge after the measurement": [*VALID, xcharge(1)],
    "a stop under the wrong counter": [*SPENT, stop("budget_exhausted", "scout_calls")],
    "a stop with no counter for a budget": [*SPENT, stop("budget_exhausted", None)],
    "a budget stop with a charge to spare": [*AT_BASELINE, EXPERIMENT_STOP],
    "a budget stop after the proposal": [
        *SCOUTED_SMALL,
        BASELINE_EVENT,
        xcharge(),
        xpropose(),
        EXPERIMENT_STOP,
    ],
    "a budget stop with the call open": [
        *SCOUTED_SMALL,
        BASELINE_EVENT,
        xcharge(),
        EXPERIMENT_STOP,
    ],
    "a measured candidate before a baseline": [*SCOUTED, measured()],
    "an interviewer phase_done in the experiment": [*AT_BASELINE, done()],
}


@pytest.mark.parametrize("plant", PLANTS)
def test_fold_aborts_on_a_planted_experiment_sequence(plant):
    error = raised(fold, PLANTS[plant])
    assert isinstance(error, AgentAborted) and str(error).startswith("event_malformed:")


def based(**change):
    return ev("engine", "baseline_measured", {**BASE, **change}, "experimenting:baseline")


def reweighted(*named: int) -> list:
    cand = candidate(len(named), hit_ids=ids(*named), bm25_weight=2.5)
    propose = xpropose(0, "reweight_fusion", 2.5)
    return [*AT_BASELINE, xcharge(), propose, measured(cand, "unchanged")]


def enlarged(*named: int) -> list:
    cand = candidate(len(named), hit_ids=ids(*named), retrieval_top_k=8)
    return [*PROPOSED, measured(cand, "unchanged")]


NO_IDS = {k: v for k, v in BASE.items() if k != "hit_ids"}
BASED = [*SCOUTED, based()]
ID_PLANTS = {  # name: (the legal log, the same with one change)
    **{
        name: (BASED, [*SCOUTED, based(hit_ids=named)])
        for name, named in {
            "an ID twice": ids(1, 1),
            "an ID of one digit": ["demo-q01", "demo-q2"],
            "an upper-case ID": ["demo-q01", "DEMO-q02"],
            "an ID with a newline": ["demo-q01", "demo-q02\n"],
            "one ID too few": ids(1),
            "one ID too many": ids(1, 2, 3),
        }.items()
    },
    "no hit_ids": (
        BASED,
        [*SCOUTED, ev("engine", "baseline_measured", NO_IDS, "experimenting:baseline")],
    ),
    "larger_top_k losing a hit": (enlarged(1, 2), enlarged(2, 3)),
    "more distinct hits than questions": (reweighted(2, 3), reweighted(3, 4)),
}


@pytest.mark.parametrize("plant", ID_PLANTS)
def test_fold_aborts_on_a_planted_list_of_hit_ids(plant):
    legal, planted = ID_PLANTS[plant]
    assert fold(legal)  # the control
    error = raised(fold, planted)
    assert isinstance(error, AgentAborted) and str(error).startswith("event_malformed:")


def test_a_reweighted_fusion_may_lose_a_hit():
    assert fold(reweighted(2, 3)).phase == "specifying"  # demo-q01 lost, demo-q03 gained


def test_the_started_budget_and_the_fingerprint_the_fold_reads_are_in_the_plants():
    assert STARTED["fingerprint"]["dev_questions"]["count"] == BASE["total"]  # type: ignore[index]
    assert Budget().experiment_calls == 3 and state.COUNTER["experimenting"] == "experiment_calls"


def test_a_started_log_without_the_fingerprint_fields_cannot_baseline():
    bare = ev("engine", "engagement_started", {**STARTED, "fingerprint": {}}, "engagement:started")
    assert str(raised(fold, [bare, *SCOUTED[1:], BASELINE_EVENT])).startswith("event_malformed")
    assert fold(AT_BASELINE)  # the control


# --- what the model sees and what the log holds ---

REQ, QUESTION_TEXT, HEADING, CHUNK, ANSWER = (
    "SENTINEL-REQ",
    "SENTINEL-Q",
    "SENTINEL-HEAD",
    "SENTINEL-CHUNK",
    "SENTINEL-ANS",
)


def exposed_run(monkeypatch):
    files = {"docs/a.md": f"# {HEADING}\n\nalpha {CHUNK} beta\n"}
    corpus = hostile_corpus(files)
    questions = [question(1, f"{QUESTION_TEXT} find alpha", "docs/a.md", HEADING)]
    bench = make_bench(corpus, questions, FakeEmbedder(), BASELINE)
    eid, gateway, adapter = begin(
        monkeypatch, ASK, DONE, REPORT, EXPERIMENT, bench=bench, corpus=corpus, request=f"{REQ} r"
    )
    result = go(gateway, eid, bench, corpus, Stakeholder(ANSWER))
    return eid, adapter, result


def test_exposure_of_the_experiment_request(monkeypatch):
    eid, adapter, result = exposed_run(monkeypatch)
    assert result.phase == "done" and result.experiment is not None
    experiment_calls = [c for c in adapter.calls if c[0]["content"] == experiment.SYSTEM]
    assert len(experiment_calls) == 1
    text = json.dumps(experiment_calls)
    for sentinel in (REQ, QUESTION_TEXT, HEADING, CHUNK, ANSWER):
        assert sentinel not in text
    assert "retrieval_top_k = 5" in text and "1 of 1 test questions" in text
    asked = json.dumps([c for c in adapter.calls if c[0]["content"] == interviewer.SYSTEM])
    assert REQ in asked  # the control: the capture does see the interviewer's request
    written = json.dumps([c for c in adapter.calls if c[0]["content"] == spec_writer.SYSTEM])
    assert REQ in written and "demo-q" not in written and "demo-q" not in text
    assert "demo-q01" in json.dumps([e.payload for e in events_of(eid)])  # the log names it


def test_the_log_holds_no_question_chunk_or_heading_text(monkeypatch):
    eid, _, _ = exposed_run(monkeypatch)
    text = json.dumps([e.payload for e in events_of(eid)])
    assert REQ in text and ANSWER in text  # the controls: the owner's own words are in the log
    for sentinel in (QUESTION_TEXT, HEADING, CHUNK):
        assert sentinel not in text
    for sentinel in (QUESTION_TEXT, CHUNK):  # nor does any file under the run folder
        assert_no_sentinel(sentinel, folder=run.RUNS_DIR)
    assert HEADING not in (run.run_folder(eid) / "spec.md").read_text(encoding="utf-8")


def test_the_experiment_never_sees_a_tool_result_or_the_transcript(monkeypatch):
    # the scout reads a block that holds the sentinel: the experiment still never sees it
    files = {"docs/a.md": f"# {HEADING}\n\nalpha {CHUNK} beta\n"}
    corpus = hostile_corpus(files)
    questions = [question(1, "find alpha", "docs/a.md", HEADING)]
    bench = make_bench(corpus, questions, FakeEmbedder(), BASELINE)
    script = [ASK, DONE, json.dumps({"action": "search", "query": "alpha"}), REPORT, EXPERIMENT]
    eid, gateway, adapter = begin(monkeypatch, *script, bench=bench, corpus=corpus)
    go(gateway, eid, bench, corpus, Stakeholder(ANSWER))
    scouted = [c for c in adapter.calls if c[0]["content"] != experiment.SYSTEM]
    assert CHUNK in json.dumps(scouted)  # the control: the scout saw the block
    seen = json.dumps([c for c in adapter.calls if c[0]["content"] == experiment.SYSTEM])
    assert CHUNK not in seen and ANSWER not in seen
    written = json.dumps([c for c in adapter.calls if c[0]["content"] == spec_writer.SYSTEM])
    assert written != "[]" and "demo-q" not in seen and "demo-q" not in written
    assert "demo-q01" in json.dumps([e.payload for e in events_of(eid)])  # the control


def test_the_experiment_prompt_is_the_same_for_different_questions():
    at = fold(AT_BASELINE)
    tools = engine.ScoutTools.build(CORPUS)
    assert at.baseline is not None

    def prompt(**change):
        assert at.baseline is not None
        changed = at.baseline.model_copy(update=change)
        return engine._prompt(at._replace(baseline=changed), tools)[1]

    assert prompt(hit_ids=ids(2, 3)) == prompt(hit_ids=ids(1, 2))
    assert prompt(total=4) != prompt(total=3)  # the control


# --- which questions were gained and lost (#186) ---

FOUR = make_bench(
    CORPUS,
    [*QUESTIONS, question(4, "how long may a run take", "docs/options.md", "quietHours")],
    FakeEmbedder(),
    BASELINE,
)
REWEIGHT = proposal("reweight_fusion", 2.5)


def scripted_hits(monkeypatch, base="1100", cand="1010"):
    """Which of the four questions hit, per config: real retrieval can't be scripted to."""

    def hit(index, target):
        row = base if index.config.bm25_weight == 1.0 else cand
        return row[int(target.id[-2:]) - 1] == "1"

    monkeypatch.setattr(diagnostics, "hit", hit)


def spec_of(eid: str) -> str:
    return (run.run_folder(eid) / "spec.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("cand", "both", "gained", "lost", "neither"),
    [  # against a baseline of q01 and q02: every candidate hits two, so the verdict is `unchanged`
        ("1010", 1, "demo-q03", "demo-q02", 1),
        ("1100", 2, "None.", "None.", 2),  # the control: the same questions
        ("0011", 0, "demo-q03, demo-q04", "demo-q01, demo-q02", 0),
    ],
)
def test_the_spec_shows_the_gained_and_lost_questions(
    monkeypatch, cand, both, gained, lost, neither
):
    scripted_hits(monkeypatch, "1100", cand)
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT, REWEIGHT, bench=FOUR)
    result = go(gateway, eid, FOUR)
    count = 2 - both  # gained and lost, the same number here
    assert result.experiment == ("reweight_fusion", 1.0, 2.5, 2, 2, 4, count, count, "unchanged")
    block = (
        f"- Questions: hit in both {both}, gained {count}, lost {count}, hit in neither {neither}\n"
        f"- Gained: {gained}\n- Lost: {lost}\n- Verdict: unchanged\n"
    )
    assert block in spec_of(eid)


def swapped_candidate(monkeypatch) -> tuple:
    """A run stopped before the candidate is recorded, then the candidate forged with another
    question and the true count, total and fingerprint."""
    scripted_hits(monkeypatch)
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT, REWEIGHT, bench=FOUR)
    crash_at(monkeypatch, gateway, eid, CANDIDATE_AT, FOUR)
    change = diagnostics.typed_change(BASELINE, "reweight_fusion", 2.5).config
    assert change is not None
    true = diagnostics.measure(FOUR, change)
    assert true.hit_ids == ("demo-q01", "demo-q03")
    planted = ("demo-q01", "demo-q04")
    cand = Measured(
        config=change, hits=2, total=4, fingerprint=true.fingerprint, hit_ids=list(planted)
    )
    payload = ExperimentMeasured(candidate=cand, verdict="unchanged")
    forge(eid, (CANDIDATE_AT, "engine", "experiment_measured", payload))
    return eid, gateway, adapter, change, planted


def test_a_swapped_question_with_the_same_total_aborts_the_resume(monkeypatch):
    eid, gateway, adapter, _, _ = swapped_candidate(monkeypatch)
    assert (
        fold(events_of(eid)).phase == "specifying"
    )  # the fold accepts it: only a re-measure bites
    calls = len(adapter.calls)
    assert str(raised(go, gateway, eid, FOUR)) == "event_malformed:invalid_value"
    assert str(raised(verify, gateway, eid, FOUR)) == "event_malformed:invalid_value"
    assert len(adapter.calls) == calls


def test_without_the_id_comparison_a_swapped_question_reaches_the_spec(monkeypatch):
    # the negative control: the re-measure reports the planted IDs, and every other value is true
    eid, gateway, _, change, planted = swapped_candidate(monkeypatch)
    real = diagnostics.measure

    def blind(bench, run_config):
        found = real(bench, run_config)
        return found._replace(hit_ids=planted) if run_config == change else found

    monkeypatch.setattr(diagnostics, "measure", blind)
    assert go(gateway, eid, FOUR).phase == "done"
    assert "- Gained: demo-q04\n" in spec_of(eid)


@pytest.mark.parametrize("started_under", ["spec-md-v2", None])
def test_a_log_from_before_the_question_ids_aborts_on_templates(monkeypatch, started_under):
    with monkeypatch.context() as patch:
        if started_under is not None:
            patch.setattr(spec_md, "SPEC_RENDER_VERSION", started_under)
        eid, gateway, _ = begin(monkeypatch, DONE, REPORT, EXPERIMENT)
        crash_at(monkeypatch, gateway, eid, BASELINE_AT, BENCH)
    base, _, _ = true_measures(BENCH)
    old = Measured.model_construct(  # past the model, which requires the IDs now
        config=BASELINE, hits=base.hits, total=base.total, fingerprint=base.fingerprint
    )
    forge(eid, (BASELINE_AT, "engine", "baseline_measured", old))
    assert "hit_ids" not in events_of(eid)[-1].payload
    want = (
        "event_malformed:missing_field"
        if started_under is None
        else "engagement_fingerprint_mismatch:templates"
    )
    for call in (go, verify):
        assert str(raised(call, gateway, eid, BENCH)) == want


# --- verifying an engagement offline (#184) ---
# A closed engagement is not measured again by a resume (ADR 0061). `verify` measures it.


def verify(gateway, eid, bench):
    return engine.verify(gateway, eid, corpus=CORPUS, bench=bench)


def counting_bench(bench):
    counting = CountingFake()
    return make_bench(CORPUS, QUESTIONS, counting, bench.baseline), counting


def closed_over(monkeypatch, plant: str, *, true: bool):
    """A finished engagement holding the event of `plant`, true or false."""
    eid, gateway, _, bench = interrupted(monkeypatch, plant)
    forge(eid, forged(plant, bench, true=true))
    with monkeypatch.context() as patch:
        patch.setattr(engine, "_check_measurements", lambda state, bench: None)
        assert go(gateway, eid, bench).phase == "done"
    return eid, gateway, bench


@pytest.mark.parametrize("plant", MEASURE_PLANTS)
def test_verify_remeasures_a_closed_engagement(monkeypatch, plant):
    eid, gateway, bench = closed_over(monkeypatch, plant, true=False)
    assert str(raised(verify, gateway, eid, bench)) == "event_malformed:invalid_value"
    fresh, counting = counting_bench(bench)
    error = raised(go, gateway, eid, fresh)  # a resume still only refuses it
    assert isinstance(error, AgentRefused) and error.reason is Reason.ENGAGEMENT_CLOSED
    assert counting.sent == []
    with monkeypatch.context() as patch:  # the negative control: without the re-measure it passes
        patch.setattr(engine, "_check_measurements", lambda state, bench: None)
        assert verify(gateway, eid, bench).phase == "done"


@pytest.mark.parametrize("plant", MEASURE_PLANTS)
def test_a_closed_log_with_the_true_numbers_verifies(monkeypatch, plant):  # the control
    eid, gateway, bench = closed_over(monkeypatch, plant, true=True)
    fresh, counting = counting_bench(bench)
    checked = verify(gateway, eid, fresh)
    assert (checked.phase, checked.measured) == ("done", 2)
    assert counting.sent and len(counting.sent) == len(set(counting.sent))


def test_verify_measures_a_lone_baseline(monkeypatch):
    eid, gateway, _, bench = interrupted(monkeypatch, "candidate hits")  # proposed, not measured
    fresh, counting = counting_bench(bench)
    checked = verify(gateway, eid, fresh)
    assert (checked.phase, checked.measured) == ("experimenting", 1)
    assert counting.sent
