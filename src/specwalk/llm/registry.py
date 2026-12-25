"""The role registry and the contamination guard (ADR 0005, ADR 0002, ADR 0048).

Code asks for a role and never a provider. `registry.yaml` maps roles to a provider, a model and
parameters; a model may carry a profile with its training cutoff."""

import calendar
import datetime
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Protocol

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from specwalk import corpus as _corpus
from specwalk.llm.adapters.fake import FakeAdapter
from specwalk.llm.adapters.openai_compat import OpenAICompat
from specwalk.llm.base import (
    Completion,
    GenerationParameters,
    LlmAborted,
    LlmRefused,
    Reason,
    Role,
    RoleBinding,
)
from specwalk.rag.config import STRICT, validated

REGISTRY_PATH = Path(__file__).parent / "registry.yaml"
_CUTOFF = re.compile(r"\d{4}-\d{2}(-\d{2})?")
_ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]*")


def parse_cutoff(text: str) -> datetime.date:
    """`YYYY-MM-DD`, or `YYYY-MM` read as the month's last day. Raises ValueError otherwise."""
    if not _CUTOFF.fullmatch(text):
        raise ValueError("not a cutoff")
    if len(text) == 7:
        year, month = int(text[:4]), int(text[5:])
        return datetime.date(year, month, calendar.monthrange(year, month)[1])
    return datetime.date.fromisoformat(text)


class _Provider(BaseModel):
    model_config = STRICT

    adapter: str
    base_url: str | None = None
    api_key_env: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> "_Provider":
        if self.adapter not in ADAPTERS:
            raise ValueError("unknown adapter")
        if self.base_url is not None and not self.base_url.startswith("https://"):
            raise ValueError("not https")
        if self.api_key_env is not None and not _ENV_NAME.fullmatch(self.api_key_env):
            raise ValueError("not an environment variable name")
        if self.adapter == "openai_compat" and (self.base_url is None or self.api_key_env is None):
            raise ValueError("base_url and api_key_env are required")
        return self


class _Model(BaseModel):
    model_config = STRICT

    training_cutoff: str | None = None  # quoted in YAML: an unquoted date is not a string

    @field_validator("training_cutoff")
    @classmethod
    def _valid_cutoff(cls, value: str | None) -> str | None:
        if value is not None:
            parse_cutoff(value)
        return value


class _RoleEntry(BaseModel):
    model_config = STRICT

    provider: Annotated[str, Field(min_length=1)]
    model: Annotated[str, Field(min_length=1)]
    parameters: GenerationParameters = GenerationParameters()


class Registry(BaseModel):
    model_config = STRICT

    providers: dict[str, _Provider]
    models: dict[str, _Model] = {}
    roles: dict[Role, _RoleEntry]

    @model_validator(mode="after")
    def _references(self) -> "Registry":
        if any(entry.provider not in self.providers for entry in self.roles.values()):
            raise ValueError("a role names an undefined provider")
        return self


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that refuses a duplicate key: YAML would silently keep the last one."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=True)
            try:
                if key in seen:
                    raise ValueError("duplicate key")
                seen.add(key)
            except TypeError:  # unhashable: SafeLoader reports it itself
                break
        return super().construct_mapping(node, deep)


def parse_registry(data: object) -> Registry:
    return validated(Registry, data, Reason.REGISTRY_INVALID, error=LlmAborted)


def load_registry() -> Registry:
    """The registry at `REGISTRY_PATH`, read at call time. It takes no path, so no caller can
    point it at data/ (ADR 0041)."""
    failed, text, data = None, "", None
    try:
        text = REGISTRY_PATH.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        failed = Reason.REGISTRY_UNREADABLE
    if failed:
        raise LlmAborted(failed)
    try:
        data = yaml.load(text, Loader=_UniqueKeyLoader)  # noqa: S506
    except (yaml.YAMLError, ValueError):
        failed = Reason.REGISTRY_MALFORMED
    if failed:
        raise LlmAborted(failed)
    return parse_registry(data)


class Adapter(Protocol):
    def complete(
        self,
        model: str,
        parameters: GenerationParameters,
        messages: list[dict[str, str]],
        schema: dict[str, Any] | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> Completion: ...


ADAPTERS: dict[str, Callable[[_Provider], Adapter]] = {
    "openai_compat": lambda p: OpenAICompat(p.base_url or "", p.api_key_env or ""),
    "fake": lambda p: FakeAdapter(),
}


@dataclass(frozen=True)
class ResolvedRole:
    binding: RoleBinding
    adapter: Adapter

    def complete(
        self,
        messages: list[dict[str, str]],
        schema: dict[str, Any] | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> Completion:
        return self.adapter.complete(
            self.binding.model, self.binding.parameters, messages, schema, tools
        )


def check_generator(binding: RoleBinding) -> None:
    """The one contamination guard (ADR 0002, pre-registration section 10), shared by `resolve`
    and the runner. The binding is re-validated first: a `model_construct`'d one is caught."""
    validated(RoleBinding, binding, Reason.REGISTRY_INVALID, error=LlmAborted)
    if binding.role != "generator":
        raise LlmRefused(Reason.ROLE_NOT_GENERATOR)
    if binding.training_cutoff is None:
        raise LlmAborted(Reason.GENERATOR_CUTOFF_MISSING)  # unknown is not "clean" (rule 3)
    if binding.training_cutoff >= _corpus.CUTOFF.date():  # read at call time
        raise LlmRefused(Reason.GENERATOR_CONTAMINATED)


def resolve(registry: Registry, role: str) -> ResolvedRole:
    entry = registry.roles.get(role)  # type: ignore[call-overload]
    if entry is None:
        raise LlmAborted(Reason.ROLE_UNMAPPED)
    profile = registry.models.get(entry.model)
    cutoff = parse_cutoff(profile.training_cutoff) if profile and profile.training_cutoff else None
    binding = RoleBinding(
        role=role,  # type: ignore[arg-type]
        provider=entry.provider,
        model=entry.model,
        parameters=entry.parameters,
        training_cutoff=cutoff,
    )
    if role == "generator":  # other roles need no cutoff (C2 registers DeepSeek, section 10)
        check_generator(binding)
    return ResolvedRole(
        binding,
        ADAPTERS[registry.providers[entry.provider].adapter](registry.providers[entry.provider]),
    )
