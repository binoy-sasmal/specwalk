"""The OpenAI-compatible adapter (C1.4, #95). `_post` is stubbed or fed a fake opener: no socket is
ever opened, and every key, body and model name here is invented."""

import http.client
import io
import json
import ssl
import urllib.error
import urllib.request

import pytest
from conftest import assert_no_sentinel

from specwalk.agents import experiment, interviewer, scout, spec_writer
from specwalk.agents.gateway import Rejected, parse
from specwalk.llm.adapters import openai_compat
from specwalk.llm.adapters.openai_compat import MAX_RESPONSE_BYTES, TIMEOUT_SECONDS, OpenAICompat
from specwalk.llm.base import (
    INVALID_OUTPUT,
    PROPOSAL_FINISH,
    TOOL_FINISH,
    GenerationParameters,
    LlmAborted,
    LlmRefused,
    ProviderUnavailable,
    Reason,
)


def handlers_of(opener):
    return opener.handlers  # type: ignore[attr-defined]  # not in the typeshed stubs


CHOICE = {"message": {"role": "assistant", "content": "the answer"}, "finish_reason": "stop"}
# a repeated key: in a choice, in its message, and in an object off the path the parser reads
_CHOICE_JSON = '{"message": %s, "finish_reason": %s}'
DUPLICATE_FINISH = (
    '{"choices": [' + _CHOICE_JSON % ('{"content": "x"}', '"stop", "finish_reason": "stop"') + "]}"
).encode()
DUPLICATE_CONTENT = (
    '{"choices": ['
    + _CHOICE_JSON % ('{"content": "x", "content": "SENTINEL-body"}', '"stop"')
    + "]}"
).encode()
DUPLICATE_ELSEWHERE = (
    '{"choices": [' + _CHOICE_JSON % ('{"content": "x"}', '"stop"') + '], "m": {"a": 1, "a": 2}}'
).encode()
REAL_POST = openai_compat._post  # captured before the conftest's autouse block replaces it
URL = "https://example.invalid/v1"
KEY_ENV = "INVENTED_API_KEY"
MESSAGES = [{"role": "user", "content": "hello"}]
PARAMS = GenerationParameters(reasoning_effort="low", max_tokens=64)


def reply(content: str | None = "the answer", finish="stop") -> bytes:
    body = {
        "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": finish}]
    }
    return json.dumps(body).encode()


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv(KEY_ENV, "SENTINEL-key")


def adapter() -> OpenAICompat:
    return OpenAICompat(URL, KEY_ENV)


def stub(monkeypatch, status=200, data=None, calls=None, retry_after=None):
    def post(url, headers, body):
        if calls is not None:
            calls.append((url, headers, body))
        return status, reply() if data is None else data, retry_after

    monkeypatch.setattr(openai_compat, "_post", post)


def complete(**kwargs):
    return adapter().complete("invented-model", kwargs.get("parameters", PARAMS), MESSAGES)


def test_request_carries_model_messages_and_set_parameters_only(monkeypatch):
    calls = []
    stub(monkeypatch, calls=calls)
    complete()
    ((url, headers, body),) = calls
    assert url == f"{URL}/chat/completions"
    assert json.loads(body) == {
        "model": "invented-model",
        "messages": MESSAGES,
        "reasoning_effort": "low",
        "max_tokens": 64,
    }
    assert headers["Authorization"] == "Bearer SENTINEL-key"


def _keywords(node):
    """Every schema keyword in a strict tree; a field's own name is not one."""
    yield from node
    for option in node.get("anyOf", []):
        yield from _keywords(option)
    for field in node.get("properties", {}).values():
        yield from _keywords(field)
    if "items" in node:
        yield from _keywords(node["items"])


def _objects(node):
    """Every object schema in a tree, at any depth."""
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield node
        for value in node.values():
            yield from _objects(value)
    elif isinstance(node, list):
        for value in node:
            yield from _objects(value)


def test_a_schema_is_sent_as_a_strict_response_format(monkeypatch):
    calls = []
    stub(monkeypatch, calls=calls)
    schema = scout.Proposal.model_json_schema()
    adapter().complete("invented-model", PARAMS, MESSAGES, schema)
    body = json.loads(calls[0][2])
    assert body.pop("response_format") == {
        "type": "json_schema",
        "json_schema": {"name": "reply", "strict": True, "schema": openai_compat._strict(schema)},
    }
    complete()  # the control: without a schema the rest of the body is the same, byte for byte
    assert calls[1][2] == json.dumps(body).encode()


def test_the_strict_form_of_the_scout_schema_is_the_one_that_was_tested_live():
    string = {"type": "string"}
    strings = {"type": "array", "items": string}
    finding = {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["evidence", "gap", "contradiction"]},
            "claim": string,
            "locators": strings,
            "searches": strings,
        },
        "required": ["kind", "claim", "locators", "searches"],
        "additionalProperties": False,
    }
    actions = ["list_documents", "search", "read_block", "report"]
    null = {"type": "null"}
    assert openai_compat._strict(scout.Proposal.model_json_schema()) == {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": actions},
            "query": {"anyOf": [string, null]},
            "locator": {"anyOf": [string, null]},
            "findings": {"anyOf": [{"type": "array", "items": finding}, null]},
        },
        "required": ["action", "query", "locator", "findings"],
        "additionalProperties": False,
    }


def test_the_strict_form_of_the_interviewer_schema():
    string, null = {"type": "string"}, {"type": "null"}
    names = ["workflow", "baseline", "costly_error", "decision", "evidence", "other"]
    topic = {"type": "string", "enum": names}
    assert openai_compat._strict(interviewer.Proposal.model_json_schema()) == {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["ask", "done"]},
            "question": {"anyOf": [string, null]},
            "topic": {"anyOf": [topic, null]},
        },
        "required": ["action", "question", "topic"],
        "additionalProperties": False,
    }


def test_a_whole_number_or_a_decimal_goes_out_as_one_number():
    """Groq refuses the union: `integer_number_overlap` (seen live, #202)."""
    strict = openai_compat._strict(experiment.Proposal.model_json_schema())
    assert strict["properties"]["value"] == {"type": "number"}
    nullable = {"anyOf": [{"type": "integer"}, {"type": "number"}, {"type": "null"}]}
    assert openai_compat._strict(nullable) == {"anyOf": [{"type": "number"}, {"type": "null"}]}
    whole = {"anyOf": [{"type": "integer"}, {"type": "null"}]}
    assert openai_compat._strict(whole) == whole  # the control: nothing overlaps, nothing changes


@pytest.mark.parametrize(
    "model", [interviewer.Proposal, scout.Proposal, experiment.Proposal, spec_writer.Draft]
)
def test_every_strict_object_requires_all_its_fields_and_only_known_keywords_go_out(model):
    strict = openai_compat._strict(model.model_json_schema())
    objects = list(_objects(strict))
    assert objects
    for node in objects:
        assert node["required"] == list(node["properties"])
        assert node["additionalProperties"] is False
    known = {"type", "enum", "anyOf", "items", "properties", "required", "additionalProperties"}
    assert set(_keywords(strict)) <= known


def called(*calls: tuple[str, str], finish="tool_calls") -> bytes:
    """A recorded reply holding tool calls: (name, arguments as text)."""
    made = [
        {"id": f"c{n}", "type": "function", "function": {"name": name, "arguments": arguments}}
        for n, (name, arguments) in enumerate(calls)
    ]
    message = {"role": "assistant", "content": None, "tool_calls": made}
    return json.dumps({"choices": [{"message": message, "finish_reason": finish}]}).encode()


def with_tools(schema=None):
    return adapter().complete("invented-model", PARAMS, MESSAGES, schema, scout.TOOLS)


def test_tools_go_out_as_required_native_functions(monkeypatch):
    calls = []
    stub(monkeypatch, calls=calls, data=called(("list_documents", "{}")))
    with_tools()
    body = json.loads(calls[0][2])
    assert (body["tool_choice"], body["parallel_tool_calls"]) == ("required", False)
    assert "response_format" not in body
    sent = {t["function"]["name"]: t["function"] for t in body["tools"]}
    assert list(sent) == ["list_documents", "search", "read_block", "report"]
    assert all(t["type"] == "function" for t in body["tools"])
    nothing = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
    assert sent["list_documents"]["parameters"] == nothing
    query = {**nothing, "properties": {"query": {"type": "string"}}, "required": ["query"]}
    assert sent["search"]["parameters"] == query
    findings = sent["report"]["parameters"]["properties"]["findings"]
    assert findings["type"] == "array"  # an argument the tool needs is never null
    shapes = findings["items"]["anyOf"]  # a finding can't name both a source and a search
    assert [list(shape["properties"]) for shape in shapes] == [
        ["kind", "claim", "locators"],
        ["kind", "claim", "searches"],
    ]
    kinds = [shape["properties"]["kind"]["enum"] for shape in shapes]
    assert kinds == [["evidence", "contradiction"], ["gap"]]
    for shape in shapes:
        assert shape["required"] == list(shape["properties"])
        assert shape["additionalProperties"] is False


def test_one_tool_call_becomes_one_proposal(monkeypatch):
    stub(monkeypatch, data=called(("search", '{"query": "quiet hours"}')))
    reply_ = with_tools()
    assert reply_.finish_reason == "tool_calls"
    assert json.loads(reply_.text) == {"action": "search", "query": "quiet hours"}


@pytest.mark.parametrize(
    "calls",
    [
        [("search", '{"query": "a"}'), ("search", '{"query": "b"}')],  # two calls
        [("container.exec", "{}")],  # a tool that was not offered
        [("search", "not json")],
        [("search", "[]")],
        [("search", '{"query": "a", "query": "b"}')],
        [("search", '{"action": "list_documents"}')],  # can't pose as another action
    ],
)
def test_a_wrong_tool_call_is_text_no_proposal_can_be_read_from(monkeypatch, calls):
    stub(monkeypatch, data=called(*calls))
    outcome = parse(with_tools().text, scout.Proposal)
    assert isinstance(outcome, Rejected) and outcome.detail == "not_json"


def test_a_tool_call_reply_may_leave_the_content_out(monkeypatch):
    data = json.loads(called(("search", '{"query": "a"}')))
    del data["choices"][0]["message"]["content"]
    stub(monkeypatch, data=json.dumps(data).encode())
    assert json.loads(with_tools().text) == {"action": "search", "query": "a"}
    with pytest.raises(LlmAborted):  # without tools the key stays required: section 11 as before
        complete()


def test_a_tool_without_arguments_may_send_an_empty_text(monkeypatch):
    stub(monkeypatch, data=called(("list_documents", "")))
    assert json.loads(with_tools().text) == {"action": "list_documents"}
    stub(monkeypatch, data=called(("search", "")))  # the control: still no valid search
    assert isinstance(parse(with_tools().text, scout.Proposal), Rejected)


@pytest.mark.parametrize("made", [None, []])
def test_a_plain_reply_is_read_where_tools_were_offered(monkeypatch, made):
    message = {"content": '{"action": "list_documents"}', "tool_calls": made}

    def data(finish):
        return json.dumps({"choices": [{"message": message, "finish_reason": finish}]}).encode()

    stub(monkeypatch, data=data("stop"))
    assert with_tools().text == message["content"]
    stub(monkeypatch, data=data("tool_calls"))  # it says there is a call, and there is none
    with pytest.raises(LlmAborted) as caught:
        with_tools()
    assert caught.value.reason is Reason.PROVIDER_RESPONSE_MALFORMED


@pytest.mark.parametrize(
    "made",
    [
        *(7, 0, "", False, {}, [7], [{}], [{"function": {"name": "search"}}]),
        [{"function": {"name": 7, "arguments": "{}"}}],
        [{"function": {"name": "search", "arguments": {"query": "a"}}}] * 2,
    ],
)
def test_tool_calls_of_the_wrong_shape_abort(monkeypatch, made):
    message = {"content": '{"action": "list_documents"}', "tool_calls": made}
    data = json.dumps({"choices": [{"message": message, "finish_reason": "stop"}]}).encode()
    stub(monkeypatch, data=data)
    with pytest.raises(LlmAborted) as caught:
        with_tools()
    assert caught.value.reason is Reason.PROVIDER_RESPONSE_MALFORMED


def test_a_tool_call_nobody_offered_is_not_read(monkeypatch):
    stub(monkeypatch, data=called(("search", '{"query": "a"}')))
    assert complete().text == ""  # as before: without tools only the content is read


def failure(code: object) -> bytes:
    error = {"message": "SENTINEL-m", "code": code, "failed_generation": "SENTINEL-g"}
    return json.dumps({"error": error}).encode()


@pytest.mark.parametrize("code", ["tool_use_failed", "json_validate_failed"])
def test_a_400_for_the_models_own_output_is_an_invalid_reply(monkeypatch, code):
    stub(monkeypatch, status=400, data=failure(code))
    for done in (with_tools(), adapter().complete("m", PARAMS, MESSAGES, {"type": "object"})):
        assert (done.text, done.finish_reason) == ("", INVALID_OUTPUT)  # the code alone is read
    with pytest.raises(LlmAborted) as caught:  # nothing was asked of the form: section 11 as before
        complete()
    assert caught.value.reason is Reason.PROVIDER_REQUEST_REJECTED
    assert_no_sentinel("SENTINEL", exc=caught.value)


@pytest.mark.parametrize(
    "data", [b"", b"not json", b"[]", b'{"error": 7}', failure("other"), failure(None), failure([])]
)
def test_any_other_400_still_aborts(monkeypatch, data):
    stub(monkeypatch, status=400, data=data)
    with pytest.raises(LlmAborted) as caught:
        with_tools()
    assert caught.value.reason is Reason.PROVIDER_REQUEST_REJECTED
    assert_no_sentinel("SENTINEL", exc=caught.value)


@pytest.mark.parametrize("status", [401, 413, 422])
def test_the_failure_code_counts_on_a_400_only(monkeypatch, status):
    stub(monkeypatch, status=status, data=failure("tool_use_failed"))
    with pytest.raises(LlmAborted) as caught:
        with_tools()
    assert caught.value.reason is Reason.PROVIDER_REQUEST_REJECTED


def test_only_a_400_returns_its_body_and_a_failed_read_gives_none(monkeypatch):
    def error(status, body):
        return urllib.error.HTTPError(URL, status, "x", {}, body)  # type: ignore[arg-type]

    body = io.BytesIO(b"details")
    assert real_post(monkeypatch, FakeOpener(error=error(400, body))) == (400, b"details", None)
    assert body.closed
    for status in (401, 429, 500):
        opener = FakeOpener(error=error(status, io.BytesIO(b"details")))
        assert real_post(monkeypatch, opener) == (status, b"", None)

    class Broken(io.BytesIO):
        def read(self, *_):
            raise ConnectionResetError("SENTINEL")

    assert real_post(monkeypatch, FakeOpener(error=error(400, Broken()))) == (400, b"", None)


def test_a_recorded_response_parses(monkeypatch):
    stub(monkeypatch, data=reply("42", "length"))
    assert (complete().text, complete().finish_reason) == ("42", "length")
    stub(monkeypatch, data=reply(None))
    assert complete().text == ""
    extra = json.loads(reply())
    extra["choices"][0]["message"]["reasoning"] = "SENTINEL-reasoning"
    extra["id"], extra["usage"] = "chatcmpl-x", {"total_tokens": 1}
    extra["x_groq"] = {"id": "req_x"}
    extra["choices"][0]["index"], extra["choices"][0]["logprobs"] = 0, None
    stub(monkeypatch, data=json.dumps(extra).encode())
    assert "SENTINEL-reasoning" not in repr(complete())  # documented metadata stays allowed
    assert complete().text == "the answer"


@pytest.mark.parametrize("finish", sorted(openai_compat.FINISH_REASONS))
def test_every_documented_finish_reason_parses(monkeypatch, finish):
    stub(monkeypatch, data=reply("x", finish))
    assert complete().finish_reason == finish


def test_the_finish_reasons_and_the_one_that_supplies_a_proposal():
    assert openai_compat.FINISH_REASONS == {
        "stop",
        "length",
        "tool_calls",
        "content_filter",
        "function_call",
    }
    assert PROPOSAL_FINISH == frozenset({"stop"})  # provider-neutral, in base (ADR 0057)
    assert TOOL_FINISH == {"stop", "tool_calls"}  # where tools were offered (ADR 0070)
    assert PROPOSAL_FINISH <= TOOL_FINISH <= openai_compat.FINISH_REASONS
    assert INVALID_OUTPUT not in openai_compat.FINISH_REASONS  # ours: a provider can't claim it


@pytest.mark.parametrize("status", [408, 429, 500, 503, 599])
def test_service_statuses_are_retryable(monkeypatch, status):
    stub(monkeypatch, status=status)
    with pytest.raises(ProviderUnavailable):
        complete()
    stub(monkeypatch, status=200)  # negative control
    assert complete().text == "the answer"


@pytest.mark.parametrize("status", [301, 302, 307, 400, 401, 403, 404, 600])
def test_other_http_errors_abort(monkeypatch, status):
    stub(monkeypatch, status=status, data=b"")
    with pytest.raises(LlmAborted) as caught:
        complete()
    assert caught.value.reason is Reason.PROVIDER_REQUEST_REJECTED


def test_redirects_are_never_followed():
    req = urllib.request.Request(f"{URL}/chat/completions", data=b"{}", method="POST")
    handler = openai_compat._NoRedirect()
    assert (
        handler.redirect_request(req, io.BytesIO(), 302, "Found", {}, "https://elsewhere.invalid/")  # type: ignore[arg-type]
        is None
    )
    kinds = [
        type(h)
        for h in handlers_of(openai_compat._OPENER)
        if isinstance(h, urllib.request.HTTPRedirectHandler)
    ]
    assert kinds == [openai_compat._NoRedirect]
    default = urllib.request.HTTPRedirectHandler().redirect_request(
        req,
        io.BytesIO(),
        302,
        "Found",
        {"location": "https://elsewhere.invalid/"},  # type: ignore[arg-type]
        "https://elsewhere.invalid/",
    )
    assert default is not None  # negative control: the stock handler would follow


def test_the_opener_has_only_https_handlers():
    handlers = {type(h) for h in handlers_of(openai_compat._OPENER)}
    assert handlers == {
        urllib.request.HTTPSHandler,
        openai_compat._NoRedirect,
        urllib.request.HTTPErrorProcessor,
        urllib.request.HTTPDefaultErrorHandler,
    }
    stock = {type(h) for h in handlers_of(urllib.request.build_opener())}  # negative control
    assert urllib.request.FileHandler in stock
    assert urllib.request.DataHandler in stock


def test_tls_verification_is_explicit_and_on():
    (https,) = (
        h for h in handlers_of(openai_compat._OPENER) if isinstance(h, urllib.request.HTTPSHandler)
    )
    assert https._context.verify_mode == ssl.CERT_REQUIRED  # type: ignore[attr-defined]
    assert https._context.check_hostname is True  # type: ignore[attr-defined]
    unverified = ssl._create_unverified_context()  # negative control: the check bites
    assert unverified.verify_mode != ssl.CERT_REQUIRED


class FakeResponse:
    def __init__(self, status=200, body=b"", read_error=None):
        self.status, self.body, self.read_error, self.read_sizes = status, body, read_error, []

    def read(self, size):
        self.read_sizes.append(size)
        if self.read_error:
            raise self.read_error
        return self.body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.opened = response, error, []

    def open(self, request, timeout):
        self.opened.append((request.full_url, timeout))
        if self.error:
            raise self.error
        return self.response


def real_post(monkeypatch, opener, url=f"{URL}/chat/completions"):
    monkeypatch.setattr(openai_compat, "_OPENER", opener)
    monkeypatch.setattr(openai_compat, "_post", REAL_POST)
    return REAL_POST(url, {}, b"{}")


def test_the_timeout_is_named_and_passed(monkeypatch):
    response = FakeResponse(body=reply())
    opener = FakeOpener(response)
    assert real_post(monkeypatch, opener) == (200, reply(), None)
    assert opener.opened == [(f"{URL}/chat/completions", TIMEOUT_SECONDS)]
    assert response.read_sizes == [MAX_RESPONSE_BYTES + 1]
    assert TIMEOUT_SECONDS == 120


def test_an_oversized_response_aborts(monkeypatch):
    stub(monkeypatch, data=b" " * (MAX_RESPONSE_BYTES + 1))
    with pytest.raises(LlmAborted) as caught:
        complete()
    assert caught.value.reason is Reason.PROVIDER_RESPONSE_TOO_LARGE
    exact = reply().ljust(MAX_RESPONSE_BYTES)  # negative control: padded to the cap, parses
    stub(monkeypatch, data=exact)
    assert complete().text == "the answer"


@pytest.mark.parametrize(
    "data",
    [
        b"SENTINEL-body",
        b'{"choices": []}',
        b'{"choices": "SENTINEL-body"}',
        json.dumps({"choices": [{"message": {"content": 5}, "finish_reason": "stop"}]}).encode(),
        json.dumps({"choices": [{"message": {"content": "SENTINEL-body"}}]}).encode(),
        b"[]",
        # audit A04: an ambiguous reply is not resolved by taking the first choice or the last key
        json.dumps({"choices": [CHOICE, CHOICE]}).encode(),
        json.dumps({"choices": [CHOICE, {"SENTINEL-body": 1}]}).encode(),
        json.dumps({"choices": CHOICE}).encode(),
        json.dumps({"choices": [CHOICE["finish_reason"]]}).encode(),
        b'{"choices": [], "choices": [' + json.dumps(CHOICE).encode() + b"]}",
        DUPLICATE_FINISH,
        DUPLICATE_CONTENT,
        DUPLICATE_ELSEWHERE,
        json.dumps({"choices": [{**CHOICE, "finish_reason": "SENTINEL-weird"}]}).encode(),
        json.dumps({"choices": [{**CHOICE, "finish_reason": "STOP"}]}).encode(),
        json.dumps({"choices": [{**CHOICE, "finish_reason": None}]}).encode(),
        json.dumps({"choices": [{"message": "SENTINEL-body", "finish_reason": "stop"}]}).encode(),
        json.dumps({"choices": [{"message": ["SENTINEL-body"], "finish_reason": "stop"}]}).encode(),
    ],
)
def test_malformed_responses_abort_without_quoting(monkeypatch, data):
    stub(monkeypatch, data=reply())
    assert complete().text == "the answer"  # the control: the same shape, unambiguous
    stub(monkeypatch, data=data)
    with pytest.raises(LlmAborted) as caught:
        complete()
    assert caught.value.reason is Reason.PROVIDER_RESPONSE_MALFORMED
    assert_no_sentinel("SENTINEL-body", exc=caught.value)
    assert_no_sentinel("SENTINEL-weird", exc=caught.value)


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_a_non_finite_constant_anywhere_aborts(monkeypatch, constant):
    """Audit A20: Python's decoder takes these non-JSON literals unless told not to, here in
    provider metadata the parser never reads."""

    def body(value: str) -> bytes:
        return ('{"choices": [' + json.dumps(CHOICE) + '], "usage": {"x": ' + value + "}}").encode()

    stub(monkeypatch, data=body("0"))
    assert complete().text == "the answer"  # the control: the same body, a finite number
    stub(monkeypatch, data=body(constant))
    with pytest.raises(LlmAborted) as caught:
        complete()
    assert caught.value.reason is Reason.PROVIDER_RESPONSE_MALFORMED
    assert_no_sentinel(constant, exc=caught.value)


@pytest.mark.parametrize(
    "bad", ["SENTINEL-key\n", "SENTINEL key", "SENTINEL-k\u00e9y", "SENTINEL\r\nX: y"]
)
def test_a_key_the_header_would_echo_aborts_before_any_request(monkeypatch, bad):
    calls = []
    stub(monkeypatch, calls=calls)
    monkeypatch.setenv(KEY_ENV, bad)
    with pytest.raises(LlmAborted) as caught:
        complete()
    assert caught.value.reason is Reason.PROVIDER_KEY_MALFORMED
    assert_no_sentinel("SENTINEL", exc=caught.value)
    assert calls == []
    monkeypatch.setenv(KEY_ENV, "SENTINEL-key")  # negative control
    assert complete().text == "the answer"


def test_a_deeply_nested_body_aborts_with_a_fixed_code(monkeypatch):
    stub(monkeypatch, data=b"[" * 100_000)
    with pytest.raises(LlmAborted) as caught:
        complete()
    assert caught.value.reason is Reason.PROVIDER_RESPONSE_MALFORMED


def test_a_missing_key_aborts_before_any_request(monkeypatch):
    calls = []
    stub(monkeypatch, calls=calls)
    monkeypatch.delenv(KEY_ENV)
    with pytest.raises(LlmAborted) as caught:
        complete()
    assert caught.value.reason is Reason.PROVIDER_KEY_MISSING
    monkeypatch.setenv(KEY_ENV, "")
    with pytest.raises(LlmAborted):
        complete()
    assert calls == []


@pytest.mark.parametrize("status", [401, 302, 500])
def test_the_key_never_reaches_an_exception(monkeypatch, status):
    stub(monkeypatch, status=status, data=b"")
    with pytest.raises((LlmAborted, ProviderUnavailable)) as caught:
        complete()
    assert_no_sentinel("SENTINEL-key", exc=caught.value)


def test_the_real_transport_is_blocked_in_tests():
    with pytest.raises(AssertionError, match="real external service"):
        complete()


# --- the real _post, fed a fake opener ---


def test_a_truncated_body_is_a_service_error(monkeypatch):
    partial = http.client.IncompleteRead(b"SENTINEL-partial", 10)
    with pytest.raises(ProviderUnavailable) as caught:
        real_post(monkeypatch, FakeOpener(FakeResponse(read_error=partial)))
    assert_no_sentinel("SENTINEL-partial", exc=caught.value)
    assert caught.value.__context__ is None
    with pytest.raises(ProviderUnavailable) as caught:  # through complete, too
        monkeypatch.setattr(openai_compat, "_OPENER", FakeOpener(FakeResponse(read_error=partial)))
        monkeypatch.setattr(openai_compat, "_post", REAL_POST)
        complete()
    assert_no_sentinel("SENTINEL-partial", exc=caught.value)
    bad_status = http.client.BadStatusLine(
        "SENTINEL-partial"
    )  # built here: a traceback shows lines
    with pytest.raises(ProviderUnavailable) as caught:
        real_post(monkeypatch, FakeOpener(error=bad_status))
    assert_no_sentinel("SENTINEL-partial", exc=caught.value)
    assert real_post(monkeypatch, FakeOpener(FakeResponse(body=reply()))) == (
        200,
        reply(),
        None,
    )  # control


def test_an_http_error_is_closed_and_only_its_status_returned(monkeypatch):
    for status, expected in ((503, ProviderUnavailable), (302, LlmAborted)):
        body = io.BytesIO(b"SENTINEL-errbody")
        error = urllib.error.HTTPError(URL, status, "x", {}, body)  # type: ignore[arg-type]
        assert real_post(monkeypatch, FakeOpener(error=error)) == (status, b"", None)
        assert body.closed
        error = urllib.error.HTTPError(URL, status, "x", {}, io.BytesIO(b"SENTINEL-errbody"))  # type: ignore[arg-type]
        monkeypatch.setattr(openai_compat, "_OPENER", FakeOpener(error=error))
        monkeypatch.setattr(openai_compat, "_post", REAL_POST)
        with pytest.raises(expected) as caught:
            complete()
        assert_no_sentinel("SENTINEL-errbody", exc=caught.value)


@pytest.mark.parametrize("error", [urllib.error.URLError("SENTINEL"), TimeoutError("SENTINEL")])
def test_a_connection_failure_is_a_service_error(monkeypatch, error):
    with pytest.raises(ProviderUnavailable) as caught:
        real_post(monkeypatch, FakeOpener(error=error))
    assert_no_sentinel("SENTINEL", exc=caught.value)


@pytest.mark.parametrize(
    "error",
    [
        ssl.SSLCertVerificationError("SENTINEL-cert"),
        urllib.error.URLError(ssl.SSLCertVerificationError("SENTINEL-cert")),
    ],
)
def test_a_certificate_failure_aborts_and_is_not_retried(monkeypatch, error):
    with pytest.raises(LlmAborted) as caught:
        real_post(monkeypatch, FakeOpener(error=error))
    assert caught.value.reason is Reason.PROVIDER_TRANSPORT_FAILED
    assert_no_sentinel("SENTINEL-cert", exc=caught.value)
    # negative control: another TLS error and a plain connection error stay service errors
    for other in (ssl.SSLError("x"), urllib.error.URLError(ConnectionResetError())):
        with pytest.raises(ProviderUnavailable):
            real_post(monkeypatch, FakeOpener(error=other))


@pytest.mark.parametrize(
    "url",
    [
        "file:///SENTINEL-x",
        "http://SENTINEL.invalid/",
        "data:,SENTINEL",
        "ftp://SENTINEL.invalid/",
        "HTTPS://SENTINEL.invalid/",
    ],
)
def test_a_non_https_url_is_refused_before_open(monkeypatch, url):
    opener = FakeOpener(FakeResponse(body=reply()))
    with pytest.raises(LlmRefused) as caught:
        real_post(monkeypatch, opener, url)
    assert caught.value.reason is Reason.PROVIDER_URL_REFUSED
    assert opener.opened == []
    assert_no_sentinel("SENTINEL", exc=caught.value)
    # through complete, with a provider that bypassed the registry's validator
    monkeypatch.setattr(openai_compat, "_OPENER", opener)
    monkeypatch.setattr(openai_compat, "_post", REAL_POST)  # the key is set by the fixture
    with pytest.raises(LlmRefused) as caught:
        OpenAICompat(url, KEY_ENV).complete("m", PARAMS, MESSAGES)
    assert caught.value.reason is Reason.PROVIDER_URL_REFUSED
    assert opener.opened == []


def test_an_https_url_reaches_the_opener(monkeypatch):
    opener = FakeOpener(FakeResponse(body=reply()))
    real_post(monkeypatch, opener, "https://example.invalid/v1/chat/completions")
    assert len(opener.opened) == 1


# --- the Retry-After header of a 429 (audit: rate limits; ADR 0057) ---


def http_error(status, *headers: tuple[str, str]):
    message = http.client.HTTPMessage()
    for name, value in headers:
        message[name] = value  # `message[...] =` appends, so a repeated name is a repeated header
    return urllib.error.HTTPError(URL, status, "x", message, io.BytesIO(b"SENTINEL-errbody"))


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ([("Retry-After", "30")], 30),
        ([("Retry-After", " 7 ")], 7),
        ([("retry-after", "0")], 0),
        ([("Retry-After", "86400")], 86400),  # a daily limit is a big number, not a bad one
        ([("Retry-After", "999999999")], 999_999_999),
        ([], None),
        ([("Retry-After", "")], None),
        ([("Retry-After", "abc")], None),
        ([("Retry-After", "-5")], None),
        ([("Retry-After", "+5")], None),
        ([("Retry-After", "1.5")], None),
        ([("Retry-After", "1e3")], None),
        ([("Retry-After", "1000000000")], None),  # ten digits: not a delta this code takes
        ([("Retry-After", "\u0663\u0660")], None),  # Arabic-Indic digits are not [0-9]
        ([("Retry-After", "Wed, 21 Oct 2026 07:28:00 GMT")], None),
        ([("Retry-After", "30"), ("Retry-After", "40")], None),  # a repeated header is ambiguous
    ],
)
def test_the_retry_after_of_a_429_is_a_delta_in_seconds_or_none(monkeypatch, headers, expected):
    error = http_error(429, *headers)
    assert real_post(monkeypatch, FakeOpener(error=error)) == (429, b"", expected)


def test_a_headers_object_without_get_all_gives_none(monkeypatch):
    error = urllib.error.HTTPError(URL, 429, "x", {"Retry-After": "30"}, io.BytesIO(b""))  # type: ignore[arg-type]
    assert real_post(monkeypatch, FakeOpener(error=error)) == (429, b"", None)


@pytest.mark.parametrize("status", [408, 500, 503, 302, 401])
def test_retry_after_is_read_for_a_429_only(monkeypatch, status):
    error = http_error(status, ("Retry-After", "30"))
    assert real_post(monkeypatch, FakeOpener(error=error)) == (status, b"", None)
    assert real_post(monkeypatch, FakeOpener(error=http_error(429, ("Retry-After", "30"))))[2] == 30


def test_the_hint_reaches_the_exception_and_its_text_stays_fixed(monkeypatch):
    stub(monkeypatch, status=429, retry_after=45)
    with pytest.raises(ProviderUnavailable) as caught:
        complete()
    assert caught.value.retry_after == 45
    assert str(caught.value) == "provider_unavailable" and caught.value.args == (
        "provider_unavailable",
    )
    stub(monkeypatch, status=503, retry_after=45)  # the adapter hands over whatever `_post` found
    with pytest.raises(ProviderUnavailable) as caught:
        complete()
    assert caught.value.retry_after == 45
    assert ProviderUnavailable().retry_after is None  # a transport failure carries none


def test_a_transport_failure_carries_no_hint(monkeypatch):
    with pytest.raises(ProviderUnavailable) as caught:
        real_post(monkeypatch, FakeOpener(error=urllib.error.URLError("SENTINEL")))
    assert caught.value.retry_after is None
