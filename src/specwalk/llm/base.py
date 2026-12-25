"""Reason codes, errors and the typed role binding of the model layer (ADR 0048).

Errors carry a fixed code, optionally `code:detail`: never a path, key, model output or value."""

import datetime
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field, PositiveInt, field_validator

from specwalk.rag.config import STRICT, Detail

Role = Literal[
    "generator",
    "interviewer",
    "scout",
    "experiment",
    "eval_designer",
    "supervisor",
    "simulator",
    "judge",
]


class Reason(StrEnum):
    REGISTRY_UNREADABLE = "registry_unreadable"  # the file can't be read as UTF-8
    REGISTRY_MALFORMED = "registry_malformed"  # not YAML, or a duplicate key
    REGISTRY_INVALID = "registry_invalid"  # an entry or binding breaks its schema
    ROLE_UNMAPPED = "role_unmapped"  # the role asked for has no entry
    ROLE_NOT_GENERATOR = "role_not_generator"  # the runner got a binding of another role
    GENERATOR_CUTOFF_MISSING = "generator_cutoff_missing"  # the generator has no training cutoff
    GENERATOR_CONTAMINATED = "generator_contaminated"  # its cutoff is on or after the corpus cutoff
    PROVIDER_KEY_MISSING = "provider_key_missing"  # the variable is unset or empty
    PROVIDER_KEY_MALFORMED = "provider_key_malformed"  # set, but not printable ASCII
    PROVIDER_URL_REFUSED = "provider_url_refused"  # the URL isn't https://; nothing was opened
    PROVIDER_TRANSPORT_FAILED = "provider_transport_failed"  # TLS certificate verification failed
    PROVIDER_REQUEST_REJECTED = "provider_request_rejected"  # a status outside 200 and the retries
    PROVIDER_RATE_LIMITED = "provider_rate_limited"  # a 429 asked for a longer wait than we make
    PROVIDER_RESPONSE_TOO_LARGE = "provider_response_too_large"
    PROVIDER_RESPONSE_MALFORMED = "provider_response_malformed"  # a 200 of the wrong shape
    ARMS_NOT_ONE_DIFFERENCE = "arms_not_one_difference"  # the RAG configs differ in 0 or 2+ leaves
    QUESTIONS_EMPTY = "questions_empty"
    QUESTION_MALFORMED = "question_malformed"
    CASE_ID_DUPLICATE = "case_id_duplicate"
    TERMINAL_RESULTS_MISMATCH = "terminal_results_mismatch"


class _LlmError(Exception):
    def __init__(self, reason: Reason, detail: Detail | None = None):
        super().__init__(reason.value if detail is None else f"{reason.value}:{detail.value}")
        self.reason = reason
        self.detail = detail


class LlmRefused(_LlmError):
    """A rule judged complete data and said no."""


class LlmAborted(_LlmError):
    """The data or environment was incomplete or malformed (decision rule 1)."""


class ProviderUnavailable(Exception):
    """A retryable service error (408, 429, 5xx, a timeout or a connection fault). Fixed text.
    `retry_after` is the delta in seconds a 429 asked for, or None: an integer, never text."""

    def __init__(self, retry_after: int | None = None) -> None:
        super().__init__("provider_unavailable")
        self.retry_after = retry_after


@dataclass(frozen=True)
class Completion:
    text: str
    finish_reason: str


# The finish reasons whose text may become an agent's proposal (ADR 0057). A cut-off or filtered
# reply is a different outcome, not a shorter proposal. Provider-neutral: the gateway reads it
# from here, never from an adapter.
PROPOSAL_FINISH = frozenset({"stop"})
# the same where tools were offered: a tool call is then the reply itself (ADR 0070)
TOOL_FINISH = PROPOSAL_FINISH | {"tool_calls"}
# ours, never a provider's: the provider refused the model's own output, so there is no text
INVALID_OUTPUT = "invalid_output"


class GenerationParameters(BaseModel):
    """Unknown fields are forbidden, so a generator `top_k` is refused (owner item 9.3)."""

    model_config = STRICT

    reasoning_effort: Literal["low", "medium", "high"] | None = None
    temperature: Annotated[float, Field(ge=0)] | None = None
    max_tokens: PositiveInt | None = None

    @field_validator("temperature")
    @classmethod
    def _no_negative_zero(cls, value: float | None) -> float | None:
        return None if value is None else value + 0.0  # -0.0 would fingerprint differently


class RoleBinding(BaseModel):
    model_config = STRICT

    role: Role
    provider: Annotated[str, Field(min_length=1)]
    model: Annotated[str, Field(min_length=1)]
    parameters: GenerationParameters
    training_cutoff: datetime.date | None = None

    @field_validator("training_cutoff", mode="before")
    @classmethod
    def _plain_date(cls, value: object) -> object:
        # a datetime is a date: comparing one with a date would raise TypeError in the guard
        if value is not None and type(value) is not datetime.date:
            raise ValueError("not a plain date")
        return value
