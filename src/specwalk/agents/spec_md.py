"""The renderers of `spec.md` (ADR 0056), a pure function of the fold, the data report and the
finding IDs the accepted draft's prompt showed, and of `stopped.md` (ADR 0080), the report of a
stopped engagement, from the same sections.

Code writes the numbers, counts, locators, fingerprints and hashes of the Data coverage,
Retrieval experiment and Provenance sections, read from the records, and under Findings what
became of each finding and how many blocks a gap's searches returned (ADR 0077). Model text (the
goal, the requirements, the open questions, the scout's claims and queries) and the owner's words
(the request, the answers, the interviewer's questions) are quoted or listed, and each model
section carries a fixed label saying that a number in it is the model's, not checked (ADR 0058,
audit A10). The topic beside a question is the interviewer model's label, from a closed list, and
code lists the named topics no question was filed under (ADR 0081). Each untrusted line carries a
fixed prefix and is escaped, so it can't open a heading, a link, an image, an HTML tag, a code
fence, an indented code block, a list or a setext underline of its own. There is no clock, so
rendering the same records twice gives the same bytes."""

import re
import unicodedata
from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from specwalk.agents.errors import STRICT, TOPICS, AgentAborted, Reason, validated
from specwalk.agents.state import (
    DataReport,
    ExperimentMeasured,
    ExperimentProposed,
    Measured,
    SpecDrafted,
    State,
    paired,
)
from specwalk.rag.config import RUNNABLE
from specwalk.rag.prompts import escape_locator

SPEC_RENDER_VERSION = "spec-md-v9"
QUOTE, ITEM = "> ", "- "  # the fixed prefix of every untrusted line
HEADINGS = (
    "# Specification",
    "## Request",
    "## Interview",
    "## Goal",
    "## Requirements",
    "## Findings",
    "### Evidence",
    "### Gaps",
    "### Contradictions",
    "## Data coverage",
    "## Retrieval experiment",
    "## Open questions",
    "## Limitations",
    "## Provenance",
)
INTRO = "A demo, not the section 11 evaluation. It makes no research claim."
YOURS = "The owner's words, quoted."
INTERVIEW = "The interviewer's questions are model text; the answers are the owner's."
GOAL = "Written by the generator model. Not checked against the documents."
CLAIMS = "Each claim is the scout model's, quoted. A number in it is the model's, not checked."
LINKS = (
    "A citation is a link the generator model chose, not proof that the requirement deals with "
    "the finding."
)
GAPS = (
    "A gap is unresolved in this corpus until the source owner confirms it. Each query is the "
    "scout model's, quoted; code counted the blocks it returned."
)
HIDDEN = "not shown for the accepted draft (prompt limit)"
UNCITED = "shown, cited by no requirement"
CITED = "shown, cited by {items}"
REQUIREMENTS = "Written by the generator model. A number in a requirement is not checked."
QUESTIONS = "Written by the generator model. A number in a question is not checked."
NO_CITE = "no source cited: no finding, no answer and not the request"
NO_QUESTION = "No question was asked."
TOPIC_NOTE = (
    "A topic is the interviewer model's own label for its question, and is not checked. A "
    "question is filed under one topic, though it may touch others. Filing a question under a "
    "topic does not show that the topic was covered or answered well, and a topic with none "
    "filed under it may still be covered by another question, the request or an answer."
)
NONE = "None."
# a stopped engagement's report (`stopped.md`): never one of the headings of a specification
STOPPED_TITLE = "# Stopped engagement: not a specification"
NOT_REACHED = "Not reached."
ENDED_HERE = "The engagement stopped in this phase."
STOPS = {  # the closed map from a stop's reason to what it means
    "budget_exhausted": "the phase's call budget was spent",
    "malformed_limit": "too many unusable replies in a row",
    "no_output": "the model service gave no answer to any attempt",
    "prompt_too_large": "the next prompt was over its size limit",
}
EXPERIMENT_NOTE = (
    "For larger_top_k the verdict can only be improved or unchanged: the larger list holds the "
    "smaller one."
)
LIMITATIONS = (
    "- The goal, the requirements and the open questions are model text. Only the IDs a "
    "requirement cites (findings, answers, the request) are checked to exist. Whether a source "
    "supports the requirement, and whether the text is true, is not checked.",
    "- A finding is the scout model's claim. Its locators were returned by code-run tools over "
    "the pinned corpus; that the claim follows from them is not checked.",
    "- The experiment measures one retrieval setting on the owner's questions: a hit is an "
    "expected section among the top blocks. It is one change, with no significance test, and "
    "the counts describe this question set only.",
    "- A bare URL in model text may become a link in some markdown viewers.",
    "- Only the numbers in Data coverage, Retrieval experiment and Provenance, and the block "
    "counts under Findings, are written by code from the records; numbers in quoted or model "
    "text are not checked.",
)
# the formats of the code-written lines; each starts with the list prefix
F_ENGAGEMENT = "- Engagement: {id}"
F_QUESTION = "- Question {n} (asked by the interviewer model):"
F_NAMED = "{name} ({meaning})"
F_TOPIC = "- Topic {n} (the interviewer model's label): {topic}"
F_UNASKED = "- Named topics no question was filed under: {topics}"
NAMED = {name: F_NAMED.format(name=name, meaning=meaning) for name, meaning in TOPICS.items()}
F_ANSWER = "- Answer {n} (typed by the owner):"
F_REQUIREMENT = "- R{n}: {text}"
F_CITE = "- R{n} cites {id} ({kind}): {where}"
F_CITE_REQUEST = "- R{n} cites the request"
F_CITE_ANSWER = "- R{n} cites answer {answer}"
F_FINDING = "- {id} ({kind}): {where}"
F_LOCATORS = "locators {items}"
F_SEARCHES = "searches {items}"
F_STATUS = "- {id} status: {status}"
F_SEARCH = "- {id} search {search}, blocks returned: {count}, query:"
F_ITEM = "- {text}"
F_COVERAGE = (
    "- Documents with a block returned by tools: {documents_seen} of {documents}",
    "- Blocks returned by tools: {blocks_seen} of {blocks}",
    "- Blocks cited by findings: {blocks_cited}",
    "- Tool calls: {tool_calls} (searches {searches}, empty searches {empty_searches}, "
    "reads {reads})",
)
F_CHANGE = "- Change: {name}, {field} {old} -> {new}"
F_RESULT = (
    "- {label}: hits {hits}/{total} (retrieval_top_k {k}, bm25_weight {bm25}, dense_weight {dense})"
)
F_PAIRED = "- Questions: hit in both {both}, gained {gained}, lost {lost}, hit in neither {neither}"
F_GAINED = "- Gained: {ids}"
F_LOST = "- Lost: {ids}"
F_VERDICT = "- Verdict: {verdict}"
F_FINGERPRINT = "- {label} fingerprint: {sha}"
F_QUESTIONS = "- Question set: {count} questions, sha256 {sha}"
F_CORPUS = "- Corpus: {sha} ({variant}, {files} files)"
F_REQUEST_SHA = "- Request sha256: {sha}"
F_DRAFT_SHA = "- Spec draft output sha256: {sha}"
F_RENDER = "- Render version: {version}"
F_STOPPED = "- Stopped in the {phase} phase: {reason} ({why}). This is not a specification."
TEMPLATE = (
    *HEADINGS,
    QUOTE,
    ITEM,
    INTRO,
    YOURS,
    INTERVIEW,
    GOAL,
    CLAIMS,
    LINKS,
    GAPS,
    HIDDEN,
    UNCITED,
    CITED,
    REQUIREMENTS,
    QUESTIONS,
    NO_CITE,
    NO_QUESTION,
    TOPIC_NOTE,
    NONE,
    EXPERIMENT_NOTE,
    *LIMITATIONS,
    F_ENGAGEMENT,
    F_QUESTION,
    F_NAMED,
    F_TOPIC,
    F_UNASKED,
    *NAMED.values(),
    F_ANSWER,
    F_REQUIREMENT,
    F_CITE,
    F_CITE_REQUEST,
    F_CITE_ANSWER,
    F_FINDING,
    F_LOCATORS,
    F_SEARCHES,
    F_STATUS,
    F_SEARCH,
    F_ITEM,
    *F_COVERAGE,
    F_CHANGE,
    F_RESULT,
    F_PAIRED,
    F_GAINED,
    F_LOST,
    F_VERDICT,
    F_FINGERPRINT,
    F_QUESTIONS,
    F_CORPUS,
    F_REQUEST_SHA,
    F_DRAFT_SHA,
    F_RENDER,
    STOPPED_TITLE,
    NOT_REACHED,
    ENDED_HERE,
    *STOPS.values(),
    F_STOPPED,
)
_SURROGATE = re.compile("[\ud800-\udfff]")
_ESCAPED = re.compile(r"([\\`*_\[\]()#|!~])")
_LEADING = re.compile(r"^( *)([-+=])")
_ORDERED = re.compile(r"^( *[0-9]+)([.)])")  # `1.` and `2)` start a numbered list
_INDENT = re.compile(r"^ +")


def _visible(char: str) -> str:
    """A format character (category Cf) as `\\uXXXX` text, as the console shows it: it can't
    hide text or turn it round (ADR 0082)."""
    if unicodedata.category(char) != "Cf":
        return char
    return f"\\u{ord(char):04x}" if ord(char) <= 0xFFFF else f"\\U{ord(char):08x}"


def md(text: str) -> str:
    """One line of untrusted text, made inert. A lone surrogate becomes U+FFFD (the file is
    UTF-8), a tab becomes four spaces, a format character becomes visible `\\uXXXX` text,
    markdown punctuation gets a backslash, and so does a leading `-`, `+` or `=`, or a number
    and its `.` or `)` (a list item or a setext underline). Then `& < > "` and every control
    character or line separator become entities, so the result is one line; the backslashes
    come first so that an entity's `#` stays whole. Last, each leading space becomes `&#32;`:
    four of them after a `> ` or `- ` would open an indented code block, and an entity is never
    read as indentation (ADR 0058, audit A09)."""
    text = _SURROGATE.sub("�", text).replace("\t", "    ")
    text = "".join(map(_visible, text))  # before the escapes: its backslash gets one too
    text = _ORDERED.sub(r"\1\\\2", _LEADING.sub(r"\1\\\2", _ESCAPED.sub(r"\\\1", text)))
    return _INDENT.sub(lambda m: "&#32;" * len(m.group()), escape_locator(text))


def quote(text: str) -> list[str]:
    """Text of any number of lines, one `> ` line each (CRLF and CR count as line ends)."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return [QUOTE + md(line) for line in lines]


class _Corpus(BaseModel):
    """The recorded corpus identity, read as JSON (its `source` stays text here)."""

    model_config = STRICT

    source: Literal["synthetic", "frozen_corpus"]
    sha: Annotated[str, Field(pattern=r"^([0-9a-f]{40}|[0-9a-f]{64})$")]
    variant: Literal["usage-md", "synthetic"]
    file_count: Annotated[int, Field(ge=0)]


class _Questions(BaseModel):
    model_config = STRICT

    count: Annotated[int, Field(gt=0)]
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


def _recorded[M: BaseModel](model: type[M], data: object) -> M:
    return validated(model, data, Reason.EVENT_MALFORMED, error=AgentAborted)


def _where(locators: list[str], searches: list[str]) -> str:
    if locators:
        return F_LOCATORS.format(items="; ".join(md(locator) for locator in locators))
    return F_SEARCHES.format(items=", ".join(searches))


def _status(ident: str, draft: SpecDrafted, shown: frozenset[str]) -> str:
    """What became of one finding: not shown for the accepted draft, or shown and cited or not."""
    if ident not in shown:
        return HIDDEN
    citing = [f"R{n}" for n, r in enumerate(draft.requirements, 1) if ident in r.findings]
    return CITED.format(items=", ".join(citing)) if citing else UNCITED


def _asked(state: State) -> list[str]:
    """The request and the interview."""
    if len(state.topics) != len(state.transcript):  # the fold keeps them in step: a plant
        raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
    out = [HEADINGS[1], "", YOURS, *quote(state.started.request), ""]
    out += [HEADINGS[2], "", INTERVIEW if state.transcript else NO_QUESTION]
    turns = zip(state.topics, state.transcript, strict=True)
    for n, (topic, (asked, answer)) in enumerate(turns, 1):
        out += [F_QUESTION.format(n=n), *quote(asked), F_TOPIC.format(n=n, topic=NAMED[topic])]
        out += [F_ANSWER.format(n=n), *quote(answer)]
    unasked = [NAMED[t] for t in TOPICS if t != "other" and t not in state.topics]
    # the blank line keeps the note out of the owner's quoted answer
    return [*out, "", TOPIC_NOTE, F_UNASKED.format(topics="; ".join(unasked) or NONE), ""]


def _found(
    state: State, report: DataReport, lead: tuple[str, ...], status: Callable[[str], list[str]]
) -> list[str]:
    """The findings by kind. `lead` holds the section's paragraphs, `status` a finding's lines
    between its first line and its claim."""
    out = [HEADINGS[5], ""]
    for paragraph in lead:
        out += [paragraph, ""]
    searched = {call.tool_id: call for call in state.tool_calls if call.tool == "search"}
    for heading, kind in zip(HEADINGS[6:9], ("evidence", "gap", "contradiction"), strict=True):
        out += [heading, ""]
        listed = [(f.id, f.finding) for f in report.findings if f.finding.kind == kind]
        if kind == "gap" and listed:
            out += [GAPS, ""]
        for ident, item in listed:
            where = _where(item.locators, item.searches)
            out.append(F_FINDING.format(id=ident, kind=kind, where=where))
            out += [*status(ident), *quote(item.claim)]
            for search in item.searches:
                call = searched.get(search)
                if call is None:  # the fold checks this: a plant, or a report from another log
                    raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
                line = F_SEARCH.format(id=ident, search=search, count=len(call.returned))
                out += [line, *quote(call.argument or "")]
        out += [""] if listed else [NONE, ""]
    return out


def _coverage(report: DataReport) -> list[str]:
    counts = report.coverage.model_dump()
    return [HEADINGS[9], "", *(line.format(**counts) for line in F_COVERAGE)]


def _result(label: str, run: Measured) -> str:
    config = run.config
    return F_RESULT.format(
        label=label,
        hits=run.hits,
        total=run.total,
        k=repr(config.retrieval_top_k),
        bm25=repr(config.bm25_weight),
        dense=repr(config.dense_weight),
    )


def _question_set(state: State) -> str:
    questions = _recorded(_Questions, state.started.fingerprint.get("dev_questions"))
    return F_QUESTIONS.format(count=questions.count, sha=questions.sha256)


def _experiment(
    state: State, base: Measured, proposed: ExperimentProposed, measured: ExperimentMeasured
) -> list[str]:
    candidate = measured.candidate
    field = RUNNABLE[proposed.intervention]
    old, new = getattr(base.config, field), getattr(candidate.config, field)
    out = [F_CHANGE.format(name=proposed.intervention, field=field, old=repr(old), new=repr(new))]
    out += [_result("Baseline", base), _result("Candidate", candidate)]
    moved = paired(base, candidate)
    counts = {"gained": len(moved.gained), "lost": len(moved.lost)}
    out.append(F_PAIRED.format(both=moved.both, neither=moved.neither, **counts))
    out.append(F_GAINED.format(ids=", ".join(moved.gained) or NONE))  # validated `demo-qNN`
    out.append(F_LOST.format(ids=", ".join(moved.lost) or NONE))
    out.append(F_VERDICT.format(verdict=measured.verdict))
    out.append(F_FINGERPRINT.format(label="Baseline", sha=base.fingerprint))
    out.append(F_FINGERPRINT.format(label="Candidate", sha=candidate.fingerprint))
    return [*out, _question_set(state), EXPERIMENT_NOTE]


def _provenance(state: State, *drafted: str) -> list[str]:
    corpus = _recorded(_Corpus, state.started.fingerprint.get("corpus"))
    return [
        HEADINGS[13],
        "",
        F_CORPUS.format(sha=corpus.sha, variant=corpus.variant, files=corpus.file_count),
        F_REQUEST_SHA.format(sha=state.started.request_sha256),
        *drafted,
        F_RENDER.format(version=SPEC_RENDER_VERSION),
    ]


def render(engagement_id: str, state: State, report: DataReport, shown: frozenset[str]) -> str:
    """The text of `spec.md`. `shown` holds the finding IDs the prompt of the accepted draft
    showed. A record the document needs and the fold lacks, or holds in the wrong shape, is
    `event_malformed:invalid_value`."""
    base, proposed, measured, draft = state.baseline, state.proposed, state.measured, state.draft
    if base is None or proposed is None or measured is None or draft is None:
        raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
    found = {f.id: f.finding for f in report.findings}
    out: list[str] = [HEADINGS[0], "", INTRO, F_ENGAGEMENT.format(id=engagement_id), ""]
    out += _asked(state)
    out += [HEADINGS[3], "", GOAL, *quote(draft.goal), "", HEADINGS[4], "", REQUIREMENTS]
    for n, requirement in enumerate(draft.requirements, 1):
        out.append(F_REQUIREMENT.format(n=n, text=md(requirement.text)))
        for ident in requirement.findings:
            item = found.get(ident)
            if item is None:  # the fold checks this: a plant, or a report from another log
                raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
            where = _where(item.locators, item.searches)
            out.append(F_CITE.format(n=n, id=ident, kind=item.kind, where=where))
        for source in requirement.stated_in:
            if source == "request":
                out.append(F_CITE_REQUEST.format(n=n))
                continue
            answer = int(source[1:])  # `qN`: the payload's pattern
            if answer > len(state.transcript):  # the fold checks this: a plant
                raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
            out.append(F_CITE_ANSWER.format(n=n, answer=answer))
        if not requirement.findings and not requirement.stated_in:
            out.append(ITEM + NO_CITE)
    out.append("")

    def status(ident: str) -> list[str]:
        return [F_STATUS.format(id=ident, status=_status(ident, draft, shown))]

    out += _found(state, report, (CLAIMS, LINKS), status)
    out += [*_coverage(report), "", HEADINGS[10], ""]
    out += [*_experiment(state, base, proposed, measured), "", HEADINGS[11], "", QUESTIONS]
    out += [F_ITEM.format(text=md(text)) for text in draft.open_questions] or [NONE]
    out += ["", HEADINGS[12], "", *LIMITATIONS, ""]
    out += _provenance(state, F_DRAFT_SHA.format(sha=draft.output_sha256))
    return "\n".join(out) + "\n"


def render_stopped(engagement_id: str, state: State, report: DataReport, reason: str) -> str:
    """The text of `stopped.md`: what a stopped engagement reached. `state` is the state before
    the stop, which still has its phase; the phase alone picks the sections. A record the phase
    can't hold, or lacks, is `event_malformed:invalid_value`."""
    phase = state.phase
    base, proposed, measured = state.baseline, state.proposed, state.measured
    holds = {  # what the fold guarantees at a stop: findings, baseline, proposal, measurement
        "interviewing": (False, False, False, False),
        "scouting": (False, False, False, False),
        "experimenting": (True, True, False, False),
        "specifying": (True, True, True, True),
    }.get(phase)
    records = (state.findings, base, proposed, measured)
    if state.draft is not None or tuple(record is not None for record in records) != holds:
        raise AgentAborted(Reason.EVENT_MALFORMED, "invalid_value")
    reported = phase in ("experimenting", "specifying")
    no_result = ENDED_HERE if phase == "specifying" else NOT_REACHED
    why = STOPS[reason]
    out = [STOPPED_TITLE, "", F_STOPPED.format(phase=phase, reason=reason, why=why), ""]
    out += [INTRO, F_ENGAGEMENT.format(id=engagement_id), "", *_asked(state)]
    out += [HEADINGS[3], "", no_result, "", HEADINGS[4], "", no_result, ""]
    if reported:
        out += _found(state, report, (CLAIMS,), lambda ident: [])
    else:
        out += [HEADINGS[5], "", ENDED_HERE if phase == "scouting" else NOT_REACHED, ""]
    out += [HEADINGS[9], "", NOT_REACHED] if phase == "interviewing" else _coverage(report)
    out += ["", HEADINGS[10], ""]
    if base is None:
        out.append(NOT_REACHED)
    elif proposed is None or measured is None:
        out += [_result("Baseline", base)]
        out += [F_FINGERPRINT.format(label="Baseline", sha=base.fingerprint), _question_set(state)]
        out += ["", ENDED_HERE]
    else:
        out += _experiment(state, base, proposed, measured)
    out += ["", HEADINGS[11], "", no_result, "", HEADINGS[12], ""]
    out += [LIMITATIONS[1]] * reported + [LIMITATIONS[2]] * (measured is not None)
    out += [*LIMITATIONS[3:], "", *_provenance(state)]
    return "\n".join(out) + "\n"
