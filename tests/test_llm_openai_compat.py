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

from specwalk.llm.adapters import openai_compat
from specwalk.llm.adapters.openai_compat import MAX_RESPONSE_BYTES, TIMEOUT_SECONDS, OpenAICompat
from specwalk.llm.base import (
    GenerationParameters,
    LlmAborted,
    LlmRefused,
    ProviderUnavailable,
    Reason,
)


def handlers_of(opener):
    return opener.handlers  # type: ignore[attr-defined]  # not in the typeshed stubs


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


def stub(monkeypatch, status=200, data=None, calls=None):
    def post(url, headers, body):
        if calls is not None:
            calls.append((url, headers, body))
        return status, reply() if data is None else data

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


def test_a_recorded_response_parses(monkeypatch):
    stub(monkeypatch, data=reply("42", "length"))
    assert (complete().text, complete().finish_reason) == ("42", "length")
    stub(monkeypatch, data=reply(None))
    assert complete().text == ""
    extra = json.loads(reply())
    extra["choices"][0]["message"]["reasoning"] = "SENTINEL-reasoning"
    stub(monkeypatch, data=json.dumps(extra).encode())
    assert "SENTINEL-reasoning" not in repr(complete())  # never kept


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
    assert real_post(monkeypatch, opener) == (200, reply())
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
    ],
)
def test_malformed_responses_abort_without_quoting(monkeypatch, data):
    stub(monkeypatch, data=data)
    with pytest.raises(LlmAborted) as caught:
        complete()
    assert caught.value.reason is Reason.PROVIDER_RESPONSE_MALFORMED
    assert_no_sentinel("SENTINEL-body", exc=caught.value)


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
    )  # control


def test_an_http_error_is_closed_and_only_its_status_returned(monkeypatch):
    for status, expected in ((503, ProviderUnavailable), (302, LlmAborted)):
        body = io.BytesIO(b"SENTINEL-errbody")
        error = urllib.error.HTTPError(URL, status, "x", {}, body)  # type: ignore[arg-type]
        assert real_post(monkeypatch, FakeOpener(error=error)) == (status, b"")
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
