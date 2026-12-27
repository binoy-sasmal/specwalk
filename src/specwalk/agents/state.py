"""The engagement's payloads and its state, a pure fold of the event log (ADR 0050, 0052, 0054,
0055, 0056, 0058).

`fold` takes events as plain objects with `seq`, `base_seq`, `respondent_id`, `actor`, `kind`,
`payload` and `event_id`, so this module needs no log. It fails closed: a payload that breaks its
model, an event the phase doesn't allow, a broken sequence, base or respondent, a call or a stop
the engine would not have made, a broken ID or step sequence, a citation no earlier tool call
made, or an empty log is `event_malformed:<detail>`. The fold has no corpus: that a logged
locator exists in the index, and that its result is the one logged, is the engine's replay check.

The fold is size-blind: it does not judge the size of a prompt or what a prompt showed. That a
logged charge fitted its cap, that a logged `prompt_too_large` stop did not, that a logged search
repeated none its prompt showed, and that a draft cites only the findings its prompt showed are
the engine's resume checks (ADR 0059, audit A14 and A16; ADR 0075), which rebuild the prompt. In
`src` only the engine calls `fold`; any other reader gets no such check."""

import hashlib
import re
from collections.abc import Iterable
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    NonNegativeInt,
    PositiveInt,
    field_validator,
    model_validator,
)

from specwalk.agents.errors import (
    DETAILS,
    STRICT,
    AgentAborted,
    Question,
    Reason,
    Topic,
    validated,
)
from specwalk.rag import config
from specwalk.rag.config import RagConfig

MALFORMED_LIMIT = 3  # model outputs in a row that fail their schema
# the owner's two inputs, cut so that prompts fit their caps (ADR 0058; ADR 0052 had 2000 and
# 16 000). A long scout history can still pass its cap: ADR 0082, B05
ANSWER_MAX = 500
REQUEST_MAX = 2_000
RESPONDENT = "terminal"  # who types an answer (ADR 0052, owner decision O7)
# the scout's caps: scout.py and scout_tools.py hold the same numbers, and tests hold them equal
LOCATOR_MAX = 1000
QUERY_MAX = 200
CLAIM_MAX = 300
FINDINGS_MAX = 20
CITES_MAX = 5
HITS_MAX = 5  # a search returns at most scout_tools.SCOUT_CONFIG.retrieval_top_k blocks
# the spec's caps: spec_writer.py holds the same numbers, and tests hold them equal
GOAL_MAX = 600
REQUIREMENT_MAX = 300
REQUIREMENTS_MAX = 10
OPEN_QUESTION_MAX = 300
OPEN_QUESTIONS_MAX = 10
INTERVIEWER, SCOUT, EXPERIMENT, GENERATOR = "interviewer", "scout", "experiment", "generator"
_ID = Annotated[str, Field(min_length=1, max_length=120)]
_Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
_Locator = Annotated[str, Field(min_length=1, max_length=LOCATOR_MAX)]
_ToolId = Annotated[str, Field(pattern=r"^t[1-9][0-9]{0,3}$")]
_QuestionId = Annotated[str, Field(pattern=r"^demo-q[0-9]{2}$")]  # `diagnostics.DemoQuestion.id`


class Budget(BaseModel):
    """Counts only (ADR 0050); T4 adds its counters."""

    model_config = STRICT

    interview_calls: PositiveInt = 12
    stakeholder_questions: PositiveInt = 8
    scout_calls: PositiveInt = 12
    tool_calls: PositiveInt = 8
    experiment_calls: PositiveInt = 3
    spec_calls: PositiveInt = 4


class EngagementStarted(BaseModel):
    model_config = STRICT

    request: str
    request_sha256: _Hash
    budget: Budget
    malformed_limit: PositiveInt
    fingerprint: dict[str, Any]

    @model_validator(mode="after")
    def _request(self) -> "EngagementStarted":
        """The request the engine gated, and the hash it recorded (the same helper)."""
        ok = bool(self.request.strip()) and len(self.request) <= REQUEST_MAX
        if not ok or self.request_sha256 != request_sha256(self.request):
            raise ValueError("the request breaks its own gate or its hash")
        return self


class ModelCallCharged(BaseModel):
    model_config = STRICT

    step_id: _ID
    k: Annotated[int, Field(ge=0)]


# Every `llm.base.Reason` value, plus "unexpected": the codes a model call can end in. `state`
# may not import `llm`, so a test holds this equal to them; a new `llm` reason needs an edit here.
CALL_ABORT_CODES = frozenset(
    {
        "registry_unreadable",
        "registry_malformed",
        "registry_invalid",
        "role_unmapped",
        "role_not_generator",
        "generator_cutoff_missing",
        "generator_contaminated",
        "provider_key_missing",
        "provider_key_malformed",
        "provider_url_refused",
        "provider_transport_failed",
        "provider_request_rejected",
        "provider_rate_limited",
        "provider_response_too_large",
        "provider_response_malformed",
        "arms_not_one_difference",
        "questions_empty",
        "question_malformed",
        "case_id_duplicate",
        "terminal_results_mismatch",
        "unexpected",
    }
)


class ModelCallAborted(BaseModel):
    model_config = STRICT

    step_id: _ID
    k: Annotated[int, Field(ge=0)]
    code: str  # one of CALL_ABORT_CODES

    @field_validator("code")
    @classmethod
    def _closed(cls, value: str) -> str:
        if value not in CALL_ABORT_CODES:
            raise ValueError("not a model-call abort code")
        return value


class QuestionAsked(BaseModel):
    model_config = STRICT

    question_id: _ID
    question: Question  # the interviewer's rule, one definition (ADR 0059, audit A14)
    topic: Topic  # the interviewer's own label, not checked (ADR 0081)
    output_sha256: _Hash


# the details each rejection code takes: the closed map of ADR 0055 (a code absent here takes none)
REJECTION_DETAILS: dict[str, frozenset[str]] = {
    "proposal_malformed": DETAILS[Reason.PROPOSAL_MALFORMED],
    "experiment_invalid": DETAILS[Reason.EXPERIMENT_INVALID],
}  # `finding_unknown` and `answer_unknown` take none (ADR 0056, ADR 0078)
# the rejection codes each phase can record: only a schema failure is a *malformed* output; the
# others are a rule saying no to a valid proposal
REJECTIONS = {
    "interviewing": frozenset({"proposal_malformed"}),
    "scouting": frozenset(
        {"proposal_malformed", "provenance_unseen", "tool_budget_exhausted", "search_repeated"}
    ),
    "experimenting": frozenset(
        {"proposal_malformed", "intervention_unsupported", "experiment_invalid"}
    ),
    "specifying": frozenset({"proposal_malformed", "finding_unknown", "answer_unknown"}),
}


class ProposalRejected(BaseModel):
    """The raw output is never stored, only its hash. A detail goes with the codes that have a
    closed set, and with nothing else."""

    model_config = STRICT

    code: Literal[
        "proposal_malformed",
        "provenance_unseen",
        "tool_budget_exhausted",
        "search_repeated",
        "intervention_unsupported",
        "experiment_invalid",
        "finding_unknown",
        "answer_unknown",
    ]
    detail: (
        Literal[
            "not_json",
            "unknown_field",
            "missing_field",
            "invalid_value",
            "not_a_rise",
            "out_of_range",
            "not_one_difference",
            "unfinished",
            "refused_output",
        ]
        | None
    ) = None
    output_sha256: _Hash

    @model_validator(mode="after")
    def _detail(self) -> "ProposalRejected":
        allowed = REJECTION_DETAILS.get(self.code)
        if (allowed is None) != (self.detail is None) or (
            allowed is not None and self.detail not in allowed
        ):
            raise ValueError("a code takes one of its own details, or none")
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


def request_sha256(request: str) -> str:
    """The one way a request is hashed: the engine records it, the fold checks it."""
    return hashlib.sha256(request.encode("utf-8", "surrogatepass")).hexdigest()


def _control(text: str) -> bool:
    return any(c < " " or "\x7f" <= c <= "\x9f" or ord(c) in (0x2028, 0x2029) for c in text)


class ToolCalled(BaseModel):
    """One tool call and what it returned. `argument` is None, the query, or the RAW locator of
    a `read_block`; `returned` holds raw locators only, never block text, and `result_sha256`
    binds the call to the text the tool gave (ADR 0058)."""

    model_config = STRICT

    tool_id: _ToolId
    tool: Literal["list_documents", "search", "read_block"]
    argument: _Locator | None
    returned: Annotated[list[_Locator], Field(max_length=HITS_MAX)]
    output_sha256: _Hash  # of the model's output that asked for the call
    result_sha256: _Hash  # of the tool's result (`engine._result_sha256`): replay checks it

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


_Verdict = Literal["improved", "unchanged", "worse"]


def verdict(baseline: int, candidate: int) -> _Verdict:
    return "improved" if candidate > baseline else "unchanged" if candidate == baseline else "worse"


class Measured(BaseModel):
    """One configuration's measurement: counts, the IDs of the questions that hit and a
    fingerprint, never a question, a heading or a chunk. The rate is hits over total, kept as two
    integers. That an ID is in the question file, and that the IDs are in the file's order, the
    fold can't tell: only the engine's re-measure can (ADR 0061, ADR 0076)."""

    model_config = STRICT

    config: RagConfig
    hits: NonNegativeInt
    total: PositiveInt
    fingerprint: _Hash
    hit_ids: list[_QuestionId]  # a list: STRICT reads a JSON list as no tuple

    @model_validator(mode="after")
    def _within(self) -> "Measured":
        if self.hits > self.total:
            raise ValueError("more hits than questions")
        if not len(self.hit_ids) == len(set(self.hit_ids)) == self.hits:
            raise ValueError("the IDs are one for each hit")
        return self


class Paired(NamedTuple):
    """The questions of two measurements over one question set, paired by ID."""

    both: int
    gained: list[str]  # hit by the candidate only
    lost: list[str]  # hit by the baseline only
    neither: int


def paired(base: Measured, candidate: Measured) -> Paired:
    """One helper for the fold, the renderer and the console, so they can't drift."""
    before, after = base.hit_ids, candidate.hit_ids
    gained = [i for i in after if i not in before]
    lost = [i for i in before if i not in after]
    return Paired(len(before) - len(lost), gained, lost, base.total - len(before) - len(gained))


class ExperimentProposed(BaseModel):
    """The one change the experiment role proposed; code has checked it against the catalogue."""

    model_config = STRICT

    intervention: Literal["larger_top_k", "reweight_fusion"]
    value: int | float
    output_sha256: _Hash

    @model_validator(mode="after")
    def _shape(self) -> "ExperimentProposed":
        if self.intervention == "larger_top_k" and type(self.value) is not int:
            raise ValueError("a top-k is a whole number")
        return self


class ExperimentMeasured(BaseModel):
    model_config = STRICT

    candidate: Measured
    verdict: _Verdict


# Model prose in a spec (the goal, a requirement, an open question): one non-blank line, and
# no number. An ASCII digit is allowed only in a run that starts right after an ASCII letter or
# `_` (`OAuth2`, `base64`, `v2`); any other digit, and any non-ASCII character that `isnumeric`
# calls a number, is refused. A limit, not a proof (ADR 0058, audit A10): `p99%` and `OAuth2` pass,
# and a scout claim has no such rule, so a number in model text is never "written by code";
# `spec_md` labels the model's sections and says so. `spec_writer.py` holds the same check.
_DIGIT_RUN = re.compile(r"(?<![A-Za-z_0-9])[0-9]")


def has_number(text: str) -> bool:
    return bool(_DIGIT_RUN.search(text)) or any(not c.isascii() and c.isnumeric() for c in text)


def _prose(text: str) -> str:
    if not text.strip() or _control(text) or has_number(text):
        raise ValueError("prose is one non-blank line with no number")
    return text


def _distinct(items: list[str]) -> list[str]:
    if len(set(items)) != len(items):
        raise ValueError("duplicate")
    return items


_Prose = Annotated[str, AfterValidator(_prose)]
_FindingId = Annotated[str, Field(pattern=r"^f[1-9][0-9]?$")]
_Source = Annotated[str, Field(pattern=r"^(request|q[1-9][0-9]?)$")]


class Requirement(BaseModel):
    """One requirement of a spec draft: model prose, the finding IDs it rests on and where the
    stakeholder stated it, if anywhere. `spec_writer.Requirement` is the same shape."""

    model_config = STRICT

    text: Annotated[_Prose, Field(min_length=1, max_length=REQUIREMENT_MAX)]
    findings: Annotated[list[_FindingId], Field(max_length=CITES_MAX), AfterValidator(_distinct)]
    stated_in: Annotated[list[_Source], Field(max_length=CITES_MAX), AfterValidator(_distinct)]


class SpecDrafted(BaseModel):
    """The spec's narrative as the generator wrote it. The numbers, locators and the rest of the
    document are code's (`spec_md`)."""

    model_config = STRICT

    goal: Annotated[_Prose, Field(min_length=1, max_length=GOAL_MAX)]
    requirements: Annotated[list[Requirement], Field(min_length=1, max_length=REQUIREMENTS_MAX)]
    open_questions: Annotated[
        list[Annotated[_Prose, Field(min_length=1, max_length=OPEN_QUESTION_MAX)]],
        Field(max_length=OPEN_QUESTIONS_MAX),
    ]
    output_sha256: _Hash


class SpecWritten(BaseModel):
    """`spec.md` is on disk: its name, the SHA-256 of its bytes and their count."""

    model_config = STRICT

    name: Literal["spec.md"]
    sha256: _Hash
    size: PositiveInt


class PhaseDone(BaseModel):
    model_config = STRICT

    phase: Literal["interviewing", "scouting"]  # `experiment_measured` and `spec_written` close
    reason: Literal["questions_exhausted", "interviewer_done", "scout_reported"]  # the later two


class EngagementStopped(BaseModel):
    model_config = STRICT

    reason: Literal["budget_exhausted", "malformed_limit", "no_output", "prompt_too_large"]
    counter: Literal["interview_calls", "scout_calls", "experiment_calls", "spec_calls"] | None = (
        None
    )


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
    "baseline_measured": Measured,
    "experiment_proposed": ExperimentProposed,
    "experiment_measured": ExperimentMeasured,
    "spec_drafted": SpecDrafted,
    "spec_written": SpecWritten,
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
    "experimenting": frozenset(
        {
            (EXPERIMENT, "model_call_charged"),
            (EXPERIMENT, "model_call_aborted"),
            (EXPERIMENT, "proposal_rejected"),
            (EXPERIMENT, "experiment_proposed"),
            ("engine", "baseline_measured"),
            ("engine", "experiment_measured"),
            ("engine", "engagement_stopped"),
        }
    ),
    "specifying": frozenset(
        {
            (GENERATOR, "model_call_charged"),
            (GENERATOR, "model_call_aborted"),
            (GENERATOR, "proposal_rejected"),
            (GENERATOR, "spec_drafted"),
            ("engine", "spec_written"),
            ("engine", "engagement_stopped"),
        }
    ),
    "done": frozenset(),
    "stopped": frozenset(),
}
CLOSED = ("done", "stopped")
PROPOSER = {
    "interviewing": INTERVIEWER,
    "scouting": SCOUT,
    "experimenting": EXPERIMENT,
    "specifying": GENERATOR,
}
# where a finished phase leads; `spec_written` ends the last one, so it has no row
AFTER = {"interviewing": "scouting", "scouting": "experimenting", "experimenting": "specifying"}
COUNTER = {  # each phase's call budget
    "interviewing": "interview_calls",
    "scouting": "scout_calls",
    "experimenting": "experiment_calls",
    "specifying": "spec_calls",
}


class Pending(NamedTuple):
    question_id: str
    question: str


class State(NamedTuple):
    phase: str
    started: EngagementStarted
    pending: Pending | None
    transcript: tuple[tuple[str, str], ...]  # (question, answer)
    questions_asked: int
    # the budget's count: model_call_charged events of this phase, less those aborted as
    # `provider_rate_limited` (ADR 0082)
    charges: int
    outcomes: int  # accepted proposals plus rejections of this phase: the `n` of the step ID
    rejections: int  # malformed rejections in a row
    aborts: int  # model_call_aborted events in the current step: the `k` of the call
    open_call: bool  # the current call is charged and has no outcome yet
    reason: str | None  # of the phase_done or the stop that closed the engagement
    seen: frozenset[str] = frozenset()  # raw locators some tool call returned
    tool_calls: tuple[ToolCalled, ...] = ()
    findings: FindingsReported | None = None
    last_rejection: str | None = None  # the code of the last outcome, if it was a rejection
    seq: int = 0  # of the last event folded
    baseline: Measured | None = None
    proposed: ExperimentProposed | None = None
    measured: ExperimentMeasured | None = None
    draft: SpecDrafted | None = None
    written: SpecWritten | None = None
    repeats: int = 0  # refused repeated searches: each spent a tool call, none was run
    topics: tuple[Topic, ...] = ()  # one per question asked; `transcript` goes into prompts


def tools_spent(state: State) -> int:
    """Tool calls run, plus refused repeats: what the tool budget counts (ADR 0075)."""
    return len(state.tool_calls) + state.repeats


def step_id(actor: str, phase: str, n: int) -> str:
    return f"{actor}:{phase}:{n}"


def _fail(detail: str = "invalid_value") -> AgentAborted:
    return AgentAborted(Reason.EVENT_MALFORMED, detail)


def _would_call(state: State) -> bool:
    """The engine would reach its model call now, whatever the budget says: no call is open,
    the malformed streak is short, and the phase still wants a proposal. This is the engine's
    own order of checks, written once for the charge and for the stops that follow it."""
    stage = "interviewing" if state.phase == "awaiting_answer" else state.phase
    budget = state.started.budget
    ok = not state.open_call and state.rejections < state.started.malformed_limit
    if stage == "interviewing":
        ok = ok and state.questions_asked < budget.stakeholder_questions
    elif stage == "scouting":  # `_step` rejects any event after the report before this is asked
        ok = ok and state.findings is None
    elif stage == "experimenting":  # the baseline comes first, and one proposal ends the calls
        ok = ok and state.baseline is not None and state.proposed is None
    else:
        ok = ok and state.draft is None
    return ok


def _may_charge(state: State) -> bool:
    """The engine would charge a call now (ADR 0058, audit A01), whatever the size of its prompt:
    the fold is size-blind, and the engine's resume check judges the prompt (ADR 0059)."""
    stage = "interviewing" if state.phase == "awaiting_answer" else state.phase
    limit = getattr(state.started.budget, COUNTER[stage])
    return _would_call(state) and state.charges < limit


def fold(events: Iterable[Any]) -> State:
    """The state after `events`, or `event_malformed:<detail>`. Besides the phase rules, each
    event must carry the next `seq`, a `base_seq` one below it, and its own respondent: the
    terminal for an answer, none for anything else. The log's own check says the same on open;
    the fold doesn't trust it (audit A01). It is size-blind (see the module docstring)."""
    state: State | None = None
    for event in events:
        model = PAYLOADS.get(event.kind)
        if model is None:
            raise _fail()
        payload = validated(model, event.payload, Reason.EVENT_MALFORMED, error=AgentAborted)
        last = 0 if state is None else state.seq
        respondent = RESPONDENT if event.kind == "answer_recorded" else None
        if (event.seq, event.base_seq, event.respondent_id) != (last + 1, last, respondent):
            raise _fail()
        state = _step(state, event, payload)._replace(seq=event.seq)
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
    if state.phase == "scouting" and state.findings is not None and kind != "phase_done":
        raise _fail()  # only the phase's end follows the report
    if state.phase == "specifying" and state.draft is not None and kind != "spec_written":
        raise _fail()  # only the write follows the draft: no stop, no second call
    stage = "interviewing" if state.phase == "awaiting_answer" else state.phase
    step = step_id(PROPOSER[stage], stage, state.outcomes)
    budget = state.started.budget
    n = state.questions_asked
    match kind:
        case "model_call_charged":
            ok = (
                _may_charge(state)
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
            if not ok:
                return _bad()
            # nothing was answered, so the charge comes back; `aborts` still rises, so no call ID
            # is used twice
            charges = state.charges - (payload.code == "provider_rate_limited")
            return state._replace(charges=charges, aborts=state.aborts + 1, open_call=False)
        case "proposal_rejected":
            refused = payload.code != "proposal_malformed"  # a rule said no: not a malformed one
            ok = state.open_call and event_id == f"{step}:rejected"
            ok = ok and payload.code in REJECTIONS[stage]
            if payload.code == "tool_budget_exhausted":
                ok = ok and tools_spent(state) >= budget.tool_calls
            repeats = state.repeats
            if payload.code == "search_repeated":  # which search, and if it showed: the engine's
                ok = ok and tools_spent(state) < budget.tool_calls
                ok = ok and any(c.tool == "search" for c in state.tool_calls)
                repeats += 1
            if not ok:
                return _bad()
            streak = 0 if refused else state.rejections + 1
            return _next(state, rejections=streak, last_rejection=payload.code, repeats=repeats)
        case "question_asked":
            ok = (
                state.open_call
                and event_id == f"{step}:proposal"
                and payload.question_id == f"q{n + 1}"
            )
            if not ok:
                return _bad()
            pending = Pending(payload.question_id, payload.question)
            return _next(
                state,
                phase="awaiting_answer",
                pending=pending,
                questions_asked=n + 1,
                topics=(*state.topics, payload.topic),
            )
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
                and tools_spent(state) < budget.tool_calls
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
        case "baseline_measured":
            ok = state.baseline is None and not state.open_call
            ok = ok and event_id == "experimenting:baseline"
            ok = ok and _recorded(state.started, "dev_questions", "count") == payload.total
            ok = ok and _recorded(state.started, "base_config", "config") == _dump(payload.config)
            return state._replace(baseline=payload) if ok else _bad()
        case "experiment_proposed":
            base = state.baseline
            ok = state.open_call and event_id == f"{step}:proposal" and base is not None
            if ok and base is not None:  # a rise inside the cap; code has checked it, the log shows
                field = config.RUNNABLE[payload.intervention]
                ok = getattr(base.config, field) < payload.value <= config.CAPS[field]
            return _next(state, proposed=payload) if ok else _bad()
        case "experiment_measured":
            base, proposed = state.baseline, state.proposed
            if base is None or proposed is None:
                return _bad()
            ok = not state.open_call and event_id == "experimenting:measured"
            if not (ok and _candidate_fits(base, proposed, payload)):
                return _bad()
            return _advance(state, "experimenting")._replace(measured=payload)
        case "spec_drafted":
            cited = {int(f[1:]) for r in payload.requirements for f in r.findings}
            known = 0 if state.findings is None else len(state.findings.findings)
            sources = {s for r in payload.requirements for s in r.stated_in}
            answers = [int(s[1:]) for s in sources - {"request"}]
            ok = state.open_call and event_id == f"{step}:proposal"
            ok = ok and max(cited, default=0) <= known
            ok = ok and max(answers, default=0) <= len(state.transcript)
            return _next(state, draft=payload) if ok else _bad()
        case "spec_written":
            ok = state.draft is not None and not state.open_call
            ok = ok and event_id == "specifying:written"
            if not ok:
                return _bad()
            return state._replace(phase="done", written=payload, reason="spec_written")
        case "phase_done":
            if payload.phase != stage:
                return _bad()
            if actor != "engine":  # the interviewer says `done`, in place of a question
                ok = state.open_call and payload.reason == "interviewer_done"
                ok = ok and event_id == f"{step}:proposal"
            elif stage == "interviewing":
                ok = not state.open_call and payload.reason == "questions_exhausted"
                ok = ok and event_id == "interviewing:done"
                ok = ok and state.questions_asked >= budget.stakeholder_questions
            else:  # the engine closes scouting once the report is in
                ok = not state.open_call and state.findings is not None
                ok = ok and payload.reason == "scout_reported" and event_id == "scouting:done"
            return _advance(state, payload.phase) if ok else _bad()
        case _:  # only engagement_stopped is left: ALLOWED already rejected engagement_started
            if kind != "engagement_stopped" or event_id != "engagement:stopped":
                return _bad()
            counter = COUNTER[stage] if payload.reason == "budget_exhausted" else None
            spent = state.charges >= getattr(budget, COUNTER[stage])
            allowed = {  # each stop only where the engine would have made it
                "budget_exhausted": _would_call(state) and spent,
                "malformed_limit": not state.open_call
                and state.rejections >= state.started.malformed_limit,
                "no_output": state.open_call,
                "prompt_too_large": _may_charge(state),
            }[payload.reason]
            if payload.counter != counter or not allowed:
                return _bad()
            return state._replace(phase="stopped", reason=payload.reason, open_call=False)


def _dump(model: BaseModel) -> Any:
    return model.model_dump(mode="json")


def _recorded(started: EngagementStarted, *path: str) -> Any:
    """A value of the recorded fingerprint, or a marker no payload equals when it isn't there."""
    found: Any = started.fingerprint
    for key in path:
        found = found.get(key, _MISSING) if isinstance(found, dict) else _MISSING
    return found


_MISSING = object()


def _candidate_fits(
    base: Measured, proposed: ExperimentProposed, payload: ExperimentMeasured
) -> bool:
    """The candidate is the baseline with the one field the proposal names set to its value, over
    the same questions, and the verdict follows from the hits. The two name no more distinct
    questions than there are, and a larger top-k loses none: its list holds the smaller one."""
    field = config.RUNNABLE[proposed.intervention]
    one, other = _dump(base.config), _dump(payload.candidate.config)
    changed = [key for key in one if one[key] != other[key]]
    moved = paired(base, payload.candidate)
    return (
        moved.neither >= 0
        and not (proposed.intervention == "larger_top_k" and moved.lost)
        and changed == [field]
        and other[field] == proposed.value
        and payload.candidate.total == base.total
        and payload.verdict == verdict(base.hits, payload.candidate.hits)
    )


def _bad() -> Any:
    raise _fail()


def _next(state: State, **change: Any) -> State:
    """A terminal outcome of the open call: the step moves on. An accepted proposal clears
    `last_rejection`; a rejection sets it, and resets or extends the malformed streak."""
    change.setdefault("rejections", 0)
    change.setdefault("last_rejection", None)
    outcomes = state.outcomes + (1 if state.open_call else 0)
    return state._replace(outcomes=outcomes, open_call=False, aborts=0, **change)


def _advance(state: State, finished: str) -> State:
    """The end of a phase: the next one starts with its own counts, so its steps begin at 0."""
    return state._replace(
        phase=AFTER[finished],
        charges=0,
        outcomes=0,
        rejections=0,
        aborts=0,
        open_call=False,
        last_rejection=None,
        reason=None,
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
