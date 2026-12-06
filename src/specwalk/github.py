"""GitHub transport seam: GraphQL and REST GET through the author's gh login.

The real transport never puts gh output into an exception or log line; raw
output from a failed call is kept only under the gitignored raw-data folder.
"""

import json
import re
import subprocess
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from specwalk.paths import RAW_DIR

Runner = Callable[[list[str], bytes | None], subprocess.CompletedProcess]


class GitHub(Protocol):
    """What commands need from a transport: GhTransport for real, FakeGitHub in tests."""

    def graphql(self, query: str, variables: dict[str, Any]) -> Any: ...
    def rest_get(self, path: str) -> Any: ...
    def version(self) -> str: ...


GH_TIMEOUT_SECONDS = 120


class TransportError(Exception):
    """A failed GitHub call. Carries only the exit status and a fixed message."""

    def __init__(self, returncode: int | None, message: str = "gh call failed"):
        super().__init__(f"{message} (exit status {returncode})")
        self.returncode = returncode


class TransportTimeout(TransportError):
    def __init__(self):
        super().__init__(None, f"gh call timed out after {GH_TIMEOUT_SECONDS}s")


def _run_gh(args: list[str], stdin: bytes | None) -> subprocess.CompletedProcess:
    return subprocess.run(
        args, input=stdin, capture_output=True, check=False, timeout=GH_TIMEOUT_SECONDS
    )


def _parse_graphql(text: str) -> Any:
    data = json.loads(text)
    if not isinstance(data, dict) or "errors" in data:  # GraphQL errors or a partial result
        raise ValueError("GraphQL response reported errors")
    return data


_WARNING_TYPE = re.compile(r"[A-Z][A-Z_]{0,63}")
_WARNING_KEY = re.compile(r"[a-z][a-z_]{0,63}")
_WARNING_ID = re.compile(r"[A-Za-z0-9_+/=-]{1,200}")


def _report_warnings(response: dict) -> None:
    """Show GraphQL warnings on stderr as type and ID-like fields only: no server free text."""
    extensions = response.get("extensions")
    warnings = extensions.get("warnings") if isinstance(extensions, dict) else None
    for warning in warnings if isinstance(warnings, list) else []:
        kind = warning.get("type") if isinstance(warning, dict) else None
        if not isinstance(kind, str) or not _WARNING_TYPE.fullmatch(kind):
            print("graphql warning: unreadable", file=sys.stderr)
            continue
        data = warning.get("data")
        ids = [
            f"{key}={value}"
            for key, value in (data.items() if isinstance(data, dict) else [])
            if isinstance(value, str)
            and _WARNING_KEY.fullmatch(key)
            and _WARNING_ID.fullmatch(value)
        ]
        print(" ".join([f"graphql warning: {kind}", *ids]), file=sys.stderr)


def _parse_version(text: str) -> str:
    match = re.match(r"gh version (\S+)", text)
    if match is None:
        raise ValueError("unrecognised gh --version output")
    return match[1]


class GhTransport:
    def __init__(self, raw_dir: Path = RAW_DIR, runner: Runner | None = None):
        self._raw_dir = Path(raw_dir)
        self._runner = runner

    def graphql(self, query: str, variables: dict[str, Any]) -> Any:
        # The body goes on stdin as UTF-8 JSON: no argument quoting or code-page issues.
        body = json.dumps({"query": query, "variables": variables}, ensure_ascii=False)
        # Next-format global IDs: legacy IDs (MDE…) are deprecated and must not be recorded.
        args = ["gh", "api", "graphql", "-H", "X-Github-Next-Global-ID: 1", "--input", "-"]
        response = self._call(args, body.encode("utf-8"), _parse_graphql)
        _report_warnings(response)
        return response

    def rest_get(self, path: str) -> Any:
        return self._call(["gh", "api", "--method", "GET", path])

    def version(self) -> str:
        return self._call(["gh", "--version"], parse=_parse_version)

    def _call(
        self, args: list[str], stdin: bytes | None = None, parse: Callable[[str], Any] = json.loads
    ) -> Any:
        # Every failure is raised outside an except block, so no exception holding
        # gh output is chained onto the TransportError.
        result = self._run(args, stdin)
        if isinstance(result, TransportError):
            raise result
        value, ok = None, False
        if result.returncode == 0:
            try:
                value = parse(result.stdout.decode("utf-8"))
                ok = True
            except ValueError:  # includes UnicodeDecodeError and JSONDecodeError
                pass
        if not ok:
            self._save_raw(result.stdout, result.stderr)
            raise TransportError(result.returncode)
        return value

    def _run(
        self, args: list[str], stdin: bytes | None
    ) -> subprocess.CompletedProcess | TransportError:
        try:
            # _run_gh is looked up at call time so the test guard can replace it.
            return (self._runner or _run_gh)(args, stdin)
        except subprocess.TimeoutExpired as timeout:
            self._save_raw(timeout.output, timeout.stderr)
            return TransportTimeout()
        except OSError:  # gh missing or not executable
            return TransportError(None, "gh could not be run")

    def _save_raw(self, stdout: bytes | None, stderr: bytes | None) -> None:
        folder = self._raw_dir / "gh-errors"
        folder.mkdir(parents=True, exist_ok=True)
        name = uuid.uuid4().hex
        (folder / f"{name}.stdout").write_bytes(stdout or b"")
        (folder / f"{name}.stderr").write_bytes(stderr or b"")


@dataclass(frozen=True)
class Request:
    operation: str  # "graphql" or "rest_get"
    target: str  # GraphQL query or REST path
    variables: dict[str, Any] | None


class FakeGitHub:
    """Serves synthetic responses from `respond` and records every request."""

    def __init__(self, respond: Callable[[Request], Any], version: str = "0.0.0-fake"):
        self.requests: list[Request] = []
        self._respond = respond
        self._version = version

    def graphql(self, query: str, variables: dict[str, Any]) -> Any:
        return self._serve(Request("graphql", query, variables))

    def rest_get(self, path: str) -> Any:
        return self._serve(Request("rest_get", path, None))

    def version(self) -> str:
        return self._version

    def _serve(self, request: Request) -> Any:
        self.requests.append(request)
        return self._respond(request)
