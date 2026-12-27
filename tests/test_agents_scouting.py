"""The scouting phase of the engagement (T2, #133; ADR 0054): the tools, the provenance check, the
budgets, resume and the fingerprint, the fold's own checks, the data report and output hygiene.
FakeAdapter only: no model is ever called. Synthetic text only."""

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
    LIST,
    MEASURED,
    REPORT,
    REQUEST,
    Stakeholder,
    connections,  # noqa: F401  (a fixture)
    finished,
    hostile_corpus,
    make_gateway,
    no_real_embedder,  # noqa: F401  (a fixture)
    read_block,
    report,
    scripted,
    search,
)
from test_agents_engine import (
    STARTED,
    H,
    begun,
    begun_small,
    charge,
    charge_of,
    closed,
    done,
    ev,
    fold,
    forge,
    interrupts,
    ireject,
    shows,
    spent,
    stop,
    stop_of,
)

from specwalk.agents import engine, interviewer, scout, scout_tools, spec_writer, state
from specwalk.agents import gateway as gateway_module
from specwalk.agents.errors import AgentAborted
from specwalk.agents.log import Actor, Log, open_log
from specwalk.agents.scout_tools import ScoutTools
from specwalk.agents.state import Budget, ToolCalled
from specwalk.llm.adapters.fake import FakeAdapter
from specwalk.llm.base import INVALID_OUTPUT, Completion, LlmAborted, ProviderUnavailable
from specwalk.llm.base import Reason as LlmReason
from specwalk.rag import prompts, run
from specwalk.rag.config import RagConfig

pytestmark = pytest.mark.usefixtures("connections", "no_real_embedder")

TOOLS = ScoutTools.build(CORPUS)
HITS = [locator for locator, _ in TOOLS.search("quietHours")]  # raw: the two quietHours blocks
R0, R1 = (TOOLS.rendered(locator) for locator in HITS)  # what the model sees and cites
UNSEEN = TOOLS.rendered(TOOLS.index.chunks[0].locator)  # a real block that search did not return
SEARCH = search("quietHours")
assert len(HITS) == 2 and UNSEEN not in (R0, R1)


def events_of(eid: str) -> list:
    reader = open_log(eid, "ro")
    try:
        return reader.events()
    finally:
        reader.close()


def payloads(eid: str, kind: str) -> list[dict]:
    return [e.payload for e in events_of(eid) if e.kind == kind]


def begin(monkeypatch, *script, budget: Budget | None = None, corpus=CORPUS, request=REQUEST):
    adapter = scripted(*script, EXPERIMENT, DRAFT)  # valid ones, for a run that gets that far
    gateway = make_gateway(monkeypatch, adapter)
    started = engine.start(gateway, request, budget, corpus=corpus, bench=BENCH)
    return started, gateway, adapter


def go(gateway, eid, corpus=CORPUS, ask=None):
    return engine.run(gateway, eid, ask or Stakeholder(), corpus=corpus, bench=BENCH)


def raised(call, *args, **kwargs) -> BaseException:
    with pytest.raises(BaseException) as caught:
        call(*args, **kwargs)
    return caught.value


def evidence(*locators: str, claim: str = "a claim") -> dict:
    return {"kind": "evidence", "claim": claim, "locators": list(locators)}


def gap(*searches: str) -> dict:
    return {"kind": "gap", "claim": "nothing said", "searches": list(searches)}


def contradiction(*locators: str) -> dict:
    return {"kind": "contradiction", "claim": "they disagree", "locators": list(locators)}


# --- the scout runs ---


def test_interview_then_scout_runs_to_done_and_the_data_report_counts_it(monkeypatch):
    findings = (evidence(R0), gap("t1"), contradiction(R0, R1))
    script = [DONE, SEARCH, read_block(R0), report(*findings)]
    eid, gateway, adapter = begin(monkeypatch, *script)
    result = go(gateway, eid)
    assert finished(result) == engine.Result("done", "spec_written", 0, 2, 3, MEASURED)
    assert [e.kind for e in events_of(eid)] == [
        "engagement_started",
        "model_call_charged",
        "phase_done",
        "model_call_charged",
        "tool_called",
        "model_call_charged",
        "tool_called",
        "model_call_charged",
        "findings_reported",
        "phase_done",
        "baseline_measured",
        "model_call_charged",
        "experiment_proposed",
        "experiment_measured",
        "model_call_charged",
        "spec_drafted",
        "spec_written",
    ]
    assert [e.event_id for e in events_of(eid)][2:6] == [
        "interviewer:interviewing:0:proposal",
        "scout:scouting:0:call:0",
        "scout:scouting:0:proposal",
        "scout:scouting:1:call:0",
    ]
    searched, read = payloads(eid, "tool_called")
    assert searched["returned"] == HITS and searched["argument"] == "quietHours"
    assert read["argument"] == HITS[0] and read["returned"] == [HITS[0]]  # raw, not rendered
    # the log round-trips: the fold of the stored events is the state the engine ended in
    folded = fold(events_of(eid))
    assert folded.phase == "done" and folded.seen == frozenset(HITS)
    report_ = engine.data_report(folded, TOOLS)
    assert [f.id for f in report_.findings] == ["f1", "f2", "f3"]
    assert report_.findings[0].finding.locators == [HITS[0]]  # raw locators
    assert report_.findings[2].finding.locators == HITS
    assert report_.findings[1].finding.searches == ["t1"]
    docs, blocks = len(CORPUS.files), len(TOOLS.index.chunks)
    assert (docs, blocks) == (2, 8)  # counted by hand: 3 blocks in one doc, 5 in the other
    assert report_.coverage.model_dump() == {
        "documents": 2,
        "blocks": 8,
        "documents_seen": 1,
        "blocks_seen": 2,
        "blocks_cited": 2,
        "tool_calls": 2,
        "searches": 1,
        "empty_searches": 0,
        "reads": 1,
    }


def test_a_stopped_engagement_still_yields_coverage_and_no_findings(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, DONE, search("zzzq"), LIST, budget=Budget(scout_calls=2))
    assert go(gateway, eid).reason == "budget_exhausted"
    stopped = engine.data_report(fold(events_of(eid)), TOOLS)
    assert stopped.findings == []
    assert stopped.coverage.tool_calls == 2 and stopped.coverage.empty_searches == 1
    assert stopped.coverage.blocks_seen == 0 and stopped.coverage.documents_seen == 0


def test_the_prompt_shows_each_result_with_its_tool_id_and_untrusted_blocks(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, DONE, LIST, SEARCH, read_block(R0), REPORT)
    go(gateway, eid)
    last = adapter.calls[-3][1]["content"]  # the scout's last: the experiment and the spec follow
    assert "[t1] list_documents" in last and "[t2] search: quietHours" in last
    assert f"[t3] read_block: {R0}" in last and "Tool calls left: 5" in last
    assert f'<doc locator="{R0}">' in last
    assert f"[t1] list_documents {scout.OLDER_NOTE}" in last  # the oldest of three: header only
    assert "docs/options.md (" not in last  # the listing's text is gone with it


def test_a_long_heading_survives_the_whole_round_trip(monkeypatch):
    heading = "long " * 150  # 750 characters: far past the 120 of an ordinary ID
    corpus = hostile_corpus({"a.md": f"# {heading}\n\nalpha body\n"})
    ((raw, _),) = ScoutTools.build(corpus).search("alpha")
    rendered = ScoutTools.build(corpus).rendered(raw)
    script = [DONE, search("alpha"), read_block(rendered), report(evidence(rendered))]
    eid, gateway, _ = begin(monkeypatch, *script, corpus=corpus)
    assert go(gateway, eid, corpus).phase == "done"


# --- the provenance check ---


def rejection(eid: str) -> dict:
    (rejected,) = payloads(eid, "proposal_rejected")
    return rejected


def test_a_report_citing_an_unseen_locator_is_rejected_charged_then_a_good_one_passes(monkeypatch):
    script = [DONE, report(evidence(UNSEEN)), SEARCH, report(evidence(R0))]
    eid, gateway, adapter = begin(monkeypatch, *script)
    result = go(gateway, eid)
    assert finished(result) == engine.Result("done", "spec_written", 0, 1, 1, MEASURED)
    assert rejection(eid) == {
        "code": "provenance_unseen",
        "detail": None,
        "output_sha256": rejection(eid)["output_sha256"],
    }
    charged = [e.event_id for e in events_of(eid) if e.kind == "model_call_charged"]
    assert charged[1:3] == ["scout:scouting:0:call:0", "scout:scouting:1:call:0"]  # charged
    assert scout.PROVENANCE_NOTE not in adapter.calls[1][1]["content"]
    assert scout.PROVENANCE_NOTE in adapter.calls[2][1]["content"]
    assert scout.PROVENANCE_NOTE not in adapter.calls[3][1]["content"]  # an accepted call clears it


def test_the_control_a_locator_a_search_returned_is_accepted(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, DONE, SEARCH, report(evidence(R1)))
    assert go(gateway, eid).findings == 1 and not payloads(eid, "proposal_rejected")


@pytest.mark.parametrize(
    ("first", "cited"),
    [(SEARCH, "t2"), (LIST, "t1"), (SEARCH, "t1000")],  # unmade, made by another tool, unmade
)
def test_a_gap_citing_a_search_that_was_not_made_is_rejected(monkeypatch, first, cited):
    eid, gateway, _ = begin(monkeypatch, DONE, first, report(gap(cited)), REPORT)
    result = go(gateway, eid)
    assert rejection(eid)["code"] == "provenance_unseen"
    assert (result.phase, result.findings) == ("done", 0)


def test_a_gap_citing_a_real_search_passes(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, DONE, SEARCH, report(gap("t1")))
    assert go(gateway, eid).findings == 1 and not payloads(eid, "proposal_rejected")


def test_read_block_of_an_unseen_locator_is_rejected(monkeypatch):
    script = [DONE, read_block(UNSEEN), REPORT]  # real, but no tool returned it
    eid, gateway, _ = begin(monkeypatch, *script)
    assert go(gateway, eid).tool_calls == 0
    assert rejection(eid)["code"] == "provenance_unseen"
    eid, gateway, _ = begin(monkeypatch, DONE, SEARCH, read_block(R0), REPORT)  # the control
    assert go(gateway, eid).tool_calls == 2


@pytest.mark.parametrize("cited", ["documents", "docs/options.md", "docs/options.md#b0"])
def test_the_documents_listing_is_not_a_locator(monkeypatch, cited):
    eid, gateway, _ = begin(monkeypatch, DONE, LIST, report(evidence(cited)), REPORT)
    assert go(gateway, eid).findings == 0
    assert rejection(eid)["code"] == "provenance_unseen"


def test_a_raw_locator_a_tool_returned_is_a_citation_and_an_unseen_one_is_not(monkeypatch):
    corpus = hostile_corpus(
        {"a.md": '# Use "a" & <b>\n\nalpha body\n', "b.md": "# x & y\n\nbeta\n"}
    )
    tools = ScoutTools.build(corpus)
    ((raw, _),), ((other, _),) = tools.search("alpha"), tools.search("beta")
    assert raw != tools.rendered(raw) and other != tools.rendered(other)
    both = contradiction(raw, tools.rendered(raw))  # one block in two spellings: one citation
    script = [search("alpha"), report(evidence(other)), report(both), read_block(raw)]
    eid, gateway, _ = begin(monkeypatch, DONE, *script, report(evidence(raw)), corpus=corpus)
    result = go(gateway, eid, corpus)
    assert (result.phase, result.findings, result.tool_calls) == ("done", 1, 2)
    refused = [(p["code"], p["detail"]) for p in payloads(eid, "proposal_rejected")]
    assert refused == [("provenance_unseen", None), ("proposal_malformed", "invalid_value")]
    assert payloads(eid, "tool_called")[1]["argument"] == raw  # the log keeps the raw form
    assert payloads(eid, "findings_reported")[0]["findings"][0]["locators"] == [raw]


# --- the tool budget ---


def test_tool_budget_boundary(monkeypatch):
    script = [DONE, LIST, LIST, LIST, REPORT]
    eid, gateway, _ = begin(monkeypatch, *script, budget=Budget(tool_calls=2))
    result = go(gateway, eid)
    assert finished(result) == engine.Result("done", "spec_written", 0, 2, 0, MEASURED)
    assert rejection(eid)["code"] == "tool_budget_exhausted" and rejection(eid)["detail"] is None
    charged = [e.event_id for e in events_of(eid) if e.kind == "model_call_charged"]
    assert len(charged) == 1 + 4 + 2  # the third tool proposal and the report are charged


def test_the_tool_budget_is_checked_before_provenance_and_never_refuses_a_report(monkeypatch):
    # an unseen read_block with the budget spent is a budget refusal, not a provenance one
    script = [DONE, LIST, read_block(UNSEEN), report(evidence(R0)), REPORT]
    eid, gateway, adapter = begin(monkeypatch, *script, budget=Budget(tool_calls=1))
    go(gateway, eid)
    codes = [p["code"] for p in payloads(eid, "proposal_rejected")]
    assert codes == ["tool_budget_exhausted", "provenance_unseen"]  # the report: provenance only
    assert scout.REPORT_NOTE in adapter.calls[3][1]["content"]
    # the control: a report that cites what a tool returned passes with the budget spent
    eid, gateway, _ = begin(
        monkeypatch, DONE, SEARCH, report(evidence(R0)), budget=Budget(tool_calls=1)
    )
    assert go(gateway, eid).findings == 1


def test_refused_rejections_do_not_count_as_malformed(monkeypatch):
    script = [DONE, LIST, LIST, LIST, LIST, REPORT]  # three over-budget proposals in a row
    eid, gateway, _ = begin(monkeypatch, *script, budget=Budget(tool_calls=1))
    assert go(gateway, eid).phase == "done"
    script = [DONE, BAD, BAD, report(evidence(UNSEEN)), BAD, REPORT]  # a refusal resets the streak
    eid, gateway, _ = begin(monkeypatch, *script)
    assert go(gateway, eid).phase == "done"


def test_three_malformed_scout_outputs_stop_malformed_limit(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, DONE, BAD, BAD, BAD)
    assert finished(go(gateway, eid)) == engine.Result("stopped", "malformed_limit", 0)
    assert [p["detail"] for p in payloads(eid, "proposal_rejected")] == ["not_json"] * 3


def test_a_malformed_scout_output_is_stored_as_hash_only(monkeypatch):
    junk = "junk SENTINEL-raw"
    eid, gateway, adapter = begin(monkeypatch, DONE, junk, REPORT)
    go(gateway, eid)
    assert set(rejection(eid)) == {"code", "detail", "output_sha256"}
    assert "SENTINEL-raw" not in json.dumps([e.payload for e in events_of(eid)])
    assert scout.INVALID_NOTE in adapter.calls[-3][1]["content"]


# --- the scout's own call budget and stops ---


def test_scout_calls_stop_before_the_call(monkeypatch):
    script = [ASK, DONE, LIST, LIST, LIST]  # two interview calls, then the scout's two
    eid, gateway, adapter = begin(monkeypatch, *script, budget=Budget(scout_calls=2))
    result = go(gateway, eid, ask=Stakeholder("a"))
    assert finished(result) == engine.Result("stopped", "budget_exhausted", 1, 2, 0)
    assert len(adapter.calls) == 2 + 2  # the interview calls plus the scout's two
    assert events_of(eid)[-1].payload == {"reason": "budget_exhausted", "counter": "scout_calls"}
    eid, gateway, adapter = begin(  # the control: one call more, and the report is made
        monkeypatch, ASK, DONE, LIST, LIST, REPORT, budget=Budget(scout_calls=3)
    )
    assert go(gateway, eid, ask=Stakeholder("a")).phase == "done"
    assert len(adapter.calls) == 2 + 3 + 2  # and the experiment's and the spec's


def test_scout_calls_are_counted_apart_from_interview_calls(monkeypatch):
    script = [ASK, DONE, LIST, REPORT]
    budget = Budget(interview_calls=2, scout_calls=2)
    eid, gateway, adapter = begin(monkeypatch, *script, budget=budget)
    assert go(gateway, eid, ask=Stakeholder("a")).phase == "done"
    charged = [e.event_id for e in events_of(eid) if e.kind == "model_call_charged"]
    assert charged == [
        "interviewer:interviewing:0:call:0",
        "interviewer:interviewing:1:call:0",
        "scout:scouting:0:call:0",
        "scout:scouting:1:call:0",
        "experiment:experimenting:0:call:0",
        "generator:specifying:0:call:0",
    ]


def test_no_output_in_scouting_stops_no_output(monkeypatch):
    down = ProviderUnavailable()
    eid, gateway, adapter = begin(monkeypatch, DONE, down, down, down, down)
    assert finished(go(gateway, eid)) == engine.Result("stopped", "no_output", 0)
    assert len(adapter.calls) == 1 + 4
    assert events_of(eid)[-1].payload == {"reason": "no_output", "counter": None}


def test_ctrl_c_inside_a_scout_call_repeats_it_uncharged_with_the_same_prompt(monkeypatch):
    script = [DONE, LIST, KeyboardInterrupt(), REPORT]
    eid, gateway, adapter = begin(monkeypatch, *script, budget=Budget(scout_calls=2))
    assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)
    assert go(gateway, eid).phase == "done"  # the repeat is not charged: 2 calls were enough
    interrupted, repeated = adapter.calls[2], adapter.calls[3]
    assert interrupted == repeated and "[t1] list_documents" in repeated[1]["content"]
    assert payloads(eid, "model_call_charged")[-3] == {"step_id": "scout:scouting:1", "k": 0}


def test_a_crash_between_findings_and_phase_done_resumes_to_done_without_a_call(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, DONE, SEARCH, report(evidence(R0)))
    real = engine.record

    def dying(log, event_id, actor, kind, payload, respondent_id=None):
        if event_id == "scouting:done":
            raise KeyboardInterrupt
        return real(log, event_id, actor, kind, payload, respondent_id)

    monkeypatch.setattr(engine, "record", dying)
    assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)
    assert events_of(eid)[-1].kind == "findings_reported"
    calls = len(adapter.calls)
    monkeypatch.setattr(engine, "record", real)
    assert finished(go(gateway, eid)) == engine.Result("done", "spec_written", 0, 1, 1, MEASURED)
    assert len(adapter.calls) == calls + 2  # only the experiment's and the spec's
    assert [e.event_id for e in events_of(eid)][-8] == "scouting:done"


# --- replay: the prompt is rebuilt from the log and checked against the index ---


def true_digest(tool_id, tool, argument, tools=TOOLS):
    """The result digest a fresh run of the tool gives (the engine's own function)."""
    return engine._result_sha256(engine._view(tool_id, tool, argument, tools))


def tool_event(tool_id, tool, argument, returned, n=0, result=None):
    payload = {
        "tool_id": tool_id,
        "tool": tool,
        "argument": argument,
        "returned": returned,
        "output_sha256": H,
        "result_sha256": result or true_digest(tool_id, tool, argument),
    }
    return ToolCalled.model_validate(payload), f"scout:scouting:{n}:proposal"


def test_replay_runs_a_logged_call_again_and_checks_it_against_the_index():
    call, _ = tool_event("t1", "search", "quietHours", HITS)
    view = engine._replay(call, TOOLS)  # the control: it replays clean
    assert view.tool_id == "t1" and [locator for locator, _ in view.blocks] == HITS
    read, _ = tool_event("t2", "read_block", HITS[0], [HITS[0]])
    assert engine._replay(read, TOOLS).argument == R0  # the header shows the escaped form


def test_replay_aborts_on_a_logged_locator_absent_from_the_index():
    absent, _ = tool_event(
        "t1", "read_block", "docs/options.md#gone#b9:L1-L2", ["docs/options.md#gone#b9:L1-L2"], 0, H
    )
    error = raised(engine._replay, absent, TOOLS)
    assert isinstance(error, AgentAborted) and str(error) == "event_malformed:invalid_value"


def test_replay_aborts_on_a_logged_search_whose_hits_differ_from_a_fresh_run():
    differs, _ = tool_event("t1", "search", "quietHours", [HITS[0]])
    error = raised(engine._replay, differs, TOOLS)
    assert isinstance(error, AgentAborted) and str(error) == "event_malformed:invalid_value"


def test_a_tampered_log_aborts_the_resume_and_a_true_one_resumes(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, DONE, KeyboardInterrupt(), REPORT)
    assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)  # a charged, open scout call

    def plant(returned):
        log = open_log(eid, "rw")
        call, event_id = tool_event("t1", "search", "quietHours", returned)
        engine.record(log, event_id, Actor.SCOUT, "tool_called", call)
        log.close()

    plant(["docs/options.md#gone#b9:L1-L2"])  # what no fresh search returns
    error = raised(go, gateway, eid)
    assert isinstance(error, AgentAborted) and str(error) == "event_malformed:invalid_value"
    eid, gateway, adapter = begin(monkeypatch, DONE, KeyboardInterrupt(), REPORT)  # the control
    assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)
    plant(HITS)
    assert go(gateway, eid).phase == "done"


# --- the fingerprint ---


def other_corpus():
    return hostile_corpus({"x.md": "# x\n\nsomething else\n"})


def bump(name, value, module=scout_tools):
    def apply(monkeypatch):
        monkeypatch.setattr(module, name, value)

    return apply


def config(**change) -> RagConfig:
    return RagConfig(**{**scout_tools.SCOUT_CONFIG.model_dump(), **change})


CHANGES = {
    "chunker": bump("SCOUT_CONFIG", config(max_chars=801)),
    "scout_config": bump("SCOUT_CONFIG", config(retrieval_top_k=4)),
    "render": bump("RENDER_VERSION", "doc-escape-v2", prompts),
    "tools": bump("PREVIEW", 301),
    "templates": bump("PROVENANCE_NOTE", scout.PROVENANCE_NOTE + " Be brief.", scout),
}


@pytest.mark.parametrize("field", CHANGES)
def test_each_scout_field_aborts_resume(monkeypatch, field):
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT)
    CHANGES[field](monkeypatch)
    assert str(raised(go, gateway, eid)) == f"engagement_fingerprint_mismatch:{field}"


def test_a_changed_corpus_aborts_the_resume_on_corpus(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT)
    error = raised(go, gateway, eid, other_corpus())
    assert str(error) == "engagement_fingerprint_mismatch:corpus"
    assert go(gateway, eid).phase == "done"  # unchanged: the control


def test_the_scout_caps_agree_across_the_modules_that_cannot_import_each_other():
    assert scout.LOCATOR_MAX == state.LOCATOR_MAX == scout_tools.LOCATOR_MAX == 1000
    assert scout.QUERY_MAX == state.QUERY_MAX == 200
    assert scout.CLAIM_MAX == state.CLAIM_MAX == 300
    assert scout.FINDINGS_MAX == state.FINDINGS_MAX == 20
    assert scout.CITES_MAX == state.CITES_MAX == 5
    assert state.HITS_MAX == scout_tools.SCOUT_CONFIG.retrieval_top_k == 5
    assert scout.has_control("a\nb") and state._control("a\nb") and not state._control("ab")
    assert scout.has_control("a b") and state._control("a b")  # separators too


# --- the fold's own checks (it has no corpus: it checks sequence and provenance) ---

INTERVIEWED = [begun(), charge(), done()]  # the interviewer says done: scouting starts
# the same with the small budget, and the scout's two calls spent: the legal base of a stop
SCOUT_SPENT = [begun_small(), charge(), done(), *spent("scout", "scout:scouting:0", 2)]


def sc(n: int = 0) -> str:
    return f"scout:scouting:{n}"


def scharge(n=0, k=0, step=None):
    return ev(
        "scout", "model_call_charged", {"step_id": step or sc(n), "k": k}, f"{sc(n)}:call:{k}"
    )


def tool(n, tool_id, name, argument, returned):
    payload = {
        "tool_id": tool_id,
        "tool": name,
        "argument": argument,
        "returned": returned,
        "output_sha256": H,
        "result_sha256": H,  # the fold has no corpus: any digest folds, and replay checks it
    }
    return ev("scout", "tool_called", payload, f"{sc(n)}:proposal")


def found(n, *findings):
    payload = {"findings": list(findings), "output_sha256": H}
    return ev("scout", "findings_reported", payload, f"{sc(n)}:proposal")


def reject(n, code, detail=None, actor="scout"):
    payload = {"code": code, "detail": detail, "output_sha256": H}
    return ev(actor, "proposal_rejected", payload, f"{sc(n)}:rejected")


SCOUT_DONE = ev(
    "engine", "phase_done", {"phase": "scouting", "reason": "scout_reported"}, "scouting:done"
)
SEARCHED = [*INTERVIEWED, scharge(0), tool(0, "t1", "search", "q", ["L1", "L2"])]
READ = [*SEARCHED, scharge(1), tool(1, "t2", "read_block", "L1", ["L1"])]
FINDINGS = (
    {"kind": "evidence", "claim": "c", "locators": ["L1"]},
    {"kind": "gap", "claim": "c", "searches": ["t1"]},
    {"kind": "contradiction", "claim": "c", "locators": ["L1", "L2"]},
)
REPORTED = [*READ, scharge(2), found(2, *FINDINGS)]
ONE_TOOL = ev(
    "engine", "engagement_started", {**STARTED, "budget": {"tool_calls": 1}}, "engagement:started"
)
TWO_TOOLS = ev(
    "engine", "engagement_started", {**STARTED, "budget": {"tool_calls": 2}}, "engagement:started"
)
REPEATED = [*SEARCHED, scharge(1), reject(1, "search_repeated")]


def test_a_valid_scouting_log_folds_to_experimenting():  # the control for every plant below
    folded = fold([*REPORTED, SCOUT_DONE])
    assert folded.phase == "experimenting" and folded.reason is None
    assert folded.seen == {"L1", "L2"} and len(folded.tool_calls) == 2
    assert folded.findings is not None and len(folded.findings.findings) == 3
    assert fold(REPORTED).phase == "scouting" and fold(SEARCHED).open_call is False
    assert fold([*SCOUT_SPENT, stop("budget_exhausted", "scout_calls")]).phase == "stopped"
    spent = [ONE_TOOL, *SEARCHED[1:], scharge(1), reject(1, "tool_budget_exhausted")]
    assert fold(spent).last_rejection == "tool_budget_exhausted"  # the tools really are spent


PLANTS = {
    "a finding citing a locator no tool returned": [
        *READ,
        scharge(2),
        found(2, {**FINDINGS[0], "locators": ["L9"]}),
    ],
    "a finding citing a locator with a character changed": [
        *READ,
        scharge(2),
        found(2, {**FINDINGS[0], "locators": ["L1x"]}),
    ],
    "a gap citing an unknown tool ID": [
        *READ,
        scharge(2),
        found(2, {**FINDINGS[1], "searches": ["t9"]}),
    ],
    "a gap citing a tool that was not a search": [
        *READ,
        scharge(2),
        found(2, {**FINDINGS[1], "searches": ["t2"]}),
    ],
    "a read_block whose argument is not seen": [
        *SEARCHED,
        scharge(1),
        tool(1, "t2", "read_block", "L9", ["L9"]),
    ],
    "a tool_called past tool_calls": [
        ONE_TOOL,
        *SEARCHED[1:],
        scharge(1),
        tool(1, "t2", "list_documents", None, []),
    ],
    "a tool_id that jumps": [*INTERVIEWED, scharge(0), tool(0, "t3", "search", "q", [])],
    "a tool_id that repeats": [*SEARCHED, scharge(1), tool(1, "t1", "search", "q", [])],
    "a read_block returning more than its argument": [
        *SEARCHED,
        scharge(1),
        tool(1, "t2", "read_block", "L1", ["L1", "L2"]),
    ],
    "a list_documents with an argument": [
        *INTERVIEWED,
        scharge(0),
        tool(0, "t1", "list_documents", "x", []),
    ],
    "a search returning more than 5": [
        *INTERVIEWED,
        scharge(0),
        tool(0, "t1", "search", "q", list("abcdef")),
    ],
    "a search returning a locator twice": [
        *INTERVIEWED,
        scharge(0),
        tool(0, "t1", "search", "q", ["a", "a"]),
    ],
    "a search with a newline in the query": [
        *INTERVIEWED,
        scharge(0),
        tool(0, "t1", "search", "a\nb", []),
    ],
    "a scout charge carrying an interviewer step ID": [
        *INTERVIEWED,
        scharge(0, step="interviewer:interviewing:0"),
    ],
    "a scout event during interviewing": [begun(), scharge(0)],
    "an interviewer event during scouting": [
        *INTERVIEWED,
        ev(
            "interviewer",
            "question_asked",
            {"question_id": "q1", "question": "Q?", "topic": "other", "output_sha256": H},
            f"{sc(0)}:proposal",
        ),
    ],
    "provenance_unseen during interviewing": [
        begun(),
        charge(),
        reject(0, "provenance_unseen", actor="interviewer"),
    ],
    "a detail on provenance_unseen": [
        *INTERVIEWED,
        scharge(0),
        reject(0, "provenance_unseen", "not_json"),
    ],
    "no detail on proposal_malformed": [*INTERVIEWED, scharge(0), reject(0, "proposal_malformed")],
    "tool_budget_exhausted with tools left": [
        *INTERVIEWED,
        scharge(0),
        reject(0, "tool_budget_exhausted"),
    ],
    # #208: a refused repeat needs an earlier search and a tool call left, and spends one
    "search_repeated with no earlier search": [
        *INTERVIEWED,
        scharge(0),
        tool(0, "t1", "list_documents", None, []),
        scharge(1),
        reject(1, "search_repeated"),
    ],
    "search_repeated with the tools spent": [
        ONE_TOOL,
        *SEARCHED[1:],
        scharge(1),
        reject(1, "search_repeated"),
    ],
    "search_repeated with the tools spent by a repeat": [
        TWO_TOOLS,
        *REPEATED[1:],
        scharge(2),
        reject(2, "search_repeated"),
    ],
    "a tool_called after repeats spent the tools": [
        TWO_TOOLS,
        *REPEATED[1:],
        scharge(2),
        tool(2, "t2", "list_documents", None, []),
    ],
    "a detail on search_repeated": [
        *SEARCHED,
        scharge(1),
        reject(1, "search_repeated", "invalid_value"),
    ],
    "search_repeated during interviewing": [
        begun(),
        charge(),
        ireject(0, "search_repeated", None),
    ],
    "a second findings_reported": [*REPORTED, scharge(3), found(3)],
    "a scout event after findings_reported": [*REPORTED, scharge(3)],
    "an event after the scouting phase_done": [*REPORTED, SCOUT_DONE, scharge(3)],
    "a phase_done after the scouting phase_done": [*REPORTED, SCOUT_DONE, SCOUT_DONE],
    "a scouting phase_done with no findings": [*INTERVIEWED, SCOUT_DONE],
    "a scouting phase_done with the wrong reason": [
        *REPORTED,
        ev(
            "engine",
            "phase_done",
            {"phase": "scouting", "reason": "interviewer_done"},
            "scouting:done",
        ),
    ],
    "a scouting phase_done by the scout": [
        *REPORTED,
        ev("scout", "phase_done", SCOUT_DONE.payload, "scouting:done"),
    ],
    "a phase_done naming the other phase": [
        *INTERVIEWED,
        ev(
            "engine",
            "phase_done",
            {"phase": "interviewing", "reason": "questions_exhausted"},
            "interviewing:done",
        ),
    ],
}


@pytest.mark.parametrize("plant", PLANTS)
def test_fold_aborts_on_a_planted_scouting_log(plant):
    error = raised(fold, PLANTS[plant])
    assert isinstance(error, AgentAborted) and str(error) == "event_malformed:invalid_value"


# each stop plant is built on a legal boundary state (audit A01, S1): the control is the same log
# with the right stop, so the plant differs from it by the one defect
INTERVIEW_SPENT = [begun_small(), *spent("interviewer", "interviewer:interviewing:0", 2)]
SCOUT_ONE_SPENT = [begun_small(), charge(), done(), *spent("scout", "scout:scouting:0", 1)]
THREE_REJECTED = [
    *INTERVIEWED,
    *[e for n in range(3) for e in (scharge(n), reject(n, "proposal_malformed", "not_json"))],
]
SCOUT_STOP = stop("budget_exhausted", "scout_calls")
STOP_PLANTS = {
    "an interview_calls stop during scouting": (
        [*SCOUT_SPENT, stop("budget_exhausted", "interview_calls")],
        [*SCOUT_SPENT, SCOUT_STOP],
    ),
    "a scout_calls stop during interviewing": (
        [*INTERVIEW_SPENT, SCOUT_STOP],
        [*INTERVIEW_SPENT, stop()],
    ),
    "a budget stop with no counter": (
        [*SCOUT_SPENT, stop("budget_exhausted", None)],
        [*SCOUT_SPENT, SCOUT_STOP],
    ),
    "a malformed_limit stop with a counter": (
        [*THREE_REJECTED, stop("malformed_limit", "scout_calls")],
        [*THREE_REJECTED, stop("malformed_limit", None)],
    ),
    "a scout budget stop with a charge to spare": (
        [*SCOUT_ONE_SPENT, SCOUT_STOP],
        [*SCOUT_SPENT, SCOUT_STOP],
    ),
    "a scout budget stop after the report": (
        # the calls are spent (the second is open, then reported): only the report is wrong
        [*SCOUT_ONE_SPENT, scharge(0, 1), found(0), SCOUT_STOP],
        [*SCOUT_SPENT, SCOUT_STOP],
    ),
}


@pytest.mark.parametrize("plant", STOP_PLANTS)
def test_a_stop_in_scouting_is_refused_unless_the_engine_would_have_made_it(plant):
    bad, good = STOP_PLANTS[plant]
    assert fold(good).phase == "stopped"
    error = raised(fold, bad)
    assert isinstance(error, AgentAborted) and str(error) == "event_malformed:invalid_value"


# --- hygiene: block text reaches the model and never the log, an error or the console ---

BODY, HEAD, CLAIM = "SENTINEL-b", "SENTINEL-h", "SENTINEL-c"
SENTINEL_CORPUS = hostile_corpus({"docs/a.md": f"# {HEAD}\n\nalpha {BODY} beta\n"})


def test_the_body_reaches_the_model_and_never_the_log(monkeypatch):
    tools = ScoutTools.build(SENTINEL_CORPUS)
    ((raw, _),) = tools.search("alpha")
    script = [DONE, search("alpha"), report(evidence(tools.rendered(raw), claim=CLAIM))]
    eid, gateway, adapter = begin(monkeypatch, *script, corpus=SENTINEL_CORPUS)
    assert go(gateway, eid, SENTINEL_CORPUS).findings == 1
    assert BODY in adapter.calls[-3][1]["content"]  # the control: the sentinel is live
    text = json.dumps([e.payload for e in events_of(eid)])
    assert BODY not in text  # code never writes a block body
    assert HEAD in text and CLAIM in text  # the control: locators and claims are in the log
    assert_no_sentinel(BODY, folder=run.RUNS_DIR)
    # the check bites: a payload that held the body would fail the folder scan
    log = open_log(eid, "rw")
    planted = state.QuestionAsked(
        question_id="q9", question=f"leak {BODY}", topic="other", output_sha256=H
    )
    engine.record(log, "plant", Actor.STAKEHOLDER, "question_asked", planted)
    log.close()
    with pytest.raises(AssertionError):
        assert_no_sentinel(BODY, folder=run.RUNS_DIR)


def test_the_interviewer_never_sees_scout_data(monkeypatch):
    script = [ASK, ASK, DONE, search("alpha"), REPORT]
    eid, gateway, adapter = begin(monkeypatch, *script, corpus=SENTINEL_CORPUS)
    go(gateway, eid, SENTINEL_CORPUS, Stakeholder("one", "two"))
    interviewer_calls = [c for c in adapter.calls if c[0]["content"] == interviewer.SYSTEM]
    scout_calls = [c for c in adapter.calls if c[0]["content"] == scout.SYSTEM]
    assert len(interviewer_calls) == 3 and len(scout_calls) == 2
    assert not [c for c in interviewer_calls if BODY in json.dumps(c) or HEAD in json.dumps(c)]
    assert BODY in json.dumps(scout_calls[-1])  # the control: the scout does see it


# --- audit A02: a tool call is bound to the text its tool gave, and replay checks it ---

PAD = "pad " * 100  # 400 characters: past the 300 of a search preview, inside the 2000 of a read


def twin_tools(token_at_start: bool):
    """Two tools over corpora of one identity (same SHA, same files, same locators) that differ by
    one token the query doesn't use: BM25's order is the same, the text is not."""

    def tools(token: str) -> ScoutTools:
        body = f"alpha {token} {PAD}end" if token_at_start else f"alpha {PAD}{token} end"
        return ScoutTools.build(hostile_corpus({"a.md": f"# Head\n\n{body}\n"}))

    return tools("bravo"), tools("delta")


@pytest.mark.parametrize(
    ("tool_name", "at_start"),
    [("search", True), ("read_block", False)],  # a preview shows the start; a read, the rest
)
def test_replay_aborts_on_changed_text_at_an_unchanged_locator(tool_name, at_start):
    logged, changed = twin_tools(at_start)
    assert logged.index.corpus == changed.index.corpus  # one identity
    ((raw, _),) = logged.search("alpha")
    assert [loc for loc, _ in changed.search("alpha")] == [raw]  # the same locator, same order
    argument = "alpha" if tool_name == "search" else raw
    call, _ = tool_event(
        "t1", tool_name, argument, [raw], 0, true_digest("t1", tool_name, argument, logged)
    )
    assert engine._replay(call, logged).tool_id == "t1"  # the control: the same tools replay clean
    error = raised(engine._replay, call, changed)
    assert isinstance(error, AgentAborted) and str(error) == "event_malformed:invalid_value"


def test_replay_aborts_on_changed_listing_counts():
    one = ScoutTools.build(hostile_corpus({"a.md": "# A\n\nalpha\n"}))
    more = ScoutTools.build(hostile_corpus({"a.md": "# A\n\nalpha\n\n# B\n\nbeta\n"}))
    assert one.documents() != more.documents()  # the same document, another block count
    call, _ = tool_event(
        "t1", "list_documents", None, [], 0, true_digest("t1", "list_documents", None, one)
    )
    assert engine._replay(call, one).blocks[0][0] == "documents"  # the control
    error = raised(engine._replay, call, more)
    assert isinstance(error, AgentAborted) and str(error) == "event_malformed:invalid_value"


def test_a_list_documents_call_records_no_returned_locators_and_replays_by_the_same_rule():
    call, _ = tool_event("t1", "list_documents", None, [])
    assert engine._returned(engine._view("t1", "list_documents", None, TOOLS)) == []
    assert engine._replay(call, TOOLS).tool == "list_documents"


def test_tool_called_records_a_result_digest_and_no_body(monkeypatch):
    tools = ScoutTools.build(SENTINEL_CORPUS)
    ((raw, _),) = tools.search("alpha")
    script = [DONE, search("alpha"), read_block(tools.rendered(raw)), REPORT]
    eid, gateway, _ = begin(monkeypatch, *script, corpus=SENTINEL_CORPUS)
    go(gateway, eid, SENTINEL_CORPUS)
    searched, read = payloads(eid, "tool_called")
    for payload, name, argument in ((searched, "search", "alpha"), (read, "read_block", raw)):
        digest = payload["result_sha256"]
        assert len(digest) == 64 and set(digest) <= set("0123456789abcdef")
        assert digest == true_digest(payload["tool_id"], name, argument, tools)
        assert digest != payload["output_sha256"]  # the model's output and the tool's result
    assert BODY not in json.dumps([e.payload for e in events_of(eid)])  # a digest, never a body


# the resume checks, modelled on the tampered-log test: the fingerprint doesn't see a changed text
# (it holds the corpus's identity), so replay is the one check that does


def patch_text(monkeypatch, which):
    """The tools give the same locators and other text, as an edited corpus would."""
    real_search, real_block = ScoutTools.search, ScoutTools.block

    def search(self, query):
        return [(loc, text + " SENTINEL-changed") for loc, text in real_search(self, query)]

    def block(self, raw):
        locator, text = real_block(self, raw)
        return locator, text + " SENTINEL-changed"

    monkeypatch.setattr(
        ScoutTools,
        "search" if which == "search" else "block",
        search if which == "search" else block,
    )


def interrupt_after_findings(monkeypatch, eid):
    real = engine.record

    def dying(log, event_id, actor, kind, payload, respondent_id=None):
        if event_id == "scouting:done":
            raise KeyboardInterrupt
        return real(log, event_id, actor, kind, payload, respondent_id)

    monkeypatch.setattr(engine, "record", dying)
    return real


def interrupt_in_the_experiments_call(monkeypatch, eid):
    return None  # the script's KeyboardInterrupt does it


def interrupt_after_the_draft(monkeypatch, eid):
    def dying(self, text):
        raise KeyboardInterrupt

    monkeypatch.setattr(Log, "write_spec", dying)


def never_written(eid) -> bool:
    return not (run.RUNS_DIR / eid / "spec.md").exists()


RESUMES = {
    "after findings_reported": ([], interrupt_after_findings),
    "at the experiment's call": ([KeyboardInterrupt()], interrupt_in_the_experiments_call),
    "after spec_drafted": ([], interrupt_after_the_draft),
}


@pytest.mark.parametrize("which", ["search", "block"])
@pytest.mark.parametrize("when", RESUMES)
def test_a_changed_result_aborts_every_resume_before_anything_is_used(monkeypatch, when, which):
    extra, interrupt = RESUMES[when]
    script = [DONE, SEARCH, read_block(R0), report(evidence(R0)), *extra]
    adapter = scripted(*script, EXPERIMENT, DRAFT)
    gateway = make_gateway(monkeypatch, adapter)
    eid = engine.start(gateway, REQUEST, None, corpus=CORPUS, bench=BENCH)
    with monkeypatch.context() as m:
        interrupt(m, eid)
        assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)
    before, calls = len(events_of(eid)), len(adapter.calls)
    with monkeypatch.context() as m:
        patch_text(m, which)  # the same locators, other text: the fingerprint can't tell
        error = raised(go, gateway, eid)
    assert isinstance(error, AgentAborted) and str(error) == "event_malformed:invalid_value"
    assert_no_sentinel("SENTINEL-changed", exc=error)
    assert len(events_of(eid)) == before and len(adapter.calls) == calls  # no event, no call
    assert never_written(eid)  # no spec.md, whichever phase the log was in
    assert go(gateway, eid).phase == "done"  # the control: the same resume, unpatched


# --- audit A12: the prompt cap and the history rule, end to end ---


def scout_first_prompt_size():
    view = scout.View(request=REQUEST, transcript=(), results=(), tools_left=8, rejection=None)
    return sum(len(m["content"]) for m in scout.messages(view, 10**9))


def test_the_prompt_cap_boundary_for_the_scout(monkeypatch):
    size = scout_first_prompt_size()
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "scout", size)
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT)
    assert go(gateway, eid).phase == "done"  # the control: exactly the cap
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "scout", size - 1)
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT)
    result = go(gateway, eid)
    assert finished(result) == engine.Result("stopped", "prompt_too_large", 0)
    assert len(adapter.calls) == 1  # the interviewer's: the scout's was never sent
    kinds = [e.kind for e in events_of(eid)]
    assert kinds == [
        "engagement_started",
        "model_call_charged",  # the interviewer's
        "phase_done",
        "engagement_stopped",  # no scout charge
    ]
    assert events_of(eid)[-1].payload == {"reason": "prompt_too_large", "counter": None}


def test_the_history_gives_way_before_the_engagement_stops(monkeypatch):
    script = [DONE, LIST, SEARCH, read_block(R0), REPORT]
    eid, gateway, adapter = begin(monkeypatch, *script)
    go(gateway, eid)
    state_ = fold(events_of(eid))
    results = tuple(engine._replay(c, TOOLS) for c in state_.tool_calls)
    view = scout.View(REQUEST, (), results, 5, None)
    sizes = {n: sum(len(m["content"]) for m in scout._messages(view, n)) for n in (2, 1, 0)}
    assert sizes[0] < sizes[1] < sizes[2]
    # a cap that holds one full result but not two: the report call still goes out
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "scout", sizes[1])
    eid, gateway, adapter = begin(monkeypatch, *script)
    assert go(gateway, eid).phase == "done"
    prompt = adapter.calls[4][1]["content"]  # the interviewer's, then the scout's fourth
    assert f"[t1] list_documents {scout.OLDER_NOTE}" in prompt
    assert scout.OLDER_NOTE in prompt.split("[t3]")[0]  # t1 and t2 are headers only
    assert f'<doc locator="{R0}">' in prompt.split("[t3]")[1]  # t3 is shown in full


def test_a_realistic_engagement_fits_every_cap_with_two_full_results():
    request = "r" * 252  # the size of demo/request.md
    transcript = tuple(
        (f"q{n} " + "q" * 146, "a" * 300) for n in range(8)
    )  # 150 and 300 characters
    cap = gateway_module.MAX_PROMPT_CHARS["scout"]
    big = tuple(
        scout.ToolView(f"t{n}", "read_block", R0, ((HITS[0], "w" * 2_200),)) for n in (1, 2)
    )
    view = scout.View(request, transcript, big, 6, None)
    prompt = scout.messages(view, cap)
    assert sum(len(m["content"]) for m in prompt) <= cap
    assert prompt == scout._messages(view, scout.FULL_RESULTS)  # both results in full: no degrading
    interview = interviewer.View(request, transcript, 1, 0)
    assert gateway_module.prompt_chars(interviewer.messages(interview)) <= cap
    findings = tuple((f"f{n}", "evidence", "c" * 200) for n in range(1, 9))
    draft = spec_writer.View(request, transcript, findings, None)
    assert gateway_module.prompt_chars(spec_writer.messages(draft, cap)) <= cap


def test_inputs_at_their_maximum_degrade_the_scout_prompt_and_do_not_stop_it():
    request = "r" * state.REQUEST_MAX
    transcript = tuple((f"q{n} " + "q" * 146, "a" * state.ANSWER_MAX) for n in range(8))
    cap = gateway_module.MAX_PROMPT_CHARS["scout"]
    big = tuple(
        scout.ToolView(f"t{n}", "read_block", R0, ((HITS[0], "w" * 2_200),)) for n in (1, 2)
    )
    view = scout.View(request, transcript, big, 6, None)
    prompt = scout.messages(view, cap)
    assert sum(len(m["content"]) for m in prompt) <= cap  # it still fits: not a stop
    assert prompt != scout._messages(view, scout.FULL_RESULTS)  # but with fewer full results


def test_a_residual_stop_remains_when_every_input_is_at_its_maximum():
    # the one way left to a prompt_too_large stop in the scout (ADR 0058): deterministic and coded.
    # With no result text, a prompt of maximal inputs is about 11.7k: long older headers pass 12 000
    request = "r" * state.REQUEST_MAX
    transcript = tuple(("q" * 500, "a" * state.ANSWER_MAX) for _ in range(8))
    cap = gateway_module.MAX_PROMPT_CHARS["scout"]
    reads = tuple(
        scout.ToolView(f"t{n}", "read_block", "l" * 1000, (("l" * 1000, "w" * 2_000),))
        for n in range(1, 9)
    )
    fits = scout.View(request, transcript, (), 8, None)  # control: no results, it fits
    assert sum(len(m["content"]) for m in scout.messages(fits, cap)) <= cap
    view = scout.View(request, transcript, reads, 0, None)
    assert sum(len(m["content"]) for m in scout.messages(view, cap)) > cap  # the headers alone


def test_the_interviewer_at_maximum_inputs_fits_its_cap():
    # ADR 0058: the request at its gate and the most question and answer pairs
    pairs = tuple(("q" * 500, "a" * state.ANSWER_MAX) for _ in range(7))
    view = interviewer.View("r" * state.REQUEST_MAX, pairs, 1, 2)
    size = gateway_module.prompt_chars(interviewer.messages(view))
    assert size == 10_351 <= gateway_module.MAX_PROMPT_CHARS["interviewer"]
    eight = interviewer.View("r" * state.REQUEST_MAX, (*pairs, pairs[0]), 0, 2)
    size = gateway_module.prompt_chars(interviewer.messages(eight))
    assert size == 11_361 <= gateway_module.MAX_PROMPT_CHARS["interviewer"]
    # the budget's 8 questions: a ninth is never asked


# --- audit A14 for the scout: a resume rebuilds the prompt, tool results included (ADR 0059) ---


def scout_stop_resume(monkeypatch, cap):
    """The interview done by a real run and a forged size stop after it: the scout's prompt then
    holds no tool result."""
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "scout", cap)
    eid, gateway, adapter = begin(monkeypatch, DONE, REPORT)
    interview_done = state.PhaseDone(phase="interviewing", reason="interviewer_done")
    forge(
        eid,
        charge_of("interviewer", "interviewing"),
        ("interviewer:interviewing:0:proposal", "interviewer", "phase_done", interview_done),
        stop_of(),
    )
    return raised(go, gateway, eid), adapter


def test_resume_checks_a_scout_prompt_too_large_stop_with_no_results(monkeypatch):
    size = scout_first_prompt_size()
    control, adapter = scout_stop_resume(monkeypatch, size - 1)  # it really was over the cap
    assert closed(control) and adapter.calls == []
    plant, adapter = scout_stop_resume(monkeypatch, size)  # it fitted: never the engine's stop
    assert shows(plant, "event_malformed:invalid_value") and adapter.calls == []


SCRIPT = [DONE, LIST, SEARCH, read_block(R0), REPORT]


def three_calls_then_a_forged_charge(monkeypatch, cap):
    """A real run under the scout `cap`, left after the third tool call with nothing open, then
    the fourth scout charge forged: its prompt carries three results, as degraded as `cap` makes
    them."""
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "scout", cap)
    eid, gateway, adapter = begin(monkeypatch, *SCRIPT)
    real = interrupts(monkeypatch, "scouting", lambda s: len(s.tool_calls) == 3)
    assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)
    monkeypatch.setitem(engine.STEPS, "scouting", real)
    forge(eid, charge_of("scout", "scouting", n=3))
    return eid, gateway, adapter


def test_resume_checks_a_charge_whose_history_the_cap_degraded(monkeypatch):
    eid, gateway, adapter = begin(monkeypatch, *SCRIPT)
    go(gateway, eid)
    state_ = fold(events_of(eid))
    results = tuple(engine._replay(c, TOOLS) for c in state_.tool_calls)
    assert len(results) == 3
    view = scout.View(REQUEST, (), results, 5, None)
    sizes = [sum(len(m["content"]) for m in scout._messages(view, n)) for n in (0, 1, 2)]
    assert sizes[0] < sizes[1] < sizes[2]
    floor = sizes[0]  # the cap that leaves every result as a header: the history degraded twice
    eid, gateway, adapter = three_calls_then_a_forged_charge(monkeypatch, floor)
    assert go(gateway, eid).phase == "done"  # the control: the fourth prompt is exactly the cap
    assert adapter.calls[-3][1]["content"].count(scout.OLDER_NOTE) == 3
    assert closed(raised(go, gateway, eid))  # a real log passes every resume check
    eid, gateway, adapter = three_calls_then_a_forged_charge(monkeypatch, floor - 1)
    calls = len(adapter.calls)
    assert shows(raised(go, gateway, eid), "event_malformed:invalid_value")
    assert len(adapter.calls) == calls  # the same prompt, one character over: nothing is sent


# --- #208: a search whose results the prompt still shows is not run again ---


def codes(eid: str) -> list[str]:
    return [p["code"] for p in payloads(eid, "proposal_rejected")]


def scout_prompts(adapter) -> list[str]:
    return [c[1]["content"] for c in adapter.calls if c[0]["content"] == scout.SYSTEM]


def test_a_refused_repeat_folds_and_counts_as_a_tool_call():
    folded = fold([*REPEATED, scharge(2), tool(2, "t2", "list_documents", None, [])])
    assert folded.repeats == 1 and [c.tool_id for c in folded.tool_calls] == ["t1", "t2"]
    spent = [TWO_TOOLS, *REPEATED[1:], scharge(2), reject(2, "tool_budget_exhausted")]
    assert fold(spent).last_rejection == "tool_budget_exhausted"  # one call and one repeat


def test_a_search_still_shown_is_refused_charged_and_noted(monkeypatch):
    script = [DONE, SEARCH, search("QUIETHOURS!"), REPORT]
    eid, gateway, adapter = begin(monkeypatch, *script)
    assert go(gateway, eid).tool_calls == 1
    assert rejection(eid) == {
        "code": "search_repeated",
        "detail": None,
        "output_sha256": rejection(eid)["output_sha256"],
    }
    charged = [e.event_id for e in events_of(eid) if e.kind == "model_call_charged"]
    assert [i for i in charged if i.startswith("scout:")] == [
        f"scout:scouting:{n}:call:0" for n in range(3)
    ]
    last = scout_prompts(adapter)[-1]
    assert scout.REPEAT_NOTE in last and "Tool calls left: 6" in last
    # the control: one word more is another search
    eid, gateway, _ = begin(monkeypatch, DONE, SEARCH, search("quietHours range"), REPORT)
    assert go(gateway, eid).tool_calls == 2 and codes(eid) == []


def test_a_search_no_longer_shown_may_be_repeated(monkeypatch):
    eid, gateway, _ = begin(monkeypatch, DONE, SEARCH, LIST, LIST, SEARCH, REPORT)
    assert go(gateway, eid).tool_calls == 4 and codes(eid) == []
    eid, gateway, _ = begin(monkeypatch, DONE, SEARCH, LIST, SEARCH, REPORT)  # still the last two
    assert go(gateway, eid).tool_calls == 2 and codes(eid) == ["search_repeated"]


def test_shown_means_the_prompt_the_scout_got(monkeypatch):
    listed = engine._view("t2", "list_documents", None, TOOLS)
    searched = engine._view("t1", "search", "quietHours", TOOLS)
    view = scout.View(REQUEST, (), (searched, listed), 6, None)
    cap = sum(len(m["content"]) for m in scout._messages(view, 1))  # room for one result
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "scout", cap)
    eid, gateway, adapter = begin(monkeypatch, DONE, SEARCH, LIST, SEARCH, REPORT)
    assert go(gateway, eid).tool_calls == 3 and codes(eid) == []
    third = scout_prompts(adapter)[2]
    assert f"[t1] search: quietHours {scout.OLDER_NOTE}" in third


class Looping(FakeAdapter):
    """A scout that sends the same search until its prompt says no tool call is left."""

    def complete(self, model, parameters, messages, schema=None, tools=None):
        if messages[0]["content"] != scout.SYSTEM:
            return super().complete(model, parameters, messages, schema, tools)
        self.calls.append([dict(m) for m in messages])
        spent = "Tool calls left: 0" in messages[1]["content"]
        return Completion(REPORT if spent else SEARCH, "stop")


def test_a_scout_that_only_repeats_still_reports(monkeypatch):
    adapter = Looping([Completion(text, "stop") for text in (DONE, EXPERIMENT, DRAFT)])
    gateway = make_gateway(monkeypatch, adapter)
    eid = engine.start(gateway, REQUEST, None, corpus=CORPUS, bench=BENCH)
    result = go(gateway, eid)
    assert (result.phase, result.tool_calls) == ("done", 1)
    assert codes(eid) == ["search_repeated"] * 7


def test_a_repeat_resets_the_malformed_streak_and_stores_only_a_hash(monkeypatch):
    first, again = search("zzsentinel quietHours"), search("QuietHours ZZSENTINEL")
    eid, gateway, _ = begin(monkeypatch, DONE, first, BAD, BAD, again, BAD, REPORT)
    assert go(gateway, eid).phase == "done"
    refused = payloads(eid, "proposal_rejected")[2]
    assert set(refused) == {"code", "detail", "output_sha256"}
    assert (refused["code"], refused["detail"]) == ("search_repeated", None)
    assert "QuietHours ZZSENTINEL" not in json.dumps([e.payload for e in events_of(eid)])
    eid, gateway, _ = begin(monkeypatch, DONE, first, BAD, BAD, BAD)  # the control
    assert go(gateway, eid).reason == "malformed_limit"


def test_a_repeat_hidden_by_its_own_note_runs_and_the_log_verifies(monkeypatch):
    searched = engine._view("t1", "search", "quietHours", TOOLS)
    view = scout.View(REQUEST, (), (searched,), 7, None)
    cap = sum(len(m["content"]) for m in scout._messages(view, 1))  # no room for the note
    monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "scout", cap)
    eid, gateway, adapter = begin(monkeypatch, DONE, SEARCH, SEARCH, SEARCH, REPORT)
    assert go(gateway, eid).tool_calls == 2 and codes(eid) == ["search_repeated"]
    assert f"[t1] search: quietHours {scout.OLDER_NOTE}" in scout_prompts(adapter)[2]
    assert engine.verify(gateway, eid, corpus=CORPUS, bench=BENCH).phase == "done"


def test_an_interrupt_after_a_refused_repeat_resumes_with_the_same_prompt(monkeypatch):
    script = [DONE, SEARCH, SEARCH, KeyboardInterrupt(), REPORT]
    eid, gateway, adapter = begin(monkeypatch, *script)
    assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)
    assert go(gateway, eid).phase == "done"
    interrupted, repeated = scout_prompts(adapter)[2:]
    assert interrupted == repeated and "Tool calls left: 6" in repeated


@pytest.mark.parametrize("tool_proposal", [SEARCH, LIST])
def test_refused_repeats_spend_the_tool_budget(monkeypatch, tool_proposal):
    script = [DONE, SEARCH, SEARCH, tool_proposal, REPORT]
    eid, gateway, adapter = begin(monkeypatch, *script, budget=Budget(tool_calls=2))
    assert go(gateway, eid).tool_calls == 1
    assert codes(eid) == ["search_repeated", "tool_budget_exhausted"]
    third = scout_prompts(adapter)[2]  # no call left after the repeat: ask for the report
    assert "Tool calls left: 0" in third and scout.REPORT_NOTE in third
    assert scout.REPEAT_NOTE not in third
    assert closed(raised(go, gateway, eid))  # every resume check passes on this log


def forged_search(monkeypatch, query: str, *first: str):
    """A real run left with the tool calls of `first` made and nothing open, then a charge and a
    search for `query` forged after them, with its true result: only the resume check can tell."""
    eid, gateway, _ = begin(monkeypatch, DONE, *first, REPORT)
    n = len(first)
    real = interrupts(monkeypatch, "scouting", lambda s: len(s.tool_calls) == n)
    assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)
    monkeypatch.setitem(engine.STEPS, "scouting", real)
    returned = [locator for locator, _ in TOOLS.search(query)]
    call, event_id = tool_event(f"t{n + 1}", "search", query, returned, n)
    forge(
        eid,
        charge_of("scout", "scouting", n=n),
        (event_id, "scout", "tool_called", call),
    )
    return gateway, eid


def test_resume_checks_a_logged_repeat_against_the_prompt(monkeypatch):
    gateway, eid = forged_search(monkeypatch, "QUIETHOURS", SEARCH)
    assert shows(raised(go, gateway, eid), "event_malformed:invalid_value")
    gateway, eid = forged_search(monkeypatch, "quietHours range", SEARCH)  # other words
    assert go(gateway, eid).phase == "done"
    gateway, eid = forged_search(monkeypatch, "QUIETHOURS", SEARCH, LIST, LIST)  # not shown
    assert go(gateway, eid).phase == "done"


def test_a_scout_out_of_tool_calls_is_told_to_report_at_once_and_after_a_bad_reply(monkeypatch):
    refused = Completion("", INVALID_OUTPUT)  # what the provider's 400 becomes (#218)
    script = [DONE, SEARCH, LIST, refused, refused, REPORT]
    eid, gateway, adapter = begin(monkeypatch, *script, budget=Budget(tool_calls=2))
    assert go(gateway, eid).phase == "done"
    assert codes(eid) == ["proposal_malformed"] * 2
    asked = [scout.REPORT_NOTE in prompt for prompt in scout_prompts(adapter)]
    assert asked == [False, False, True, True, True]  # from the first prompt with none left
    assert engine.verify(gateway, eid, corpus=CORPUS, bench=BENCH).phase == "done"


@pytest.mark.parametrize("name", ["REPEAT_NOTE", "REPORT_NOTE"])
def test_a_changed_note_aborts_the_resume(monkeypatch, name):
    eid, gateway, _ = begin(monkeypatch, DONE, REPORT)
    monkeypatch.setattr(scout, name, "Be brief.")
    assert str(raised(go, gateway, eid)) == "engagement_fingerprint_mismatch:templates"


@pytest.mark.parametrize(
    "tools",  # a query with no word equals the empty argument of a listing, which is no search
    [(LIST, search("???")), (search("???"), LIST)],
    ids=["a listing is not an earlier search", "a listing is not a repeat"],
)
def test_only_a_search_repeats_a_search(monkeypatch, tools):
    eid, gateway, _ = begin(monkeypatch, DONE, *tools, REPORT)
    assert go(gateway, eid).tool_calls == 2 and codes(eid) == []


# --- the last call the scout budget allows is offered no tool (B02, ADR 0082) ---

UNCITABLE = report(evidence("docs/nowhere.md#b0"))  # refused: no tool returned it
QUERIES = ["quietHours", "maxRetries", "nightly jobs", "cadence words", "teams", "options", "run"]


def late_in_the_scout(monkeypatch, *last):
    """Four refused reports and seven searches: 11 of the 12 scout calls, 7 of the 8 tool calls."""
    return begin(monkeypatch, DONE, *[UNCITABLE] * 4, *[search(q) for q in QUERIES], *last)


def test_the_last_scout_call_is_offered_no_tool_live_and_on_its_replay(monkeypatch):
    eid, gateway, adapter = late_in_the_scout(monkeypatch, KeyboardInterrupt(), REPORT)
    assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)
    assert go(gateway, eid).phase == "done"
    prompts_ = scout_prompts(adapter)
    assert len(prompts_) == 13  # twelve calls, the last one asked twice
    before, live, replayed = prompts_[-3:]
    assert before.endswith("Tool calls left: 2\n")  # the control: the call before it
    assert live.endswith(f"Tool calls left: 0\n{scout.REPORT_NOTE}") and replayed == live
    assert engine.verify(gateway, eid, corpus=CORPUS, bench=BENCH).phase == "done"


def test_the_call_before_the_last_is_replayed_as_first_sent(monkeypatch):
    # an open call is already charged: counted twice, its replay would ask for the report too early
    script = [DONE, *[UNCITABLE] * 4, *[search(q) for q in QUERIES[:-1]]]
    script += [KeyboardInterrupt(), search(QUERIES[-1]), REPORT]
    eid, gateway, adapter = begin(monkeypatch, *script)
    assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)
    assert go(gateway, eid).phase == "done"
    first, replayed = scout_prompts(adapter)[-3:-1]
    assert replayed == first and first.endswith("Tool calls left: 2\n")


def test_a_charged_abort_counts_towards_the_last_scout_call(monkeypatch):
    # audit B14: three refused reports, one abort that keeps its charge and seven searches are 11
    aborted = LlmAborted(LlmReason.PROVIDER_REQUEST_REJECTED)
    script = [DONE, aborted, *[UNCITABLE] * 3, *[search(q) for q in QUERIES], REPORT]
    eid, gateway, adapter = begin(monkeypatch, *script)
    assert raised(go, gateway, eid) is aborted
    assert go(gateway, eid).phase == "done"
    before, final = scout_prompts(adapter)[-2:]
    assert before.endswith("Tool calls left: 2\n")
    assert final.endswith(f"Tool calls left: 0\n{scout.REPORT_NOTE}")


def test_a_rate_limit_before_the_last_scout_call_does_not_ask_early(monkeypatch):
    # audit B14: the limited call gave its charge back, so call 11 is still not the last
    script = [DONE, *[UNCITABLE] * 4, *[search(q) for q in QUERIES[:-1]]]
    script += [ProviderUnavailable(86400), search(QUERIES[-1]), REPORT]
    eid, gateway, adapter = begin(monkeypatch, *script)
    assert isinstance(raised(go, gateway, eid), LlmAborted)
    assert go(gateway, eid).phase == "done"
    limited, again, final = scout_prompts(adapter)[-3:]
    assert again == limited and again.endswith("Tool calls left: 2\n")
    assert final.endswith(f"Tool calls left: 0\n{scout.REPORT_NOTE}")


@pytest.mark.parametrize(
    ("query", "tools", "refused"),
    [("job start", 8, []), (QUERIES[-1], 7, ["search_repeated"])],
    ids=["a new search runs", "a repeat is refused"],
)
def test_a_search_made_on_the_last_scout_call_anyway(monkeypatch, query, tools, refused):
    eid, gateway, _ = late_in_the_scout(monkeypatch, search(query))
    result = go(gateway, eid)
    assert (result.phase, result.reason, result.tool_calls) == (
        "stopped",
        "budget_exhausted",
        tools,
    )
    assert codes(eid)[4:] == refused
    assert engine.verify(gateway, eid, corpus=CORPUS, bench=BENCH).phase == "stopped"


def test_a_search_on_the_replay_of_the_last_scout_call_runs(monkeypatch):
    # audit B14: as on the live call, the search runs and is logged, and the budget then stops it
    eid, gateway, _ = late_in_the_scout(monkeypatch, KeyboardInterrupt(), search("job start"))
    assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)
    result = go(gateway, eid)
    assert (result.reason, result.tool_calls) == ("budget_exhausted", 8)
    assert codes(eid)[4:] == []
    assert engine.verify(gateway, eid, corpus=CORPUS, bench=BENCH).phase == "stopped"


# --- audit B07: two checks no test held ---


@pytest.mark.parametrize(
    ("result", "code"),
    [(None, None), ("f" * 64, "event_malformed:invalid_value")],
    ids=["the true digest", "a false digest"],
)
def test_verify_replays_the_last_tool_call_of_an_interrupted_scout(monkeypatch, result, code):
    """No later charge rebuilds a prompt from this call, so only the tool replay can tell."""
    eid, gateway, _ = begin(monkeypatch, DONE, KeyboardInterrupt())
    assert isinstance(raised(go, gateway, eid), KeyboardInterrupt)  # a charged, open scout call
    call, event_id = tool_event("t1", "search", "quietHours", HITS, result=result)
    forge(eid, (event_id, "scout", "tool_called", call))
    if code is None:
        assert engine.verify(gateway, eid, corpus=CORPUS, bench=BENCH).phase == "scouting"
    else:
        assert str(raised(engine.verify, gateway, eid, corpus=CORPUS, bench=BENCH)) == code


def test_data_coverage_counts_reads_apart_from_searches(monkeypatch):
    script = [DONE, SEARCH, search("maxRetries"), read_block(R0), REPORT]
    eid, gateway, _ = begin(monkeypatch, *script)
    assert go(gateway, eid).phase == "done"
    coverage = engine.data_report(fold(events_of(eid)), TOOLS).coverage
    assert (coverage.tool_calls, coverage.searches, coverage.reads) == (3, 2, 1)
