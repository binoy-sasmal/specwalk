"""The engagement loop over the event log, with the interviewer and a scripted stakeholder
(T1, #132; ADR 0050, ADR 0052). FakeAdapter only: no model is ever called. Synthetic text only."""

import hashlib
import json
from types import SimpleNamespace

import pytest
from conftest import assert_no_sentinel
from pydantic import BaseModel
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
    completion,
    connections,  # noqa: F401  (a fixture)
    finished,
    make_gateway,
    no_real_embedder,  # noqa: F401  (a fixture)
    scripted,
)
from test_agents_log import raw, rewrite

from specwalk.agents import engine, experiment, fingerprint, interviewer, scout, state
from specwalk.agents import gateway as gateway_module
from specwalk.agents.errors import AgentAborted, AgentRefused, Reason
from specwalk.agents.gateway import Gateway, Proposed, Rejected
from specwalk.agents.log import Actor, new_engagement_id, open_log
from specwalk.agents.scout_tools import ScoutTools
from specwalk.agents.state import RESPONDENT, Budget
from specwalk.llm import registry
from specwalk.llm.base import INVALID_OUTPUT, LlmAborted, LlmRefused, ProviderUnavailable
from specwalk.llm.base import Reason as LlmReason
from specwalk.rag import config, run, runner
from specwalk.rag.diagnostics import BASELINE

pytestmark = pytest.mark.usefixtures("connections", "no_real_embedder")
SECRET = "SENTINEL-secret-3d9a"


def numbered(events):
    """Hand-built events with the `seq`, `base_seq` and `respondent_id` the log would give them.
    A real `Event`, or one that already has a `seq`, passes through unchanged."""
    out = []
    for i, event in enumerate(events, 1):
        if isinstance(event, SimpleNamespace) and not hasattr(event, "seq"):
            respondent = RESPONDENT if event.kind == "answer_recorded" else None
            event = SimpleNamespace(**vars(event), seq=i, base_seq=i - 1, respondent_id=respondent)
        out.append(event)
    return out


def fold(events):
    return state.fold(numbered(events))


def tweaked(events, index, **change):
    """The numbered events with the one at `index` changed: a plant that differs from its
    control by that field alone."""
    full = numbered(events)
    full[index] = SimpleNamespace(**{**vars(full[index]), **change})
    return full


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
    assert finished(result) == engine.Result("stopped", "budget_exhausted", 2)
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
    assert finished(result) == engine.Result("stopped", "malformed_limit", 0)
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


def topical(topic: str | None = None, question: str = "Which teams will use it first?") -> str:
    """An `ask` reply under that topic, or with no topic field at all."""
    fields = {} if topic is None else {"topic": topic}
    return json.dumps({"action": "ask", "question": question, **fields})


def test_a_bad_topic_is_charged_and_the_same_question_with_a_topic_is_asked(monkeypatch):
    bad = (topical(f"{SECRET}-topic"), topical())  # unknown, then missing
    eid, gateway, _ = begin(monkeypatch, *bad, topical("costly_error"), DONE, REPORT)
    assert go(gateway, eid, Stakeholder("a")).phase == "done"
    events = events_of(eid)
    before = events[: [e.kind for e in events].index("question_asked")]
    assert [e.kind for e in before].count("model_call_charged") == 3
    rejected = [e.payload for e in before if e.kind == "proposal_rejected"]
    assert [(p["code"], p["detail"]) for p in rejected] == [
        ("proposal_malformed", "invalid_value")
    ] * 2
    assert kinds(eid).count("question_asked") == 1
    assert SECRET not in json.dumps([e.payload for e in events])
    eid, gateway, _ = begin(monkeypatch, topical("costly_error"), DONE, REPORT)  # the control
    go(gateway, eid, Stakeholder("a"))
    assert "proposal_rejected" not in kinds(eid)


def test_three_bad_topics_stop_the_run(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, *[topical("budget")] * 3)
    result = go(gateway, eid, Stakeholder())
    assert finished(result) == engine.Result("stopped", "malformed_limit", 0)
    assert "question_asked" not in kinds(eid)


def test_the_topic_reaches_no_prompt(monkeypatch):
    def calls(topic: str, question: str = "Which teams will use it first?") -> list:
        eid, gateway, adapter = begin(monkeypatch, topical(topic, question), DONE, REPORT)
        assert go(gateway, eid, Stakeholder("a")).phase == "done"
        assert len(adapter.calls) == 5  # the interviewer twice, scout, experiment, generator
        return adapter.calls

    plain = calls("workflow")
    assert calls("costly_error") == plain
    assert calls("workflow", "How often?") != plain  # the control: the question does reach them


def test_the_note_after_a_rejection_reaches_the_next_call(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, BAD, DONE, REPORT)
    go(gateway, eid, Stakeholder())
    assert interviewer.INVALID_NOTE not in adapter.calls[0][1]["content"]
    assert interviewer.INVALID_NOTE in adapter.calls[1][1]["content"]


def test_no_output_after_four_service_errors(monkeypatch):
    down = ProviderUnavailable()
    eid, gateway, adapter = begin(monkeypatch, down, down, down, down)
    result = go(gateway, eid, Stakeholder())
    assert finished(result) == engine.Result("stopped", "no_output", 0)
    assert len(adapter.calls) == 4 and kinds(eid).count("model_call_charged") == 1
    assert last(eid).payload["reason"] == "no_output"
    eid, gateway, adapter = begin(monkeypatch, down, down, down, DONE, REPORT)  # the control
    assert go(gateway, eid, Stakeholder()).phase == "done"  # 3 failures, then ok


# --- crashes and resume ---


def test_ctrl_c_at_the_prompt_resumes_without_a_model_call(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, topical("costly_error"), DONE, REPORT)
    interrupted = raised(go, gateway, eid, Stakeholder(KeyboardInterrupt()))
    assert isinstance(interrupted, KeyboardInterrupt)
    assert len(adapter.calls) == 1
    (logged,) = [e for e in events_of(eid) if e.kind == "question_asked"]
    assert logged.payload["topic"] == "costly_error"
    again = Stakeholder("a")
    assert go(gateway, eid, again).phase == "done"
    assert [s[2] for s in again.shown] == ["Which teams will use it first?"]  # shown again
    assert kinds(eid).count("question_asked") == 1 and len(adapter.calls) == 5
    assert [e for e in events_of(eid) if e.kind == "question_asked"] == [logged]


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
    assert finished(go(gateway, eid, Stakeholder())) == engine.Result(
        "stopped", "budget_exhausted", 0
    )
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


@pytest.mark.parametrize("proposer", [interviewer, experiment], ids=lambda m: m.__name__)
def test_each_output_schema_is_part_of_the_templates_fingerprint(monkeypatch, proposer):
    tools = ScoutTools.build(CORPUS)
    before = fingerprint.current({}, tools, BENCH)
    monkeypatch.setattr(proposer.Proposal, "model_json_schema", dict)  # `{}`: another schema
    after = fingerprint.current({}, tools, BENCH)
    assert {f for f in before if before[f] != after[f]} == {"templates"}


def test_the_field_order_of_an_output_schema_is_fingerprinted(monkeypatch):
    """The order is sent, and it is the order the model writes the fields in."""
    tools = ScoutTools.build(CORPUS)
    before = fingerprint.current({}, tools, BENCH)["templates"]
    schema = interviewer.Proposal.model_json_schema()
    turned = {**schema, "properties": dict(reversed(schema["properties"].items()))}
    assert turned == schema  # equal as dicts: only the order differs
    monkeypatch.setattr(interviewer.Proposal, "model_json_schema", lambda: turned)
    after = fingerprint.current({}, tools, BENCH)["templates"]
    assert {t for t in before if before[t] != after[t]} == {"interviewer"}


def test_the_scouts_tools_are_fingerprinted(monkeypatch):
    tools = ScoutTools.build(CORPUS)
    before = fingerprint.current({}, tools, BENCH)["templates"]
    monkeypatch.setattr(scout, "TOOLS", [{**scout.TOOLS[0], "description": "x"}, *scout.TOOLS[1:]])
    after = fingerprint.current({}, tools, BENCH)["templates"]
    assert {t for t in before if before[t] != after[t]} == {"scout"}


def test_a_tool_call_finishes_a_reply_only_where_tools_were_offered(monkeypatch):
    called = completion('{"action": "list_documents"}', "tool_calls")
    _, gateway, adapter = begin(monkeypatch, called)
    state_ = SimpleNamespace(aborts=0, open_call=True, charges=0)
    say = [{"role": "user", "content": "x"}]
    args: tuple = (None, Actor.SCOUT, "s", say, scout.Proposal, state_, 1)
    outcome = gateway.propose(*args, tools=scout.TOOLS)
    assert isinstance(outcome, Proposed) and outcome.proposal.action == "list_documents"
    adapter.script = [called]
    outcome = gateway.propose(*args)
    assert isinstance(outcome, Rejected) and outcome.detail == "unfinished"  # the control


def test_an_invalid_reply_the_provider_caught_is_a_rejection_and_the_run_goes_on(monkeypatch):
    bad = completion("", INVALID_OUTPUT)
    eid, gateway, adapter = begin(monkeypatch, DONE, bad, REPORT)
    result = go(gateway, eid, Stakeholder())
    assert result.phase == "done"
    assert scout.INVALID_NOTE in adapter.calls[2][1]["content"]
    details = [e.payload["detail"] for e in events_of(eid) if e.kind == "proposal_rejected"]
    assert details == ["refused_output"]  # its own detail: not a cut-off reply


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
    assert state.REQUEST_MAX == 2_000 and state.ANSWER_MAX == 500  # ADR 0058, before: 16 000, 2000
    assert start(gateway, "x" * 2_000)  # the control: exactly the cap
    created = sorted(p.name for p in run.RUNS_DIR.iterdir())
    error = raised(start, gateway, "x" * 2_001)
    assert isinstance(error, AgentRefused) and error.reason is Reason.REQUEST_TOO_LARGE
    assert sorted(p.name for p in run.RUNS_DIR.iterdir()) == created  # nothing new on refusal


@pytest.mark.parametrize("answer", ["", "  \n", "x" * 501, 7])
def test_the_engine_rechecks_the_answer(monkeypatch, answer):
    eid, gateway, _ = begin(monkeypatch, ASK, DONE)
    error = raised(go, gateway, eid, Stakeholder(answer))
    assert isinstance(error, AgentAborted) and str(error) == "answer_malformed:invalid_value"
    assert kinds(eid)[-1] == "question_asked"  # nothing was recorded; still resumable
    eid, gateway, _ = begin(monkeypatch, ASK, DONE, REPORT)  # the control: the cap itself passes
    assert go(gateway, eid, Stakeholder("x" * 500)).phase == "done"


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
    payload = {"question_id": f"q{q}", "question": "Q?", "topic": "other", "output_sha256": H}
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


SMALL = {
    "interview_calls": 2,
    "stakeholder_questions": 1,
    "scout_calls": 2,
    "tool_calls": 1,
    "experiment_calls": 1,
    "spec_calls": 1,
}
STARTED_SMALL = {**STARTED, "budget": SMALL}  # boundary logs stay short


def begun_with(**budget):
    """`engagement_started` with the given budget over the plants' usual defaults."""
    started = {**STARTED, "budget": {**STARTED["budget"], **budget}}  # type: ignore[dict-item]
    return ev("engine", "engagement_started", started, "engagement:started")


def begun_small():
    return ev("engine", "engagement_started", STARTED_SMALL, "engagement:started")


def charged(actor, step, k=0):
    return ev(actor, "model_call_charged", {"step_id": step, "k": k}, f"{step}:call:{k}")


def aborts(actor, step, k=0):
    payload = {"step_id": step, "k": k, "code": "provider_request_rejected"}
    return ev(actor, "model_call_aborted", payload, f"{step}:call:{k}:aborted")


def spent(actor, step, calls):
    """`calls` charges, each aborted: a phase whose budget is used up with no call open."""
    return [e for k in range(calls) for e in (charged(actor, step, k), aborts(actor, step, k))]


def ireject(n=0, code="proposal_malformed", detail: str | None = "not_json"):
    payload = {"code": code, "detail": detail, "output_sha256": H}
    return ev("interviewer", "proposal_rejected", payload, f"interviewer:interviewing:{n}:rejected")


QUESTIONS_DONE = ev(
    "engine",
    "phase_done",
    {"phase": "interviewing", "reason": "questions_exhausted"},
    "interviewing:done",
)
# a budget spent in the interviewing phase: the legal base for a `budget_exhausted` stop
INT_SPENT = [begun_small(), *spent("interviewer", STEP, 2)]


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
    assert fold([*INT_SPENT, stop()]).phase == "stopped"  # a stop the engine would have made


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
    "an event after engagement_stopped": [*INT_SPENT, stop(), charge(2)],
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


# --- audit A01: the fold enforces what the engine enforces ---
# each pair is (plant, control): the control is legal, and the plant differs by the one defect.
# The fold does not judge the size of a prompt: a `prompt_too_large` stop or a charge is legal
# here whatever the prompt was. The engine's resume checks judge the size, against the prompt
# rebuilt from the log (ADR 0059, audit A14): the tests under "audit A14" below, and the ones
# for the scout, the experiment and the generator.

I = "interviewer"  # noqa: E741  (the actor, as a one-letter name for the tables)
S0 = "interviewer:interviewing:0"
SQ2 = begun_with(stakeholder_questions=2)
THREE_REJECTED = [begun(), charge(0), ireject(0), charge(1), ireject(1), charge(2), ireject(2)]
A01 = {
    "a charge past the call budget": (
        [*INT_SPENT, charged(I, STEP, 2)],  # a third charge of two
        INT_SPENT[:-1],  # the control: the second charge folds
    ),
    "a charge after three malformed outputs": (
        [*THREE_REJECTED, charge(3)],
        THREE_REJECTED[:-1],  # the control: the charge after two
    ),
    "a charge when every question is asked": (
        [SQ2, charge(0), asked(0, 1), answer(1), charge(1), asked(1, 2), answer(2), charge(2)],
        [SQ2, charge(0), asked(0, 1), answer(1), charge(1)],  # one question left
    ),
    "questions_exhausted with none asked": (
        [begun_small(), QUESTIONS_DONE],
        [begun_small(), charged(I, S0), asked(0, 1), answer(1), QUESTIONS_DONE],
    ),
    "a budget stop with a charge to spare": (
        [begun_small(), *spent(I, S0, 1), stop()],
        [*INT_SPENT, stop()],
    ),
    "a budget stop with a call open": (
        [begun_small(), *spent(I, S0, 1), charged(I, S0, 1), stop()],
        [*INT_SPENT, stop()],
    ),
    "a budget stop with every question asked": (
        [begun_small(), *spent(I, S0, 1), charged(I, S0, 1), asked(0, 1), answer(1), stop()],
        [*INT_SPENT, stop()],
    ),
    "a malformed_limit stop after two": (
        [begun(), charge(0), ireject(0), charge(1), ireject(1), stop("malformed_limit", None)],
        [*THREE_REJECTED, stop("malformed_limit", None)],
    ),
    "a no_output stop with no call open": (
        [begun(), stop("no_output", None)],
        [begun(), charge(0), stop("no_output", None)],
    ),
    # size-blind controls: the fold does not ask whether the prompt fitted, the engine's resume
    # check does (audit A14; the tests below)
    "a prompt_too_large stop with a call open": (
        [begun(), charge(0), stop("prompt_too_large", None)],
        [begun(), stop("prompt_too_large", None)],
    ),
    "a prompt_too_large stop with the budget spent": (
        [*INT_SPENT, stop("prompt_too_large", None)],
        [begun_small(), *spent(I, S0, 1), stop("prompt_too_large", None)],
    ),
    "a stop naming a counter it doesn't use": (
        [begun(), charge(0), stop("no_output", "interview_calls")],
        [begun(), charge(0), stop("no_output", None)],
    ),
}


@pytest.mark.parametrize("name", A01)
def test_the_fold_refuses_what_the_engine_would_not_have_done(name):
    plant, control = A01[name]
    assert fold(control)  # the legal boundary log folds
    error = raised(fold, plant)
    assert isinstance(error, AgentAborted) and str(error) == "event_malformed:invalid_value"


def test_the_boundary_controls_are_the_ones_the_engine_reaches():
    assert fold(INT_SPENT[:-1]).charges == 2  # charge number `limit`
    assert fold([*INT_SPENT, stop()]).reason == "budget_exhausted"
    assert fold([*THREE_REJECTED, stop("malformed_limit", None)]).reason == "malformed_limit"
    # size-blind: the fold takes this stop whatever the prompt was; the engine tests below judge it
    assert fold([begun(), stop("prompt_too_large", None)]).reason == "prompt_too_large"
    assert fold([begun(), charge(0), stop("no_output", None)]).reason == "no_output"
    assert fold([SQ2, charge(0), asked(0, 1), answer(1), charge(1)]).questions_asked == 1


def test_seq_base_and_respondent_are_checked_by_the_fold_itself():
    log = [begun(), charge(), asked(), answer()]
    assert fold(log).seq == 4  # the control: 1..n, base one below, the terminal on the answer only
    gap, repeat = numbered(log), numbered(log)
    gap[2] = SimpleNamespace(**{**vars(gap[2]), "seq": 4, "base_seq": 3})  # 1, 2, 4, 4
    repeat[2] = SimpleNamespace(**{**vars(repeat[2]), "seq": 2, "base_seq": 1})  # 1, 2, 2, 4
    for plant in (
        gap,
        repeat,
        tweaked(log, 1, base_seq=2),  # base is its own seq, not the head
        tweaked(log, 3, respondent_id=None),  # an answer with nobody behind it
        tweaked(log, 1, respondent_id="terminal"),  # a charge with a respondent
        tweaked(log, 3, respondent_id="someone"),
    ):
        error = raised(state.fold, plant)
        assert isinstance(error, AgentAborted) and str(error) == "event_malformed:invalid_value"
    assert state.fold(tweaked(log, 1, base_seq=1)).seq == 4  # the control: base is seq - 1


def started_event(**change):
    return ev("engine", "engagement_started", {**STARTED, **change}, "engagement:started")


def test_the_started_request_is_checked_against_its_gate_and_its_hash():
    true = hashlib.sha256(("x" * state.REQUEST_MAX).encode()).hexdigest()
    ok = started_event(request="x" * state.REQUEST_MAX, request_sha256=true)
    assert fold([ok]).started.request == "x" * state.REQUEST_MAX  # the control: exactly the cap
    blank = hashlib.sha256(b"  ").hexdigest()
    over = "x" * (state.REQUEST_MAX + 1)
    plants = [
        started_event(request="another text"),  # the hash of "r"
        started_event(request="  ", request_sha256=blank),
        started_event(request=over, request_sha256=hashlib.sha256(over.encode()).hexdigest()),
    ]
    for plant in plants:
        assert str(raised(fold, [plant])) == "event_malformed:invalid_value"


def test_a_lone_surrogate_request_hashes_the_way_the_engine_does():
    request = "a\ud800b"
    assert (
        state.request_sha256(request)
        == hashlib.sha256(request.encode("utf-8", "surrogatepass")).hexdigest()
    )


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
        "max_prompt_chars",
    }
    assert roles["max_prompt_chars"] == 12_000  # ADR 0058: the cap is fingerprinted with the role
    assert roles["training_cutoff"] == "2024-06-30"  # ISO date, from the profile's month


def test_a_provider_without_an_endpoint_fingerprints_nulls(monkeypatch):
    gateway = make_gateway(monkeypatch, scripted())
    roles = gateway.bindings()["interviewer"]
    assert (roles["adapter"], roles["base_url"], roles["api_key_env"]) == ("fake", None, None)
    assert roles["training_cutoff"] == "2024-06-30"


# --- the rate limit: an abort that is recorded, resumable and gives its charge back (ADR 0082) ---


def test_a_rate_limit_abort_is_recorded_and_resumable(monkeypatch):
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


def test_the_fold_gives_a_rate_limited_call_its_charge_back():
    log = [begun(), charge()]
    limited = fold([*log, aborted_call("provider_rate_limited")])
    assert (limited.charges, limited.aborts, limited.open_call) == (0, 1, False)
    for code in state.CALL_ABORT_CODES - {"provider_rate_limited"}:  # every other abort keeps it
        other = fold([*log, aborted_call(code)])
        assert (other.charges, other.aborts, other.open_call) == (1, 1, False), code


@pytest.mark.parametrize(
    ("failure", "phase"),
    [
        (ProviderUnavailable(86400), "done"),
        (LlmAborted(LlmReason.PROVIDER_REQUEST_REJECTED), "stopped"),  # the control
    ],
    ids=["rate limited", "another abort"],
)
def test_only_a_rate_limit_leaves_the_experiment_its_three_calls(monkeypatch, failure, phase):
    """Three aborts at the experiment call, each resumed early. The phase has three calls."""
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT, failure, failure, failure)
    for _ in range(3):
        assert isinstance(raised(go, gateway, eid, Stakeholder()), LlmAborted)
        assert "engagement_stopped" not in kinds(eid)
    result = go(gateway, eid, Stakeholder())
    assert result.phase == phase
    assert result.reason == ("spec_written" if phase == "done" else "budget_exhausted")
    assert engine.verify(gateway, eid, corpus=CORPUS, bench=BENCH).phase == phase
    calls = [e.event_id for e in events_of(eid) if e.kind == "model_call_charged"]
    ids = [i for i in calls if i.startswith("experiment:")]  # each call keeps its own ID
    assert ids == [f"experiment:experimenting:0:call:{k}" for k in range(len(ids))]
    assert len(ids) == (4 if phase == "done" else 3)


def test_a_rate_limit_on_the_replay_of_an_open_call_gives_one_charge_back(monkeypatch):
    limited = ProviderUnavailable(86400)
    eid, gateway, _ = begin(monkeypatch, KeyboardInterrupt(), limited, DONE, REPORT)
    assert isinstance(raised(go, gateway, eid, Stakeholder()), KeyboardInterrupt)
    assert isinstance(raised(go, gateway, eid, Stakeholder()), LlmAborted)  # the replay, uncharged
    folded = state.fold(events_of(eid))
    assert (folded.charges, folded.aborts, folded.open_call) == (0, 1, False)
    assert go(gateway, eid, Stakeholder()).phase == "done"


# --- audit A01 (startup gap): `start` is one transaction, so no handle lacks its first event ---


def test_an_interrupted_start_leaves_no_engagement_without_its_first_event(monkeypatch):
    from specwalk.agents import log

    handles, real = [], engine.new_engagement_id

    def remembered():
        handles.append(real())
        return handles[-1]

    monkeypatch.setattr(engine, "new_engagement_id", remembered)
    gateway = make_gateway(monkeypatch, scripted())
    once = log.iso_z

    def dying(moment):
        monkeypatch.setattr(log, "iso_z", once)  # once only
        raise KeyboardInterrupt

    monkeypatch.setattr(log, "iso_z", dying)
    assert isinstance(raised(start, gateway, REQUEST), KeyboardInterrupt)
    error = raised(open_log, handles[0], "rw")  # the spent handle holds no tables at all
    assert isinstance(error, AgentAborted) and str(error) == "event_log_corrupt:schema"
    eid = start(gateway, REQUEST)  # the control: an uninterrupted start has its first event
    assert kinds(eid) == ["engagement_started"]
    assert fold(events_of(eid)).phase == "interviewing"


# --- audit A04, the gateway half: a completion that did not end with `stop` ---


@pytest.mark.parametrize("finish", ["length", "content_filter", "tool_calls", None])
def test_a_completion_that_did_not_stop_is_a_charged_rejection(monkeypatch, finish):
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT)
    adapter.script.insert(0, completion(ASK, finish))  # a valid ASK, but cut off or filtered
    go(gateway, eid, Stakeholder())
    events = events_of(eid)
    rejected = [e for e in events if e.kind == "proposal_rejected"]
    assert [e.payload["detail"] for e in rejected] == ["unfinished"]
    assert rejected[0].payload["code"] == "proposal_malformed"
    assert rejected[0].payload["output_sha256"] == hashlib.sha256(ASK.encode()).hexdigest()
    assert "question_asked" not in [e.kind for e in events]  # the text was never parsed
    charged = [e.event_id for e in events if e.kind == "model_call_charged"]
    assert charged[:2] == ["interviewer:interviewing:0:call:0", "interviewer:interviewing:1:call:0"]
    assert interviewer.INVALID_NOTE in adapter.calls[1][1]["content"]  # and it is noted


def test_the_control_a_stop_completion_gives_the_proposal(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, ASK, DONE, REPORT)
    go(gateway, eid, Stakeholder("a"))
    assert "proposal_rejected" not in kinds(eid) and "question_asked" in kinds(eid)


def test_three_length_finishes_in_a_row_end_the_engagement_as_malformed_limit(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, DONE)
    adapter.script[:0] = [completion(ASK, "length")] * 3
    result = go(gateway, eid, Stakeholder())
    assert finished(result) == engine.Result("stopped", "malformed_limit", 0)
    details = [e.payload["detail"] for e in events_of(eid) if e.kind == "proposal_rejected"]
    assert details == ["unfinished"] * 3


# --- audit A12: the prompt cap, per role, checked before the charge (ADR 0058) ---


def first_prompt_size(request=REQUEST):
    view = interviewer.View(
        request=request, transcript=(), left=Budget().stakeholder_questions, rejections=0
    )
    return gateway_module.prompt_chars(interviewer.messages(view))


def test_the_prompt_cap_boundary_for_the_interviewer(monkeypatch):
    size = first_prompt_size()
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "interviewer", size)
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT)
    assert go(gateway, eid, Stakeholder()).phase == "done"  # the control: exactly the cap
    assert len(adapter.calls) >= 1
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "interviewer", size - 1)
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT)
    result = go(gateway, eid, Stakeholder())
    assert finished(result) == engine.Result("stopped", "prompt_too_large", 0)
    assert len(adapter.calls) == 0 and kinds(eid) == ["engagement_started", "engagement_stopped"]
    assert last(eid).payload == {"reason": "prompt_too_large", "counter": None}
    assert "model_call_charged" not in kinds(eid)  # nothing was charged and nothing sent
    error = raised(go, gateway, eid, Stakeholder())  # a stop is final: the engagement is closed
    assert isinstance(error, AgentRefused) and error.reason is Reason.ENGAGEMENT_CLOSED


def test_a_replayed_open_call_skips_the_size_check(monkeypatch):
    # the call was charged when its prompt passed; the repeat is not judged again
    gateway = make_gateway(monkeypatch, scripted(DONE))
    eid = start(gateway, REQUEST)
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "interviewer", 10)
    prompt = [{"role": "user", "content": "x" * 50}]
    log = open_log(eid, "rw")
    try:
        args = (log, Actor.INTERVIEWER, STEP, prompt, interviewer.Proposal)
        fresh = gateway.propose(*args, fold([begun()]), 5)
        assert fresh == gateway_module.PROMPT_TOO_LARGE  # not charged: nothing recorded
        assert log.head() == 1
        replay = gateway.propose(*args, fold([begun(), charge()]), 5)
        assert isinstance(replay, gateway_module.Proposed)  # the open call is repeated
    finally:
        log.close()


def test_the_cap_and_the_history_rule_are_fingerprinted(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, ASK, DONE, REPORT)
    raised(go, gateway, eid, Stakeholder(KeyboardInterrupt()))
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "scout", 13_000)
    assert str(raised(go, gateway, eid, Stakeholder("a"))) == (
        "engagement_fingerprint_mismatch:roles"
    )
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "scout", 12_000)  # back: the control
    monkeypatch.setattr(scout, "FULL_RESULTS", 3)
    assert str(raised(go, gateway, eid, Stakeholder("a"))) == (
        "engagement_fingerprint_mismatch:templates"
    )
    monkeypatch.setattr(scout, "FULL_RESULTS", 2)
    monkeypatch.setattr(scout, "OLDER_NOTE", "(not shown)")
    assert str(raised(go, gateway, eid, Stakeholder("a"))) == (
        "engagement_fingerprint_mismatch:templates"
    )
    monkeypatch.setattr(scout, "OLDER_NOTE", "(older result: not shown)")
    assert go(gateway, eid, Stakeholder("a")).phase == "done"


# --- audit A14: a resume checks every logged prompt decision against the rebuilt prompt ---
# (ADR 0059). The cap is fingerprinted, so it can't change between a start and its resume: each
# plant starts under its cap, forges the event the engine would not have written, and resumes.
# The control is the same forged log under the cap one character the other way.


def forge(eid, *items):
    """Append events the engine's own code would not write, to a real log. The log's chain
    accepts them: only the engine's resume checks can tell. Items are (id, actor, kind, payload)."""
    log = open_log(eid, "rw")
    try:
        for event_id, actor, kind, payload in items:
            gateway_module.record(log, event_id, Actor(actor), kind, payload)
    finally:
        log.close()


def charge_of(actor, phase, n=0, k=0):
    step = f"{actor}:{phase}:{n}"
    return (
        f"{step}:call:{k}",
        actor,
        "model_call_charged",
        state.ModelCallCharged(step_id=step, k=k),
    )


def stop_of():
    payload = state.EngagementStopped(reason="prompt_too_large", counter=None)
    return "engagement:stopped", "engine", "engagement_stopped", payload


def interrupts(monkeypatch, phase, when=lambda s: True):
    """The step of `phase` raises Ctrl-C as soon as `when(state)` holds, before any call: the log
    is left at that state with nothing open. Returns the real step, to put back."""
    real = engine.STEPS[phase]

    def step(gateway, log, current, ask, tools, bench):
        if when(current):
            raise KeyboardInterrupt
        return real(gateway, log, current, ask, tools, bench)

    monkeypatch.setitem(engine.STEPS, phase, step)
    return real


def head_of(eid):
    return len(events_of(eid))


def shows(error, text):
    return isinstance(error, AgentAborted) and str(error) == text


def closed(error):
    return isinstance(error, AgentRefused) and error.reason is Reason.ENGAGEMENT_CLOSED


def test_a_question_with_no_listed_topic_does_not_fold():
    whole = asked().payload
    missing = {k: v for k, v in whole.items() if k != "topic"}
    for payload, detail in (
        (missing, "missing_field"),
        ({**whole, "topic": "x"}, "invalid_value"),
        ({**whole, "topic": None}, "invalid_value"),
    ):
        planted = ev("interviewer", "question_asked", payload, asked().event_id)
        assert shows(raised(fold, [begun(), charge(), planted]), f"event_malformed:{detail}")
    assert fold([begun(), charge(), asked()]).topics == ("other",)  # the control


def test_a_blank_question_does_not_fold():
    payload = {**asked().payload, "question": " \t "}
    blank = ev("interviewer", "question_asked", payload, asked().event_id)
    assert shows(raised(fold, [begun(), charge(), blank]), "event_malformed:invalid_value")
    assert fold([begun(), charge(), asked()]).phase == "awaiting_answer"  # the control: "Q?"


@pytest.mark.parametrize("text", ["Q?", "x" * 500, "", " ", "\t\n ", "x" * 501])
def test_the_question_rule_is_one_definition(text):
    """The interviewer's schema and the logged payload accept exactly the same questions. On main
    the blank ones (" ", "\\t\\n ") were taken by the log and refused by the schema."""

    def accepts(make) -> bool:
        try:
            make()
        except ValueError:  # a pydantic ValidationError is one
            return False
        return True

    proposed = accepts(lambda: interviewer.Proposal(action="ask", question=text, topic="other"))
    logged = accepts(
        lambda: state.QuestionAsked(question_id="q1", question=text, topic="other", output_sha256=H)
    )
    assert proposed == logged == (bool(text.strip()) and len(text) <= 500)


def cap_of(monkeypatch, role, cap):
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, role, cap)


def test_resume_checks_that_a_logged_charge_fitted(monkeypatch):
    size = first_prompt_size()
    cap_of(monkeypatch, "interviewer", size)  # the control: the prompt is exactly the cap
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT)
    forge(eid, charge_of("interviewer", "interviewing"))
    assert go(gateway, eid, Stakeholder()).phase == "done"  # the open call is repeated
    assert len(adapter.calls) >= 1
    cap_of(monkeypatch, "interviewer", size - 1)  # the plant: the same prompt, one over
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT)
    forge(eid, charge_of("interviewer", "interviewing"))
    before = head_of(eid)
    assert shows(raised(go, gateway, eid, Stakeholder()), "event_malformed:invalid_value")
    assert adapter.calls == [] and head_of(eid) == before


def test_resume_checks_that_a_logged_prompt_too_large_stop_did_not_fit(monkeypatch):
    size = first_prompt_size()
    cap_of(monkeypatch, "interviewer", size - 1)  # the control: the prompt really was over
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT)
    forge(eid, stop_of())
    assert closed(raised(go, gateway, eid, Stakeholder())) and adapter.calls == []
    cap_of(monkeypatch, "interviewer", size)  # the plant: it fitted, so the stop was never made
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT)
    forge(eid, stop_of())
    # on main this was `engagement_closed`: the closed refusal now comes after the checks
    assert shows(raised(go, gateway, eid, Stakeholder()), "event_malformed:invalid_value")
    assert adapter.calls == []


def stop_after(monkeypatch, phase, when, script, ask, role, cap):
    """A real run under `cap`, left at the state `when` names, then a forged size stop and a
    resume: returns the resume's error."""
    cap_of(monkeypatch, role, cap)
    eid, gateway, _ = begin(monkeypatch, *script)
    real = interrupts(monkeypatch, phase, when)
    assert isinstance(raised(go, gateway, eid, ask()), KeyboardInterrupt)
    monkeypatch.setitem(engine.STEPS, phase, real)
    forge(eid, stop_of())
    return raised(go, gateway, eid, ask())


def test_the_later_interview_prompt_is_rebuilt_with_its_answer_and_its_rejection(monkeypatch):
    script = (ASK, BAD, DONE, REPORT)  # the third call comes after an answer and a rejection
    eid, gateway, adapter = begin(monkeypatch, *script)
    assert go(gateway, eid, Stakeholder("one")).phase == "done"
    text = adapter.calls[2][1]["content"]
    assert "A1: one" in text and interviewer.INVALID_NOTE in text  # what the rebuild must have
    size = gateway_module.prompt_chars(adapter.calls[2])
    args = (monkeypatch, "interviewing", lambda s: s.rejections == 1, script)
    control = stop_after(*args, lambda: Stakeholder("one"), "interviewer", size - 1)
    assert closed(control)
    plant = stop_after(*args, lambda: Stakeholder("one"), "interviewer", size)
    assert shows(plant, "event_malformed:invalid_value")


def test_the_experiment_prompt_is_rebuilt_from_the_baseline(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT)
    assert go(gateway, eid, Stakeholder()).phase == "done"
    size = gateway_module.prompt_chars(adapter.calls[2])  # interview, scout, then the experiment's
    args = (monkeypatch, "experimenting", lambda s: s.baseline is not None, (DONE, REPORT))
    control = stop_after(*args, Stakeholder, "experiment", size - 1)
    assert closed(control)
    plant = stop_after(*args, Stakeholder, "experiment", size)
    assert shows(plant, "event_malformed:invalid_value")


# --- audit A17: the fingerprint is checked from a start envelope every log version shares ---


class OldToolCalled(BaseModel):
    """A tool call as ADR 0054 logged it, before `result_sha256` (ADR 0058)."""

    tool_id: str
    tool: str
    argument: str | None
    returned: list[str]
    output_sha256: str


def started_payload(recorded) -> state.EngagementStarted:
    return state.EngagementStarted(
        request=REQUEST,
        request_sha256=state.request_sha256(REQUEST),
        budget=Budget(),
        malformed_limit=state.MALFORMED_LIMIT,
        fingerprint=recorded,
    )


def old_log(monkeypatch, drop_cap: bool):
    """A log that has already called a tool, in the old payload shape. Its start records the
    fingerprint of the code before ADR 0058 (no prompt cap in the roles) if `drop_cap`, else the
    current one. Built through the log's own first-event transaction."""
    adapter = scripted(DONE, REPORT)
    gateway = make_gateway(monkeypatch, adapter)
    recorded = fingerprint.current(gateway.bindings(), ScoutTools.build(CORPUS), BENCH)
    if drop_cap:
        for binding in recorded["roles"].values():
            del binding["max_prompt_chars"]
    first = ("engagement:started", Actor.ENGINE, "engagement_started", started_payload(recorded))
    eid = new_engagement_id()
    open_log(eid, "rwc", first=first).close()
    interviewer_done = state.PhaseDone(phase="interviewing", reason="interviewer_done")
    old_call = OldToolCalled(
        tool_id="t1", tool="list_documents", argument=None, returned=[], output_sha256=H
    )
    forge(
        eid,
        charge_of("interviewer", "interviewing"),
        (f"{STEP}:proposal", "interviewer", "phase_done", interviewer_done),
        charge_of("scout", "scouting"),
        ("scout:scouting:0:proposal", "scout", "tool_called", old_call),
    )
    return eid, gateway, adapter


def test_an_old_format_log_reports_the_fingerprint_mismatch_before_the_fold(monkeypatch):
    # the control: the same events under the current fingerprint don't fold, so the fold still
    # refuses the old shape; it is the order that makes the mismatch the one reported
    eid, gateway, adapter = old_log(monkeypatch, drop_cap=False)
    assert shows(raised(go, gateway, eid, Stakeholder()), "event_malformed:missing_field")
    eid, gateway, adapter = old_log(monkeypatch, drop_cap=True)
    before = head_of(eid)
    error = raised(go, gateway, eid, Stakeholder())
    assert shows(error, "engagement_fingerprint_mismatch:roles")
    assert adapter.calls == [] and head_of(eid) == before


class NoFingerprint(BaseModel):
    request: str


class ListFingerprint(BaseModel):
    fingerprint: list[int]


def test_a_start_without_its_envelope_aborts_before_the_fold(monkeypatch):
    adapter = scripted(DONE, REPORT, EXPERIMENT, DRAFT)
    gateway = make_gateway(monkeypatch, adapter)
    good = started_payload({})
    other = state.PhaseDone(phase="interviewing", reason="interviewer_done")
    engine_actor, started = Actor.ENGINE, "engagement_started"
    firsts = {
        "an empty log": None,
        "no fingerprint": ("engagement:started", engine_actor, started, NoFingerprint(request="r")),
        "a list": ("engagement:started", engine_actor, started, ListFingerprint(fingerprint=[1])),
        "another kind": ("engagement:started", engine_actor, "phase_done", other),
        "another event ID": ("engagement:begun", engine_actor, started, good),
        "another actor": ("engagement:started", Actor.INTERVIEWER, started, good),
    }
    for name, first in firsts.items():
        eid = new_engagement_id()
        open_log(eid, "rwc", first=first).close()
        error = raised(go, gateway, eid, Stakeholder())
        assert shows(error, "event_malformed:invalid_value"), name
    assert adapter.calls == []
    eid = start(gateway, REQUEST)  # the control: a real start resumes
    assert go(gateway, eid, Stakeholder()).phase == "done"


def test_a_closed_engagement_under_changed_code_reports_the_mismatch(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT)
    assert go(gateway, eid, Stakeholder()).phase == "done"
    assert closed(raised(go, gateway, eid, Stakeholder()))  # the control: the same code
    changed = (interviewer.TEMPLATE[0] + " ", interviewer.TEMPLATE[1])
    monkeypatch.setattr(interviewer, "TEMPLATE", changed)
    error = raised(go, gateway, eid, Stakeholder())  # on main this was `engagement_closed`
    assert str(error) == "engagement_fingerprint_mismatch:templates"


def test_a_float_for_an_int_in_the_recorded_fingerprint_aborts_with_no_call(monkeypatch):
    # audit A22: `3.0 == 3` in Python, so a start recording a float count passed the check and
    # the fold, and spent every call of the engagement before the spec's own model refused it
    adapter = scripted(DONE, REPORT, EXPERIMENT, DRAFT)
    gateway = make_gateway(monkeypatch, adapter)
    current = fingerprint.current(gateway.bindings(), ScoutTools.build(CORPUS), BENCH)

    def log_of(recorded) -> str:
        first = (
            "engagement:started",
            Actor.ENGINE,
            "engagement_started",
            started_payload(recorded),
        )
        eid = new_engagement_id()
        open_log(eid, "rwc", first=first).close()
        return eid

    float_count = {**current, "dev_questions": {**current["dev_questions"], "count": 3.0}}
    assert float_count["dev_questions"] == current["dev_questions"]  # Python calls them equal
    eid = log_of(float_count)
    error = raised(go, gateway, eid, Stakeholder())
    assert shows(error, "engagement_fingerprint_mismatch:dev_questions")
    assert adapter.calls == [] and head_of(eid) == 1
    assert go(gateway, log_of(current), Stakeholder()).phase == "done"  # the control


# --- verifying an engagement offline (#184) ---


def verify(gateway, eid, receipt=None):
    return engine.verify(gateway, eid, corpus=CORPUS, bench=BENCH, receipt=receipt)


def test_verify_runs_the_checks_a_resume_runs(monkeypatch):
    with monkeypatch.context() as patch:
        eid, gateway, _ = begin(patch, ASK)
        raised(go, gateway, eid, Stakeholder(KeyboardInterrupt()))
        patch.setattr(interviewer, "TEMPLATE", (interviewer.TEMPLATE[0] + " ", "{request}"))
        assert str(raised(verify, gateway, eid)) == "engagement_fingerprint_mismatch:templates"
    size = first_prompt_size()
    for cap, fits in ((size, True), (size - 1, False)):  # the plant, then the control
        monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "interviewer", cap)  # fingerprinted
        eid, gateway, _ = begin(monkeypatch)
        forge(eid, stop_of())  # `prompt_too_large`, whether or not the prompt fitted
        if fits:
            assert str(raised(verify, gateway, eid)) == "event_malformed:invalid_value"
        else:  # the resume writes `stopped.md`, which the verify then checks
            assert closed(raised(go, gateway, eid, Stakeholder()))
            assert verify(gateway, eid).phase == "stopped"


# --- a head receipt (#185) ---

SHORT = "event_log_corrupt:head"


def head_of_log(eid):
    return last(eid).seq, last(eid).hash


def cut_after(eid, seq):
    with raw(eid) as connection:
        connection.execute("DELETE FROM events WHERE seq > ?", (seq,))


def test_a_finished_run_returns_its_head(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT)
    result = go(gateway, eid, Stakeholder())
    assert result.phase == "done" and (result.head_seq, result.head_hash) == head_of_log(eid)
    eid, gateway, _ = begin(monkeypatch, BAD, BAD, BAD)
    result = go(gateway, eid, Stakeholder())
    assert result.phase == "stopped" and (result.head_seq, result.head_hash) == head_of_log(eid)


def test_a_receipt_from_the_end_verifies(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT)
    go(gateway, eid, Stakeholder())
    receipt = head_of_log(eid)
    checked = verify(gateway, eid, receipt)
    assert checked.phase == "done" and checked.events - receipt[0] == 0


def test_a_receipt_from_a_pending_question_still_verifies_after_the_run(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, ASK, DONE, REPORT)
    raised(go, gateway, eid, Stakeholder(KeyboardInterrupt()))
    pending = verify(gateway, eid)
    go(gateway, eid, Stakeholder("fine"))
    added = len(events_of(eid)) - pending.events
    assert added > 0
    checked = verify(gateway, eid, (pending.head_seq, pending.head_hash))
    assert checked.phase == "done" and checked.events - pending.head_seq == added


def test_a_truncated_log_fails_only_against_its_receipt(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, ASK, DONE, REPORT)
    go(gateway, eid, Stakeholder("fine"))
    events = events_of(eid)
    end = head_of_log(eid)
    assert (events[8].seq, events[8].kind) == (9, "phase_done")  # the scout's
    ninth, tenth = (9, events[8].hash), (10, events[9].hash)
    cut_after(eid, 9)
    checked = verify(gateway, eid)  # the control: without a receipt the cut log passes in full
    assert (checked.phase, checked.events, checked.measured) == ("experimenting", 9, 0)
    assert shows(raised(verify, gateway, eid, end), SHORT)
    assert verify(gateway, eid, ninth).events == 9  # the boundary: the last event left
    assert shows(raised(verify, gateway, eid, tenth), SHORT)


def test_a_rebuilt_chain_fails_only_against_its_receipt(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, ASK, ASK)
    raised(go, gateway, eid, Stakeholder("one", KeyboardInterrupt()))
    receipt = head_of_log(eid)
    assert verify(gateway, eid, receipt).phase == "awaiting_answer"  # the receipt, before
    (answer,) = [e for e in events_of(eid) if e.kind == "answer_recorded"]
    changed = config.canonical_json({**answer.payload, "text": "two"}).decode()
    rewrite(eid, {answer.seq: changed})
    assert verify(gateway, eid).phase == "awaiting_answer"  # the control: without a receipt
    assert shows(raised(verify, gateway, eid, receipt), SHORT)


def test_a_receipt_must_name_both_the_sequence_and_the_hash(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, ASK)
    raised(go, gateway, eid, Stakeholder(KeyboardInterrupt()))
    events = events_of(eid)
    seq, tip = head_of_log(eid)
    for wrong in ((seq - 1, tip), (seq, events[0].hash), (0, tip)):
        assert shows(raised(verify, gateway, eid, wrong), SHORT)
    assert verify(gateway, eid, (seq, tip)).events == seq  # the control: the true pair


def test_the_receipt_is_checked_before_anything_else(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, ASK)
    raised(go, gateway, eid, Stakeholder(KeyboardInterrupt()))
    seq, tip = head_of_log(eid)
    monkeypatch.setattr(interviewer, "TEMPLATE", (interviewer.TEMPLATE[0] + " ", "{request}"))
    assert shows(raised(verify, gateway, eid, (seq + 1, tip)), SHORT)
    for receipt in ((seq, tip), None):
        error = raised(verify, gateway, eid, receipt)
        assert shows(error, "engagement_fingerprint_mismatch:templates")


def test_an_empty_log_is_shorter_than_any_receipt(monkeypatch):
    eid, gateway, _ = begin(monkeypatch)
    receipt = head_of_log(eid)
    cut_after(eid, 0)
    assert shows(raised(verify, gateway, eid, receipt), SHORT)
