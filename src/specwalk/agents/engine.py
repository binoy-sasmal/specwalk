"""The engagement loop (ADR 0050, ADR 0052): a plain state machine over the event log.

`start` records the request; `run` is both the first run and every resume. Each pass folds the
log, takes one step and appends what happened, so a crash at any point repeats at most the step
it died in. The stakeholder is a callback: this module has no terminal of its own."""

import hashlib
from collections.abc import Callable
from typing import NamedTuple

from specwalk.agents import fingerprint
from specwalk.agents.errors import AgentAborted, AgentRefused, Reason, validated
from specwalk.agents.gateway import (
    BUDGET_EXHAUSTED,
    NO_OUTPUT,
    Gateway,
    Proposed,
    Rejected,
    record,
)
from specwalk.agents.interviewer import Proposal, View, messages
from specwalk.agents.log import Actor, Log, new_engagement_id, open_log
from specwalk.agents.state import (
    CLOSED,
    MALFORMED_LIMIT,
    REQUEST_MAX,
    AnswerRecorded,
    Budget,
    EngagementStarted,
    EngagementStopped,
    PhaseDone,
    ProposalRejected,
    QuestionAsked,
    State,
    fold,
    step_id,
)

type Ask = Callable[[int, int, str], str]  # (question number, of how many, the question) -> answer
RESPONDENT = "terminal"


class Result(NamedTuple):
    phase: str  # done or stopped
    reason: str | None
    questions: int


def start(gateway: Gateway, request: str, budget: Budget | None = None) -> str:
    """A new engagement holding `request`; returns its handle. Nothing is created if the
    request is blank or over the cap."""
    if not request.strip():
        raise AgentRefused(Reason.REQUEST_EMPTY)
    if len(request) > REQUEST_MAX:
        raise AgentRefused(Reason.REQUEST_TOO_LARGE)
    started = EngagementStarted(  # built first: a failed start leaves its folder behind
        request=request,
        request_sha256=hashlib.sha256(request.encode("utf-8", "surrogatepass")).hexdigest(),
        budget=budget or Budget(),
        malformed_limit=MALFORMED_LIMIT,
        fingerprint=fingerprint.current(gateway.bindings()),
    )
    engagement_id = new_engagement_id()
    log = open_log(engagement_id, "rwc")
    try:
        record(log, "engagement:started", Actor.ENGINE, "engagement_started", started)
    finally:
        log.close()
    return engagement_id


def run(gateway: Gateway, engagement_id: str, ask: Ask) -> Result:
    """Run or resume an engagement until it is done or stopped. A closed one is refused."""
    log = open_log(engagement_id, "rw")
    try:
        state = fold(log.events())
        if state.phase in CLOSED:
            raise AgentRefused(Reason.ENGAGEMENT_CLOSED)
        fingerprint.check(state.started.fingerprint, fingerprint.current(gateway.bindings()))
        while state.phase not in CLOSED:
            STEPS[state.phase](gateway, log, state, ask)
            state = fold(log.events())
        return Result(state.phase, state.reason, state.questions_asked)
    finally:
        log.close()


def _stop(log: Log, reason: str, counter: str | None = None) -> None:
    stopped = EngagementStopped.model_validate({"reason": reason, "counter": counter})
    record(log, "engagement:stopped", Actor.ENGINE, "engagement_stopped", stopped)


def _interview(gateway: Gateway, log: Log, state: State, ask: Ask) -> None:
    budget = state.started.budget
    if state.pending is not None:  # shown again from the log after a crash: no model call
        text = ask(state.questions_asked, budget.stakeholder_questions, state.pending.question)
        data = {"question_id": state.pending.question_id, "text": text}
        answer = validated(AnswerRecorded, data, Reason.ANSWER_MALFORMED, error=AgentAborted)
        event_id = f"{answer.question_id}:answer"
        record(log, event_id, Actor.STAKEHOLDER, "answer_recorded", answer, RESPONDENT)
        return
    if state.rejections >= state.started.malformed_limit:
        return _stop(log, "malformed_limit")
    if state.questions_asked >= budget.stakeholder_questions:  # a normal end, not a stop
        done = PhaseDone(phase="interviewing", reason="questions_exhausted")
        record(log, "interviewing:done", Actor.ENGINE, "phase_done", done)
        return
    step = step_id(state.outcomes)
    view = View(
        request=state.started.request,
        transcript=state.transcript,
        left=budget.stakeholder_questions - state.questions_asked,
        rejections=state.rejections,
    )
    outcome = gateway.propose(
        log, Actor.INTERVIEWER, step, messages(view), Proposal, state, budget.interview_calls
    )
    if outcome == BUDGET_EXHAUSTED:
        _stop(log, "budget_exhausted", "interview_calls")
    elif outcome == NO_OUTPUT:
        _stop(log, "no_output")
    elif isinstance(outcome, Rejected):
        rejected = ProposalRejected.model_validate(
            {
                "code": "proposal_malformed",
                "detail": outcome.detail,
                "output_sha256": outcome.output_sha256,
            }  # fmt: skip
        )
        record(log, f"{step}:rejected", Actor.INTERVIEWER, "proposal_rejected", rejected)
    elif isinstance(outcome, Proposed):
        proposal = outcome.proposal
        if proposal.action == "ask":
            asked = QuestionAsked(
                question_id=f"q{state.questions_asked + 1}",
                question=proposal.question,
                output_sha256=outcome.output_sha256,
            )
            record(log, f"{step}:proposal", Actor.INTERVIEWER, "question_asked", asked)
        else:
            done = PhaseDone(phase="interviewing", reason="interviewer_done")
            record(log, f"{step}:proposal", Actor.INTERVIEWER, "phase_done", done)


STEPS = {"interviewing": _interview, "awaiting_answer": _interview}  # T2 to T4 add theirs
