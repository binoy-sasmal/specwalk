"""Shared synthetic helpers for the model-layer tests. Invented keys, models and cutoffs only."""

from datetime import date

from specwalk.llm.adapters.fake import FakeAdapter
from specwalk.llm.base import GenerationParameters, RoleBinding
from specwalk.llm.registry import ResolvedRole

PARAMS = GenerationParameters(reasoning_effort="low", temperature=0.25, max_tokens=512)


def binding(
    role: str = "generator", cutoff: date | None = date(2024, 6, 30), params=PARAMS
) -> RoleBinding:
    return RoleBinding(
        role=role,  # type: ignore[arg-type]
        provider="fake-provider",
        model="fake-model",
        parameters=params,
        training_cutoff=cutoff,
    )


def fake_generator(adapter: FakeAdapter | None = None, **change) -> ResolvedRole:
    return ResolvedRole(binding(**change), adapter or FakeAdapter())


def registry_data(**change) -> dict:
    """A valid registry with a fake provider; `change` replaces top-level keys."""
    base = {
        "providers": {"fake": {"adapter": "fake"}},
        "models": {"fake-model": {"training_cutoff": "2024-06"}},
        "roles": {"generator": {"provider": "fake", "model": "fake-model"}},
    }
    return base | change


def with_field(obj, /, **change):
    """A copy built past validation (`model_construct`), as a bug or a hostile caller could."""
    return type(obj).model_construct(**(obj.__dict__ | change))
