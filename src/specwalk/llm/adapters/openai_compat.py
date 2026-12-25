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
from typing import Any

from specwalk.llm.base import (
    INVALID_OUTPUT,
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
_SERVICE_STATUSES = frozenset({408, 429, *range(500, 600)})
# The OpenAI-documented values; Groq's list is unverified offline, and the first live call is the
# check. An unknown value fails closed (ADR 0057).
FINISH_REASONS = frozenset({"stop", "length", "tool_calls", "content_filter", "function_call"})
# Groq's codes for a 400 about the model's output, not our request (seen live, #202, #205)
_BAD_OUTPUT = frozenset({"tool_use_failed", "json_validate_failed"})
_DELTA = re.compile(r"[0-9]{1,9}")  # `Retry-After` in seconds; a date or a sign is not taken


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


def _retry_after(headers: object) -> int | None:
    """The one `Retry-After` header as whole seconds, or None: absent, repeated, a date, signed,
    fractional, or more than nine digits. The text is parsed here and never kept."""
    values = getattr(headers, "get_all", lambda _: None)("Retry-After") or []
    if len(values) != 1 or not isinstance(values[0], str):
        return None
    text = values[0].strip()
    return int(text) if _DELTA.fullmatch(text) else None


def _post(url: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes, int | None]:
    """`(status, body, retry_after)`. An HTTP error returns its status and an empty body, except a
    400: `_model_fault` reads one code from its body, and nothing else is kept (ADR 0070). A 429
    also returns its `Retry-After` in seconds, if it sent one."""
    if not url.startswith("https://"):  # case-sensitive on purpose
        raise LlmRefused(Reason.PROVIDER_URL_REFUSED)
    status, data, failed, tls, retry_after = 0, b"", False, False, None
    try:
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
            status, data = response.status, response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:  # first: it subclasses URLError and OSError
        with contextlib.closing(error):  # holds an open response
            status = error.code
            if status == 400:
                with contextlib.suppress(OSError, http.client.HTTPException):
                    data = error.read(MAX_RESPONSE_BYTES + 1)
            if status == 429:
                retry_after = _retry_after(error.headers)
    except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
        tls = isinstance(error, ssl.SSLCertVerificationError) or isinstance(
            getattr(error, "reason", None), ssl.SSLCertVerificationError
        )
        failed = not tls  # a timeout, a dropped connection or a truncated body: a service error
    if tls:
        raise LlmAborted(Reason.PROVIDER_TRANSPORT_FAILED)  # an environment fault, not a service's
    if failed:
        raise ProviderUnavailable
    return status, data, retry_after


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate key")  # never shown: the caller maps it to a fixed code
    return dict(pairs)


def _finite(constant: str) -> object:
    raise ValueError("not JSON")  # NaN, Infinity or -Infinity: the caller maps it to a fixed code


def _model_fault(data: bytes) -> bool:
    """Whether a 400's body blames the model's output. Only its code is looked at, against a
    closed set: the message and the failed output are never kept."""
    try:
        return json.loads(data)["error"]["code"] in _BAD_OUTPUT
    except (ValueError, KeyError, TypeError, RecursionError):
        return False


def _call_text(calls: Any, offered: set[str]) -> str:
    """The proposal in a reply's tool calls: `{"action": <tool>, **arguments}`. Anything but one
    call of an offered tool with an object of arguments gives text that is not JSON, so the
    gateway rejects it and logs its hash. A call of another shape raises: the reply is malformed."""
    if not isinstance(calls, list):
        raise TypeError
    made = [(call["function"]["name"], call["function"]["arguments"]) for call in calls]
    if not all(isinstance(name, str) and isinstance(text, str) for name, text in made):
        raise TypeError
    if len(made) == 1 and made[0][0] in offered:
        arguments = None
        with contextlib.suppress(ValueError, RecursionError):
            arguments = json.loads(
                made[0][1] or "{}", object_pairs_hook=_unique, parse_constant=_finite
            )
        if isinstance(arguments, dict) and "action" not in arguments:
            return json.dumps({"action": made[0][0], **arguments})
    return "tool calls: " + " ".join(f"{name} {text}" for name, text in made)


def _parse(data: bytes, tools: list[dict[str, Any]] | None = None) -> Completion:
    """Exactly one choice, no repeated key anywhere, no `NaN` or `Infinity` anywhere (audit A20),
    and a finish reason from the closed set. A reply that fits none of that is not read as if it
    did (audit A04). Provider metadata (`id`, `usage`, `x_groq`, `message.reasoning`) is allowed
    and never kept."""
    text, finish, ok = "", "", False
    try:
        choices = json.loads(data, object_pairs_hook=_unique, parse_constant=_finite)["choices"]
        if isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict):
            message, finish = choices[0]["message"], choices[0]["finish_reason"]
            if not isinstance(message, dict):
                raise TypeError
            calls = message.get("tool_calls") if tools else None
            content = message.get("content") if calls else message["content"]
            ok = (
                (content is None or isinstance(content, str))
                and isinstance(finish, str)
                and finish in FINISH_REASONS
            )
            text = content or ""
            if tools and calls is not None and calls != []:
                text = _call_text(calls, {tool["name"] for tool in tools})
            elif tools and finish == "tool_calls":  # it says there is a call, and there is none
                ok = False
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


def _strict(schema: dict[str, Any]) -> dict[str, Any]:
    """A pydantic JSON schema in the form strict mode takes (ADR 0069): every field required, no
    other field allowed, references written out, and only the keywords below. A length, a pattern
    or a default is dropped, not enforced here: the caller still validates the reply.

    shortcut: a recursive model would not end, and none exists; keep `$ref` if one is added."""
    defs = schema.get("$defs", {})

    def form(node: dict[str, Any]) -> dict[str, Any]:
        if "$ref" in node:
            return form(defs[node["$ref"].rsplit("/", 1)[1]])
        kept = {key: node[key] for key in ("type", "enum") if key in node}
        if "anyOf" in node:
            options = [form(option) for option in node["anyOf"]]
            if {"type": "number"} in options:  # Groq refuses a union of `integer` and `number`
                options = [option for option in options if option != {"type": "integer"}]
            if len(options) == 1:
                return options[0]
            kept["anyOf"] = options
        if "items" in node:
            kept["items"] = form(node["items"])
        if "properties" in node:
            kept["properties"] = {name: form(field) for name, field in node["properties"].items()}
            kept["required"] = list(node["properties"])
            kept["additionalProperties"] = False
        return kept

    return form(schema)


class OpenAICompat:
    def __init__(self, base_url: str, api_key_env: str):
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env

    def complete(
        self,
        model: str,
        parameters: GenerationParameters,
        messages: list[dict[str, str]],
        schema: dict[str, Any] | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> Completion:
        key = os.environ.get(self.api_key_env)  # at call time, never stored
        if not key:
            raise LlmAborted(Reason.PROVIDER_KEY_MISSING)
        if not _HEADER_SAFE.fullmatch(key):  # a control character would echo the key
            raise LlmAborted(Reason.PROVIDER_KEY_MALFORMED)
        request = {"model": model, "messages": messages, **parameters.model_dump(exclude_none=True)}
        if schema is not None:
            form = {"name": "reply", "strict": True, "schema": _strict(schema)}
            request["response_format"] = {"type": "json_schema", "json_schema": form}
        if tools:
            request["tools"] = [
                {"type": "function", "function": {**t, "parameters": _strict(t["parameters"])}}
                for t in tools
            ]
            request |= {"tool_choice": "required", "parallel_tool_calls": False}
        body = json.dumps(request).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "llm-client/1.0",  # some providers' edge refuses urllib's default
        }
        status, data, retry_after = _post(f"{self.base_url}/chat/completions", headers, body)
        if status in _SERVICE_STATUSES:
            raise ProviderUnavailable(retry_after)
        if status == 400 and (schema is not None or tools) and _model_fault(data):
            return Completion("", INVALID_OUTPUT)
        if status != 200:
            raise LlmAborted(Reason.PROVIDER_REQUEST_REJECTED)
        if len(data) > MAX_RESPONSE_BYTES:
            raise LlmAborted(Reason.PROVIDER_RESPONSE_TOO_LARGE)
        return _parse(data, tools)
