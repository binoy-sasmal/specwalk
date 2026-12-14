"""The engagement loop over the event log, with the interviewer and a scripted stakeholder
(T1, #132; ADR 0050, ADR 0052). FakeAdapter only: no model is ever called. Synthetic text only."""

import hashlib
import json
from types import SimpleNamespace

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
    REPORT,
    REQUEST,
    Stakeholder,
    connections,  # noqa: F401  (a fixture)
    finished,
    make_gateway,
    no_real_embedder,  # noqa: F401  (a fixture)
    scripted,
)

from specwalk.agents import engine, fingerprint, interviewer, state
from specwalk.agents.errors import AgentAborted, AgentRefused, Reason
from specwalk.agents.gateway import Gateway
from specwalk.agents.log import open_log
from specwalk.agents.scout_tools import ScoutTools
from specwalk.agents.state import Budget, fold
from specwalk.llm import registry
from specwalk.llm.base import LlmAborted, LlmRefused, ProviderUnavailable
from specwalk.llm.base import Reason as LlmReason
from specwalk.rag import run, runner
from specwalk.rag.diagnostics import BASELINE

pytestmark = pytest.mark.usefixtures("connections", "no_real_embedder")
SECRET = "SENTINEL-secret-3d9a"


def go(gateway, engagement_id, ask):
    """`engine.run` over the Lanternfile fixture corpus and its question set."""
    return engine.run(gateway, engagement_id, ask, corpus=CORPUS, bench=BENCH)


def start(gateway, request, budget=None):
    return engine.start(gateway, request, budget, corpus=CORPUS, bench=BENCH)


def events_of(engagement_id: str) -> list:
    reader = open_log(engagement_id, "ro")
    try:
        return reader.events()
    finally:
        reader.close()


def kinds(engagement_id: str) -> list[str]:
    return [e.kind for e in events_of(engagement_id)]


def begin(monkeypatch, *script, budget: Budget | None = None, request: str = REQUEST):
    adapter = scripted(*script, EXPERIMENT, DRAFT)  # valid ones, for a run that gets that far
    gateway = make_gateway(monkeypatch, adapter)
    engagement_id = start(gateway, request, budget or Budget())
    return engagement_id, gateway, adapter


def last(engagement_id: str):
    return events_of(engagement_id)[-1]


def raised(call, *args) -> BaseException:
    with pytest.raises(BaseException) as caught:
        call(*args)
    return caught.value


# --- the interview runs ---


def test_interview_runs_to_done(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, ASK, ASK, DONE, REPORT)
    asker = Stakeholder("one", "unknown")
    result = go(gateway, eid, asker)
    assert kinds(eid) == [
        "engagement_started",
        "model_call_charged",
        "question_asked",
        "answer_recorded",
        "model_call_charged",
        "question_asked",
        "answer_recorded",
        "model_call_charged",
        "phase_done",  # the interviewer's: the interview is over
        "model_call_charged",
        "findings_reported",
        "phase_done",  # the engine's: the scout has reported
        "baseline_measured",
        "model_call_charged",  # the experiment's one call
        "experiment_proposed",
        "experiment_measured",
        "model_call_charged",  # the generator's one call
        "spec_drafted",
        "spec_written",  # the last event: it closes the engagement
    ]
    assert finished(result) == engine.Result("done", "spec_written", 2, 0, 0, MEASURED)
    assert len(adapter.calls) == 6 and [s[:2] for s in asker.shown] == [(1, 8), (2, 8)]
    answers = [e for e in events_of(eid) if e.kind == "answer_recorded"]
    assert [a.payload["text"] for a in answers] == ["one", "unknown"]  # no special status
    assert {a.respondent_id for a in answers} == {"terminal"}


@pytest.mark.parametrize(("limit", "questions"), [(2, 2), (3, 3)])
def test_question_budget_ends_the_phase_normally(monkeypatch, limit, questions):
    script = [*[ASK] * questions, REPORT]  # the scout's call follows the last question
    eid, gateway, adapter = begin(monkeypatch, *script, budget=Budget(stakeholder_questions=limit))
    result = go(gateway, eid, Stakeholder("a", "b", "c"))
    assert finished(result) == engine.Result("done", "spec_written", questions, 0, 0, MEASURED)
    assert len(adapter.calls) == questions + 3  # no interview call once the questions are used
    phases = [e.payload["reason"] for e in events_of(eid) if e.kind == "phase_done"]
    assert phases == ["questions_exhausted", "scout_reported"]
    assert last(eid).kind == "spec_written" and "engagement_stopped" not in kinds(eid)


def test_call_budget_stops_before_the_call(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, ASK, ASK, ASK, budget=Budget(interview_calls=2))
    result = go(gateway, eid, Stakeholder("a", "b"))
    assert result == engine.Result("stopped", "budget_exhausted", 2)
    assert len(adapter.calls) == 2
    assert last(eid).payload == {"reason": "budget_exhausted", "counter": "interview_calls"}
    # the control: one call more and the third call is made
    eid, gateway, adapter = begin(
        monkeypatch, ASK, ASK, DONE, REPORT, budget=Budget(interview_calls=3)
    )
    assert go(gateway, eid, Stakeholder("a", "b")).phase == "done"
    assert (
        len(adapter.calls) == 6
    )  # three interview calls, then the scout's, experiment's and spec's


def test_three_malformed_in_a_row_stop_and_each_is_charged(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, BAD, BAD, BAD)
    result = go(gateway, eid, Stakeholder())
    assert result == engine.Result("stopped", "malformed_limit", 0)
    events = events_of(eid)
    charges = [e.event_id for e in events if e.kind == "model_call_charged"]
    rejected = [e.event_id for e in events if e.kind == "proposal_rejected"]
    assert charges == [f"interviewer:interviewing:{n}:call:0" for n in range(3)]
    assert rejected == [f"interviewer:interviewing:{n}:rejected" for n in range(3)]
    hash_only = {"code": "proposal_malformed", "detail": "not_json"}
    for e in events:
        if e.kind == "proposal_rejected":
            assert e.payload == {**hash_only, "output_sha256": e.payload["output_sha256"]}
    assert BAD not in json.dumps([e.payload for e in events])  # the raw text is never stored


def test_a_good_proposal_resets_the_malformed_count(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, BAD, BAD, ASK, BAD, BAD, DONE, REPORT)  # the control
    result = go(gateway, eid, Stakeholder("a"))
    assert finished(result) == engine.Result("done", "spec_written", 1, 0, 0, MEASURED)


def test_the_note_after_a_rejection_reaches_the_next_call(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, BAD, DONE, REPORT)
    go(gateway, eid, Stakeholder())
    assert interviewer.INVALID_NOTE not in adapter.calls[0][1]["content"]
    assert interviewer.INVALID_NOTE in adapter.calls[1][1]["content"]


def test_no_output_after_four_service_errors(monkeypatch):
    down = ProviderUnavailable()
    eid, gateway, adapter = begin(monkeypatch, down, down, down, down)
    result = go(gateway, eid, Stakeholder())
    assert result == engine.Result("stopped", "no_output", 0)
    assert len(adapter.calls) == 4 and kinds(eid).count("model_call_charged") == 1
    assert last(eid).payload["reason"] == "no_output"
    eid, gateway, adapter = begin(monkeypatch, down, down, down, DONE, REPORT)  # the control
    assert go(gateway, eid, Stakeholder()).phase == "done"  # 3 failures, then ok


# --- crashes and resume ---


def test_ctrl_c_at_the_prompt_resumes_without_a_model_call(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, ASK, DONE, REPORT)
    interrupted = raised(go, gateway, eid, Stakeholder(KeyboardInterrupt()))
    assert isinstance(interrupted, KeyboardInterrupt)
    assert len(adapter.calls) == 1
    again = Stakeholder("a")
    assert go(gateway, eid, again).phase == "done"
    assert [s[2] for s in again.shown] == ["Which teams will use it first?"]  # shown again
    assert kinds(eid).count("question_asked") == 1 and len(adapter.calls) == 5


def test_ctrl_c_inside_the_model_call_repeats_it_uncharged(monkeypatch):
    # one call allowed: the repeated call is a replay, so the exhausted budget doesn't stop it
    eid, gateway, adapter = begin(
        monkeypatch, KeyboardInterrupt(), DONE, REPORT, budget=Budget(interview_calls=1)
    )
    assert isinstance(raised(go, gateway, eid, Stakeholder()), KeyboardInterrupt)
    assert kinds(eid) == ["engagement_started", "model_call_charged"]
    assert go(gateway, eid, Stakeholder()).phase == "done"
    charged = [e.event_id for e in events_of(eid) if e.kind == "model_call_charged"]
    assert charged == [
        "interviewer:interviewing:0:call:0",
        "scout:scouting:0:call:0",
        "experiment:experimenting:0:call:0",
        "generator:specifying:0:call:0",
    ]
    assert (
        len(adapter.calls) == 5
    )  # the interrupted call, its repeat, the scout's, the experiment's and the spec's


@pytest.mark.parametrize(
    "failure",
    [LlmAborted(LlmReason.PROVIDER_REQUEST_REJECTED), LlmRefused(LlmReason.PROVIDER_URL_REFUSED)],
)
def test_an_llm_abort_is_recorded_and_the_resume_is_charged(monkeypatch, failure):
    eid, gateway, adapter = begin(monkeypatch, failure, DONE, REPORT)
    assert raised(go, gateway, eid, Stakeholder()) is failure
    aborted = last(eid)
    assert aborted.kind == "model_call_aborted"
    assert aborted.payload["code"] == failure.reason.value and aborted.payload["k"] == 0
    assert go(gateway, eid, Stakeholder()).phase == "done"
    charges = [e.event_id for e in events_of(eid) if e.kind == "model_call_charged"]
    assert charges == [
        "interviewer:interviewing:0:call:0",
        "interviewer:interviewing:0:call:1",
        "scout:scouting:0:call:0",
        "experiment:experimenting:0:call:0",
        "generator:specifying:0:call:0",
    ]


def test_a_resume_loop_after_aborts_ends_in_budget_exhausted(monkeypatch):
    failure = LlmAborted(LlmReason.PROVIDER_REQUEST_REJECTED)
    eid, gateway, adapter = begin(
        monkeypatch, failure, failure, DONE, budget=Budget(interview_calls=2)
    )
    for _ in range(2):
        assert isinstance(raised(go, gateway, eid, Stakeholder()), LlmAborted)
    assert go(gateway, eid, Stakeholder()) == engine.Result("stopped", "budget_exhausted", 0)
    assert len(adapter.calls) == 2


def test_an_unexpected_adapter_error_is_recorded_and_shows_nothing(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, RuntimeError(SECRET), DONE, REPORT)
    error = raised(go, gateway, eid, Stakeholder())
    assert isinstance(error, AgentAborted) and error.reason is Reason.MODEL_CALL_UNEXPECTED
    assert error.__context__ is None and error.__cause__ is None
    assert_no_sentinel(SECRET, exc=error)
    assert last(eid).payload["code"] == "unexpected"
    assert SECRET not in json.dumps([e.payload for e in events_of(eid)])
    assert go(gateway, eid, Stakeholder()).phase == "done"  # still resumable


def test_a_closed_engagement_is_refused_on_resume(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, ASK, DONE, REPORT)
    raised(go, gateway, eid, Stakeholder(KeyboardInterrupt()))
    assert go(gateway, eid, Stakeholder("a")).phase == "done"  # open until now: the control
    error = raised(go, gateway, eid, Stakeholder())  # done
    assert isinstance(error, AgentRefused) and error.reason is Reason.ENGAGEMENT_CLOSED
    stopped, gateway, _ = begin(monkeypatch, BAD, BAD, BAD)
    go(gateway, stopped, Stakeholder())
    error = raised(go, gateway, stopped, Stakeholder())  # stopped
    assert isinstance(error, AgentRefused) and error.reason is Reason.ENGAGEMENT_CLOSED


def test_a_changed_binding_aborts_the_resume_on_roles(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, ASK, DONE, REPORT)
    raised(go, gateway, eid, Stakeholder(KeyboardInterrupt()))
    changed = {"provider": "fake", "model": "another-model"}
    other = registry.parse_registry({**_data(), "roles": {r: changed for r in _ROLES}})
    error = raised(go, Gateway(other), eid, Stakeholder("a"))
    assert isinstance(error, AgentAborted) and str(error) == "engagement_fingerprint_mismatch:roles"
    assert go(gateway, eid, Stakeholder("a")).phase == "done"  # unchanged: the control


_ROLES = ("interviewer", "scout", "experiment", "generator")


def _data() -> dict:
    return {
        "providers": {"fake": {"adapter": "fake"}},
        "models": {
            "fake-model": {"training_cutoff": "2024-06"},
            "another-model": {"training_cutoff": "2024-06"},
        },
    }


def test_a_changed_template_aborts_the_resume_on_templates(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, ASK, DONE, REPORT)
    raised(go, gateway, eid, Stakeholder(KeyboardInterrupt()))
    monkeypatch.setattr(interviewer, "TEMPLATE", (interviewer.TEMPLATE[0] + " ", "{request}"))
    error = raised(go, gateway, eid, Stakeholder("a"))
    assert str(error) == "engagement_fingerprint_mismatch:templates"


def test_the_note_the_model_sees_is_part_of_the_templates_fingerprint(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, ASK, DONE, REPORT)
    raised(go, gateway, eid, Stakeholder(KeyboardInterrupt()))
    monkeypatch.setattr(interviewer, "INVALID_NOTE", interviewer.INVALID_NOTE + " Be brief.")
    error = raised(go, gateway, eid, Stakeholder("a"))
    assert str(error) == "engagement_fingerprint_mismatch:templates"


def test_a_log_without_a_recorded_field_counts_as_changed():
    current = fingerprint.current({"interviewer": {"model": "m"}}, ScoutTools.build(CORPUS), BENCH)
    assert fingerprint.check(current, current) is None
    for recorded in ({}, {"roles": current["roles"]}, {"templates": current["templates"]}):
        assert str(raised(fingerprint.check, recorded, current)).startswith(
            "engagement_fingerprint_mismatch:"
        )
    t1_era = {"roles": current["roles"], "templates": current["templates"]}
    assert str(raised(fingerprint.check, t1_era, current)) == (
        "engagement_fingerprint_mismatch:corpus"
    )  # the first field a T1-era log lacks


@pytest.mark.parametrize("role", ["interviewer", "scout", "experiment", "generator"])
def test_the_shipped_registry_binds_the_role(monkeypatch, role):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)  # resolving needs no key
    binding = Gateway.from_registry().bindings()[role]
    assert binding["model"] == "openai/gpt-oss-120b" and binding["provider"] == "groq"
    # audit A03: where the call goes, which variable names its key, and the contamination cutoff
    assert binding["adapter"] == "openai_compat"
    assert binding["base_url"] == "https://api.groq.com/openai/v1"  # as written, no normalising
    assert binding["api_key_env"] == "GROQ_API_KEY"
    assert binding["training_cutoff"] == "2024-06-30"
    parameters = binding["parameters"]
    assert parameters["reasoning_effort"] == "low"
    assert parameters.get("temperature") is None and parameters.get("max_tokens") is None


# --- the request and answer caps ---


@pytest.mark.parametrize("request_text", ["", "   \n\t"])
def test_a_blank_request_is_refused_and_nothing_is_created(monkeypatch, request_text):
    gateway = make_gateway(monkeypatch, scripted())
    error = raised(start, gateway, request_text)
    assert isinstance(error, AgentRefused) and error.reason is Reason.REQUEST_EMPTY
    assert not run.RUNS_DIR.exists()


def test_request_size_boundary(monkeypatch):
    gateway = make_gateway(monkeypatch, scripted())
    assert start(gateway, "x" * 16_000)  # the control: exactly the cap
    created = sorted(p.name for p in run.RUNS_DIR.iterdir())
    error = raised(start, gateway, "x" * 16_001)
    assert isinstance(error, AgentRefused) and error.reason is Reason.REQUEST_TOO_LARGE
    assert sorted(p.name for p in run.RUNS_DIR.iterdir()) == created  # nothing new on refusal


@pytest.mark.parametrize("answer", ["", "  \n", "x" * 2001, 7])
def test_the_engine_rechecks_the_answer(monkeypatch, answer):
    eid, gateway, _ = begin(monkeypatch, ASK, DONE)
    error = raised(go, gateway, eid, Stakeholder(answer))
    assert isinstance(error, AgentAborted) and str(error) == "answer_malformed:invalid_value"
    assert kinds(eid)[-1] == "question_asked"  # nothing was recorded; still resumable
    eid, gateway, _ = begin(monkeypatch, ASK, DONE, REPORT)  # the control: the cap itself passes
    assert go(gateway, eid, Stakeholder("x" * 2000)).phase == "done"


# --- the fold ---

H = "a" * 64
STARTED = {
    "request": "r",
    "request_sha256": hashlib.sha256(b"r").hexdigest(),
    "budget": {"interview_calls": 20, "stakeholder_questions": 8},
    "malformed_limit": 3,
    # the parts of the recorded fingerprint the fold reads: the baseline and the question count
    "fingerprint": {
        "roles": {},
        "templates": {},
        "base_config": {"config": BASELINE.model_dump(mode="json")},
        "dev_questions": {"sha256": "b" * 64, "count": 3},
    },
}
STEP = "interviewer:interviewing:0"


def ev(actor, kind, payload, event_id):
    return SimpleNamespace(actor=actor, kind=kind, payload=payload, event_id=event_id)


def charge(n=0, k=0):
    return ev(
        "interviewer",
        "model_call_charged",
        {"step_id": f"interviewer:interviewing:{n}", "k": k},
        f"interviewer:interviewing:{n}:call:{k}",
    )


def asked(n=0, q=1):
    payload = {"question_id": f"q{q}", "question": "Q?", "output_sha256": H}
    return ev("interviewer", "question_asked", payload, f"interviewer:interviewing:{n}:proposal")


def answer(q=1):
    return ev(
        "stakeholder", "answer_recorded", {"question_id": f"q{q}", "text": "a"}, f"q{q}:answer"
    )


def done(actor="interviewer", reason="interviewer_done", event_id=None):
    payload = {"phase": "interviewing", "reason": reason}
    return ev(actor, "phase_done", payload, event_id or f"{STEP}:proposal")


def stop(reason="budget_exhausted", counter: str | None = "interview_calls"):
    payload = {"reason": reason, "counter": counter}
    return ev("engine", "engagement_stopped", payload, "engagement:stopped")


def begun():
    return ev("engine", "engagement_started", STARTED, "engagement:started")


def valid():
    return [begun(), charge(), asked(), answer()]


def test_a_valid_log_folds_and_continues():  # the control for every plant below
    folded = fold(valid())
    assert folded.phase == "interviewing" and folded.transcript == (("Q?", "a"),)
    assert folded.pending is None and folded.questions_asked == 1 and folded.outcomes == 1
    finished = [*valid(), charge(1), done(event_id="interviewer:interviewing:1:proposal")]
    assert fold(finished).phase == "scouting"  # the interview ends in the scout's phase
    assert fold(finished).outcomes == 0 and fold(finished).charges == 0  # its own counts
    assert fold([*valid(), charge(1)]).open_call and fold([*valid(), charge(1)]).charges == 2
    assert fold([begun(), charge(), asked()]).phase == "awaiting_answer"
    assert fold([*valid(), stop()]).phase == "stopped"


# a valid charge payload, in order, by an actor the interviewing phase doesn't allow it to
ENGINE_CHARGE = ev("engine", "model_call_charged", charge().payload, charge().event_id)
PLANTS = {
    "an empty log": [],
    "no engagement_started first": [charge(), asked()],
    "a second engagement_started": [*valid(), begun()],
    "a pair not allowed in the phase": [
        begun(),
        ev("stakeholder", "question_asked", asked().payload, asked().event_id),
    ],  # fmt: skip
    "an answer for another question": [begun(), charge(), asked(), answer(2)],
    "a question while one is pending": [begun(), charge(), asked(), asked(0, 2)],
    "an event after phase_done": [
        *valid(),
        charge(1),
        done(event_id="interviewer:interviewing:1:proposal"),
        charge(2),
    ],  # fmt: skip
    "an event after engagement_stopped": [*valid(), stop(), charge(1)],
    "a step number that jumps": [begun(), charge(5)],
    "a charge number that jumps": [begun(), charge(0, 1)],
    "a charge with the wrong event ID": [
        begun(),
        ev("interviewer", "model_call_charged", charge().payload, "x"),
    ],  # fmt: skip
    "two charges in a row": [begun(), charge(), charge()],
    "an outcome with no charge": [begun(), asked()],
    "a pair the ALLOWED table lacks": [begun(), ENGINE_CHARGE],
    "a question number that jumps": [begun(), charge(), asked(0, 2)],
    "an answer with no question": [begun(), answer()],
}


@pytest.mark.parametrize("plant", PLANTS)
def test_fold_aborts_on_a_planted_sequence(plant):
    error = raised(fold, PLANTS[plant])
    assert isinstance(error, AgentAborted) and str(error) == "event_malformed:invalid_value"


def test_fold_aborts_on_a_planted_payload():
    planted = {**charge().payload, "x": SECRET}
    extra = [begun(), ev("interviewer", "model_call_charged", planted, charge().event_id)]
    missing = [begun(), ev("interviewer", "model_call_charged", {"k": 0}, charge().event_id)]
    unknown = [begun(), ev("interviewer", "surprise", {}, "e")]
    assert str(raised(fold, extra)) == "event_malformed:unknown_field"
    assert str(raised(fold, missing)) == "event_malformed:missing_field"
    assert str(raised(fold, unknown)) == "event_malformed:invalid_value"
    assert_no_sentinel(SECRET, exc=raised(fold, extra))


def test_the_event_kinds_are_exactly_the_payload_models():
    assert set(state.PAYLOADS) == {
        "engagement_started",
        "model_call_charged",
        "model_call_aborted",
        "question_asked",
        "proposal_rejected",
        "answer_recorded",
        "tool_called",
        "findings_reported",
        "phase_done",
        "baseline_measured",
        "experiment_proposed",
        "experiment_measured",
        "spec_drafted",
        "spec_written",
        "engagement_stopped",
    }


# --- nothing from the request, an answer or a model output reaches an error ---


def test_sentinels_never_reach_errors_or_the_log_by_the_wrong_route(monkeypatch):
    request, typed, output = f"req {SECRET}-r", f"{SECRET}-a" + "x" * 2000, f"junk {SECRET}-m"
    eid, gateway, _ = begin(monkeypatch, ASK, output, output, output, request=request)
    result = go(gateway, eid, Stakeholder("fine"))  # a malformed output, three times
    assert result.reason == "malformed_limit"
    text = json.dumps([e.payload for e in events_of(eid)])
    assert f"{SECRET}-r" in text  # the control: the request is in the log
    assert f"{SECRET}-m" not in text  # the model output is not: its hash only
    eid, gateway, _ = begin(monkeypatch, ASK, request=request)
    error = raised(go, gateway, eid, Stakeholder(typed))  # an over-long answer
    assert str(error) == "answer_malformed:invalid_value"
    assert_no_sentinel(SECRET, exc=error)
    assert f"{SECRET}-a" not in json.dumps([e.payload for e in events_of(eid)])
    eid, gateway, _ = begin(monkeypatch, ASK, RuntimeError(f"{SECRET}-e"), request=request)
    error = raised(go, gateway, eid, Stakeholder("typed " + f"{SECRET}-t"))
    assert isinstance(error, AgentAborted) and str(error) == "model_call_unexpected"
    assert_no_sentinel(SECRET, exc=error)
    assert f"{SECRET}-t" in json.dumps([e.payload for e in events_of(eid)])  # the control


# --- audit A07: the model-call abort code is a closed set ---


def aborted_call(code):
    payload = {"step_id": STEP, "k": 0, "code": code}
    return ev("interviewer", "model_call_aborted", payload, f"{STEP}:call:0:aborted")


def test_model_call_aborted_takes_a_closed_code():
    log = [begun(), charge()]
    assert fold([*log, aborted_call("provider_request_rejected")]).aborts == 1  # the control
    for code in ("unexpected", "provider_rate_limited"):
        assert fold([*log, aborted_call(code)]).aborts == 1
    for bad in ("made_up", "", "Provider_Key_Missing", "provider_key_missing ", "x" * 41, 7):
        assert str(raised(fold, [*log, aborted_call(bad)])) == "event_malformed:invalid_value"


def test_call_abort_codes_match_the_llm_reasons():
    # `state` may not import `llm`, so this holds its copy equal: a new reason needs an edit there
    assert state.CALL_ABORT_CODES == {r.value for r in LlmReason} | {"unexpected"}


# --- audit A03: the role fingerprint names the endpoint, key variable, adapter and cutoff ---

KEY_ENV = "INVENTED_A03_KEY"
PROVIDER = {
    "adapter": "openai_compat",
    "base_url": "https://api.example.invalid/v1",
    "api_key_env": KEY_ENV,
}


def endpoint_gateway(monkeypatch, adapter, provider=None, cutoff="2024-06"):
    """A gateway whose four roles use one `openai_compat` provider, answered by `adapter`."""
    monkeypatch.setitem(registry.ADAPTERS, "openai_compat", lambda p: adapter)
    data = {
        "providers": {"p": {**PROVIDER, **(provider or {})}},
        "models": {"m": {"training_cutoff": cutoff}},
        "roles": {r: {"provider": "p", "model": "m"} for r in _ROLES},
    }
    return Gateway(registry.parse_registry(data))


CHANGES = {
    "the endpoint": {"provider": {"base_url": "https://other.example.invalid/v1"}},
    "the endpoint's path": {"provider": {"base_url": "https://api.example.invalid/v2"}},
    "a trailing slash": {"provider": {"base_url": "https://api.example.invalid/v1/"}},
    "the key variable": {"provider": {"api_key_env": "OTHER_A03_KEY"}},
    "the adapter": {"provider": {"adapter": "fake", "base_url": None, "api_key_env": None}},
    "the cutoff": {"cutoff": "2024-05"},
}


@pytest.mark.parametrize("change", CHANGES)
def test_a_changed_provider_detail_aborts_the_resume_on_roles(monkeypatch, change):
    adapter = scripted(ASK, DONE, REPORT, EXPERIMENT, DRAFT)
    gateway = endpoint_gateway(monkeypatch, adapter)
    eid = start(gateway, REQUEST)
    raised(go, gateway, eid, Stakeholder(KeyboardInterrupt()))
    other = endpoint_gateway(monkeypatch, adapter, **CHANGES[change])
    error = raised(go, other, eid, Stakeholder("a"))
    assert isinstance(error, AgentAborted) and str(error) == "engagement_fingerprint_mismatch:roles"
    same = endpoint_gateway(monkeypatch, adapter)  # the control: the same registry, rebuilt
    assert go(same, eid, Stakeholder("a")).phase == "done"


def test_the_key_value_is_not_fingerprinted_and_never_reaches_the_log(monkeypatch):
    secret = "SENTINEL-key-a03"
    monkeypatch.setenv(KEY_ENV, secret)
    adapter = scripted(ASK, DONE, REPORT, EXPERIMENT, DRAFT)
    gateway = endpoint_gateway(monkeypatch, adapter)
    eid = start(gateway, REQUEST)
    raised(go, gateway, eid, Stakeholder(KeyboardInterrupt()))
    monkeypatch.setenv(KEY_ENV, secret + "-rotated")  # a rotated key must not block a resume
    assert go(gateway, eid, Stakeholder("a")).phase == "done"
    assert_no_sentinel(secret, folder=run.RUNS_DIR)
    roles = events_of(eid)[0].payload["fingerprint"]["roles"]["interviewer"]
    assert roles["api_key_env"] == KEY_ENV and secret not in json.dumps(roles)
    assert set(roles) == {
        "provider",
        "model",
        "parameters",
        "adapter",
        "base_url",
        "api_key_env",
        "training_cutoff",
    }
    assert roles["training_cutoff"] == "2024-06-30"  # ISO date, from the profile's month


def test_a_provider_without_an_endpoint_fingerprints_nulls(monkeypatch):
    gateway = make_gateway(monkeypatch, scripted())
    roles = gateway.bindings()["interviewer"]
    assert (roles["adapter"], roles["base_url"], roles["api_key_env"]) == ("fake", None, None)
    assert roles["training_cutoff"] == "2024-06-30"


# --- the rate limit: an abort that is recorded, resumable and charged (ADR 0057) ---


def test_a_rate_limit_abort_is_recorded_resumable_and_charged_once(monkeypatch):
    waited = []
    monkeypatch.setattr(runner, "_sleep", waited.append)
    limited = ProviderUnavailable(86400)  # a daily limit: far beyond the wait cap
    eid, gateway, adapter = begin(monkeypatch, limited, DONE, REPORT)
    error = raised(go, gateway, eid, Stakeholder())
    assert isinstance(error, LlmAborted) and error.reason is LlmReason.PROVIDER_RATE_LIMITED
    assert error.__context__ is None and waited == [] and len(adapter.calls) == 1
    assert last(eid).kind == "model_call_aborted"
    assert last(eid).payload == {
        "step_id": "interviewer:interviewing:0",
        "k": 0,
        "code": "provider_rate_limited",
    }
    assert "engagement_stopped" not in kinds(eid)  # not `no_output`: the engagement lives
    assert go(gateway, eid, Stakeholder()).phase == "done"  # the resume completes the step
    charges = [e.event_id for e in events_of(eid) if e.kind == "model_call_charged"]
    assert charges[:2] == ["interviewer:interviewing:0:call:0", "interviewer:interviewing:0:call:1"]
