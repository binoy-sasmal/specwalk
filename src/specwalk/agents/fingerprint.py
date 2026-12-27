"""What a resumed engagement must still be: the fingerprint fields, in ADR 0050's order, that T1,
T2 and T3 have (ADR 0052, ADR 0054, ADR 0055). Each later ticket adds its own fields; a log
recorded without one counts as changed, so a log from older code never resumes under newer code.
T4 (ADR 0056) adds none: two templates, and the generator's binding in `roles`. The prompt cap
sits in `roles` (each role's `max_prompt_chars`) and the scout's history rule in its template
(ADR 0058).

Everything is read at call time, through the modules and the built index, so a change to any of
it changes the fingerprint."""

import json
from typing import Any

from pydantic import BaseModel

from specwalk.agents import experiment, interviewer, scout, spec_md, spec_writer
from specwalk.agents.errors import AgentAborted, Reason, canonical_json
from specwalk.agents.scout_tools import ScoutTools
from specwalk.rag import diagnostics, prompts

FIELDS = (
    "corpus",
    "chunker",
    "scout_config",
    "render",
    "tools",
    "roles",
    "templates",
    "base_config",
    "embedder",
    "dev_questions",
)


def current(
    bindings: dict[str, Any], tools: ScoutTools, bench: diagnostics.Bench
) -> dict[str, Any]:
    """The fingerprint of this code, these role bindings, the corpus behind `tools` and the
    measuring bench."""
    index = tools.index

    def output(schema: type[BaseModel]) -> str:  # what the reply is held to (ADR 0069)
        return json.dumps(schema.model_json_schema())  # unsorted: the field order is sent too

    # the notes and the output schema (the scout: its tools) are part of what the model is sent:
    # hashed with the template
    system, user = interviewer.TEMPLATE
    asked = (system, f"{user}\n{interviewer.INVALID_NOTE}\n{output(interviewer.Proposal)}")
    system, user = scout.TEMPLATE
    notes = "\n".join(
        (scout.INVALID_NOTE, scout.PROVENANCE_NOTE, scout.REPORT_NOTE, scout.REPEAT_NOTE)
    )
    history = f"full_results={scout.FULL_RESULTS}\n{scout.OLDER_NOTE}"  # ADR 0058
    scouted = (system, f"{user}\n{notes}\n{history}\n{json.dumps(scout.TOOLS)}")
    system, user = experiment.TEMPLATE
    notes = "\n".join(
        (experiment.INVALID_NOTE, experiment.UNSUPPORTED_NOTE, experiment.CHANGE_NOTE)
    )
    experimented = (system, f"{user}\n{notes}\n{output(experiment.Proposal)}")
    system, user = spec_writer.TEMPLATE
    notes = "\n".join(
        (
            spec_writer.INVALID_NOTE,
            spec_writer.FINDING_NOTE,
            spec_writer.ANSWER_NOTE,
            spec_writer.OMITTED_NOTE,
        )
    )
    written = (system, f"{user}\n{notes}\n{output(spec_writer.Draft)}")
    rendered = (spec_md.SPEC_RENDER_VERSION, "\n".join(spec_md.TEMPLATE))  # the document's text
    return {
        "corpus": index.corpus.model_dump(mode="json"),
        "chunker": f"{index.parser}+{index.chunker}",
        "scout_config": tools.identity(),  # the scout's embedder identity sits inside it
        "render": prompts.RENDER_VERSION,
        "tools": tools.version(),
        "roles": bindings,
        "templates": {
            "interviewer": prompts.template_sha256(asked),
            "scout": prompts.template_sha256(scouted),
            "experiment": prompts.template_sha256(experimented),
            "generator": prompts.template_sha256(written),
            "spec_md": prompts.template_sha256(rendered),
        },
        # the bench's own corpus too: the experiment must measure the corpus the scout read
        "base_config": {
            **diagnostics.identity(bench.baseline),
            "corpus": bench.corpus.identity.model_dump(mode="json"),
        },
        "embedder": bench.embedder.identity,  # the experiment's own; the scout's sits in its config
        "dev_questions": {"sha256": bench.questions_sha256, "count": len(bench.questions)},
    }


def check(recorded: dict[str, Any], current: dict[str, Any]) -> None:
    """Aborts naming the first field that differs; a field missing from `recorded` differs. A
    recorded field this code doesn't know is `event_malformed:unknown_field`, after the known ones
    are compared, so an older log still reports its mismatch (ADR 0082). Fields
    are compared as canonical JSON, not with `==`: `3.0` and `3`, or `True` and `1`, are equal to
    Python and different to the log (ADR 0061, audit A22). `open_log` admits only canonical JSON,
    so `recorded` always encodes; `current` could fail only through a code bug."""
    for field in FIELDS:
        if field not in recorded or canonical_json(recorded[field]) != canonical_json(
            current[field]
        ):
            raise AgentAborted(Reason.ENGAGEMENT_FINGERPRINT_MISMATCH, field)
    if set(recorded) - set(FIELDS):
        raise AgentAborted(Reason.EVENT_MALFORMED, "unknown_field")
