"""What a resumed engagement must still be: the fingerprint fields, in ADR 0050's order, that T1
and T2 have (ADR 0052, ADR 0054). Each later ticket adds its own fields; a log recorded without
one counts as changed, so a log from older code never resumes under newer code.

Everything is read at call time, through the modules and the built index, so a change to any of
it changes the fingerprint."""

from typing import Any

from specwalk.agents import interviewer, scout
from specwalk.agents.errors import AgentAborted, Reason
from specwalk.agents.scout_tools import ScoutTools
from specwalk.rag import prompts

FIELDS = ("corpus", "chunker", "scout_config", "render", "tools", "roles", "templates")


def current(bindings: dict[str, Any], tools: ScoutTools) -> dict[str, Any]:
    """The fingerprint of this code, these role bindings and the corpus behind `tools`."""
    index = tools.index
    # the notes are part of what the model sees, so they are hashed with the template
    system, user = interviewer.TEMPLATE
    asked = (system, f"{user}\n{interviewer.INVALID_NOTE}")
    system, user = scout.TEMPLATE
    notes = "\n".join((scout.INVALID_NOTE, scout.PROVENANCE_NOTE, scout.TOOLS_NOTE))
    scouted = (system, f"{user}\n{notes}")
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
        },
    }


def check(recorded: dict[str, Any], current: dict[str, Any]) -> None:
    """Aborts naming the first field that differs; a field missing from `recorded` differs."""
    missing = object()
    for field in FIELDS:
        if recorded.get(field, missing) != current[field]:
            raise AgentAborted(Reason.ENGAGEMENT_FINGERPRINT_MISMATCH, field)
