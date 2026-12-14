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
from test_agents_engine import STARTED, H, begun, charge, done, ev, stop

from specwalk.agents import engine, interviewer, scout, scout_tools, state
from specwalk.agents.errors import AgentAborted
from specwalk.agents.log import Actor, open_log
from specwalk.agents.scout_tools import ScoutTools
from specwalk.agents.state import Budget, ToolCalled, fold
from specwalk.llm.base import ProviderUnavailable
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
    assert f"[t3] read_block: {R0}" in last and "Tool calls left: 13" in last
    assert f'<doc locator="{R0}">' in last and "docs/options.md (" in last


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


def test_a_raw_locator_that_differs_from_its_rendered_form_is_rejected(monkeypatch):
    corpus = hostile_corpus({"a.md": '# Use "a" & <b>\n\nalpha body\n'})
    tools = ScoutTools.build(corpus)
    ((raw, _),) = tools.search("alpha")
    assert raw != tools.rendered(raw)
    script = [DONE, search("alpha"), report(evidence(raw)), report(evidence(tools.rendered(raw)))]
    eid, gateway, _ = begin(monkeypatch, *script, corpus=corpus)
    result = go(gateway, eid, corpus)
    assert rejection(eid)["code"] == "provenance_unseen"  # the raw form
    assert result.findings == 1  # the control: the rendered form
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
    assert scout.TOOLS_NOTE in adapter.calls[3][1]["content"]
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
    assert go(gateway, eid) == engine.Result("stopped", "malformed_limit", 0)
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
    assert result == engine.Result("stopped", "budget_exhausted", 1, 2, 0)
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
    assert go(gateway, eid) == engine.Result("stopped", "no_output", 0)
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


def tool_event(tool_id, tool, argument, returned, n=0):
    payload = {
        "tool_id": tool_id,
        "tool": tool,
        "argument": argument,
        "returned": returned,
        "output_sha256": H,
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
        "t1", "read_block", "docs/options.md#gone#b9:L1-L2", ["docs/options.md#gone#b9:L1-L2"]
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


def test_a_valid_scouting_log_folds_to_experimenting():  # the control for every plant below
    folded = fold([*REPORTED, SCOUT_DONE])
    assert folded.phase == "experimenting" and folded.reason is None
    assert folded.seen == {"L1", "L2"} and len(folded.tool_calls) == 2
    assert folded.findings is not None and len(folded.findings.findings) == 3
    assert fold(REPORTED).phase == "scouting" and fold(SEARCHED).open_call is False
    assert fold([*INTERVIEWED, stop("budget_exhausted", "scout_calls")]).phase == "stopped"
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
            {"question_id": "q1", "question": "Q?", "output_sha256": H},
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
    "an interview_calls stop during scouting": [
        *INTERVIEWED,
        stop("budget_exhausted", "interview_calls"),
    ],
    "a scout_calls stop during interviewing": [begun(), stop("budget_exhausted", "scout_calls")],
    "a budget stop with no counter": [*INTERVIEWED, stop("budget_exhausted", None)],
    "a malformed_limit stop with a counter": [*INTERVIEWED, stop("malformed_limit", "scout_calls")],
}


@pytest.mark.parametrize("plant", PLANTS)
def test_fold_aborts_on_a_planted_scouting_log(plant):
    error = raised(fold, PLANTS[plant])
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
    planted = state.QuestionAsked(question_id="q9", question=f"leak {BODY}", output_sha256=H)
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
