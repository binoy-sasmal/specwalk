"""The engagement loop (ADR 0050, 0052, 0054, 0055): a plain state machine over the event log.

`start` records the request; `run` is both the first run and every resume. Each pass folds the
log, takes one step and appends what happened, so a crash at any point repeats at most the step
it died in. The stakeholder is a callback: this module has no terminal of its own.

Scouting runs after the interview, then the retrieval experiment. Models propose and code
decides: the tools run here, the budget is checked here, every locator and search ID a model
names must have been returned or made by an earlier tool call, and a proposed change is checked
against the catalogue before code measures it.

Every resume checks, before any step is taken (ADR 0058, ADR 0059): the fingerprint, read from
the start envelope every log version shares; then the log folds; then the logged tool calls are
replayed through the tools against their recorded digests; then every logged prompt decision is
checked against the prompt rebuilt from the log (a charge fitted its cap, a size stop did not, a
search repeated none its prompt showed, a draft cites only what its prompt showed); then a closed
engagement is refused; and last, before the first step, every recorded measurement is measured
again against the bench (ADR 0061).

A stop writes `stopped.md` from the log, after `engagement_stopped` is recorded (ADR 0080). It is
not an event: a resume of a stopped engagement writes a missing or different file again, after it
has measured the log's numbers again, and then refuses.

`verify` runs the same checks on a log that need not be open, without the closed refusal, and
checks `spec.md`, or a stopped engagement's `stopped.md`, against it (ADR 0073, ADR 0080). It
takes no step, calls no model and writes nothing.

A head is a log's last (seq, hash). `run` returns it, and `verify` given one as a receipt first
checks that the log still holds that event, so a cut or rebuilt log shows (ADR 0074)."""

import hashlib
from collections.abc import Callable
from typing import NamedTuple

from specwalk.agents import experiment, fingerprint, interviewer, scout, spec_md, spec_writer
from specwalk.agents.errors import AgentAborted, AgentRefused, Reason, canonical_json, validated
from specwalk.agents.gateway import (
    BUDGET_EXHAUSTED,
    MAX_PROMPT_CHARS,
    Gateway,
    Proposed,
    Rejected,
    fits,
    record,
)
from specwalk.agents.log import (
    STOPPED_NAME,
    Actor,
    Log,
    LogReader,
    new_engagement_id,
    open_log,
)
from specwalk.agents.scout_tools import ScoutTools, same_search
from specwalk.agents.state import (
    CLOSED,
    MALFORMED_LIMIT,
    REQUEST_MAX,
    RESPONDENT,
    AnswerRecorded,
    Budget,
    Coverage,
    DataReport,
    EngagementStarted,
    EngagementStopped,
    ExperimentMeasured,
    ExperimentProposed,
    Finding,
    FindingsReported,
    Measured,
    PhaseDone,
    ProposalRejected,
    QuestionAsked,
    ReportFinding,
    SpecDrafted,
    SpecWritten,
    State,
    ToolCalled,
    fold,
    paired,
    request_sha256,
    step_id,
    tools_spent,
    verdict,
)
from specwalk.rag import config, diagnostics
from specwalk.rag.config import Corpus

type Ask = Callable[[int, int, str], str]  # (question number, of how many, the question) -> answer


class Result(NamedTuple):
    phase: str  # done or stopped
    reason: str | None
    questions: int
    tool_calls: int = 0
    findings: int = 0
    # (intervention, old value, new value, baseline hits, candidate hits, total, questions
    # gained, questions lost, verdict)
    experiment: tuple[str, int | float, int | float, int, int, int, int, int, str] | None = None
    spec_sha256: str | None = None  # of the bytes of `runs/<id>/spec.md`
    head_seq: int = 0  # the last event's seq and hash: what a receipt names (ADR 0074)
    head_hash: str = ""
    stopped_sha256: str | None = None  # of `runs/<id>/stopped.md`


class Verified(NamedTuple):
    phase: str
    events: int
    head_seq: int
    head_hash: str
    measured: int  # measurements made again: 0, 1 (the baseline) or 2
    spec_sha256: str | None  # None: the log records no spec
    stopped_sha256: str | None = None  # None: the engagement did not stop


def check_request(request: str) -> None:
    """The request gate, also run by the CLI before it loads the embedder."""
    if not request.strip():
        raise AgentRefused(Reason.REQUEST_EMPTY)
    if len(request) > REQUEST_MAX:
        raise AgentRefused(Reason.REQUEST_TOO_LARGE)


def start(
    gateway: Gateway,
    request: str,
    budget: Budget | None = None,
    *,
    corpus: Corpus,
    bench: diagnostics.Bench,
) -> str:
    """A new engagement holding `request`; returns its handle. Nothing is created if the
    request is blank or over the cap, or the corpus can't be indexed."""
    check_request(request)
    tools = ScoutTools.build(corpus)
    started = EngagementStarted(  # built first: a failed start leaves its folder behind
        request=request,
        request_sha256=request_sha256(request),
        budget=budget or Budget(),
        malformed_limit=MALFORMED_LIMIT,
        fingerprint=fingerprint.current(gateway.bindings(), tools, bench),
    )
    engagement_id = new_engagement_id()
    first = ("engagement:started", Actor.ENGINE, "engagement_started", started)
    # one transaction with the schema: an interrupt leaves no handle without its first event
    open_log(engagement_id, "rwc", first=first).close()
    return engagement_id


def run(
    gateway: Gateway, engagement_id: str, ask: Ask, *, corpus: Corpus, bench: diagnostics.Bench
) -> Result:
    """Run or resume an engagement until it is done or stopped. A closed one is refused, after
    the log passes the checks of ADR 0059: a `prompt_too_large` stop is always terminal, so its
    check could never run if the refusal came first. The measurements are measured again for an
    engagement that will take a step (ADR 0061), and for a stopped one whose `stopped.md` has to
    be written again, before the write (ADR 0080): no other closed one has anything to guard."""
    log = open_log(engagement_id, "rw")
    try:
        events = log.events()
        state, tools = _check_log(gateway, events, corpus, bench)
        if state.phase in CLOSED:
            # a stop whose file was lost or changed: written again, from numbers measured again
            if state.phase == "stopped" and _check_stopped(log, events, tools)[1] is not None:
                _check_measurements(state, bench)
                _write_stopped(log, events, tools)
            raise AgentRefused(Reason.ENGAGEMENT_CLOSED)
        _check_measurements(state, bench)
        while state.phase not in CLOSED:
            STEPS[state.phase](gateway, log, state, ask, tools, bench)
            events = log.events()
            state = fold(events)
        found = 0 if state.findings is None else len(state.findings.findings)
        stopped = _write_stopped(log, events, tools) if state.phase == "stopped" else None
        return Result(
            state.phase,
            state.reason,
            state.questions_asked,
            len(state.tool_calls),
            found,
            _experiment_line(state),
            None if state.written is None else state.written.sha256,
            events[-1].seq,
            events[-1].hash,
            stopped,
        )
    finally:
        log.close()


def verify(
    gateway: Gateway,
    engagement_id: str,
    *,
    corpus: Corpus,
    bench: diagnostics.Bench,
    receipt: tuple[int, str] | None = None,
) -> Verified:
    """Check an engagement in any phase, offline, and write nothing (ADR 0073): the receipt if one
    is given, then the checks a resume runs, then `spec.md` or `stopped.md`, then the
    measurements. The files come before the measurements because they are cheap: an edited one
    fails without waiting for the corpus to be embedded.

    `receipt` is a head taken earlier: the log must still hold that event (ADR 0074). It comes
    first, so a cut log says so even under a changed fingerprint. Membership, not an index: an
    empty log is shorter than any receipt, and seq 0 must not read the last event."""
    log = open_log(engagement_id, "ro")
    try:
        events = log.events()
        if receipt is not None and receipt not in [(e.seq, e.hash) for e in events]:
            raise AgentAborted(Reason.EVENT_LOG_CORRUPT, "head")
        state, tools = _check_log(gateway, events, corpus, bench)  # an empty log aborts here
        if state.written is not None:
            _check_spec(log, events, state, tools)
        stopped = None
        if state.phase == "stopped":
            stopped, unbound = _check_stopped(log, events, tools)
            if unbound is not None:
                raise AgentAborted(Reason.STOPPED_FILE_UNBOUND, unbound)
        measured = _check_measurements(state, bench)
        head = events[-1]
        spec = None if state.written is None else state.written.sha256
        return Verified(state.phase, len(events), head.seq, head.hash, measured, spec, stopped)
    finally:
        log.close()


def _check_log(
    gateway: Gateway, events: list, corpus: Corpus, bench: diagnostics.Bench
) -> tuple[State, ScoutTools]:
    """The checks a resume and a verification share, in ADR 0061's order: the fingerprint, the
    fold, the tool replay and the logged prompt decisions."""
    tools = ScoutTools.build(corpus)  # once: the tools are pure, and keep their results
    current = fingerprint.current(gateway.bindings(), tools, bench)
    # the raw envelope, before any payload model: a log from older code reports its mismatch
    fingerprint.check(_recorded_fingerprint(events), current)
    state = fold(events)
    for call in state.tool_calls:  # in any phase: nothing rests on a result that changed
        _replay(call, tools)
    _check_decisions(events, tools)
    return state, tools


def _spec_text(engagement_id: str, events: list, state: State, tools: ScoutTools) -> str:
    """`spec.md` from the log alone, for the write and for the re-render. The findings the
    generator was shown are rebuilt from the log before the accepted draft: the state after it
    has lost the retry note, which takes prompt space."""
    at = next(i for i, event in enumerate(events) if event.kind == "spec_drafted")
    _, _, shown = _prompt(fold(events[:at]), tools)
    return spec_md.render(engagement_id, state, data_report(state, tools), shown)


def _stopped_text(engagement_id: str, events: list, tools: ScoutTools) -> str:
    """`stopped.md` from the log alone. The stop is the last event, since nothing follows one, and
    the state before it still has its phase."""
    state = fold(events[:-1])
    reason = events[-1].payload["reason"]
    return spec_md.render_stopped(engagement_id, state, data_report(state, tools), reason)


def _write_stopped(log: Log, events: list, tools: ScoutTools) -> str:
    """Write `stopped.md`, over whatever is there, and return the SHA-256 of its bytes."""
    text = _stopped_text(log.engagement_id, events, tools)
    return log.write_spec(text, STOPPED_NAME)[0]


def _check_stopped(log: LogReader, events: list, tools: ScoutTools) -> tuple[str, str | None]:
    """The SHA-256 of what the log renders `stopped.md` to, and how the file on disk differs:
    None, `missing` (absent or unreadable) or `differs`. No hash of it is logged."""
    text = _stopped_text(log.engagement_id, events, tools)
    sha = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    on_disk = log.spec_sha256(STOPPED_NAME)
    return sha, None if on_disk == sha else ("missing" if on_disk is None else "differs")


def _check_spec(log: LogReader, events: list, state: State, tools: ScoutTools) -> None:
    """The recorded spec against the log, then the file against the record (ADR 0073). The
    re-render reads neither `phase`, `reason` nor `written` from the final state, and rebuilds
    what was shown from the log as the write did, so it renders as the write did."""
    assert state.written is not None
    text = _spec_text(log.engagement_id, events, state, tools)
    data = text.encode("utf-8", "surrogatepass")  # it can't raise, so a plant ends as a code
    written = (state.written.sha256, state.written.size)
    if (hashlib.sha256(data).hexdigest(), len(data)) != written:
        raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
    on_disk = log.spec_sha256()
    if on_disk != state.written.sha256:
        raise AgentAborted(Reason.SPEC_FILE_UNBOUND, "missing" if on_disk is None else "differs")


def _recorded_fingerprint(events: list) -> dict:
    """The fingerprint the start event recorded, read from the raw envelope every log version
    shares (actor, kind, event ID and `payload["fingerprint"]`), not through the current payload
    models: so an old log reports the mismatch, not `missing_field` (ADR 0059, audit A17). The
    events are chain-verified by `open_log`; anything else wrong with the start is the fold's."""
    first = events[0] if events else None
    envelope = first is not None and (str(first.actor), first.kind, first.event_id) == (
        "engine",
        "engagement_started",
        "engagement:started",
    )
    recorded = first.payload.get("fingerprint") if envelope and first is not None else None
    if not isinstance(recorded, dict):
        raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
    return recorded


def _check_decisions(events: list, tools: ScoutTools) -> None:
    """Every logged prompt decision against the prompt rebuilt from the log before it (ADR 0059,
    audit A14 and A16): a charge only if its prompt fitted the cap, a `prompt_too_large` stop only
    if it did not, a search only if it repeats none its prompt showed (ADR 0075), a draft only if
    it cites findings its prompt showed. The fold is size-blind; this is the check that makes a
    resumed log one the engine could have written."""
    for index, event in enumerate(events):
        stopped = (
            event.kind == "engagement_stopped" and event.payload["reason"] == "prompt_too_large"
        )
        searched = event.kind == "tool_called" and event.payload["tool"] == "search"
        if event.kind not in ("model_call_charged", "spec_drafted") and not (stopped or searched):
            continue
        # shortcut: quadratic prefix folds; the call budgets bound a log to about 150 events, not
        # counting rate-limited calls, which give their charge back and so are not bounded by them
        # (ADR 0082); switch to a states() generator if budgets grow or such aborts pile up
        state = fold(events[:index])
        actor, prompt, shown = _prompt(state, tools)
        if searched:
            ok = not _repeats(event.payload["argument"], state.tool_calls, shown)
        elif event.kind == "model_call_charged":
            ok = fits(actor.value, prompt)
        elif stopped:
            ok = not fits(actor.value, prompt)
        else:
            cited = {
                i for requirement in event.payload["requirements"] for i in requirement["findings"]
            }
            ok = cited <= shown
        if not ok:
            raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")


def _check_measurements(state: State, bench: diagnostics.Bench) -> int:
    """Every recorded measurement against the bench, measured again (ADR 0061, audit A21): the
    fold checks a hit count's bounds, never that it was measured. The configs are the live step's
    own (the bench's baseline, `typed_change` for the candidate); hits, total, the retrieval
    fingerprint, which binds the config, and the IDs that hit, in order, must all agree (ADR 0076),
    or the log is not one the engine wrote
    on this bench. Nothing is sent to a model, and nothing is written. Returns how many
    measurements it compared."""
    base, proposed, measured = state.baseline, state.proposed, state.measured
    if base is None:  # nothing recorded yet: the fold allows no candidate without a baseline
        return 0
    recorded = [(base, bench.baseline)]
    if proposed is not None and measured is not None:
        change = diagnostics.typed_change(base.config, proposed.intervention, proposed.value)
        if change.config is None:  # the log holds a change the rule refuses
            raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
        recorded.append((measured.candidate, change.config))
    for logged, run_config in recorded:
        found = diagnostics.measure(bench, run_config)
        kept = (logged.hits, logged.total, logged.fingerprint, tuple(logged.hit_ids))
        if kept != tuple(found):
            raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
    return len(recorded)


def _prompt(state: State, tools: ScoutTools) -> tuple[Actor, list[dict[str, str]], frozenset[str]]:
    """The next model call of a proposer phase: its actor, its messages and the IDs they show in
    full (the scout: tool IDs; the generator: finding IDs; else none). The one builder for the
    live step and the resume check, so they cannot drift."""
    budget = state.started.budget
    stage = "interviewing" if state.phase == "awaiting_answer" else state.phase
    # a question is model text: one line in every prompt, so it can't forge an answer line
    # (ADR 0082). The log, `spec.md` and `stopped.md` keep it as asked
    transcript = tuple((" ".join(q.split()), a) for q, a in state.transcript)
    if stage == "interviewing":
        view = interviewer.View(
            request=state.started.request,
            transcript=transcript,
            left=budget.stakeholder_questions - state.questions_asked,
            rejections=state.rejections,
        )
        return Actor.INTERVIEWER, interviewer.messages(view), frozenset()
    if stage == "scouting":
        # the last call the budget allows is offered no tool call, so the prompt asks for the
        # report (ADR 0082). Calls made: `charges`, less one if this call is already charged
        last = state.charges - state.open_call >= budget.scout_calls - 1
        seen = scout.View(
            request=state.started.request,
            transcript=transcript,
            results=tuple(_replay(call, tools) for call in state.tool_calls),
            tools_left=0 if last else budget.tool_calls - tools_spent(state),
            rejection=state.last_rejection,
        )
        cap = MAX_PROMPT_CHARS[Actor.SCOUT.value]
        first = len(seen.results) - scout.shown(seen, cap)  # not `[-count:]`: all of them at 0
        ids = frozenset(result.tool_id for result in seen.results[first:])
        return Actor.SCOUT, scout.messages(seen, cap), ids
    if stage == "experimenting":
        base = state.baseline
        if base is None:  # the fold has ruled this out: a call needs the baseline first
            raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
        asked = experiment.View(
            top_k=base.config.retrieval_top_k,
            bm25_weight=base.config.bm25_weight,
            dense_weight=base.config.dense_weight,
            hits=base.hits,
            total=base.total,
            top_k_cap=int(config.CAPS["retrieval_top_k"]),
            bm25_cap=float(config.CAPS["bm25_weight"]),
            rejection=state.last_rejection,
        )
        return Actor.EXPERIMENT, experiment.messages(asked), frozenset()
    report = data_report(state, tools)  # also checks every seen locator against the index
    written = spec_writer.View(
        request=state.started.request,
        transcript=transcript,
        findings=tuple((f.id, f.finding.kind, f.finding.claim) for f in report.findings),
        rejection=state.last_rejection,
    )
    cap = MAX_PROMPT_CHARS[Actor.GENERATOR.value]
    ids = frozenset(ident for ident, _, _ in written.findings[: spec_writer.shown(written, cap)])
    return Actor.GENERATOR, spec_writer.messages(written, cap), ids


def _stop(log: Log, reason: str, counter: str | None = None) -> None:
    stopped = EngagementStopped.model_validate({"reason": reason, "counter": counter})
    record(log, "engagement:stopped", Actor.ENGINE, "engagement_stopped", stopped)


def _reject(log: Log, actor: Actor, step: str, code: str, detail: str | None, sha: str) -> None:
    payload = {"code": code, "detail": detail, "output_sha256": sha}
    rejected = ProposalRejected.model_validate(payload)
    record(log, f"{step}:rejected", actor, "proposal_rejected", rejected)


def _interview(
    gateway: Gateway,
    log: Log,
    state: State,
    ask: Ask,
    tools: ScoutTools,
    bench: diagnostics.Bench,
) -> None:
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
    step = step_id("interviewer", "interviewing", state.outcomes)
    _, prompt, _ = _prompt(state, tools)
    outcome = gateway.propose(
        log,
        Actor.INTERVIEWER,
        step,
        prompt,
        interviewer.Proposal,
        state,
        budget.interview_calls,
    )
    if outcome == BUDGET_EXHAUSTED:
        _stop(log, "budget_exhausted", "interview_calls")
    elif isinstance(outcome, str):  # no_output or prompt_too_large: the fold checks which
        _stop(log, outcome)
    elif isinstance(outcome, Rejected):
        _reject(
            log,
            Actor.INTERVIEWER,
            step,
            "proposal_malformed",
            outcome.detail,
            outcome.output_sha256,
        )
    elif isinstance(outcome, Proposed):
        proposal = outcome.proposal
        if proposal.action == "ask":
            asked = QuestionAsked(
                question_id=f"q{state.questions_asked + 1}",
                question=proposal.question,
                topic=proposal.topic,
                output_sha256=outcome.output_sha256,
            )
            record(log, f"{step}:proposal", Actor.INTERVIEWER, "question_asked", asked)
        else:
            done = PhaseDone(phase="interviewing", reason="interviewer_done")
            record(log, f"{step}:proposal", Actor.INTERVIEWER, "phase_done", done)


def _view(tool_id: str, tool: str, argument: str | None, tools: ScoutTools) -> scout.ToolView:
    """A tool run through the tools, as the prompt shows it. `argument` is None, the query or the
    RAW locator; a locator the index lacks is `event_malformed` (only a stored log can name one)."""
    if tool == "list_documents":
        listing = "\n".join(f"{doc} ({n} blocks)" for doc, n in tools.documents())
        return scout.ToolView(tool_id, tool, None, (("documents", listing),))
    if tool == "search":
        return scout.ToolView(tool_id, tool, argument, tuple(tools.search(argument or "")))
    raw = argument or ""
    return scout.ToolView(tool_id, tool, tools.rendered(raw), (tools.block(raw),))


def _returned(view: scout.ToolView) -> list[str]:
    """The raw locators the call logs as returned: a listing returns none (its one block is
    not a locator)."""
    return [] if view.tool == "list_documents" else [locator for locator, _ in view.blocks]


def _result_sha256(view: scout.ToolView) -> str:
    """The SHA-256 of the canonical JSON of the raw locators and capped texts the tool gave. The
    tool's name and argument are bound by the event, not by this digest (ADR 0058, audit A02)."""
    return hashlib.sha256(canonical_json([[loc, text] for loc, text in view.blocks])).hexdigest()


def _replay(call: ToolCalled, tools: ScoutTools) -> scout.ToolView:
    """A logged tool call run again through the tools. The locators it returns and the digest of
    its result must be the logged ones, else `event_malformed`: the index changed under the log,
    and the model would be shown text the provenance check never approved."""
    view = _view(call.tool_id, call.tool, call.argument, tools)
    if _returned(view) != call.returned or _result_sha256(view) != call.result_sha256:
        raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
    return view


def _scout(
    gateway: Gateway,
    log: Log,
    state: State,
    ask: Ask,
    tools: ScoutTools,
    bench: diagnostics.Bench,
) -> None:
    budget = state.started.budget
    if state.findings is not None:  # the report is in: a normal end
        done = PhaseDone(phase="scouting", reason="scout_reported")
        record(log, "scouting:done", Actor.ENGINE, "phase_done", done)
        return
    if state.rejections >= state.started.malformed_limit:
        return _stop(log, "malformed_limit")
    step = step_id("scout", "scouting", state.outcomes)
    _, prompt, shown = _prompt(state, tools)
    outcome = gateway.propose(
        log, Actor.SCOUT, step, prompt, scout.Proposal, state, budget.scout_calls, scout.TOOLS
    )
    if outcome == BUDGET_EXHAUSTED:
        _stop(log, "budget_exhausted", "scout_calls")
    elif isinstance(outcome, str):  # no_output or prompt_too_large: the fold checks which
        _stop(log, outcome)
    elif isinstance(outcome, Rejected):
        _reject(log, Actor.SCOUT, step, "proposal_malformed", outcome.detail, outcome.output_sha256)
    elif isinstance(outcome, Proposed):
        proposal, sha = outcome.proposal, outcome.output_sha256
        # schema, then the tool budget, then a repeat, then provenance
        refusal = _refusal(proposal, state, tools, shown)
        if refusal is not None:
            _reject(log, Actor.SCOUT, step, *refusal, sha)
        elif proposal.action == "report":
            found = FindingsReported(findings=_findings(proposal, tools), output_sha256=sha)
            record(log, f"{step}:proposal", Actor.SCOUT, "findings_reported", found)
        else:
            call = _tool_call(proposal, state, tools, sha)
            record(log, f"{step}:proposal", Actor.SCOUT, "tool_called", call)


def _repeats(query: str, calls: tuple[ToolCalled, ...], shown: frozenset[str]) -> bool:
    """`query` uses the words of a search whose results the prompt showed (ADR 0075)."""
    return any(
        call.tool == "search" and call.tool_id in shown and same_search(query, call.argument or "")
        for call in calls
    )


def _refusal(
    proposal: scout.Proposal, state: State, tools: ScoutTools, shown: frozenset[str]
) -> tuple[str, str | None] | None:
    """The code and detail a valid proposal is refused with, if any. A report is never refused
    for the tool budget."""
    seen = state.seen
    if proposal.action == "report":
        searches = {c.tool_id for c in state.tool_calls if c.tool == "search"}
        for claim in proposal.findings or []:
            cited = {tools.raw(locator) for locator in claim.locators}
            if None in cited or not cited <= seen or not set(claim.searches) <= searches:
                return "provenance_unseen", None
            if len(cited) != len(claim.locators):
                # one block in two spellings: the repeat `Claim` refuses in one (ADR 0071)
                return "proposal_malformed", "invalid_value"
        return None
    if tools_spent(state) >= state.started.budget.tool_calls:
        return "tool_budget_exhausted", None
    if proposal.action == "search" and _repeats(proposal.query or "", state.tool_calls, shown):
        return "search_repeated", None
    if proposal.action == "read_block" and tools.raw(proposal.locator or "") not in seen:
        return (
            "provenance_unseen",
            None,
        )  # also when the locator maps to nothing: `None` is never seen
    return None


def _findings(proposal: scout.Proposal, tools: ScoutTools) -> list[Finding]:
    """The report's findings with raw locators, which `_refusal` has shown are all seen."""
    return [
        Finding(
            kind=claim.kind,
            claim=claim.claim,
            locators=[tools.raw(locator) or "" for locator in claim.locators],
            searches=list(claim.searches),
        )
        for claim in proposal.findings or []
    ]


def _tool_call(proposal: scout.Proposal, state: State, tools: ScoutTools, sha: str) -> ToolCalled:
    argument: str | None = None
    if proposal.action == "search":
        argument = proposal.query
    elif proposal.action == "read_block":
        argument = tools.raw(proposal.locator or "")  # the RAW form is what the log keeps
    tool_id = f"t{len(state.tool_calls) + 1}"
    view = _view(tool_id, proposal.action, argument, tools)  # the one view replay rebuilds
    call = {
        "tool_id": tool_id,
        "tool": proposal.action,
        "argument": argument,
        "returned": _returned(view),
        "output_sha256": sha,
        "result_sha256": _result_sha256(view),
    }
    # a coded abort, not a bare ValidationError, if a config change let a search outgrow the payload
    return validated(ToolCalled, call, Reason.EVENT_MALFORMED, error=AgentAborted)


def data_report(state: State, tools: ScoutTools) -> DataReport:
    """The scout's coverage and findings, a pure function of the fold and the index. Code counts
    the coverage; the model proposed only the claims and their citations. A document is found
    through the index, never by splitting a locator."""
    documents, blocks = tools.totals()
    reported = [] if state.findings is None else state.findings.findings
    searches = [c for c in state.tool_calls if c.tool == "search"]
    coverage = Coverage(
        documents=documents,
        blocks=blocks,
        documents_seen=len({tools.doc(locator) for locator in state.seen}),
        blocks_seen=len(state.seen),
        blocks_cited=len({locator for f in reported for locator in f.locators}),
        tool_calls=len(state.tool_calls),
        searches=len(searches),
        empty_searches=sum(1 for c in searches if not c.returned),
        reads=sum(1 for c in state.tool_calls if c.tool == "read_block"),
    )
    findings = [ReportFinding(id=f"f{n}", finding=f) for n, f in enumerate(reported, 1)]
    return DataReport(coverage=coverage, findings=findings)


def _measured(run_config: config.RagConfig, found: diagnostics.Measurement) -> Measured:
    return Measured(
        config=run_config,
        hits=found.hits,
        total=found.total,
        fingerprint=found.fingerprint,
        hit_ids=list(found.hit_ids),
    )


def _experiment_line(state: State) -> tuple | None:
    base, proposed, measured = state.baseline, state.proposed, state.measured
    if base is None or proposed is None or measured is None:
        return None
    old = getattr(base.config, config.RUNNABLE[proposed.intervention])
    hits = (base.hits, measured.candidate.hits, base.total)
    moved = paired(base, measured.candidate)
    counts = (len(moved.gained), len(moved.lost))
    return (proposed.intervention, old, proposed.value, *hits, *counts, measured.verdict)


def _experiment(
    gateway: Gateway,
    log: Log,
    state: State,
    ask: Ask,
    tools: ScoutTools,
    bench: diagnostics.Bench,
) -> None:
    """The baseline, then one proposed change, then its measurement. Measuring makes no model
    call, so a Ctrl-C during a long build resumes without one."""
    budget = state.started.budget
    base = state.baseline
    if base is None:
        found = diagnostics.measure(bench, bench.baseline)
        measured = _measured(bench.baseline, found)
        record(log, "experimenting:baseline", Actor.ENGINE, "baseline_measured", measured)
        return
    if state.proposed is not None:
        proposed = state.proposed
        change = diagnostics.typed_change(base.config, proposed.intervention, proposed.value)
        if change.config is None:  # the log holds a change the rule refuses
            raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
        found = diagnostics.measure(bench, change.config)
        done = ExperimentMeasured(
            candidate=_measured(change.config, found), verdict=verdict(base.hits, found.hits)
        )
        record(log, "experimenting:measured", Actor.ENGINE, "experiment_measured", done)
        return
    if state.rejections >= state.started.malformed_limit:
        return _stop(log, "malformed_limit")
    step = step_id("experiment", "experimenting", state.outcomes)
    _, prompt, _ = _prompt(state, tools)
    outcome = gateway.propose(
        log,
        Actor.EXPERIMENT,
        step,
        prompt,
        experiment.Proposal,
        state,
        budget.experiment_calls,
    )
    actor = Actor.EXPERIMENT
    if outcome == BUDGET_EXHAUSTED:
        _stop(log, "budget_exhausted", "experiment_calls")
    elif isinstance(outcome, str):  # no_output or prompt_too_large: the fold checks which
        _stop(log, outcome)
    elif isinstance(outcome, Rejected):
        _reject(log, actor, step, "proposal_malformed", outcome.detail, outcome.output_sha256)
    elif isinstance(outcome, Proposed):
        proposal, sha = outcome.proposal, outcome.output_sha256
        if proposal.intervention not in config.RUNNABLE:  # a valid name that can't run in v0.1
            return _reject(log, actor, step, "intervention_unsupported", None, sha)
        change = diagnostics.typed_change(base.config, proposal.intervention, proposal.value)
        if change.config is None:
            _reject(log, actor, step, "experiment_invalid", change.detail, sha)
        else:
            payload = ExperimentProposed(
                intervention=proposal.intervention, value=proposal.value, output_sha256=sha
            )
            record(log, f"{step}:proposal", actor, "experiment_proposed", payload)


def _specify(
    gateway: Gateway,
    log: Log,
    state: State,
    ask: Ask,
    tools: ScoutTools,
    bench: diagnostics.Bench,
) -> None:
    """The spec's narrative from the generator, then `spec.md` from code. The write follows the
    recorded draft and makes no model call, so a crash at any point resumes without one, and
    writes the same bytes again. A stop here is final, with no spec: `stopped.md` holds what the
    engagement reached (ADR 0080)."""
    if state.draft is not None:
        text = _spec_text(log.engagement_id, log.events(), state, tools)
        sha, size = log.write_spec(text)
        written = SpecWritten(name="spec.md", sha256=sha, size=size)
        record(log, "specifying:written", Actor.ENGINE, "spec_written", written)
        return
    if state.rejections >= state.started.malformed_limit:
        return _stop(log, "malformed_limit")
    step = step_id("generator", "specifying", state.outcomes)
    _, prompt, shown = _prompt(state, tools)
    outcome = gateway.propose(
        log,
        Actor.GENERATOR,
        step,
        prompt,
        spec_writer.Draft,
        state,
        state.started.budget.spec_calls,
    )
    actor = Actor.GENERATOR
    if outcome == BUDGET_EXHAUSTED:
        _stop(log, "budget_exhausted", "spec_calls")
    elif isinstance(outcome, str):  # no_output or prompt_too_large: the fold checks which
        _stop(log, outcome)
    elif isinstance(outcome, Rejected):
        _reject(log, actor, step, "proposal_malformed", outcome.detail, outcome.output_sha256)
    elif isinstance(outcome, Proposed):
        draft, sha = outcome.proposal, outcome.output_sha256
        cited = {ident for requirement in draft.requirements for ident in requirement.findings}
        if not cited <= shown:  # a finding its prompt hid is as unknown as one the report lacks
            return _reject(log, actor, step, "finding_unknown", None, sha)
        given = {"request", *(f"q{n}" for n in range(1, len(state.transcript) + 1))}
        if not {s for requirement in draft.requirements for s in requirement.stated_in} <= given:
            return _reject(log, actor, step, "answer_unknown", None, sha)
        payload = {**draft.model_dump(mode="json"), "output_sha256": sha}
        drafted = validated(SpecDrafted, payload, Reason.EVENT_MALFORMED, error=AgentAborted)
        record(log, f"{step}:proposal", actor, "spec_drafted", drafted)


STEPS = {
    "interviewing": _interview,
    "awaiting_answer": _interview,
    "scouting": _scout,
    "experimenting": _experiment,
    "specifying": _specify,
}
