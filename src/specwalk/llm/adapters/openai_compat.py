"""An OpenAI-compatible chat-completions adapter (Groq first), on the standard library (ADR 0048).

The key goes only to an `https://` `base_url`. Redirects, proxies and every non-HTTPS scheme are
off, so `Authorization` can't reach another host or a file. Every exception is raised outside its
`except`, so none carries a body, a key or partial bytes in `__context__`."""

import contextlib
import http.client
import json
import os
import re
import ssl
import urllib.error
import urllib.request

from specwalk.llm.base import (
    Completion,
    GenerationParameters,
    LlmAborted,
    LlmRefused,
    ProviderUnavailable,
    Reason,
)

_HEADER_SAFE = re.compile(r"[\x21-\x7e]+")  # printable ASCII, no space or control character
# shortcut: the timeout bounds each socket operation, not the whole call; a slow-dripping server
# can hold a read open longer. Read against a monotonic deadline before an acceptance run.
TIMEOUT_SECONDS = 120
MAX_RESPONSE_BYTES = 1_000_000
# shortcut: 429 and 5xx are retried on a fixed backoff and `Retry-After` is ignored; honour it
# without spending the retry budget before P3 (owner item 9.2).
_SERVICE_STATUSES = frozenset({408, 429, *range(500, 600)})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a 3xx surfaces as an HTTPError and is rejected


def _opener() -> urllib.request.OpenerDirector:
    """HTTPS only: no file, ftp, data or plain-http handler, and no proxy handler. The context is
    explicit, so no library that replaces the default one can switch verification off."""
    opener = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        _NoRedirect(),
        urllib.request.HTTPErrorProcessor(),
        urllib.request.HTTPDefaultErrorHandler(),
    ):
        opener.add_handler(handler)
    return opener


_OPENER = _opener()


def _post(url: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
    """`(status, body)`. An HTTP error returns its status and an empty body, never its text."""
    if not url.startswith("https://"):  # case-sensitive on purpose
        raise LlmRefused(Reason.PROVIDER_URL_REFUSED)
    status, data, failed, tls = 0, b"", False, False
    try:
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
            status, data = response.status, response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:  # first: it subclasses URLError and OSError
        with contextlib.closing(error):  # holds an open response; its body is never read
            status = error.code
    except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
        tls = isinstance(error, ssl.SSLCertVerificationError) or isinstance(
            getattr(error, "reason", None), ssl.SSLCertVerificationError
        )
        failed = not tls  # a timeout, a dropped connection or a truncated body: a service error
    if tls:
        raise LlmAborted(Reason.PROVIDER_TRANSPORT_FAILED)  # an environment fault, not a service's
    if failed:
        raise ProviderUnavailable
    return status, data


def _parse(data: bytes) -> Completion:
    text, finish, ok = "", "", False
    try:
        choice = json.loads(data)["choices"][0]
        content, finish = choice["message"]["content"], choice["finish_reason"]
        ok = (content is None or isinstance(content, str)) and isinstance(finish, str)
        text = content or ""
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        RecursionError,
    ):  # the messages can quote the body
        ok = False
    if not ok:
        raise LlmAborted(Reason.PROVIDER_RESPONSE_MALFORMED)
    return Completion(text, finish)


class OpenAICompat:
    def __init__(self, base_url: str, api_key_env: str):
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env

    def complete(
        self, model: str, parameters: GenerationParameters, messages: list[dict[str, str]]
    ) -> Completion:
        key = os.environ.get(self.api_key_env)  # at call time, never stored
        if not key:
            raise LlmAborted(Reason.PROVIDER_KEY_MISSING)
        if not _HEADER_SAFE.fullmatch(key):  # a control character would echo the key
            raise LlmAborted(Reason.PROVIDER_KEY_MALFORMED)
        body = json.dumps(
            {"model": model, "messages": messages, **parameters.model_dump(exclude_none=True)}
        ).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "llm-client/1.0",  # some providers' edge refuses urllib's default
        }
        status, data = _post(f"{self.base_url}/chat/completions", headers, body)
        if status in _SERVICE_STATUSES:
            raise ProviderUnavailable
        if status != 200:
            raise LlmAborted(Reason.PROVIDER_REQUEST_REJECTED)
        if len(data) > MAX_RESPONSE_BYTES:
            raise LlmAborted(Reason.PROVIDER_RESPONSE_TOO_LARGE)
        return _parse(data)
