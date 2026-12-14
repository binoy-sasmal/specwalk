"""The gateway: the only place in `agents/` that calls a model (ADR 0050, ADR 0052).

It resolves roles once, charges a call before making it, parses the output against a STRICT
schema and records what went wrong. Models propose and code decides: the budget is enforced here,
outside any prompt. Errors carry fixed codes only and are raised outside any `except`."""

import hashlib
import json
from typing import Any, NamedTuple

from pydantic import BaseModel

from specwalk.agents.errors import AgentAborted, Reason, validated
from specwalk.agents.log import Actor, Log
from specwalk.agents.state import ModelCallAborted, ModelCallCharged, State
from specwalk.llm.base import LlmAborted, LlmRefused, Role
from specwalk.llm.registry import Registry, ResolvedRole, load_registry, resolve
from specwalk.rag.runner import call_with_retries

ROLES: tuple[Role, ...] = ("interviewer", "scout", "experiment", "generator")  # generator: guard


class Proposed(NamedTuple):
    proposal: Any  # a validated instance of the schema
    output_sha256: str


class Rejected(NamedTuple):
    detail: str  # one of the proposal_malformed details; never the output
    output_sha256: str


NO_OUTPUT = "no_output"  # every attempt hit a service error
BUDGET_EXHAUSTED = "budget_exhausted"  # the call budget is spent, so no call was made
type Outcome = Proposed | Rejected | str


def parse(text: str, schema: type[BaseModel]) -> Proposed | Rejected:
    """JSON in the text, checked against `schema`; a failure is a rejection with the hash only."""
    digest = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    data, bad = None, False
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):  # RecursionError: deeply nested output
        bad = True
    if bad:
        return Rejected("not_json", digest)
    proposal, failed = None, None
    try:
        proposal = validated(schema, data, Reason.PROPOSAL_MALFORMED, error=AgentAborted)
    except AgentAborted as error:
        failed = error
    if failed is not None:
        return Rejected(str(failed.detail), digest)
    return Proposed(proposal, digest)


def record(
    log: Log,
    event_id: str,
    actor: Actor,
    kind: str,
    payload: BaseModel,
    respondent_id: str | None = None,
) -> int:
    """Append one event at the log's head."""
    return log.append(event_id, log.head(), actor, kind, payload, respondent_id)


class Gateway:
    def __init__(self, registry: Registry):
        self._roles: dict[str, ResolvedRole] = {role: resolve(registry, role) for role in ROLES}
        # kept for `bindings`: the binding names the provider, the registry says where it goes
        self._providers = {r: registry.providers[registry.roles[r].provider] for r in ROLES}

    @classmethod
    def from_registry(cls) -> "Gateway":
        return cls(load_registry())

    def bindings(self) -> dict[str, dict[str, Any]]:
        """Each role's provider, model and parameters, and where its calls go: the adapter, the
        endpoint exactly as the registry writes it, the NAME of the key variable (never its
        value) and the training cutoff the guard judged. As plain JSON (ADR 0057, audit A03)."""
        return {
            role: {
                "provider": r.binding.provider,
                "model": r.binding.model,
                "parameters": r.binding.parameters.model_dump(mode="json"),
                "adapter": self._providers[role].adapter,
                "base_url": self._providers[role].base_url,
                "api_key_env": self._providers[role].api_key_env,
                "training_cutoff": (
                    None
                    if r.binding.training_cutoff is None
                    else r.binding.training_cutoff.isoformat()
                ),
            }
            for role, r in self._roles.items()
        }

    def propose(
        self,
        log: Log,
        actor: Actor,
        step: str,
        messages: list[dict[str, str]],
        schema: type[BaseModel],
        state: State,
        limit: int,
    ) -> Outcome:
        """Charge, call, parse. A call already charged without an outcome is a replay: it is
        repeated without a budget check or a new charge (ADR 0050, the uncounted call)."""
        k = state.aborts
        call_id = f"{step}:call:{k}"
        if not state.open_call:
            if state.charges >= limit:
                return BUDGET_EXHAUSTED
            record(log, call_id, actor, "model_call_charged", ModelCallCharged(step_id=step, k=k))
        completion, failure, caught = None, None, None
        try:
            completion, _ = call_with_retries(self._roles[actor.value], messages)
        except (LlmAborted, LlmRefused) as error:
            failure, caught = error.reason.value, error
        except Exception:  # anything else is recorded, and shown as a fixed code only
            failure = "unexpected"
        if failure is not None:
            aborted = ModelCallAborted(step_id=step, k=k, code=failure)
            record(log, f"{call_id}:aborted", actor, "model_call_aborted", aborted)
            if caught is not None:
                raise caught
            raise AgentAborted(Reason.MODEL_CALL_UNEXPECTED)
        return NO_OUTPUT if completion is None else parse(completion.text, schema)
