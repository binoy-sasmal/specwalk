"""The role registry and the contamination guard (C1.4, #95). Synthetic data only."""

import copy
import inspect
from datetime import UTC, date, datetime

import pytest
from conftest import assert_no_sentinel
from support_llm import binding, fake_generator, registry_data, with_field

import specwalk.corpus
from specwalk.llm import registry
from specwalk.llm.adapters.fake import FakeAdapter
from specwalk.llm.base import LlmAborted, LlmRefused, Reason, RoleBinding
from specwalk.llm.registry import (
    ResolvedRole,
    check_generator,
    load_registry,
    parse_registry,
    resolve,
)
from specwalk.rag.config import Detail


def with_cutoff(cutoff, role="generator"):
    data = registry_data()
    data["models"]["fake-model"] = {} if cutoff is None else {"training_cutoff": cutoff}
    data["roles"] = {role: {"provider": "fake", "model": "fake-model"}}
    return parse_registry(data)


def refused(call, *args) -> Reason:
    with pytest.raises(LlmRefused) as caught:
        call(*args)
    return caught.value.reason


def aborted(call, *args) -> tuple[Reason, Detail | None]:
    with pytest.raises(LlmAborted) as caught:
        call(*args)
    return caught.value.reason, caught.value.detail


def test_cutoff_dates_at_the_boundary():
    assert resolve(with_cutoff("2026-05-31"), "generator")  # negative control: accepted
    assert refused(resolve, with_cutoff("2026-06-01"), "generator") is Reason.GENERATOR_CONTAMINATED
    assert refused(resolve, with_cutoff("2027-01-15"), "generator") is Reason.GENERATOR_CONTAMINATED


def test_cutoff_months_read_as_the_last_day():
    assert resolve(with_cutoff("2026-05"), "generator").binding.training_cutoff == date(2026, 5, 31)
    assert refused(resolve, with_cutoff("2026-06"), "generator") is Reason.GENERATOR_CONTAMINATED


def test_the_guard_reads_the_project_cutoff(monkeypatch):
    monkeypatch.setattr(specwalk.corpus, "CUTOFF", datetime(2026, 5, 1, tzinfo=UTC))
    assert refused(resolve, with_cutoff("2026-05-01"), "generator") is Reason.GENERATOR_CONTAMINATED
    assert resolve(with_cutoff("2026-04-30"), "generator")


def test_a_generator_without_a_cutoff_aborts():
    assert aborted(resolve, with_cutoff(None), "generator") == (
        Reason.GENERATOR_CUTOFF_MISSING,
        None,
    )
    data = registry_data(models={})
    assert aborted(resolve, parse_registry(data), "generator")[0] is Reason.GENERATOR_CUTOFF_MISSING


@pytest.mark.parametrize(
    "cutoff",
    ["2026-02-30", "2024-6", "20240630", 2024, date(2024, 6, 30), datetime(2024, 6, 30, 12), ""],
)
def test_malformed_cutoffs_abort(cutoff):
    data = registry_data(models={"fake-model": {"training_cutoff": cutoff}})
    assert aborted(parse_registry, data) == (Reason.REGISTRY_INVALID, Detail.INVALID_VALUE)
    assert parse_registry(registry_data())  # negative control


def test_a_malformed_cutoff_string_is_not_quoted():
    data = registry_data(models={"fake-model": {"training_cutoff": "SENTINEL-cutoff"}})
    with pytest.raises(LlmAborted) as caught:
        parse_registry(data)
    assert_no_sentinel("SENTINEL-cutoff", exc=caught.value)


def test_non_generator_roles_resolve_without_or_with_any_cutoff():
    assert resolve(with_cutoff("2027-01", role="judge"), "judge").binding.role == "judge"
    assert resolve(with_cutoff(None, role="simulator"), "simulator")


@pytest.mark.parametrize(
    ("path", "value", "detail"),
    [
        (("extra",), 1, Detail.UNKNOWN_FIELD),
        (("providers", "fake", "extra"), 1, Detail.UNKNOWN_FIELD),
        (("models", "fake-model", "extra"), 1, Detail.UNKNOWN_FIELD),
        (("roles", "generator", "extra"), 1, Detail.UNKNOWN_FIELD),
        (("roles", "generator", "parameters"), {"top_k": 5}, Detail.UNKNOWN_FIELD),
        (("roles", "generator", "provider"), None, Detail.MISSING_FIELD),
        (("roles", "generator", "provider"), "undefined", Detail.INVALID_VALUE),
        (("roles", "other"), {"provider": "fake", "model": "m"}, Detail.INVALID_VALUE),
        (("providers", "fake"), {"adapter": "nope"}, Detail.INVALID_VALUE),
        (
            ("providers", "fake"),
            {"adapter": "openai_compat", "api_key_env": "K"},
            Detail.INVALID_VALUE,
        ),
        (("providers", "fake", "base_url"), "http://example.invalid", Detail.INVALID_VALUE),
        (("providers", "fake", "api_key_env"), "lowercase", Detail.INVALID_VALUE),
        (("providers", "fake", "api_key_env"), "", Detail.INVALID_VALUE),
        (("roles", "generator", "parameters"), {"temperature": "SENTINEL"}, Detail.INVALID_VALUE),
        (("roles", "generator", "parameters"), {"max_tokens": 1.0}, Detail.INVALID_VALUE),
        (("roles", "generator", "parameters"), {"temperature": float("nan")}, Detail.INVALID_VALUE),
        (("roles", "generator", "parameters"), {"temperature": float("inf")}, Detail.INVALID_VALUE),
        (("roles", "generator", "parameters"), {"temperature": -1.0}, Detail.INVALID_VALUE),
        (("roles", "generator", "parameters"), {"reasoning_effort": "max"}, Detail.INVALID_VALUE),
    ],
)
def test_registry_schema_fails_closed(path, value, detail):
    data = copy.deepcopy(registry_data())
    node = data
    for key in path[:-1]:
        node = node[key]
    if value is None:
        del node[path[-1]]
    else:
        node[path[-1]] = value
    with pytest.raises(LlmAborted) as caught:
        parse_registry(data)
    assert (caught.value.reason, caught.value.detail) == (Reason.REGISTRY_INVALID, detail)
    assert_no_sentinel("SENTINEL", exc=caught.value)
    assert parse_registry(registry_data())  # negative control


def write_registry(tmp_path, monkeypatch, text: str):
    path = tmp_path / "registry.yaml"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(registry, "REGISTRY_PATH", path)


def test_duplicate_yaml_keys_are_refused(tmp_path, monkeypatch):
    write_registry(tmp_path, monkeypatch, "providers: {}\nproviders: {}\n")
    assert aborted(load_registry) == (Reason.REGISTRY_MALFORMED, None)
    write_registry(tmp_path, monkeypatch, "providers: {a: 1, a: 2}\n")
    assert aborted(load_registry)[0] is Reason.REGISTRY_MALFORMED
    ok = "providers: {fake: {adapter: fake}}\nroles: {generator: {provider: fake, model: m}}\n"
    write_registry(tmp_path, monkeypatch, ok)  # negative control: unique keys load
    assert load_registry().roles["generator"].model == "m"


def test_unreadable_or_non_yaml_registry_aborts(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "REGISTRY_PATH", tmp_path / "SENTINEL-missing.yaml")
    with pytest.raises(LlmAborted) as caught:
        load_registry()
    assert caught.value.reason is Reason.REGISTRY_UNREADABLE
    assert_no_sentinel("SENTINEL-missing", exc=caught.value)
    (tmp_path / "bad.yaml").write_bytes(b"\xff\xfe\x00")
    monkeypatch.setattr(registry, "REGISTRY_PATH", tmp_path / "bad.yaml")
    assert aborted(load_registry)[0] is Reason.REGISTRY_UNREADABLE
    write_registry(tmp_path, monkeypatch, "a: [SENTINEL-yaml\n")
    with pytest.raises(LlmAborted) as caught:
        load_registry()
    assert caught.value.reason is Reason.REGISTRY_MALFORMED
    assert_no_sentinel("SENTINEL-yaml", exc=caught.value)


def test_an_unquoted_yaml_date_is_refused(tmp_path, monkeypatch):
    text = (
        "providers: {fake: {adapter: fake}}\n"
        "models: {m: {training_cutoff: 2024-06-30}}\n"
        "roles: {generator: {provider: fake, model: m}}\n"
    )
    write_registry(tmp_path, monkeypatch, text)
    assert aborted(load_registry) == (Reason.REGISTRY_INVALID, Detail.INVALID_VALUE)
    write_registry(tmp_path, monkeypatch, text.replace("2024-06-30", "2024-06-30 12:00:00"))
    assert aborted(load_registry) == (Reason.REGISTRY_INVALID, Detail.INVALID_VALUE)
    write_registry(tmp_path, monkeypatch, text.replace("2024-06-30", '"2024-06-30"'))
    assert load_registry()  # negative control


def test_load_registry_takes_no_path():
    assert not inspect.signature(load_registry).parameters


def test_an_unmapped_role_aborts():
    assert aborted(resolve, parse_registry(registry_data()), "judge") == (
        Reason.ROLE_UNMAPPED,
        None,
    )


def test_the_shipped_registry_matches_section_10(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)  # resolving needs no key
    role = resolve(load_registry(), "generator")
    assert role.binding.model.endswith("gpt-oss-120b")
    assert role.binding.parameters.reasoning_effort == "low"
    assert role.binding.training_cutoff == date(2024, 6, 30)


# --- check_generator: the one guard, shared with the runner ---


def test_a_non_generator_binding_is_refused():
    assert (
        refused(check_generator, binding("judge", cutoff=date(2020, 1, 1)))
        is Reason.ROLE_NOT_GENERATOR
    )
    check_generator(binding())  # negative control


def test_a_missing_or_late_cutoff_fails_the_guard():
    assert aborted(check_generator, binding(cutoff=None))[0] is Reason.GENERATOR_CUTOFF_MISSING
    assert (
        refused(check_generator, binding(cutoff=date(2026, 6, 1))) is Reason.GENERATOR_CONTAMINATED
    )
    check_generator(binding(cutoff=date(2026, 5, 31)))


def test_a_datetime_cutoff_is_refused_under_strict():
    with pytest.raises(ValueError, match="plain date"):
        RoleBinding(
            role="generator",
            provider="p",
            model="m",
            parameters={},  # type: ignore[arg-type]
            training_cutoff=datetime(2026, 5, 31, 12),  # type: ignore[arg-type]
        )
    bad = with_field(binding(), training_cutoff=datetime(2026, 5, 31, 12))
    assert aborted(check_generator, bad) == (Reason.REGISTRY_INVALID, Detail.INVALID_VALUE)
    check_generator(binding(cutoff=date(2026, 5, 31)))  # negative control


def test_binding_revalidation_hides_pydantic_text():
    bad = with_field(binding(), training_cutoff="SENTINEL-cutoff")
    with pytest.raises(LlmAborted) as caught:
        check_generator(bad)
    assert (caught.value.reason, caught.value.detail) == (
        Reason.REGISTRY_INVALID,
        Detail.INVALID_VALUE,
    )
    assert caught.value.__context__ is None
    assert_no_sentinel("SENTINEL-cutoff", exc=caught.value)
    check_generator(binding())  # negative control


def test_a_resolved_generator_completes_through_the_fake():
    role = resolve(parse_registry(registry_data()), "generator")
    assert isinstance(role.adapter, FakeAdapter)
    assert role.complete([{"role": "user", "content": "hi"}]).finish_reason == "stop"
    assert isinstance(fake_generator(), ResolvedRole)
