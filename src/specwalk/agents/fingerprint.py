"""What a resumed engagement must still be: the fingerprint fields, in ADR 0050's order, that T1
has (ADR 0052). Each later ticket adds its own fields; a log recorded without one counts as
changed, so a log from older code never resumes under newer code."""

from typing import Any

from specwalk.agents import interviewer
from specwalk.agents.errors import AgentAborted, Reason
from specwalk.rag.prompts import template_sha256

FIELDS = ("roles", "templates")  # T2 to T4 extend this, in ADR 0050's order


def current(bindings: dict[str, Any]) -> dict[str, Any]:
    """The fingerprint of this code and these role bindings."""
    system, user = interviewer.TEMPLATE
    # the note is part of what the model sees, so it is hashed with the template
    sent = (system, f"{user}\n{interviewer.INVALID_NOTE}")
    return {"roles": bindings, "templates": {"interviewer": template_sha256(sent)}}


def check(recorded: dict[str, Any], current: dict[str, Any]) -> None:
    """Aborts naming the first field that differs; a field missing from `recorded` differs."""
    missing = object()
    for field in FIELDS:
        if recorded.get(field, missing) != current[field]:
            raise AgentAborted(Reason.ENGAGEMENT_FINGERPRINT_MISMATCH, field)
