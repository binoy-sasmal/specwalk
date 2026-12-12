"""The engagement's payloads and its state, a pure fold of the event log (ADR 0050, ADR 0052).

`fold` takes events as plain objects with `actor`, `kind`, `payload` and `event_id`, so this
module needs no log. It fails closed: a payload that breaks its model, an event the phase doesn't
allow, a broken ID or step sequence, or an empty log is `event_malformed:<detail>`."""

from collections.abc import Iterable
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import BaseModel, Field, PositiveInt, field_validator

from specwalk.agents.errors import STRICT, AgentAborted, Reason, validated

MALFORMED_LIMIT = 3  # model outputs in a row that fail their schema
ANSWER_MAX = 2000
REQUEST_MAX = 16_000
ACTOR = "interviewer"  # the one proposing actor of T1; T2 to T4 add theirs
_ID = Annotated[str, Field(min_length=1, max_length=120)]
_Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Budget(BaseModel):
    """Counts only (ADR 0050); T2 to T4 add their counters."""

    model_config = STRICT

    interview_calls: PositiveInt = 20
    stakeholder_questions: PositiveInt = 8


class EngagementStarted(BaseModel):
    model_config = STRICT

    request: str
    request_sha256: _Hash
    budget: Budget
    malformed_limit: PositiveInt
    fingerprint: dict[str, Any]


class ModelCallCharged(BaseModel):
    model_config = STRICT

    step_id: _ID
    k: Annotated[int, Field(ge=0)]


class ModelCallAborted(BaseModel):
    model_config = STRICT

    step_id: _ID
    k: Annotated[int, Field(ge=0)]
    code: Annotated[str, Field(pattern=r"^[a-z_]{1,40}$")]  # an llm Reason value, or "unexpected"


class QuestionAsked(BaseModel):
    model_config = STRICT

    question_id: _ID
    question: Annotated[str, Field(min_length=1, max_length=500)]
    output_sha256: _Hash


class ProposalRejected(BaseModel):
    """The raw output is never stored, only its hash."""

    model_config = STRICT

    code: Literal["proposal_malformed"]
    detail: Literal["not_json", "unknown_field", "missing_field", "invalid_value"]
    output_sha256: _Hash


class AnswerRecorded(BaseModel):
    model_config = STRICT

    question_id: _ID
    text: Annotated[str, Field(min_length=1, max_length=ANSWER_MAX)]

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("blank")
        return value


class PhaseDone(BaseModel):
    model_config = STRICT

    phase: Literal["interviewing"]
    reason: Literal["questions_exhausted", "interviewer_done"]


class EngagementStopped(BaseModel):
    model_config = STRICT

    reason: Literal["budget_exhausted", "malformed_limit", "no_output"]
    counter: Literal["interview_calls"] | None = None


PAYLOADS: dict[str, type[BaseModel]] = {
    "engagement_started": EngagementStarted,
    "model_call_charged": ModelCallCharged,
    "model_call_aborted": ModelCallAborted,
    "question_asked": QuestionAsked,
    "proposal_rejected": ProposalRejected,
    "answer_recorded": AnswerRecorded,
    "phase_done": PhaseDone,
    "engagement_stopped": EngagementStopped,
}
# `(actor, kind)` rows each phase allows (ADR 0050's ALLOWED); nothing follows `done` or `stopped`
ALLOWED: dict[str, frozenset[tuple[str, str]]] = {
    "interviewing": frozenset(
        {
            (ACTOR, "model_call_charged"),
            (ACTOR, "model_call_aborted"),
            (ACTOR, "question_asked"),
            (ACTOR, "proposal_rejected"),
            (ACTOR, "phase_done"),
            ("engine", "phase_done"),
            ("engine", "engagement_stopped"),
        }
    ),
    "awaiting_answer": frozenset({("stakeholder", "answer_recorded")}),
    "done": frozenset(),
    "stopped": frozenset(),
}
CLOSED = ("done", "stopped")


class Pending(NamedTuple):
    question_id: str
    question: str


class State(NamedTuple):
    phase: str
    started: EngagementStarted
    pending: Pending | None
    transcript: tuple[tuple[str, str], ...]  # (question, answer)
    questions_asked: int
    charges: int  # model_call_charged events, aborted or not: what the call budget counts
    outcomes: int  # accepted proposals plus rejections: the `n` of the step ID
    rejections: int  # rejections in a row
    aborts: int  # model_call_aborted events in the current step: the `k` of the call
    open_call: bool  # the current call is charged and has no outcome yet
    reason: str | None  # of the phase_done or the stop that closed the engagement


def step_id(outcomes: int) -> str:
    return f"{ACTOR}:interviewing:{outcomes}"


def _fail(detail: str = "invalid_value") -> AgentAborted:
    return AgentAborted(Reason.EVENT_MALFORMED, detail)


def fold(events: Iterable[Any]) -> State:
    """The state after `events`, or `event_malformed:<detail>`."""
    state: State | None = None
    for event in events:
        model = PAYLOADS.get(event.kind)
        if model is None:
            raise _fail()
        payload = validated(model, event.payload, Reason.EVENT_MALFORMED, error=AgentAborted)
        state = _step(state, event, payload)
    if state is None:
        raise _fail()  # no engagement_started: a start that died before its first append
    return state


def _step(state: State | None, event: Any, payload: Any) -> State:
    kind, actor, event_id = event.kind, str(event.actor), event.event_id
    if state is None:
        if (actor, kind, event_id) != ("engine", "engagement_started", "engagement:started"):
            raise _fail()
        return State("interviewing", payload, None, (), 0, 0, 0, 0, 0, False, None)
    if (actor, kind) not in ALLOWED[state.phase]:
        raise _fail()
    step = step_id(state.outcomes)
    n = state.questions_asked
    match kind:
        case "model_call_charged":
            ok = (
                not state.open_call
                and payload.step_id == step
                and payload.k == state.aborts
                and event_id == f"{step}:call:{payload.k}"
            )
            return state._replace(charges=state.charges + 1, open_call=True) if ok else _bad()
        case "model_call_aborted":
            ok = (
                state.open_call
                and payload.step_id == step
                and payload.k == state.aborts
                and event_id == f"{step}:call:{payload.k}:aborted"
            )
            return state._replace(aborts=state.aborts + 1, open_call=False) if ok else _bad()
        case "proposal_rejected":
            ok = state.open_call and event_id == f"{step}:rejected"
            return _next(state, rejections=state.rejections + 1) if ok else _bad()
        case "question_asked":
            ok = (
                state.open_call
                and event_id == f"{step}:proposal"
                and payload.question_id == f"q{n + 1}"
            )
            if not ok:
                return _bad()
            pending = Pending(payload.question_id, payload.question)
            return _next(state, phase="awaiting_answer", pending=pending, questions_asked=n + 1)
        case "answer_recorded":
            ok = (
                state.pending is not None
                and payload.question_id == state.pending.question_id
                and event_id == f"{payload.question_id}:answer"
            )
            if not ok or state.pending is None:
                return _bad()
            transcript = (*state.transcript, (state.pending.question, payload.text))
            return state._replace(phase="interviewing", pending=None, transcript=transcript)
        case "phase_done":
            if actor == ACTOR:  # the interviewer says `done`, in place of a question
                ok = state.open_call and payload.reason == "interviewer_done"
                ok = ok and event_id == f"{step}:proposal"
            else:
                ok = not state.open_call and payload.reason == "questions_exhausted"
                ok = ok and event_id == "interviewing:done"
            return _next(state, phase="done", reason=payload.reason) if ok else _bad()
        case _:  # only engagement_stopped is left: ALLOWED already rejected engagement_started
            if kind != "engagement_stopped" or event_id != "engagement:stopped":
                return _bad()
            return state._replace(phase="stopped", reason=payload.reason, open_call=False)


def _bad() -> Any:
    raise _fail()


def _next(state: State, **change: Any) -> State:
    """A terminal outcome of the open call, or the end of the phase: the step moves on."""
    change.setdefault("rejections", 0)
    outcomes = state.outcomes + (1 if state.open_call else 0)
    return state._replace(outcomes=outcomes, open_call=False, aborts=0, **change)
