"""The renderer of `spec.md` (T4, #135; ADR 0056): every number comes from the records, model and
owner text can't forge structure, the bytes are the hash's. FakeAdapter and fake embedders only;
invented text only."""

import hashlib
import json
import re
import unicodedata
from typing import get_args

import pytest
from markdown_it import MarkdownIt
from support_agents import (
    BAD,
    BENCH,
    CORPUS,
    DONE,
    EXPERIMENT,
    REQUEST,
    Stakeholder,
    connections,  # noqa: F401  (a fixture)
    draft,
    make_gateway,
    no_real_embedder,  # noqa: F401  (a fixture)
    report,
    scripted,
    search,
)
from test_agents_scouting import R0, R1, TOOLS, contradiction, evidence, gap

from specwalk.agents import engine, interviewer, scout, spec_md, spec_writer
from specwalk.agents import gateway as gateway_module
from specwalk.agents.errors import AgentAborted
from specwalk.agents.gateway import Rejected, parse
from specwalk.agents.log import open_log
from specwalk.agents.state import (
    Budget,
    Coverage,
    DataReport,
    EngagementStopped,
    ExperimentMeasured,
    fold,
)
from specwalk.llm.base import ProviderUnavailable
from specwalk.rag.run import run_folder

pytestmark = pytest.mark.usefixtures("connections", "no_real_embedder")
HOSTILE = (
    "x\n# Forged heading\n===\n---\n![x](https://example.invalid/SENTINEL)\n<img src=x>\n"
    "```\n[l](u)\n- item\n+ item\n1. first\n  22) second\n> quote\r\n\ttabbed\rlast"
)
ONE_LINE = "# Forged ![x](https://example.invalid/SENTINEL) <img src=x> ``` [l](u) *b* _i_ ~s~ | |"


def ask(question: str, topic: str = "other") -> str:
    return json.dumps({"action": "ask", "question": question, "topic": topic})


class Run:
    """One engagement driven to `done` over the Lanternfile corpus, and what it left behind."""

    def __init__(self, monkeypatch, *, request=REQUEST, question="Who?", answer="Us.", claim="c",
                 goal="Suggest defaults.", text="Offer a set.", open_question="Which teams?",
                 findings=None, query=None, asks=None):  # fmt: skip
        found = findings or [evidence(R0, claim=claim), gap("t1"), contradiction(R0, R1)]
        cites = {"text": text, "findings": ["f1", "f2", "f3"][: len(found)], "stated_in": []}
        spec = json.dumps(
            {"goal": goal, "requirements": [cites], "open_questions": [open_question]}
        )
        searches = [search("quietHours")] + ([] if query is None else [search(query)])
        asks = [ask(question)] if asks is None else asks
        script = [*asks, DONE, *searches, report(*found), EXPERIMENT, spec]
        self.gateway = gateway = make_gateway(monkeypatch, scripted(*script))
        self.eid = engine.start(gateway, request, corpus=CORPUS, bench=BENCH)
        answers = Stakeholder(*[answer] * len(asks))
        self.result = engine.run(gateway, self.eid, answers, corpus=CORPUS, bench=BENCH)
        log = open_log(self.eid, "ro")
        try:
            self.events = log.events()
        finally:
            log.close()
        self.before = fold(self.events[:-1])  # the state `spec_written` was rendered from
        self.state = fold(self.events)
        self.report = engine.data_report(self.state, TOOLS)

    def render(self, state=None, report_=None, shown=None) -> str:
        data = report_ or self.report
        if shown is None:  # by default the generator saw every finding
            shown = frozenset(f.id for f in data.findings)
        return spec_md.render(self.eid, state or self.before, data, shown)

    def on_disk(self) -> bytes:
        from specwalk.rag.run import run_folder

        return (run_folder(self.eid) / "spec.md").read_bytes()


def test_the_file_is_the_render_and_the_hash_is_of_its_bytes(monkeypatch):
    run = Run(monkeypatch)
    text = run.render()
    assert run.on_disk() == text.encode("utf-8") and run.result.phase == "done"
    assert run.render() == text  # no clock: the same records give the same text
    assert text.endswith("\n") and "\r" not in text
    headings = [line for line in text.split("\n") if line.startswith("#")]
    assert headings == list(spec_md.HEADINGS)  # all of them, in the fixed order
    assert text.startswith("# Specification\n\nA demo")


# --- every number comes from the records ---

LINE = {
    "seen": r"- Documents with a block returned by tools: (\d+) of (\d+)",
    "blocks": r"- Blocks returned by tools: (\d+) of (\d+)",
    "cited": r"- Blocks cited by findings: (\d+)",
    "calls": r"- Tool calls: (\d+) \(searches (\d+), empty searches (\d+), reads (\d+)\)",
    "change": r"- Change: (\w+), (\w+) (\S+) -> (\S+)",
    "baseline": r"- Baseline: hits (\d+)/(\d+) \(retrieval_top_k (\S+), bm25_weight (\S+), "
    r"dense_weight (\S+)\)",
    "candidate": r"- Candidate: hits (\d+)/(\d+) \(retrieval_top_k (\S+), bm25_weight (\S+), "
    r"dense_weight (\S+)\)",
    "verdict": r"- Verdict: (\w+)",
}


def parsed(text: str) -> dict:
    found = {}
    for name, pattern in LINE.items():
        (match,) = re.findall(f"^{pattern}$", text, re.MULTILINE)
        found[name] = match
    return found


def demo_ids(first: int, last: int) -> list[str]:
    return [f"demo-q{n:02d}" for n in range(first, last + 1)]


def invented(run: Run, candidate_hits: int = 9):
    base = run.before.baseline
    measured = run.before.measured
    assert base is not None and measured is not None
    base = base.model_copy(update={"hits": 7, "total": 13, "hit_ids": demo_ids(1, 7)})
    config = measured.candidate.config.model_copy(update={"retrieval_top_k": 8})
    cand = measured.candidate.model_copy(
        update={
            "hits": candidate_hits,
            "total": 13,
            "config": config,
            "hit_ids": demo_ids(3, candidate_hits + 2),  # two of the baseline's are lost
        }
    )
    after = ExperimentMeasured.model_construct(candidate=cand, verdict="improved")
    state = run.before._replace(baseline=base, measured=after)
    coverage = Coverage(
        documents=53, blocks=411, documents_seen=19, blocks_seen=37, blocks_cited=5,
        tool_calls=14, searches=7, empty_searches=2, reads=6,
    )  # fmt: skip
    return state, DataReport(coverage=coverage, findings=run.report.findings)


# --- the topic of each question, and the named topics with none (#190) ---

NAMED = ("workflow", "baseline", "costly_error", "decision", "evidence")  # all but `other`
MEANS = {
    "workflow": "how the work is done today",
    "baseline": "how long, how often or how well it is done today",
    "costly_error": "the mistake that would do the most harm",
    "decision": "the build decision being considered",
    "evidence": "what would change the build decision",
    "other": "anything else",
}
BASELINE_MEANS = MEANS["baseline"]
TOPIC_1 = "- Topic 1 (the interviewer model's label): "
OTHER_LINE = f"{TOPIC_1}other (anything else)"
UNFILED = "- Named topics no question was filed under: "


def unfiled(*topics: str) -> str:
    return UNFILED + ("; ".join(f"{t} ({MEANS[t]})" for t in topics) or "None.")


def interview(text: str) -> list[str]:
    return [x for x in text.split("## Interview\n")[1].split("## Goal")[0].split("\n") if x]


def test_each_question_shows_its_topic_and_the_rest_are_listed(monkeypatch):
    asks = [ask("Which error?", "costly_error"), ask("Who does it?", "workflow")]
    run = Run(monkeypatch, asks=asks)
    got = interview(run.on_disk().decode("utf-8"))
    assert got[1:6] == [
        "- Question 1 (asked by the interviewer model):",
        "> Which error?",
        f"{TOPIC_1}costly_error (the mistake that would do the most harm)",
        "- Answer 1 (typed by the owner):",
        "> Us.",
    ]
    assert got[8] == (
        "- Topic 2 (the interviewer model's label): workflow (how the work is done today)"
    )
    assert got[-2:] == [spec_md.TOPIC_NOTE, unfiled("baseline", "decision", "evidence")]
    verified = engine.verify(run.gateway, run.eid, corpus=CORPUS, bench=BENCH)
    assert verified.spec_sha256 == run.result.spec_sha256


def test_an_interview_with_no_question_lists_every_named_topic(monkeypatch):
    got = interview(Run(monkeypatch, asks=[]).render())
    assert got == [spec_md.NO_QUESTION, spec_md.TOPIC_NOTE, unfiled(*NAMED)]


def test_other_is_shown_but_never_listed_and_all_five_give_none(monkeypatch):
    assert interview(Run(monkeypatch).render())[-1] == unfiled(*NAMED)
    every = Run(monkeypatch, asks=[ask("Q?", topic) for topic in NAMED])  # the control
    assert interview(every.render())[-1] == UNFILED + "None."


def in_a_quote(text: str, line: str) -> bool:
    depth = 0
    for token in parse_markdown(text):
        depth += {"blockquote_open": 1, "blockquote_close": -1}.get(token.type, 0)
        if token.type == "inline" and line in token.content:
            return depth > 0
    raise AssertionError("the line is in no paragraph")


def test_the_topic_note_is_not_part_of_the_owners_quoted_answer(monkeypatch):
    text = Run(monkeypatch).render()
    assert not in_a_quote(text, spec_md.TOPIC_NOTE)
    glued = text.replace("\n\n" + spec_md.TOPIC_NOTE, "\n" + spec_md.TOPIC_NOTE)
    assert glued != text and in_a_quote(glued, spec_md.TOPIC_NOTE)  # the control: the blank line


def test_topics_that_do_not_match_the_answers_abort(monkeypatch):
    run = Run(monkeypatch)
    for plant in ((), ("other", "other")):
        with pytest.raises(AgentAborted, match="event_malformed:invalid_value"):
            run.render(run.before._replace(topics=plant))
    assert run.render()  # the control


def test_the_topic_texts_are_fingerprinted():
    for line in (spec_md.TOPIC_NOTE, spec_md.F_NAMED, spec_md.F_TOPIC, spec_md.F_UNASKED):
        assert line in spec_md.TEMPLATE
    for topic, meaning in MEANS.items():
        assert f"{topic} ({meaning})" in spec_md.TEMPLATE


def test_every_number_comes_from_the_records(monkeypatch):
    run = Run(monkeypatch)
    state, data = invented(run)
    shown = parsed(run.render(state, data))
    assert shown["seen"] == ("19", "53") and shown["blocks"] == ("37", "411")
    assert shown["cited"] == "5" and shown["calls"] == ("14", "7", "2", "6")
    assert shown["baseline"] == ("7", "13", "5", "1.0", "1.0")
    assert shown["candidate"] == ("9", "13", "8", "1.0", "1.0")
    assert shown["change"] == ("larger_top_k", "retrieval_top_k", "5", "8")
    # the negative control: a different record gives a different line
    other = parsed(run.render(*invented(run, candidate_hits=10)))
    assert other["candidate"][0] == "10" and other["candidate"] != shown["candidate"]
    assert "- Questions: hit in both 5, gained 5, lost 2, hit in neither 1\n" in run.render(
        *invented(run, candidate_hits=10)
    )
    text = run.render(state, data)
    fingerprints = (state.baseline.fingerprint, state.measured.candidate.fingerprint)  # type: ignore[union-attr]
    for sha in (*fingerprints, state.started.request_sha256, state.draft.output_sha256):  # type: ignore[union-attr]
        assert text.count(sha) >= 1
    assert "- Questions: hit in both 5, gained 4, lost 2, hit in neither 2\n" in text
    assert "- Gained: demo-q08, demo-q09, demo-q10, demo-q11\n" in text
    assert "- Lost: demo-q01, demo-q02\n" in text
    count = state.started.fingerprint["dev_questions"]["count"]
    assert f"- Question set: {count} questions, sha256 " in text


def test_digits_sit_only_in_code_written_lines_or_in_quoted_and_requirement_lines(monkeypatch):
    # audit A10: code writes the numbers of three sections; a number in a claim is the model's
    run = Run(
        monkeypatch, request="plain", question="Who", answer="plain", claim="Retries run 3 times"
    )
    text = run.render()
    allowed = r"^(> |- (Documents|Blocks|Tool|Change|Baseline|Candidate|Questions|Gained|Lost|"
    allowed += r"Verdict|Question set|"
    allowed += r"Corpus|Request|Spec draft|Render|Engagement|R\d+ cites|f\d+ (\(|status|search)|"
    allowed += r"Question \d|Topic \d|"
    allowed += r"Answer \d|R\d+:))"
    for line in text.split("\n"):
        if re.search(r"\d", line) and line not in spec_md.TEMPLATE:
            assert re.match(allowed, line), line  # a digit only on a code line or a quoted one
    digit_lines = [line for line in text.split("\n") if re.search(r"\d", line)]
    assert "> Retries run 3 times" in digit_lines  # the control: a model number does get in


def test_a_numeric_scout_claim_is_quoted_under_the_claims_label(monkeypatch):
    run = Run(monkeypatch, claim="Retries run 3 times")
    findings = run.render().split("## Findings")[1].split("## Data coverage")[0]
    assert spec_md.CLAIMS in findings and "A number in it is the model's" in spec_md.CLAIMS
    assert findings.index(spec_md.CLAIMS) < findings.index("> Retries run 3 times")


def test_the_limitation_says_which_numbers_code_wrote(monkeypatch):
    text = Run(monkeypatch).render()
    limit = "numbers in quoted or model text are not checked"
    assert limit in text.split("## Limitations")[1] and limit in " ".join(spec_md.LIMITATIONS)


def test_a_numeric_requirement_is_refused_and_a_spelled_one_is_labelled(monkeypatch):
    def drafted(text: str):
        requirement = {"text": text, "findings": [], "stated_in": []}
        body = {"goal": "A goal.", "requirements": [requirement]}
        return parse(json.dumps({**body, "open_questions": []}), spec_writer.Draft)

    refused = drafted("Support Node 20")
    assert isinstance(refused, Rejected) and refused.detail == "invalid_value"
    assert not isinstance(drafted("Support Node twenty"), Rejected)  # the control
    # a documented limit: a digit right after a letter passes, and is labelled, not checked
    assert not isinstance(drafted("guarantee p99%"), Rejected)
    run = Run(monkeypatch, text="guarantee p99%")
    text = run.render()
    assert text.index(spec_md.REQUIREMENTS) < text.index("- R1: guarantee p99%")
    assert spec_md.QUESTIONS in text and text.index(spec_md.QUESTIONS) < text.index("- Which teams")


# --- model and owner text can't forge structure ---


def structure_problems(text: str, expected=spec_md.HEADINGS) -> list[str]:
    fixed = set(spec_md.TEMPLATE) | set(expected)
    problems = []
    headings = {line for line in text.split("\n") if line.startswith("#")}
    if headings != set(expected):
        problems.append("headings")
    for line in text.split("\n"):
        ok = line == "" or line in fixed or line.startswith(("> ", "- "))
        if not ok or line.startswith("# ") and line not in expected:
            problems.append(f"line {line!r}")
    for bad in ("![", "<img", "```", "](u)", "\r", "\t"):
        if bad in text:
            problems.append(bad)
    return problems


def hostile_run(monkeypatch) -> Run:
    return Run(
        monkeypatch, request=HOSTILE, question=HOSTILE, answer=HOSTILE, claim=HOSTILE,
        goal="===", text=ONE_LINE, open_question="---",
    )  # fmt: skip


def test_model_and_owner_text_cannot_forge_structure(monkeypatch):
    run = hostile_run(monkeypatch)
    text = run.render()
    assert structure_problems(text) == []
    assert "> 1\\. first" in text and "> &#32;&#32;22\\) second" in text  # no numbered list
    assert "SENTINEL" in text  # the control: the hostile text is in the file, only inert
    assert "\\=\\=\\=" not in text and "> \\===" in text  # `===` is escaped at its start
    assert run.on_disk() == text.encode("utf-8")


def test_the_structure_check_bites_when_the_escape_or_the_prefix_is_removed(monkeypatch):
    run = hostile_run(monkeypatch)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(spec_md, "md", lambda text: text)
        assert structure_problems(run.render())
    with pytest.MonkeyPatch.context() as m:  # the prefix removed: the `===` line stands alone
        m.setattr(spec_md, "QUOTE", "")
        m.setattr(spec_md, "ITEM", "")
        m.setattr(spec_md, "F_REQUIREMENT", "{text}")
        m.setattr(spec_md, "F_ITEM", "{text}")
        problems = structure_problems(run.render())
        assert any(p.startswith("line") for p in problems)


@pytest.mark.parametrize("field", ["request", "goal"])
def test_a_lone_surrogate_renders_and_encodes(monkeypatch, field):
    run = Run(monkeypatch, **{field: "a\ud800b"})
    text = run.render()
    assert text.encode("utf-8") == run.on_disk()  # encode() raises on a lone surrogate
    assert "\ufffd" in text and "\ud800" not in text


def test_a_lone_surrogate_in_an_answer_a_question_or_a_claim_renders_too(monkeypatch):
    # the payload models refuse them (below), so the renderer is tried on records built past them
    run = Run(monkeypatch)
    first = run.report.findings[0]
    finding = first.model_construct(  # past validation, which refuses the surrogate
        id=first.id,
        finding=first.finding.model_construct(**{**dict(first.finding), "claim": "a\ud800b"}),
    )
    data = DataReport.model_construct(
        coverage=run.report.coverage, findings=[finding, *run.report.findings[1:]]
    )
    state = run.before._replace(transcript=(("q\ud800", "a\ud800b"),))
    text = run.render(state, data)
    assert text.encode("utf-8") and "\ud800" not in text and text.count("\ufffd") == 3


def test_a_question_a_claim_and_an_answer_with_a_lone_surrogate_never_reach_the_log(monkeypatch):
    bad = "a\ud800b"
    assert isinstance(parse(ask(bad), interviewer.Proposal), Rejected)
    assert isinstance(parse(report(evidence(R0, claim=bad)), scout.Proposal), Rejected)
    with pytest.raises(AgentAborted, match="answer_malformed:invalid_value"):
        Run(monkeypatch, answer=bad)


def test_the_bytes_on_disk_are_the_rendered_text_with_lf_and_a_crlf_write_would_fail(monkeypatch):
    request = "line one\r\nline two\rline\tthree\n"
    run = Run(monkeypatch, request=request, answer="a\r\nb\tc", claim="x\r\ny")
    text = run.render()
    assert run.on_disk() == text.encode("utf-8") and b"\r" not in run.on_disk()
    assert "\t" not in text and "    three" in text  # a tab is four spaces
    assert "> line one\n> line two\n> line    three\n> \n" in text  # CRLF and CR end a line
    assert text.replace("\n", "\r\n").encode("utf-8") != run.on_disk()  # the control
    logged = run.events[-1].payload
    assert logged["sha256"] == hashlib.sha256(run.on_disk()).hexdigest()
    assert logged["size"] == len(run.on_disk())


def test_findings_are_grouped_by_kind_and_a_gap_shows_its_searches(monkeypatch):
    run = Run(monkeypatch, claim="found it")
    text = run.render()
    evidence_part = text.split("### Evidence")[1].split("### Gaps")[0]
    gaps_part = text.split("### Gaps")[1].split("### Contradictions")[0]
    contra_part = text.split("### Contradictions")[1].split("## Data coverage")[0]
    assert "- f1 (evidence): locators " in evidence_part and "> found it" in evidence_part
    assert "- f2 (gap): searches t1\n" in gaps_part
    assert "- f2 search t1, blocks returned: 2, query:\n> quietHours\n" in gaps_part
    assert "> quietHours" not in evidence_part + contra_part  # only a gap lists its searches
    assert "- f3 (contradiction): locators " in contra_part
    assert "f2" not in evidence_part and "f1" not in gaps_part
    # an evidence line lists its raw locators, escaped
    assert spec_md.md(run.report.findings[0].finding.locators[0]) in evidence_part


def test_no_findings_give_none_and_a_requirement_with_no_citation_is_labelled(monkeypatch):
    gateway = make_gateway(monkeypatch, scripted(DONE, report(), EXPERIMENT, draft()))
    eid = engine.start(gateway, REQUEST, corpus=CORPUS, bench=BENCH)
    engine.run(gateway, eid, Stakeholder(), corpus=CORPUS, bench=BENCH)
    log = open_log(eid, "ro")
    events = log.events()
    log.close()
    state = fold(events[:-1])
    text = spec_md.render(eid, state, engine.data_report(state, TOOLS), frozenset())
    for heading in ("### Evidence", "### Gaps", "### Contradictions"):
        assert text.split(heading)[1].lstrip("\n").startswith("None.")
    assert f"- {spec_md.NO_CITE}" in text
    assert spec_md.GAPS not in text  # no gap, nothing to qualify
    assert f"## Interview\n\n{spec_md.NO_QUESTION}\n" in text
    assert spec_md.INTERVIEW not in text and "from the interview" not in text
    asked = Run(monkeypatch).render()  # the control: one question was asked
    assert spec_md.INTERVIEW in asked and spec_md.NO_QUESTION not in asked
    assert spec_md.NO_CITE not in asked  # findings and no source


# --- what became of each finding, and what a gap rests on (#187) ---


def statuses(text: str) -> list[str]:
    return [line for line in text.split("\n") if re.match(r"- f\d+ status: ", line)]


def test_every_finding_has_exactly_one_status_line(monkeypatch):
    run = Run(monkeypatch)
    draft_ = run.before.draft
    assert draft_ is not None
    one = draft_.requirements[0]
    cites = [one.model_copy(update={"findings": ids}) for ids in (["f1"], [], ["f1"])]
    state = run.before._replace(draft=draft_.model_copy(update={"requirements": cites}))
    text = run.render(state, shown=frozenset({"f1", "f2"}))
    assert statuses(text) == [
        "- f1 status: shown, cited by R1, R3",
        "- f2 status: shown, cited by no requirement",
        "- f3 status: not shown for the accepted draft (prompt limit)",
    ]
    assert spec_md.CLAIMS + "\n\n" + spec_md.LINKS + "\n" in text  # two paragraphs
    control = statuses(run.render(state))  # all three shown
    assert control[2] == "- f3 status: shown, cited by no requirement"


def test_two_gaps_show_the_blocks_their_searches_returned(monkeypatch):
    found = [evidence(R0), gap("t2"), gap("t1")]  # t2 finds nothing, t1 the quietHours blocks
    run = Run(monkeypatch, findings=found, query="zzzq")
    gaps_part = run.render().split("### Gaps")[1].split("### Contradictions")[0]
    assert gaps_part.startswith(f"\n\n{spec_md.GAPS}\n")
    assert "- f2 search t2, blocks returned: 0, query:\n> zzzq\n" in gaps_part
    assert "- f3 search t1, blocks returned: 2, query:\n> quietHours\n" in gaps_part


def test_a_gap_citing_a_search_the_log_lacks_aborts(monkeypatch):
    run = Run(monkeypatch)
    assert run.render()  # the control: the full record renders
    with pytest.raises(AgentAborted, match="event_malformed:invalid_value"):
        run.render(run.before._replace(tool_calls=()))


# --- records the document needs ---


def test_a_missing_or_malformed_record_aborts_event_malformed(monkeypatch):
    run = Run(monkeypatch)
    assert run.render()  # the control
    state = run.before
    for field in ("baseline", "proposed", "measured", "draft"):
        with pytest.raises(AgentAborted, match="event_malformed:invalid_value"):
            run.render(state._replace(**{field: None}))
    fingerprint = state.started.fingerprint

    def with_fingerprint(**change):
        changed = {k: v for k, v in fingerprint.items() if k not in change} | {
            k: v for k, v in change.items() if v is not None
        }
        return state._replace(started=state.started.model_copy(update={"fingerprint": changed}))

    for change in (
        {"dev_questions": None},  # the key is missing
        {"dev_questions": {"count": 0, "sha256": "a" * 64}},
        {"dev_questions": {"count": 3, "sha256": "A" * 64}},
        {"dev_questions": {"count": 3, "sha256": "a" * 64, "extra": 1}},
        {"corpus": None},
        {"corpus": {**fingerprint["corpus"], "sha": "zz"}},
    ):
        with pytest.raises(AgentAborted, match=r"event_malformed:(invalid_value|unknown_field)"):
            run.render(with_fingerprint(**change))
    assert run.render(with_fingerprint(dev_questions={"count": 3, "sha256": "a" * 64}))
    drafted = state.draft
    assert drafted is not None
    cited = drafted.requirements[0].model_copy(update={"findings": ["f9"]})
    unknown = state._replace(draft=drafted.model_copy(update={"requirements": [cited]}))
    with pytest.raises(AgentAborted, match="event_malformed:invalid_value"):
        run.render(unknown)  # a citation the report lacks (the fold stops it earlier, too)
    answered = drafted.requirements[0].model_copy(update={"stated_in": ["q9"]})
    past = state._replace(draft=drafted.model_copy(update={"requirements": [answered]}))
    with pytest.raises(AgentAborted, match="event_malformed:invalid_value"):
        run.render(past)  # an answer the transcript lacks


# --- audit A09: indentation can't open a code block, a list or a quote of its own ---

CODE_LIKE = [
    "    code",
    "\tcode",
    "  - nested",
    "   # h",
    "<div>x</div>",
    "1. x",
    "```",
    "---",
    "> q",
]
FORBIDDEN = {"code_block", "fence", "html_block", "hr", "ordered_list_open"}
FORBIDDEN_INLINE = {"html_inline", "image", "link_open"}


def parse_markdown(text: str):
    return MarkdownIt("commonmark").parse(text)


def structure_of(text: str, expected=spec_md.HEADINGS) -> list[str]:
    """What a CommonMark parser makes of the document, beyond the fixed structure."""
    tokens = parse_markdown(text)
    problems = []
    headings = [
        f"{t.markup} {tokens[i + 1].content}"
        for i, t in enumerate(tokens)
        if t.type == "heading_open"
    ]
    if headings != list(expected):
        problems.append("headings")
    quote_depth = list_depth = 0
    for token in tokens:
        problems += [token.type] * (token.type in FORBIDDEN)
        problems += [c.type for c in token.children or [] if c.type in FORBIDDEN_INLINE]
        if token.type == "blockquote_open":
            quote_depth += 1
            problems += ["nested quote"] * (quote_depth > 1 or list_depth > 0)
        if token.type == "blockquote_close":
            quote_depth -= 1
        if token.type == "bullet_list_open":
            list_depth += 1
            problems += ["list in a list or a quote"] * (list_depth > 1 or quote_depth > 0)
        if token.type == "bullet_list_close":
            list_depth -= 1
        if quote_depth and token.type not in (
            "blockquote_open",
            "blockquote_close",
            "paragraph_open",
            "paragraph_close",
            "inline",
        ):
            problems.append(f"{token.type} in a quote")
    return problems


def code_like_state(run: Run):
    """The records with the code-like lines in every field the owner and the model write."""
    hostile = "\n".join(CODE_LIKE)
    draft = run.before.draft
    assert draft is not None
    requirement = draft.requirements[0].model_copy(update={"text": CODE_LIKE[0]})
    texts = [requirement.model_copy(update={"text": line}) for line in CODE_LIKE]
    draft = draft.model_copy(
        update={"goal": hostile, "requirements": texts, "open_questions": list(CODE_LIKE)}
    )
    started = run.before.started.model_copy(update={"request": hostile})
    findings = [
        f.model_copy(update={"finding": f.finding.model_copy(update={"claim": hostile})})
        for f in run.report.findings
    ]
    state = run.before._replace(draft=draft, started=started, transcript=((hostile, hostile),))
    state = state._replace(
        tool_calls=tuple(c.model_copy(update={"argument": hostile}) for c in state.tool_calls)
    )
    return state, DataReport(coverage=run.report.coverage, findings=findings)


def test_parsed_markdown_has_only_the_fixed_structure(monkeypatch):
    run = Run(monkeypatch)
    assert structure_of(run.render()) == []  # the control: an ordinary document
    state, data = code_like_state(run)
    text = run.render(state, data)
    assert structure_of(text) == []
    assert "&#32;&#32;&#32;&#32;code" in text  # the four spaces are there, as entities
    assert "SENTINEL" not in text and "<div>" not in text  # nothing raw


def test_the_structure_check_bites_when_the_indent_encoding_is_removed(monkeypatch):
    run = Run(monkeypatch)
    state, data = code_like_state(run)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(spec_md, "_INDENT", re.compile("(?!)"))  # matches nothing: spaces stay spaces
        problems = structure_of(run.render(state, data))
    assert "code_block" in problems


# --- a gap's queries are the scout's text, quoted (#187) ---


def with_query(run: Run, query: str):
    calls = tuple(c.model_copy(update={"argument": query}) for c in run.before.tool_calls)
    return run.before._replace(tool_calls=calls)


@pytest.mark.parametrize("line", CODE_LIKE)
def test_a_hostile_query_stays_inert(monkeypatch, line):
    run = Run(monkeypatch)
    assert structure_of(run.render(with_query(run, line))) == []


def test_the_query_check_bites_when_md_does_nothing(monkeypatch):
    run = Run(monkeypatch)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(spec_md, "md", lambda text: text)
        # disabling `md` unescapes locators and claims too: the pair pins it on the query
        assert structure_of(run.render(with_query(run, "quiet hours"))) == []
        assert structure_of(run.render(with_query(run, CODE_LIKE[0])))


def test_a_hostile_query_from_the_scout_is_quoted_and_inert(monkeypatch):
    hostile = "# Forged ![x](https://example.invalid/SENTINEL) <img src=x> ``` [l](u)"
    run = Run(monkeypatch, findings=[evidence(R0), gap("t2")], query=hostile)
    text = run.render()
    assert structure_problems(text) == [] and structure_of(text) == []
    assert "> " + spec_md.md(hostile) + "\n" in text  # the control: it is in the file, inert


# --- a stopped engagement's report (#189) ---

PHASES = ("interviewing", "scouting", "experimenting", "specifying")
REFUSED_CHANGE = json.dumps({"intervention": "graph_rag", "value": 1})
# a report's headings once it lists findings, and before it does
FULL = (spec_md.STOPPED_TITLE, *spec_md.HEADINGS[1:])
SHORT = (spec_md.STOPPED_TITLE, *spec_md.HEADINGS[1:6], *spec_md.HEADINGS[9:])
SEARCHED = [ask("Who?"), DONE, search("quietHours")]
FOUND = [*SEARCHED, report(evidence(R0, claim="a claim"), gap("t1"))]


class Stopped:
    """One engagement driven to a stop over the Lanternfile corpus, and what it left behind."""

    def __init__(self, monkeypatch, *script, budget=None, request=REQUEST, answer="Us."):
        gateway = make_gateway(monkeypatch, scripted(*script))
        self.eid = engine.start(gateway, request, budget, corpus=CORPUS, bench=BENCH)
        self.result = engine.run(gateway, self.eid, Stakeholder(answer), corpus=CORPUS, bench=BENCH)
        log = open_log(self.eid, "ro")
        try:
            self.events = log.events()
        finally:
            log.close()
        assert self.events[-1].kind == "engagement_stopped"
        self.state = fold(self.events[:-1])  # the state before the stop still has its phase
        self.reason = self.events[-1].payload["reason"]
        self.report = engine.data_report(self.state, TOOLS)

    def render(self, state=None, report_=None) -> str:
        data = report_ or self.report
        return spec_md.render_stopped(self.eid, state or self.state, data, self.reason)

    def on_disk(self) -> bytes:
        return (run_folder(self.eid) / "stopped.md").read_bytes()


def headed(text: str) -> dict[str, list[str]]:
    """Each heading's own lines, blank lines dropped."""
    out: dict[str, list[str]] = {}
    body: list[str] = []
    for line in text.split("\n"):
        if line.startswith("#"):
            body = out.setdefault(line, [])
        elif line:
            body.append(line)
    return out


def stopped_in(monkeypatch, phase: str) -> Stopped:
    """A stop in each phase, each for a different reason."""
    if phase == "interviewing":
        monkeypatch.setitem(gateway_module.MAX_PROMPT_CHARS, "interviewer", 1)
        return Stopped(monkeypatch)
    if phase == "scouting":
        return Stopped(monkeypatch, *SEARCHED, *[ProviderUnavailable()] * 4)
    if phase == "experimenting":
        return Stopped(monkeypatch, *FOUND, REFUSED_CHANGE, budget=Budget(experiment_calls=1))
    return Stopped(monkeypatch, *FOUND, EXPERIMENT, BAD, BAD, BAD)


REASONS = dict(
    zip(PHASES, ("prompt_too_large", "no_output", "budget_exhausted", "malformed_limit"),
        strict=True)
)  # fmt: skip


@pytest.mark.parametrize("phase", PHASES)
def test_a_stop_in_each_phase_renders_exactly_what_was_reached(monkeypatch, phase):
    run = stopped_in(monkeypatch, phase)
    assert (run.state.phase, run.reason) == (phase, REASONS[phase])
    text = run.render()
    assert run.on_disk() == text.encode("utf-8")
    assert not (run_folder(run.eid) / "spec.md").exists()
    listed = phase in ("experimenting", "specifying")
    got = headed(text)
    assert tuple(got) == (FULL if listed else SHORT)
    no_result = [spec_md.ENDED_HERE] if phase == "specifying" else [spec_md.NOT_REACHED]
    why = spec_md.STOPS[run.reason]
    assert got[spec_md.STOPPED_TITLE] == [
        spec_md.F_STOPPED.format(phase=phase, reason=run.reason, why=why),
        spec_md.INTRO,
        spec_md.F_ENGAGEMENT.format(id=run.eid),
    ]
    assert got["## Request"] == [spec_md.YOURS, "> " + REQUEST]
    asked = [spec_md.INTERVIEW, spec_md.F_QUESTION.format(n=1), "> Who?", OTHER_LINE]
    asked += [spec_md.F_ANSWER.format(n=1), "> Us."]
    expected = [spec_md.NO_QUESTION] if phase == "interviewing" else asked
    assert got["## Interview"] == [*expected, spec_md.TOPIC_NOTE, unfiled(*NAMED)]
    for heading in ("## Goal", "## Requirements", "## Open questions"):
        assert got[heading] == no_result

    if not listed:
        ended = spec_md.ENDED_HERE if phase == "scouting" else spec_md.NOT_REACHED
        assert got["## Findings"] == [ended]
    else:
        assert got["## Findings"] == [spec_md.CLAIMS]
        assert got["### Evidence"][0].startswith("- f1 (evidence): locators ")
        assert got["### Evidence"][1:] == ["> a claim"]
        assert got["### Gaps"][0] == spec_md.GAPS
        assert got["### Gaps"][-2:] == [
            "- f2 search t1, blocks returned: 2, query:",
            "> quietHours",
        ]
        assert got["### Contradictions"] == [spec_md.NONE]

    counts = run.report.coverage.model_dump()
    coverage = [line.format(**counts) for line in spec_md.F_COVERAGE]
    assert got["## Data coverage"] == (
        [spec_md.NOT_REACHED] if phase == "interviewing" else coverage
    )

    experiment = got["## Retrieval experiment"]
    base, measured = run.state.baseline, run.state.measured
    if phase in ("interviewing", "scouting"):
        assert experiment == [spec_md.NOT_REACHED]
    elif phase == "experimenting":
        assert base is not None and measured is None
        assert experiment[0].startswith(f"- Baseline: hits {base.hits}/{base.total} (")
        assert experiment[1] == f"- Baseline fingerprint: {base.fingerprint}"
        assert experiment[2].startswith("- Question set: 3 questions, sha256 ")
        assert experiment[3:] == [spec_md.ENDED_HERE]
    else:
        assert base is not None and measured is not None
        starts = ("Change", "Baseline", "Candidate", "Questions", "Gained", "Lost", "Verdict")
        starts += ("Baseline fingerprint", "Candidate fingerprint", "Question set")
        assert len(experiment) == len(starts) + 1
        assert all(x.startswith(f"- {s}:") for x, s in zip(experiment, starts, strict=False))
        assert experiment[-1] == spec_md.EXPERIMENT_NOTE
        assert f"- Candidate fingerprint: {measured.candidate.fingerprint}" in experiment

    limits = list(spec_md.LIMITATIONS[3:])
    if phase == "specifying":
        limits = [spec_md.LIMITATIONS[2], *limits]
    if listed:
        limits = [spec_md.LIMITATIONS[1], *limits]
    assert got["## Limitations"] == limits
    provenance = got["## Provenance"]
    assert [line.split(":")[0] for line in provenance] == [
        "- Corpus",
        "- Request sha256",
        "- Render version",
    ]
    assert provenance[-1] == f"- Render version: {spec_md.SPEC_RENDER_VERSION}"
    # nothing that needs a draft, anywhere
    for absent in (spec_md.LINKS, spec_md.GOAL, spec_md.REQUIREMENTS, spec_md.QUESTIONS):
        assert absent not in text
    assert "status:" not in text and "Spec draft" not in text
    assert (spec_md.EXPERIMENT_NOTE in text) == (phase == "specifying")
    assert (spec_md.CLAIMS in text) == listed


def test_a_stop_in_the_interview_after_a_question_shows_its_topic(monkeypatch):
    run = Stopped(monkeypatch, ask("Who?", "baseline"), BAD, BAD, BAD)
    assert run.state.phase == "interviewing"
    text = run.render()
    assert run.on_disk() == text.encode("utf-8")
    got = headed(text)["## Interview"]
    assert f"{TOPIC_1}baseline ({BASELINE_MEANS})" in got
    assert got[-2:] == [spec_md.TOPIC_NOTE, unfiled("workflow", *NAMED[2:])]


def test_a_report_with_no_findings_keeps_none_under_each_kind(monkeypatch):
    run = Stopped(monkeypatch, DONE, report(), BAD, BAD, BAD)
    got = headed(run.render())
    assert got["## Findings"] == [spec_md.CLAIMS]
    for heading in ("### Evidence", "### Gaps", "### Contradictions"):
        assert got[heading] == [spec_md.NONE]


def test_a_scouting_stop_with_no_tool_call_is_not_an_interview_stop(monkeypatch):
    run = Stopped(monkeypatch, DONE, BAD, BAD, BAD)
    first = headed(run.render())["## Data coverage"][0]
    assert first == "- Documents with a block returned by tools: 0 of 2"
    control = Stopped(monkeypatch, BAD, BAD, BAD)
    assert headed(control.render())["## Data coverage"] == [spec_md.NOT_REACHED]


def test_a_run_that_only_listed_the_documents_counts_none_as_returned(monkeypatch):
    run = Stopped(monkeypatch, DONE, json.dumps({"action": "list_documents"}), BAD, BAD, BAD)
    listed, returned, cited, calls = headed(run.render())["## Data coverage"]
    assert listed == "- Documents with a block returned by tools: 0 of 2"
    assert returned == f"- Blocks returned by tools: 0 of {len(TOOLS.index.chunks)}"
    assert calls == "- Tool calls: 1 (searches 0, empty searches 0, reads 0)"


def test_every_stop_reason_has_a_fixed_text():
    reasons = get_args(EngagementStopped.model_fields["reason"].annotation)
    assert set(spec_md.STOPS) == set(reasons) and len(reasons) == 4
    new = (spec_md.STOPPED_TITLE, spec_md.F_STOPPED, spec_md.NOT_REACHED, spec_md.ENDED_HERE)
    for line in (*new, *spec_md.STOPS.values()):
        assert line and line in spec_md.TEMPLATE  # all of it is fingerprinted
        assert not re.search(r"\d", line)
    assert spec_md.STOPPED_TITLE not in spec_md.HEADINGS  # spec.md's headings are unchanged


def test_the_title_and_first_line_say_it_is_not_a_specification(monkeypatch):
    lines = Stopped(monkeypatch, BAD, BAD, BAD).render().split("\n")
    assert lines[0] == "# Stopped engagement: not a specification"
    assert lines[2] == (
        "- Stopped in the interviewing phase: malformed_limit (too many unusable replies in a "
        "row). This is not a specification."
    )


def hostile_stop(monkeypatch) -> Stopped:
    script = [ask(HOSTILE), DONE, search("quietHours"), search(ONE_LINE)]
    script.append(report(evidence(R0, claim=HOSTILE), gap("t2")))
    return Stopped(monkeypatch, *script, EXPERIMENT, BAD, BAD, BAD, request=HOSTILE, answer=HOSTILE)


def test_hostile_text_stays_inert_in_a_stopped_report(monkeypatch):
    run = hostile_stop(monkeypatch)
    text = run.render()
    assert structure_problems(text, FULL) == [] and structure_of(text, FULL) == []
    assert "SENTINEL" in text  # the control: the hostile text is in the file, only inert
    assert run.on_disk() == text.encode("utf-8")
    with pytest.MonkeyPatch.context() as m:  # the control: the check bites
        m.setattr(spec_md, "md", lambda text: text)
        assert structure_problems(run.render(), FULL) and structure_of(run.render(), FULL)


def test_a_stopped_report_refuses_a_draft_or_records_its_phase_cannot_hold(monkeypatch):
    run = Stopped(monkeypatch, *FOUND, EXPERIMENT, BAD, BAD, BAD)
    assert run.render()  # the control
    state = run.state
    done = Run(monkeypatch)
    plants = [
        {"draft": done.before.draft},
        {"measured": None},  # a proposal without its measurement
        {"proposed": None},  # and the reverse
        {"proposed": None, "measured": None},  # specifying needs both
        {"baseline": None},
        {"findings": None},
        {"phase": "done"},
        {"phase": "interviewing"},  # records an earlier phase can't hold
        {"phase": "scouting"},
        {"phase": "experimenting"},
    ]
    for plant in plants:
        with pytest.raises(AgentAborted, match="event_malformed:invalid_value"):
            run.render(state._replace(**plant))
    unmeasured = state._replace(phase="experimenting", proposed=None, measured=None)
    assert run.render(unmeasured)  # the control: that phase does hold this
    for plant in ({"baseline": None}, {"findings": None}):
        with pytest.raises(AgentAborted, match="event_malformed:invalid_value"):
            run.render(unmeasured._replace(**plant))


# --- audit B10: a format character can't hide or reorder text in a document ---

INVISIBLE = "Teams \u202eeman\u202c zero\u200bwidth \ufeff\U000e0041."


@pytest.mark.parametrize("name", ["spec.md", "stopped.md"])
def test_a_format_character_is_written_as_visible_text(monkeypatch, name):
    if name == "spec.md":
        fields = ("request", "question", "answer", "claim", "goal", "text", "open_question")
        run: Run | Stopped = Run(monkeypatch, **dict.fromkeys(fields, INVISIBLE))
    else:
        script = [ask(INVISIBLE), DONE, search("quietHours"), report(evidence(R0, claim=INVISIBLE))]
        script += [EXPERIMENT, BAD, BAD, BAD]
        run = Stopped(monkeypatch, *script, request=INVISIBLE, answer=INVISIBLE)
    text = run.on_disk().decode("utf-8")
    assert not [c for c in text if unicodedata.category(c) == "Cf"]
    for code in ("\\\\u202e", "\\\\u200b", "\\\\U000e0041"):  # a doubled backslash in markdown
        assert code in text
    shown_to_a_reader = MarkdownIt("commonmark").render(text)
    assert "zero\\u200bwidth" in shown_to_a_reader
