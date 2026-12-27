"""The three-arm runner (pre-registration section 11, ADR 0048): closed book, default RAG and
discovery-informed RAG, over synthetic questions, through the source gate.

The two RAG arms differ in exactly one config leaf. Every case gets one terminal result per arm:
an answer, or `no_output` after 4 attempts at service errors. Results stay in memory (P3 adds
the encrypted store); only the saved indexes reach disk."""

import os
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal

from specwalk.llm.base import Completion, LlmAborted, LlmRefused, ProviderUnavailable, Reason
from specwalk.llm.registry import ResolvedRole, check_generator
from specwalk.rag import prompts, sources
from specwalk.rag.config import Corpus, RagAborted, RagConfig
from specwalk.rag.config import Reason as RagReason
from specwalk.rag.retrieve import Embedder, Hit, Index
from specwalk.rag.run import RUN_ID, closed_book_identity, fingerprint, save_index

MAX_ATTEMPTS = 4  # pre-registration section 11: up to 3 retries
BACKOFF = (2, 4, 8)  # seconds before attempts 2, 3 and 4
MAX_WAIT = 90  # seconds: the longest `Retry-After` waited out; a longer one aborts (ADR 0057)
_sleep = time.sleep  # a module attribute so tests don't wait


class Arm(StrEnum):
    CLOSED_BOOK = "closed_book"
    DEFAULT_RAG = "default_rag"
    DISCOVERY_INFORMED_RAG = "discovery_informed_rag"


@dataclass(frozen=True)
class Prediction:
    case_id: str
    arm: Arm
    status: Literal["answered", "no_output"]
    text: str
    finish_reason: str | None
    attempts: int
    locators: tuple[str, ...]


@dataclass(frozen=True)
class ArmsResult:
    fingerprints: Mapping[Arm, str]
    predictions: Mapping[Arm, tuple[Prediction, ...]]


def _leaves(value: object, prefix: str = "") -> dict[str, object]:
    if isinstance(value, dict):
        return {
            k: v for key, sub in value.items() for k, v in _leaves(sub, f"{prefix}{key}.").items()
        }
    return {prefix.rstrip("."): value}


def differing_leaves(one: RagConfig, other: RagConfig) -> int:
    a, b = _leaves(one.model_dump()), _leaves(other.model_dump())
    missing = object()
    return sum(1 for key in a.keys() | b.keys() if a.get(key, missing) != b.get(key, missing))


def check_terminal(
    predictions: Mapping[Arm, Sequence[Prediction]], case_ids: Sequence[str]
) -> None:
    """Each arm holds exactly one result per case: measured against the question file's IDs,
    an independent source (decision rule 11)."""
    wanted = Counter(case_ids)
    if set(predictions) != set(Arm) or any(
        Counter(p.case_id for p in predictions[arm]) != wanted for arm in Arm
    ):
        raise LlmAborted(Reason.TERMINAL_RESULTS_MISMATCH)


def _questions(path: str | os.PathLike) -> list[tuple[str, str]]:
    records = sources.read_records(path)  # the gate: synthetic records only
    if not records:
        raise LlmAborted(Reason.QUESTIONS_EMPTY)
    cases = []
    for record in records:
        question = record.get("question")
        if not (isinstance(question, str) and question.strip()):
            raise LlmAborted(Reason.QUESTION_MALFORMED)
        cases.append((record["id"], question))
    if len({case_id for case_id, _ in cases}) != len(cases):
        raise LlmAborted(Reason.CASE_ID_DUPLICATE)
    return cases


def call_with_retries(
    generator: ResolvedRole,
    messages: list[dict[str, str]],
    schema: dict[str, Any] | None = None,
    tools: list[dict[str, Any]] | None = None,
) -> tuple[Completion | None, int]:
    """Up to MAX_ATTEMPTS calls, retrying service errors only; anything else propagates. A 429
    that asks for a wait waits `max(hint, backoff)`; one that asks for more than MAX_WAIT aborts
    `provider_rate_limited` at once, on any attempt, so the engagement can be resumed later, and
    first says on stderr how long the provider asked for."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        hint = None  # per attempt: an earlier hint must not delay a later plain error
        try:
            return generator.complete(messages, schema, tools), attempt
        except ProviderUnavailable as error:
            hint = error.retry_after
        if hint is not None and hint > MAX_WAIT:
            print(f"rate limited; the provider asks for a wait of {hint} s", file=sys.stderr)
            raise LlmAborted(Reason.PROVIDER_RATE_LIMITED)
        if attempt < MAX_ATTEMPTS:
            delay = BACKOFF[attempt - 1] if hint is None else max(hint, BACKOFF[attempt - 1])
            if hint is not None:  # stderr: stdout stays clean for a later MCP host
                print(f"rate limited; waiting {delay} s", file=sys.stderr)
            _sleep(delay)
    return None, MAX_ATTEMPTS


def run_arms(
    questions_path: str | os.PathLike,
    corpus: Corpus,
    default: RagConfig,
    informed: RagConfig,
    embedder: Embedder,
    generator: ResolvedRole,
    run_id: str,
) -> ArmsResult:
    check_generator(generator.binding)  # first: before anything is read, built or called
    if differing_leaves(default, informed) != 1:
        raise LlmRefused(Reason.ARMS_NOT_ONE_DIFFERENCE)
    run_ids = {
        Arm.DEFAULT_RAG: f"{run_id}-default-rag",
        Arm.DISCOVERY_INFORMED_RAG: f"{run_id}-informed-rag",
    }
    if not all(RUN_ID.fullmatch(i) for i in run_ids.values()):
        raise RagAborted(RagReason.RUN_ID_MALFORMED)
    cases = _questions(questions_path)

    # Each template is read once: the same object is sent and hashed.
    rag_template, closed_template = prompts.RAG, prompts.CLOSED_BOOK
    indexes: dict[Arm, Index] = {}
    fingerprints = {Arm.CLOSED_BOOK: fingerprint(closed_book_identity(generator, closed_template))}
    for arm, config in ((Arm.DEFAULT_RAG, default), (Arm.DISCOVERY_INFORMED_RAG, informed)):
        indexes[arm] = Index.build(corpus, config, embedder)
        _, fingerprints[arm] = save_index(indexes[arm], run_ids[arm], generator, rag_template)

    results: dict[Arm, list[Prediction]] = {arm: [] for arm in Arm}
    for case_id, question in cases:  # interleaved, so throttling spreads over the arms
        for arm in Arm:
            hits: list[Hit] = [] if arm is Arm.CLOSED_BOOK else indexes[arm].search(question)
            template = closed_template if arm is Arm.CLOSED_BOOK else rag_template
            completion, attempts = call_with_retries(
                generator, prompts.render(template, question, hits)
            )
            locators = tuple(h.chunk.locator for h in hits)
            if completion is None:
                prediction = Prediction(case_id, arm, "no_output", "", None, attempts, locators)
            else:
                prediction = Prediction(
                    case_id,
                    arm,
                    "answered",
                    completion.text,
                    completion.finish_reason,
                    attempts,
                    locators,
                )
            results[arm].append(prediction)
    predictions = {arm: tuple(results[arm]) for arm in Arm}
    check_terminal(predictions, [case_id for case_id, _ in cases])
    return ArmsResult(fingerprints, predictions)
