"""The engagement's payloads and its state, a pure fold of the event log (ADR 0050, 0052, 0054).

`fold` takes events as plain objects with `actor`, `kind`, `payload` and `event_id`, so this
module needs no log. It fails closed: a payload that breaks its model, an event the phase doesn't
allow, a broken ID or step sequence, a citation no earlier tool call made, or an empty log is
`event_malformed:<detail>`. The fold has no corpus: that a logged locator exists in the index is
the engine's replay check."""

from collections.abc import Iterable
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import BaseModel, Field, NonNegativeInt, PositiveInt, field_validator, model_validator

from specwalk.agents.errors import STRICT, AgentAborted, Reason, validated

MALFORMED_LIMIT = 3  # model outputs in a row that fail their schema
ANSWER_MAX = 2000
REQUEST_MAX = 16_000
# the scout's caps: scout.py and scout_tools.py hold the same numbers, and tests hold them equal
LOCATOR_MAX = 1000
QUERY_MAX = 200
CLAIM_MAX = 300
FINDINGS_MAX = 20
CITES_MAX = 5
HITS_MAX = 5  # a search returns at most scout_tools.SCOUT_CONFIG.retrieval_top_k blocks
INTERVIEWER, SCOUT = "interviewer", "scout"
_ID = Annotated[str, Field(min_length=1, max_length=120)]
_Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
_Locator = Annotated[str, Field(min_length=1, max_length=LOCATOR_MAX)]
_ToolId = Annotated[str, Field(pattern=r"^t[1-9][0-9]{0,3}$")]


class Budget(BaseModel):
    """Counts only (ADR 0050); T3 and T4 add their counters."""

    model_config = STRICT

    interview_calls: PositiveInt = 20
    stakeholder_questions: PositiveInt = 8
    scout_calls: PositiveInt = 24
    tool_calls: PositiveInt = 16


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
    """The raw output is never stored, only its hash. A detail goes with `proposal_malformed`
    and with nothing else."""

    model_config = STRICT

    code: Literal["proposal_malformed", "provenance_unseen", "tool_budget_exhausted"]
    detail: Literal["not_json", "unknown_field", "missing_field", "invalid_value"] | None = None
    output_sha256: _Hash

    @model_validator(mode="after")
    def _detail(self) -> "ProposalRejected":
        if (self.code == "proposal_malformed") != (self.detail is not None):
            raise ValueError("a detail goes with proposal_malformed only")
        return self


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


def _control(text: str) -> bool:
    return any(c < " " or "\x7f" <= c <= "\x9f" or ord(c) in (0x2028, 0x2029) for c in text)


class ToolCalled(BaseModel):
    """One tool call and what it returned. `argument` is None, the query, or the RAW locator of
    a `read_block`; `returned` holds raw locators only, never block text."""

    model_config = STRICT

    tool_id: _ToolId
    tool: Literal["list_documents", "search", "read_block"]
    argument: _Locator | None
    returned: Annotated[list[_Locator], Field(max_length=HITS_MAX)]
    output_sha256: _Hash

    @model_validator(mode="after")
    def _shape(self) -> "ToolCalled":
        arg = self.argument
        if self.tool == "list_documents":
            ok = arg is None and not self.returned
        elif self.tool == "search":
            ok = arg is not None and 0 < len(arg) <= QUERY_MAX and bool(arg.strip())
            ok = ok and not _control(arg or "") and len(set(self.returned)) == len(self.returned)
        else:
            ok = arg is not None and self.returned == [arg]
        if not ok:
            raise ValueError("a tool call breaks its tool's shape")
        return self


class Finding(BaseModel):
    """One finding. Evidence cites 1 to 5 locators, a contradiction 2 to 5, a gap 1 to 5 of the
    scout's own searches; all distinct. `scout.Claim` is the same shape."""

    model_config = STRICT

    kind: Literal["evidence", "gap", "contradiction"]
    claim: Annotated[str, Field(min_length=1, max_length=CLAIM_MAX)]
    locators: Annotated[list[_Locator], Field(max_length=CITES_MAX)] = Field(default_factory=list)
    searches: Annotated[list[_ToolId], Field(max_length=CITES_MAX)] = Field(default_factory=list)

    @model_validator(mode="after")
    def _shape(self) -> "Finding":
        loc, sea = len(self.locators), len(self.searches)
        ok = {"evidence": loc >= 1 and sea == 0, "contradiction": loc >= 2 and sea == 0}.get(
            self.kind, loc == 0 and sea >= 1
        )
        distinct = len(set(self.locators)) == loc and len(set(self.searches)) == sea
        if not (ok and distinct and self.claim.strip()):
            raise ValueError("a finding breaks its kind's shape")
        return self


class FindingsReported(BaseModel):
    model_config = STRICT

    findings: Annotated[list[Finding], Field(max_length=FINDINGS_MAX)]
    output_sha256: _Hash


class PhaseDone(BaseModel):
    model_config = STRICT

    phase: Literal["interviewing", "scouting"]
    reason: Literal["questions_exhausted", "interviewer_done", "scout_reported"]


class EngagementStopped(BaseModel):
    model_config = STRICT

    reason: Literal["budget_exhausted", "malformed_limit", "no_output"]
    counter: Literal["interview_calls", "scout_calls"] | None = None


PAYLOADS: dict[str, type[BaseModel]] = {
    "engagement_started": EngagementStarted,
    "model_call_charged": ModelCallCharged,
    "model_call_aborted": ModelCallAborted,
    "question_asked": QuestionAsked,
    "proposal_rejected": ProposalRejected,
    "answer_recorded": AnswerRecorded,
    "tool_called": ToolCalled,
    "findings_reported": FindingsReported,
    "phase_done": PhaseDone,
    "engagement_stopped": EngagementStopped,
}
# `(actor, kind)` rows each phase allows (ADR 0050's ALLOWED); nothing follows `done` or `stopped`
ALLOWED: dict[str, frozenset[tuple[str, str]]] = {
    "interviewing": frozenset(
        {
            (INTERVIEWER, "model_call_charged"),
            (INTERVIEWER, "model_call_aborted"),
            (INTERVIEWER, "question_asked"),
            (INTERVIEWER, "proposal_rejected"),
            (INTERVIEWER, "phase_done"),
            ("engine", "phase_done"),
            ("engine", "engagement_stopped"),
        }
    ),
    "awaiting_answer": frozenset({("stakeholder", "answer_recorded")}),
    "scouting": frozenset(
        {
            (SCOUT, "model_call_charged"),
            (SCOUT, "model_call_aborted"),
            (SCOUT, "tool_called"),
            (SCOUT, "findings_reported"),
            (SCOUT, "proposal_rejected"),
            ("engine", "phase_done"),
            ("engine", "engagement_stopped"),
        }
    ),
    "done": frozenset(),
    "stopped": frozenset(),
}
CLOSED = ("done", "stopped")
PROPOSER = {"interviewing": INTERVIEWER, "scouting": SCOUT}  # the actor that proposes in a phase
AFTER = {"interviewing": "scouting", "scouting": "done"}  # where a finished phase leads
COUNTER = {"interviewing": "interview_calls", "scouting": "scout_calls"}  # its call budget


class Pending(NamedTuple):
    question_id: str
    question: str


class State(NamedTuple):
    phase: str
    started: EngagementStarted
    pending: Pending | None
    transcript: tuple[tuple[str, str], ...]  # (question, answer)
    questions_asked: int
    charges: int  # model_call_charged events of this phase, aborted or not: the budget's count
    outcomes: int  # accepted proposals plus rejections of this phase: the `n` of the step ID
    rejections: int  # malformed rejections in a row
    aborts: int  # model_call_aborted events in the current step: the `k` of the call
    open_call: bool  # the current call is charged and has no outcome yet
    reason: str | None  # of the phase_done or the stop that closed the engagement
    seen: frozenset[str] = frozenset()  # raw locators some tool call returned
    tool_calls: tuple[ToolCalled, ...] = ()
    findings: FindingsReported | None = None
    last_rejection: str | None = None  # the code of the last outcome, if it was a rejection


def step_id(actor: str, phase: str, n: int) -> str:
    return f"{actor}:{phase}:{n}"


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
    if state.findings is not None and kind != "phase_done":  # only the phase's end follows
        raise _fail()
    stage = "interviewing" if state.phase == "awaiting_answer" else state.phase
    step = step_id(PROPOSER[stage], stage, state.outcomes)
    budget = state.started.budget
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
            refused = payload.code != "proposal_malformed"  # a rule said no: not a malformed one
            ok = state.open_call and event_id == f"{step}:rejected"
            ok = ok and (stage == "scouting" or not refused)
            if payload.code == "tool_budget_exhausted":
                ok = ok and len(state.tool_calls) >= budget.tool_calls
            streak = 0 if refused else state.rejections + 1
            return _next(state, rejections=streak, last_rejection=payload.code) if ok else _bad()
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
        case "tool_called":
            made = len(state.tool_calls)
            ok = (
                state.open_call
                and event_id == f"{step}:proposal"
                and payload.tool_id == f"t{made + 1}"
                and made < budget.tool_calls
                and (payload.tool != "read_block" or payload.argument in state.seen)
            )
            if not ok:
                return _bad()
            return _next(
                state,
                tool_calls=(*state.tool_calls, payload),
                seen=state.seen | frozenset(payload.returned),
            )
        case "findings_reported":
            searches = {c.tool_id for c in state.tool_calls if c.tool == "search"}
            ok = state.open_call and event_id == f"{step}:proposal"
            ok = ok and all(
                set(f.locators) <= state.seen and set(f.searches) <= searches
                for f in payload.findings
            )
            return _next(state, findings=payload) if ok else _bad()
        case "phase_done":
            if payload.phase != stage:
                return _bad()
            if actor != "engine":  # the interviewer says `done`, in place of a question
                ok = state.open_call and payload.reason == "interviewer_done"
                ok = ok and event_id == f"{step}:proposal"
            elif stage == "interviewing":
                ok = not state.open_call and payload.reason == "questions_exhausted"
                ok = ok and event_id == "interviewing:done"
            else:  # the engine closes scouting once the report is in
                ok = not state.open_call and state.findings is not None
                ok = ok and payload.reason == "scout_reported" and event_id == "scouting:done"
            return _advance(state, payload) if ok else _bad()
        case _:  # only engagement_stopped is left: ALLOWED already rejected engagement_started
            if kind != "engagement_stopped" or event_id != "engagement:stopped":
                return _bad()
            counter = COUNTER[stage] if payload.reason == "budget_exhausted" else None
            if payload.counter != counter:
                return _bad()
            return state._replace(phase="stopped", reason=payload.reason, open_call=False)


def _bad() -> Any:
    raise _fail()


def _next(state: State, **change: Any) -> State:
    """A terminal outcome of the open call: the step moves on. An accepted proposal clears
    `last_rejection`; a rejection sets it, and resets or extends the malformed streak."""
    change.setdefault("rejections", 0)
    change.setdefault("last_rejection", None)
    outcomes = state.outcomes + (1 if state.open_call else 0)
    return state._replace(outcomes=outcomes, open_call=False, aborts=0, **change)


def _advance(state: State, done: PhaseDone) -> State:
    """The end of a phase: the next one starts with its own counts, so its steps begin at 0."""
    phase = AFTER[done.phase]
    return state._replace(
        phase=phase,
        charges=0,
        outcomes=0,
        rejections=0,
        aborts=0,
        open_call=False,
        last_rejection=None,
        reason=done.reason if phase == "done" else None,
    )


class Coverage(BaseModel):
    """What the scout covered, counted by code from the fold and the index."""

    model_config = STRICT

    documents: NonNegativeInt
    blocks: NonNegativeInt
    documents_seen: NonNegativeInt
    blocks_seen: NonNegativeInt
    blocks_cited: NonNegativeInt
    tool_calls: NonNegativeInt
    searches: NonNegativeInt
    empty_searches: NonNegativeInt
    reads: NonNegativeInt


class ReportFinding(BaseModel):
    """A finding with its report ID (`f1`, `f2`, ...) and raw locators. Its claim is model text."""

    model_config = STRICT

    id: str
    finding: Finding


class DataReport(BaseModel):
    """Not a payload: a pure function of the fold and the index (`engine.data_report`)."""

    model_config = STRICT

    coverage: Coverage
    findings: list[ReportFinding]
