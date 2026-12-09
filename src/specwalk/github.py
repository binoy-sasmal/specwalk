"""GitHub transport seam: GraphQL and REST GET through the author's gh login.

The real transport never puts gh output into an exception, a log line or a file:
a failed call keeps only fixed values (ADR-0019).
"""

import base64
import json
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

Runner = Callable[[list[str], bytes | None], subprocess.CompletedProcess]


class GitHub(Protocol):
    """What commands need from a transport: GhTransport for real, FakeGitHub in tests."""

    def graphql(
        self, query: str, variables: dict[str, Any], *, single_attempt: bool = False
    ) -> Any: ...
    def rest_get(self, path: str) -> Any: ...
    def version(self) -> str: ...


GH_TIMEOUT_SECONDS = 120
# Seconds before the second and third tries: at most 3 attempts per call, only for these (#66).
RETRY_DELAYS = (2, 4)
_RETRIED = frozenset({"server_error", "timeout"})
_sleep = time.sleep  # looked up at call time so tests can replace it


class TransportError(Exception):
    """A failed GitHub call. Carries only fixed values: exit status, failure kind, category and
    error types. exit_status and failure_kind are None when gh never ran or never exited."""

    def __init__(
        self,
        exit_status: int | None,
        message: str = "gh call failed",
        category: str = "other",
        graphql_errors: tuple[str, ...] = (),
        failure_kind: str | None = None,
    ):
        # Closed sets, checked with fixed messages: these values reach the error record.
        if category not in _CATEGORIES:
            raise ValueError("unknown transport failure category")
        if any(kind not in _GRAPHQL_ERROR_TYPES | _GRAPHQL_ERROR_CODES for kind in graphql_errors):
            raise ValueError("unknown GraphQL error type")
        if failure_kind is not None and failure_kind not in _FAILURE_KINDS:
            raise ValueError("unknown transport failure kind")
        if exit_status is not None and type(exit_status) is not int:
            raise ValueError("exit status must be an integer")
        super().__init__(f"{message}: {category} (exit status {exit_status})")
        self.exit_status = exit_status
        self.category = category
        self.graphql_errors = graphql_errors
        self.failure_kind = failure_kind


class TransportTimeout(TransportError):
    def __init__(self):
        message = f"gh call timed out after {GH_TIMEOUT_SECONDS}s"
        super().__init__(None, message, "timeout", failure_kind="timeout")


# What went wrong with gh's result (ADR 0033): it failed, its output didn't decode or parse,
# or GitHub reported GraphQL errors on exit 0.
_FAILURE_KINDS = frozenset(
    {"nonzero_exit", "invalid_json", "invalid_utf8", "graphql_errors", "timeout"}
)
_CATEGORIES = frozenset(
    {"auth", "rate_limit", "network", "not_found", "timeout", "server_error", "other"}
)
_HTTP_5XX = re.compile(r"\bhttp 5\d\d\b")  # gh's stderr status line, e.g. "HTTP 502: Bad Gateway"
_GATEWAY_BODIES = ("502 bad gateway", "504 gateway time")  # proxy error pages, read on failure only
# First match wins. Only the category name is kept, never the text it matched.
_STDERR_CATEGORIES = [
    ("rate_limit", ("rate limit", "http 429")),
    ("auth", ("http 401", "http 403", "bad credentials", "gh auth login")),
    ("not_found", ("http 404", "not found")),
    (
        "network",
        (
            "dial tcp",
            "no such host",
            "connection refused",
            "connection reset",
            "i/o timeout",
            "tls handshake",
            "error connecting",
        ),
    ),
]
_GRAPHQL_ERROR_TYPES = frozenset(
    {
        "NOT_FOUND",
        "FORBIDDEN",
        "RATE_LIMITED",
        "INTERNAL",
        "MAX_NODE_LIMIT_EXCEEDED",
        "UNPROCESSABLE",
    }
)
# An untyped error's extensions.code (schema validation and query-cost errors), plus "unknown".
_GRAPHQL_ERROR_CODES = frozenset(
    {"undefinedField", "argumentLiteralsIncompatible", "MAX_NODE_LIMIT_EXCEEDED", "unknown"}
)
_GRAPHQL_CATEGORIES = [
    ("RATE_LIMITED", "rate_limit"),
    ("FORBIDDEN", "auth"),
    ("NOT_FOUND", "not_found"),
]


def _graphql_error_kind(error: object) -> str:
    """An error's allow-listed type; without a type, its allow-listed extensions.code."""
    if not isinstance(error, dict):
        return "unknown"
    if error.get("type") is not None:
        kind, allowed = error["type"], _GRAPHQL_ERROR_TYPES
    else:
        extensions = error.get("extensions")
        kind = extensions.get("code") if isinstance(extensions, dict) else None
        allowed = _GRAPHQL_ERROR_CODES
    return kind if isinstance(kind, str) and kind in allowed else "unknown"


def _graphql_error_types(stdout: bytes) -> tuple[str, ...]:
    """GitHub's error types or codes from a GraphQL body: allow-listed, anything else "unknown"."""
    try:
        body = json.loads(stdout)
    except (ValueError, RecursionError):
        return ()
    errors = body.get("errors") if isinstance(body, dict) else None
    if not isinstance(errors, list):
        return ()
    return tuple(sorted({_graphql_error_kind(e) for e in errors}))


def _parses(stdout: bytes) -> bool:
    try:
        json.loads(stdout)
    except (ValueError, RecursionError):
        return False
    return True


def _category(
    returncode: int, stdout: bytes, stderr: bytes, graphql_errors: tuple[str, ...]
) -> str:
    # gh exits 0 on success, so only a failed exit's stderr and body describe the failure.
    if returncode == 0:
        text = body = ""
    else:
        text = stderr.decode("utf-8", errors="replace").lower()
        # A proxy error page isn't JSON; a JSON body's data could quote the gateway words.
        body = "" if _parses(stdout) else stdout.decode("utf-8", errors="replace").lower()
    if _HTTP_5XX.search(text):
        return "server_error"
    for name, needles in _STDERR_CATEGORIES:
        if any(needle in text for needle in needles):
            return name
    if any(needle in body for needle in _GATEWAY_BODIES):
        return "server_error"
    for kind, name in _GRAPHQL_CATEGORIES:
        if kind in graphql_errors:
            return name
    return "other"


def _failure(returncode: int, kind: str, stdout: bytes, stderr: bytes) -> TransportError:
    graphql_errors = _graphql_error_types(stdout)
    category = _category(returncode, stdout, stderr, graphql_errors)
    return TransportError(
        returncode, category=category, graphql_errors=graphql_errors, failure_kind=kind
    )


def _run_gh(args: list[str], stdin: bytes | None) -> subprocess.CompletedProcess:
    return subprocess.run(
        args, input=stdin, capture_output=True, check=False, timeout=GH_TIMEOUT_SECONDS
    )


class _GraphQLErrors(ValueError):
    """A GraphQL body that reports errors, even an empty list or alongside a partial result."""


def _parse_graphql(text: str) -> Any:
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("not a GraphQL response")
    if "errors" in data:
        raise _GraphQLErrors("GraphQL response reported errors")
    return data


_NEXT_ID = re.compile(r"[A-Z]{1,8}_([A-Za-z0-9_-]{1,200})")
_LEGACY_ID = re.compile(r"0\d+:[A-Za-z]+\d+")  # decoded legacy ID, e.g. "010:Repository1"


def _is_next_id(value: object) -> bool:
    """Type prefix, "_", then strict base64url whose first byte is a MessagePack fixarray."""
    match = _NEXT_ID.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return False
    payload = match[1] + "=" * (-len(match[1]) % 4)
    try:
        decoded = base64.b64decode(payload, altchars=b"-_", validate=True)
    except ValueError:  # binascii.Error
        return False
    return 0x90 <= decoded[0] <= 0x9F


def is_legacy_id(value: object) -> bool:
    if not isinstance(value, str) or len(value) > 200:
        return False
    try:
        decoded = base64.b64decode(value, validate=True).decode("ascii")
    except ValueError:  # binascii.Error and UnicodeDecodeError
        return False
    return _LEGACY_ID.fullmatch(decoded) is not None


# The warning types Specwalk can read, each with the data keys it may print and their checks.
_WARNINGS: dict[str, dict[str, Callable[[object], bool]]] = {
    "DEPRECATION": {"legacy_global_id": is_legacy_id, "next_global_id": _is_next_id},
}


def _warning_line(warning: object, ids: bool) -> str:
    if not isinstance(warning, dict):
        return "graphql warning: unreadable"
    kind, data = warning.get("type"), warning.get("data")
    if not isinstance(kind, str) or kind not in _WARNINGS:
        return "graphql warning: unreadable"
    if not ids:  # collection: a warning's ID may name a node the collector hasn't checked yet
        return f"graphql warning: {kind}"
    checks = _WARNINGS[kind]
    if not isinstance(data, dict) or any(
        key not in checks or not checks[key](value) for key, value in data.items()
    ):
        return f"graphql warning: {kind} (unreadable data)"
    return " ".join([f"graphql warning: {kind}", *(f"{k}={data[k]}" for k in sorted(data))])


def _report_warnings(response: dict, ids: bool) -> None:
    """Show GraphQL warnings on stderr: allow-listed types, and checked IDs only if `ids`
    (ADR-0019, ADR 0031)."""
    if "extensions" not in response:
        return
    extensions = response["extensions"]
    warnings = extensions.get("warnings", []) if isinstance(extensions, dict) else None
    if not isinstance(warnings, list):
        print("graphql warning: unreadable", file=sys.stderr)
        return
    for warning in warnings:
        print(_warning_line(warning, ids), file=sys.stderr)


def _parse_version(text: str) -> str:
    match = re.match(r"gh version (\S+)", text)
    if match is None:
        raise ValueError("unrecognised gh --version output")
    return match[1]


class GhTransport:
    def __init__(self, runner: Runner | None = None, warning_ids: bool = False):
        self._runner = runner
        self._warning_ids = warning_ids  # stage A only: collection prints warning types alone

    def graphql(
        self, query: str, variables: dict[str, Any], *, single_attempt: bool = False
    ) -> Any:
        """`single_attempt`: no retry, so a boundary-sensitive call is received at most once
        (ADR 0034)."""
        # The body goes on stdin as UTF-8 JSON: no argument quoting or code-page issues.
        body = json.dumps({"query": query, "variables": variables}, ensure_ascii=False)
        # Next-format global IDs: legacy IDs (MDE…) are deprecated and must not be recorded.
        args = ["gh", "api", "graphql", "-H", "X-Github-Next-Global-ID: 1", "--input", "-"]
        delays = () if single_attempt else RETRY_DELAYS
        response = self._call(args, body.encode("utf-8"), _parse_graphql, delays)
        _report_warnings(response, self._warning_ids)
        return response

    def rest_get(self, path: str) -> Any:
        return self._call(["gh", "api", "--method", "GET", path])

    def version(self) -> str:
        return self._call(["gh", "--version"], parse=_parse_version)

    def _call(
        self,
        args: list[str],
        stdin: bytes | None = None,
        parse: Callable[[str], Any] = json.loads,
        delays: tuple[int, ...] = RETRY_DELAYS,
    ) -> Any:
        # Every failure is raised outside an except block, so no exception holding
        # gh output is chained onto the TransportError.
        for delay in (*delays, None):
            value, error = self._once(args, stdin, parse)
            if error is None:
                return value
            if delay is None or error.category not in _RETRIED:
                raise error
            _sleep(delay)

    def _once(
        self, args: list[str], stdin: bytes | None, parse: Callable[[str], Any]
    ) -> tuple[Any, TransportError | None]:
        """One gh call, parsed: (value, None), or (None, the failure)."""
        result = self._run(args, stdin)
        if isinstance(result, TransportError):
            return None, result
        kind = "nonzero_exit"
        if result.returncode == 0:
            try:
                return parse(result.stdout.decode("utf-8")), None
            except UnicodeDecodeError:
                kind = "invalid_utf8"
            except _GraphQLErrors:
                kind = "graphql_errors"
            except (ValueError, RecursionError):  # undecodable, too deep, or the wrong shape
                kind = "invalid_json"
        stdout, stderr = result.stdout or b"", result.stderr or b""
        return None, _failure(result.returncode, kind, stdout, stderr)

    def _run(
        self, args: list[str], stdin: bytes | None
    ) -> subprocess.CompletedProcess | TransportError:
        try:
            # _run_gh is looked up at call time so the test guard can replace it.
            return (self._runner or _run_gh)(args, stdin)
        except subprocess.TimeoutExpired:
            return TransportTimeout()
        except OSError:  # gh missing or not executable
            return TransportError(None, "gh could not be run")


@dataclass(frozen=True)
class Request:
    operation: str  # "graphql" or "rest_get"
    target: str  # GraphQL query or REST path
    variables: dict[str, Any] | None
    single_attempt: bool = False


class FakeGitHub:
    """Serves synthetic responses from `respond` and records every request."""

    def __init__(self, respond: Callable[[Request], Any], version: str = "0.0.0-fake"):
        self.requests: list[Request] = []
        self._respond = respond
        self._version = version

    def graphql(
        self, query: str, variables: dict[str, Any], *, single_attempt: bool = False
    ) -> Any:
        return self._serve(Request("graphql", query, variables, single_attempt))

    def rest_get(self, path: str) -> Any:
        return self._serve(Request("rest_get", path, None))

    def version(self) -> str:
        return self._version

    def _serve(self, request: Request) -> Any:
        self.requests.append(request)
        return self._respond(request)
