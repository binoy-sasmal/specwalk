"""The experiment agent: one typed change to a retrieval setting, proposed as STRICT JSON
(ADR 0050, ADR 0055).

A proposer: it builds the prompt and names the schema, and never parses, calls or records. It
sees the baseline's numbers and the caps, and nothing else: no request, no transcript, no
question, no heading and no chunk, so there is no text to inject into. Code checks the change
against the catalogue and measures it."""

from typing import Literal, NamedTuple

from pydantic import BaseModel, model_validator

from specwalk.agents.errors import STRICT

SYSTEM = (
    "You tune a retrieval system that finds documentation blocks for questions. A baseline "
    "configuration was measured on a fixed set of test questions; you propose exactly one change "
    "to it, and code measures that change.\n"
    "You may change one of two settings, and only upwards:\n"
    "larger_top_k: retrieve more blocks per question (a whole number).\n"
    "reweight_fusion: give keyword (BM25) matches more weight when they are fused with the "
    "meaning-based (dense) matches (a number).\n"
    "Reply with exactly one JSON object and nothing else, with no markdown fence, in one of "
    "these two forms:\n"
    '{"intervention": "larger_top_k", "value": <a whole number above the current top-k>}\n'
    '{"intervention": "reweight_fusion", "value": <a number above the current BM25 weight>}\n'
    "The value must stay within the limit shown."
)
USER = (
    "Baseline: retrieval_top_k = {top_k}, bm25_weight = {bm25_weight}, "
    "dense_weight = {dense_weight}\n"
    "Baseline result: {hits} of {total} test questions retrieved an expected section.\n"
    "Limits: retrieval_top_k at most {top_k_cap}; bm25_weight at most {bm25_cap}.\n{note}"
)
TEMPLATE = (SYSTEM, USER)
INVALID_NOTE = (
    "Your previous output was invalid. Reply with exactly one JSON object of one of the forms "
    "above."
)
UNSUPPORTED_NOTE = "That change cannot be run. Choose larger_top_k or reweight_fusion."
CHANGE_NOTE = (
    "That value breaks the rule. It must be above the baseline value and within the limit shown."
)


def note(rejection: str | None) -> str:
    """The fixed note for the code of the last rejection, or none. Read at call time."""
    notes = {
        "proposal_malformed": INVALID_NOTE,
        "intervention_unsupported": UNSUPPORTED_NOTE,
        "experiment_invalid": CHANGE_NOTE,
    }
    return notes.get(rejection or "", "")


class Proposal(BaseModel):
    model_config = STRICT

    # ADR 0050's closed catalogue. Only reweight_fusion and larger_top_k can run in v0.1, and the
    # prompt offers only those; code refuses the other five (`intervention_unsupported`).
    intervention: Literal[
        "parser_tier",
        "contextual_chunking",
        "reweight_fusion",
        "larger_top_k",
        "query_decomposition",
        "graph_rag",
        "source_authority",
    ]
    value: int | float

    @model_validator(mode="after")
    def _shape(self) -> "Proposal":
        if self.intervention == "larger_top_k" and type(self.value) is not int:
            raise ValueError("a top-k is a whole number")
        return self


class View(NamedTuple):
    """All the model sees besides the template: numbers only."""

    top_k: int
    bm25_weight: float
    dense_weight: float
    hits: int
    total: int
    top_k_cap: int
    bm25_cap: float
    rejection: str | None  # the code of the last rejection, if the last outcome was one


def messages(view: View) -> list[dict[str, str]]:
    system, user = TEMPLATE
    return [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": user.format(
                top_k=view.top_k,
                bm25_weight=view.bm25_weight,
                dense_weight=view.dense_weight,
                hits=view.hits,
                total=view.total,
                top_k_cap=view.top_k_cap,
                bm25_cap=view.bm25_cap,
                note=note(view.rejection),
            ),
        },
    ]
