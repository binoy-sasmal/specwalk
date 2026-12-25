import builtins
import io
import json
import logging
import os
import runpy
import subprocess
from datetime import UTC, datetime
from typing import Any

import pytest
from conftest import assert_no_sentinel, exception_texts

import specwalk.github
from specwalk import queries
from specwalk.attempts import Command, Reason, attempt, reason_for
from specwalk.github import (
    FakeGitHub,
    GhTransport,
    Request,
    TransportError,
    TransportTimeout,
    UnregisteredQuery,
)

SENTINEL = "SENTINEL-gh-91c2"
REAL_RUN_GH = specwalk.github._run_gh  # captured before the autouse guard replaces it
# Any registered document: the transport never interprets the query (ADR 0036).
REGISTERED = queries.REGISTRY["corpus._HEAD_QUERY"]


class StubRunner:
    """Stands in for subprocess.run: records calls, returns canned bytes or raises."""

    def __init__(self, returncode=0, stdout=b"", stderr=b"", raises=None):
        self.result = (returncode, stdout, stderr)
        self.raises = raises
        self.calls = []

    def __call__(self, args, input=None):
        self.calls.append((args, input))
        if self.raises is not None:
            raise self.raises
        code, out, err = self.result
        return subprocess.CompletedProcess(args, code, out, err)


def test_graphql_posts_query_and_variables_as_utf8_json_on_stdin():
    runner = StubRunner(stdout=json.dumps({"data": {"x": "é ✓"}}, ensure_ascii=False).encode())
    gh = GhTransport(runner=runner)

    assert gh.graphql(REGISTERED, {"n": "ü"}) == {"data": {"x": "é ✓"}}

    args, stdin = runner.calls[0]
    assert args == ["gh", "api", "graphql", "-H", "X-Github-Next-Global-ID: 1", "--input", "-"]
    assert json.loads(stdin.decode("utf-8")) == {
        "query": REGISTERED,
        "variables": {"n": "ü"},
    }


LEGACY_ID = "MDE4OkRpc2N1c3Npb25DYXRlZ29yeTE="  # invented: "018:DiscussionCategory1"
NEXT_ID = "DIC_kwDOAAAAAM4AAAAA"  # invented
WORD = "SyntheticSentinel"  # one token: valid base64 characters, no spaces


def warnings_printed(capsys, extensions, warning_ids=True):
    """Stage A's output by default; warning_ids=False is every other command's (ADR 0031)."""
    response = {"data": {"x": 1}, "extensions": extensions}
    runner = StubRunner(stdout=json.dumps(response).encode())
    gh = GhTransport(runner=runner, warning_ids=warning_ids)
    assert gh.graphql(REGISTERED, {}) == response  # a warning is not fatal
    captured = capsys.readouterr()
    assert captured.out == ""
    assert SENTINEL not in captured.err and WORD not in captured.err
    return captured.err.splitlines()


def deprecation(**data):
    return {"type": "DEPRECATION", "message": f"legacy ID used {SENTINEL}", "data": data}


def test_stage_a_graphql_warning_prints_its_fixed_type_and_checked_ids(capsys):
    warning = deprecation(next_global_id=NEXT_ID, legacy_global_id=LEGACY_ID)
    warning["link"] = f"https://example.invalid/{SENTINEL}"

    assert warnings_printed(capsys, {"warnings": [warning]}) == [
        f"graphql warning: DEPRECATION legacy_global_id={LEGACY_ID} next_global_id={NEXT_ID}"
    ]


@pytest.mark.parametrize(
    ("warning", "line"),
    [
        (deprecation(next_global_id=NEXT_ID, legacy_global_id=LEGACY_ID), "DEPRECATION"),
        (deprecation(next_global_id=WORD), "DEPRECATION"),
        ({"type": "NOTICE", "data": {"note": WORD}}, "unreadable"),
        (WORD, "unreadable"),
    ],
    ids=["checked-ids", "unreadable-data", "unknown-type", "not-object"],
)
def test_by_default_a_graphql_warning_prints_only_its_fixed_type(capsys, warning, line):
    printed = warnings_printed(capsys, {"warnings": [warning]}, warning_ids=False)
    assert printed == [f"graphql warning: {line}"]
    assert NEXT_ID not in printed[0] and LEGACY_ID not in printed[0]


@pytest.mark.parametrize("next_id", ["R_kgDOAAAAAA", NEXT_ID])
def test_next_format_ids_pass_as_messagepack_arrays(capsys, next_id):
    warning = {"type": "DEPRECATION", "data": {"next_global_id": next_id}}
    assert warnings_printed(capsys, {"warnings": [warning]}) == [
        f"graphql warning: DEPRECATION next_global_id={next_id}"
    ]


@pytest.mark.parametrize(
    "data",
    [
        {"legacy_global_id": LEGACY_ID, "note": WORD},
        {"legacy_global_id": WORD},
        {"legacy_global_id": "TURFNE9rUnBjMk4xYzNOcGIyNURZWFJsWjI5eWVURT0="},
        {"next_global_id": WORD},
        {"next_global_id": f"DIC_{SENTINEL} x"},
        {"next_global_id": "ABC_word"},
        {"next_global_id": f"ABC_{WORD}"},
        {"next_global_id": "R_kgDOA"},
        {"next_global_id": 7},
        WORD,
    ],
    ids=[
        "unknown-key",
        "legacy-word",
        "legacy-bad-shape",
        "next-word",
        "next-text",
        "next-prefixed-word",
        "next-prefixed-sentinel",
        "next-bad-length",
        "non-string",
        "data-not-object",
    ],
)
def test_graphql_warning_with_unreadable_data_prints_only_its_type(capsys, data):
    warning = {"type": "DEPRECATION", "data": data}
    assert warnings_printed(capsys, {"warnings": [warning]}) == [
        "graphql warning: DEPRECATION (unreadable data)"
    ]


@pytest.mark.parametrize(
    "extensions",
    [
        {"warnings": [{"type": "NOTICE", "data": {"note": WORD}}]},
        {"warnings": [{"type": WORD.upper(), "data": {}}]},
        {"warnings": [WORD]},
        {"warnings": WORD},
        WORD,
    ],
    ids=["unknown-type", "word-as-type", "warning-not-object", "warnings-not-list", "extensions"],
)
def test_unknown_warning_shapes_print_the_fixed_unreadable_line(capsys, extensions):
    assert warnings_printed(capsys, extensions) == ["graphql warning: unreadable"]


def test_no_extensions_prints_nothing(capsys):
    gh = GhTransport(runner=StubRunner(stdout=b'{"data": {"x": 1}}'))
    gh.graphql(REGISTERED, {})
    assert capsys.readouterr().err == ""


def test_rest_get_decodes_utf8():
    runner = StubRunner(stdout='[{"name": "ō"}]'.encode())
    gh = GhTransport(runner=runner)

    assert gh.rest_get("repos/o/r/contents/docs") == [{"name": "ō"}]
    assert runner.calls[0] == (["gh", "api", "--method", "GET", "repos/o/r/contents/docs"], None)


def test_version_reads_gh_version_line():
    runner = StubRunner(stdout=b"gh version 2.98.0 (2026-08-20)\nhttps://example.invalid\n")
    assert GhTransport(runner=runner).version() == "2.98.0"


@pytest.mark.parametrize(
    ("returncode", "stdout", "kind"),
    [
        (1, f'{{"errors": [{{"message": "{SENTINEL}"}}]}}'.encode(), "nonzero_exit"),
        (0, f"not json {SENTINEL}".encode(), "invalid_json"),
        (0, SENTINEL.encode() + b"\xff\xfe", "invalid_utf8"),
        (
            0,
            f'{{"data": null, "errors": [{{"message": "{SENTINEL}"}}]}}'.encode(),
            "graphql_errors",
        ),
        (
            0,
            f'{{"data": {{"x": 1}}, "errors": [{{"message": "{SENTINEL}"}}]}}'.encode(),
            "graphql_errors",
        ),
        (0, f'{{"data": null, "errors": []}} {SENTINEL}'.encode(), "invalid_json"),
        (0, f'["{SENTINEL}"]'.encode(), "invalid_json"),  # JSON, but not a GraphQL response
    ],
    ids=[
        "nonzero-exit",
        "invalid-json",
        "invalid-utf8",
        "graphql-errors",
        "partial-result",
        "trailing-text",
        "not-an-object",
    ],
)
def test_failure_carries_only_exit_status_kind_and_fixed_message(
    caplog, capsys, returncode, stdout, kind
):
    runner = StubRunner(returncode, stdout, f"gh: {SENTINEL}".encode())
    gh = GhTransport(runner=runner)

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TransportError) as info:
            gh.graphql(REGISTERED, {})

    assert (info.value.exit_status, info.value.failure_kind) == (returncode, kind)
    assert_no_sentinel(SENTINEL, exc=info.value, caplog=caplog, capsys=capsys)


def test_an_empty_errors_list_on_exit_0_is_a_graphql_errors_failure():
    runner = StubRunner(0, b'{"data": null, "errors": []}', b"")
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {})
    assert (info.value.exit_status, info.value.failure_kind, info.value.graphql_errors) == (
        0,
        "graphql_errors",
        (),
    )


@pytest.mark.parametrize(
    ("raised", "error_type", "reason"),
    [
        (
            subprocess.TimeoutExpired(["gh"], 120, SENTINEL.encode(), SENTINEL.encode()),
            TransportTimeout,
            "transport_timeout",
        ),
        (
            FileNotFoundError(2, f"not found {SENTINEL}", "gh"),
            TransportError,
            "transport_error",
        ),
    ],
    ids=["timeout", "gh-missing"],
)
def test_runner_failures_abort_the_attempt_with_a_fixed_reason(
    tmp_path, caplog, capsys, raised, error_type, reason
):
    log = tmp_path / "attempts.jsonl"
    gh = GhTransport(runner=StubRunner(raises=raised))

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(error_type) as info:
            with attempt(log, lambda: datetime(2026, 1, 1, tzinfo=UTC), Command.STAGE_A_SETUP):
                gh.rest_get("repos/o/r")

    outcome = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert (outcome["outcome"], outcome["reason"]) == ("aborted", reason)
    assert_no_sentinel(SENTINEL, exc=info.value, caplog=caplog, capsys=capsys, folder=tmp_path)


def forbid_opening_files(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the transport opened a file")

    for module, name in [(builtins, "open"), (io, "open"), (os, "open")]:
        monkeypatch.setattr(module, name, refuse)


@pytest.mark.parametrize(
    "runner",
    [
        StubRunner(1, f'{{"errors": [{{"message": "{SENTINEL}"}}]}}'.encode(), SENTINEL.encode()),
        StubRunner(0, f"not json {SENTINEL}".encode(), SENTINEL.encode()),
        StubRunner(0, SENTINEL.encode() + b"\xff\xfe"),
        StubRunner(raises=subprocess.TimeoutExpired(["gh"], 1, SENTINEL.encode(), b"")),
        StubRunner(raises=FileNotFoundError(2, SENTINEL, "gh")),
    ],
    ids=["nonzero-exit", "invalid-json", "invalid-utf8", "timeout", "gh-missing"],
)
def test_a_failed_call_opens_no_file(monkeypatch, runner):
    gh = GhTransport(runner=runner)
    forbid_opening_files(monkeypatch)
    with pytest.raises(TransportError):
        gh.graphql(REGISTERED, {})


def test_real_runner_sets_a_timeout(monkeypatch):
    seen = {}

    def fake_run(args, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    REAL_RUN_GH(["gh", "--version"], None)
    assert seen["timeout"] > 0


def test_fake_records_every_request_and_serves_responses():
    fake = FakeGitHub(lambda req: {"op": req.operation})

    assert fake.graphql(REGISTERED, {"n": 1}) == {"op": "graphql"}
    assert fake.rest_get("repos/o/r") == {"op": "rest_get"}
    assert fake.requests == [
        Request("graphql", REGISTERED, {"n": 1}),
        Request("rest_get", "repos/o/r", None),
    ]


def test_fake_passes_injected_failures_through():
    def fail(req):
        raise TransportError(1)

    fake = FakeGitHub(fail)
    with pytest.raises(TransportError):
        fake.rest_get("repos/o/r")
    assert len(fake.requests) == 1


@pytest.mark.parametrize(
    ("returncode", "stderr", "category"),
    [
        (1, "gh: API rate limit exceeded for user", "rate_limit"),
        (1, "gh: HTTP 429: too many", "rate_limit"),
        (1, "gh: HTTP 403: Forbidden", "auth"),
        (1, "gh: HTTP 401: Bad credentials", "auth"),
        (4, "To get started with GitHub CLI, please run:  gh auth login", "auth"),
        (1, "gh: Not Found (HTTP 404)", "not_found"),
        (1, "error connecting to api.github.com", "network"),
        (1, "dial tcp: lookup api.github.com: no such host", "network"),
        (1, "gh: something else broke", "other"),
        (1, "gh: HTTP 502: Bad Gateway (https://api.github.com/graphql)", "server_error"),
        (1, "gh: HTTP 500: Internal Server Error", "server_error"),
        (1, "gh: HTTP 504: Gateway Timeout", "server_error"),
    ],
)
def test_failure_is_classified_into_a_fixed_category(
    tmp_path, caplog, capsys, returncode, stderr, category
):
    runner = StubRunner(returncode, b"", f"{SENTINEL} {stderr} {SENTINEL}".encode())

    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).rest_get("repos/o/r")

    assert info.value.category == category
    assert info.value.graphql_errors == ()
    assert_no_sentinel(SENTINEL, exc=info.value, caplog=caplog, capsys=capsys, folder=tmp_path)
    for text in exception_texts(info.value):
        assert stderr not in text  # the matched text is never kept


@pytest.mark.parametrize(
    ("raised", "category", "kind"),
    [
        (
            subprocess.TimeoutExpired(["gh"], 120, SENTINEL.encode(), SENTINEL.encode()),
            "timeout",
            "timeout",
        ),
        (FileNotFoundError(2, "not found", "gh"), "other", None),  # gh never ran: no kind
    ],
    ids=["timeout", "gh-missing"],
)
def test_runner_failures_have_a_fixed_category(raised, category, kind):
    with pytest.raises(TransportError) as info:
        GhTransport(runner=StubRunner(raises=raised)).rest_get("repos/o/r")
    assert (info.value.category, info.value.exit_status, info.value.failure_kind) == (
        category,
        None,
        kind,
    )


@pytest.mark.parametrize("stdout", [b"not json", b"\xff\xfe"], ids=["invalid-json", "invalid-utf8"])
def test_unreadable_output_is_other(stdout):
    runner = StubRunner(0, stdout, b"warning: API rate limit almost exceeded")
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).rest_get("repos/o/r")
    assert (info.value.category, info.value.graphql_errors) == ("other", ())


def test_graphql_error_types_are_kept_only_from_the_allow_list(caplog, capsys, tmp_path):
    body = {
        "data": None,
        "errors": [
            {"type": "RATE_LIMITED", "message": SENTINEL},
            {"type": SENTINEL, "message": SENTINEL},
            {"message": SENTINEL},
            SENTINEL,
            {"type": "RATE_LIMITED"},
        ],
    }
    runner = StubRunner(0, json.dumps(body).encode(), b"")

    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {})

    assert info.value.graphql_errors == ("RATE_LIMITED", "unknown")
    assert info.value.category == "rate_limit"  # stderr said nothing: the type decides
    assert_no_sentinel(SENTINEL, exc=info.value, caplog=caplog, capsys=capsys, folder=tmp_path)


@pytest.mark.parametrize(
    ("types", "stderr", "category"),
    [
        (["NOT_FOUND", "FORBIDDEN"], "", "auth"),
        (["NOT_FOUND"], "", "not_found"),
        (["INTERNAL"], "", "other"),
        (["RATE_LIMITED"], "gh: HTTP 401", "auth"),  # stderr wins when it matched
    ],
)
def test_graphql_error_types_decide_the_category_only_when_stderr_did_not(types, stderr, category):
    body = {"errors": [{"type": t} for t in types]}
    runner = StubRunner(1, json.dumps(body).encode(), stderr.encode())

    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {})

    assert info.value.category == category


@pytest.mark.parametrize(
    "fields",
    [
        {"category": SENTINEL},
        {"graphql_errors": (SENTINEL,)},
        {"failure_kind": SENTINEL},
        {"stdout_kind": SENTINEL},
        {"exit_status": SENTINEL},
        {"exit_status": True},
    ],
    ids=[
        "category",
        "graphql-errors",
        "failure-kind",
        "stdout-kind",
        "exit-status",
        "exit-status-bool",
    ],
)
def test_transport_error_accepts_only_its_closed_sets(fields):
    with pytest.raises(ValueError) as info:
        TransportError(**({"exit_status": 1} | fields))
    assert_no_sentinel(SENTINEL, exc=info.value)


# --- #66: server errors, extensions codes, bounded retry


@pytest.mark.parametrize(
    "body",
    [b"<html><h1>502 Bad Gateway</h1></html>", b"<html>504 Gateway Time-out</html>"],
    ids=["502", "504"],
)
def test_a_gateway_body_is_a_server_error_when_stderr_said_nothing(body, caplog, capsys, tmp_path):
    runner = StubRunner(1, SENTINEL.encode() + body, f"gh: {SENTINEL}".encode())
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {})
    assert (info.value.category, info.value.graphql_errors) == ("server_error", ())
    assert_no_sentinel(SENTINEL, exc=info.value, caplog=caplog, capsys=capsys, folder=tmp_path)


def test_gateway_words_inside_a_json_body_are_not_a_server_error(sleeps):
    body = {"data": {"x": "we got a 502 Bad Gateway"}, "errors": [{"type": "FORBIDDEN"}]}
    runner = SequenceRunner((1, json.dumps(body).encode(), b"gh: something"), OK)
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {})
    assert (info.value.category, runner.calls) == ("auth", 1)


def test_deeply_nested_json_on_exit_0_is_invalid_json():
    runner = StubRunner(0, b"[" * 100_000, b"")
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {})
    assert info.value.failure_kind == "invalid_json"


def test_a_gateway_body_on_exit_0_is_not_read_as_a_server_error():
    runner = StubRunner(0, b"<html>502 Bad Gateway</html>", b"")
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {})
    assert info.value.category == "other"


def test_an_untyped_graphql_error_keeps_only_an_allow_listed_extensions_code(
    caplog, capsys, tmp_path
):
    body = {
        "errors": [
            {"message": SENTINEL, "extensions": {"code": "undefinedField"}},
            {"extensions": {"code": "argumentLiteralsIncompatible"}},
            {"extensions": {"code": "MAX_NODE_LIMIT_EXCEEDED"}},
            {"extensions": {"code": SENTINEL}},
            {"extensions": {"code": 7}},
            {"extensions": SENTINEL},
            {"type": "NOT_FOUND", "extensions": {"code": "undefinedField"}},  # the type wins
        ]
    }
    runner = StubRunner(1, json.dumps(body).encode(), b"")
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {})
    assert info.value.graphql_errors == (
        "MAX_NODE_LIMIT_EXCEEDED",
        "NOT_FOUND",
        "argumentLiteralsIncompatible",
        "undefinedField",
        "unknown",
    )
    assert_no_sentinel(SENTINEL, exc=info.value, caplog=caplog, capsys=capsys, folder=tmp_path)


def test_an_unknown_type_is_unknown_even_with_an_allow_listed_code():
    body = {"errors": [{"type": SENTINEL, "extensions": {"code": "undefinedField"}}]}
    runner = StubRunner(1, json.dumps(body).encode(), b"")
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {})
    assert info.value.graphql_errors == ("unknown",)


class SequenceRunner:
    """Serves one canned (returncode, stdout, stderr) or exception per call, in order."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def __call__(self, args, input=None):
        outcome = self.outcomes[self.calls]
        self.calls += 1
        if isinstance(outcome, BaseException):
            raise outcome
        return subprocess.CompletedProcess(args, *outcome)


BAD_GATEWAY = (1, b"", b"gh: HTTP 502: Bad Gateway")
OK = (0, json.dumps({"data": {"x": 1}}).encode(), b"")


@pytest.fixture
def sleeps(monkeypatch):
    slept = []
    monkeypatch.setattr(specwalk.github, "_sleep", slept.append)
    return slept


def test_a_transient_502_is_retried_and_the_retry_passes(sleeps):
    runner = SequenceRunner(BAD_GATEWAY, OK)
    assert GhTransport(runner=runner).graphql(REGISTERED, {}) == {"data": {"x": 1}}
    assert (runner.calls, sleeps) == (2, [2])


def test_three_502s_abort_with_server_error_after_three_attempts(tmp_path, sleeps):
    runner = SequenceRunner(BAD_GATEWAY, BAD_GATEWAY, BAD_GATEWAY)
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(TransportError) as info:
        with attempt(log, lambda: datetime(2026, 1, 1, tzinfo=UTC), Command.STAGE_A_SETUP):
            GhTransport(runner=runner).graphql(REGISTERED, {})
    assert info.value.category == "server_error"
    assert (runner.calls, sleeps) == (3, [2, 4])
    outcome = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert (outcome["outcome"], outcome["reason"]) == ("aborted", "transport_error")


def test_a_timeout_is_retried_and_three_timeouts_stay_a_timeout(sleeps):
    timeout = subprocess.TimeoutExpired(["gh"], 120)
    assert GhTransport(runner=SequenceRunner(timeout, OK)).graphql(REGISTERED, {}) == {
        "data": {"x": 1}
    }
    runner = SequenceRunner(timeout, timeout, timeout)
    with pytest.raises(TransportTimeout):
        GhTransport(runner=runner).graphql(REGISTERED, {})
    assert runner.calls == 3


@pytest.mark.parametrize(
    "outcome",
    [
        (1, b"", b"gh: HTTP 401: Bad credentials"),
        (1, b"", b"gh: API rate limit exceeded"),
        (1, b"", b"gh: something else broke"),
        (0, b"not json", b""),
        FileNotFoundError(2, "not found", "gh"),
    ],
    ids=["auth", "rate-limit", "other", "unreadable", "gh-missing"],
)
def test_only_server_errors_and_timeouts_are_retried(sleeps, outcome):
    runner = SequenceRunner(outcome, OK)
    with pytest.raises(TransportError):
        GhTransport(runner=runner).graphql(REGISTERED, {})
    assert (runner.calls, sleeps) == (1, [])


def test_the_retried_response_still_goes_through_every_check(sleeps):
    partial = (0, json.dumps({"data": {"x": 1}, "errors": [{"type": "NOT_FOUND"}]}).encode(), b"")
    runner = SequenceRunner(BAD_GATEWAY, partial)
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {})
    assert (info.value.category, info.value.graphql_errors) == ("not_found", ("NOT_FOUND",))


# --- ADR 0034: boundary-sensitive calls are single attempts


PARTIAL_PAST_CUTOFF = json.dumps(
    {
        "data": {
            "repository": {
                "discussions": {
                    "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                    "nodes": [{"id": "D_late", "createdAt": "2026-06-02T00:00:00Z"}],
                }
            }
        }
    }
).encode()


def test_a_boundary_failure_carrying_data_is_never_retried(sleeps):
    gateway_with_data = (1, PARTIAL_PAST_CUTOFF, b"gh: HTTP 502: Bad Gateway")
    runner = SequenceRunner(gateway_with_data, OK, OK)
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {}, single_attempt=True)
    assert info.value.category == "server_error"
    assert (runner.calls, sleeps) == (1, [])  # the partial body was received once, not three times


def test_a_boundary_timeout_with_no_output_is_retried(sleeps):
    runner = SequenceRunner(subprocess.TimeoutExpired(["gh"], 120), OK)
    assert GhTransport(runner=runner).graphql(REGISTERED, {}, single_attempt=True) == {
        "data": {"x": 1}
    }
    assert (runner.calls, sleeps) == (2, [2])


def test_a_boundary_timeout_after_partial_output_is_not_retried(sleeps):
    partial = subprocess.TimeoutExpired(["gh"], 120, output=PARTIAL_PAST_CUTOFF[:40])
    runner = SequenceRunner(partial, OK)
    with pytest.raises(TransportTimeout) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {}, single_attempt=True)
    assert (runner.calls, sleeps) == (1, [])
    assert info.value.stdout_kind == "other"


def test_the_listing_receives_a_failed_boundary_page_once(sleeps):
    """Negative control at the transport: the same 502 is retried for an ordinary call."""
    from specwalk.listing import list_discussions
    from specwalk.windows import WINDOWS

    gateway_with_data = (1, PARTIAL_PAST_CUTOFF, b"gh: HTTP 502: Bad Gateway")
    runner = SequenceRunner(gateway_with_data, gateway_with_data, gateway_with_data)
    with pytest.raises(TransportError):
        list_discussions(GhTransport(runner=runner), "DIC_x", WINDOWS["development"], {})
    assert runner.calls == 1
    ordinary = SequenceRunner(gateway_with_data, gateway_with_data, gateway_with_data)
    with pytest.raises(TransportError):
        GhTransport(runner=ordinary).graphql(REGISTERED, {})
    assert ordinary.calls == 3


def test_the_listing_continues_after_a_no_data_failure(sleeps):
    """ADR 0035: a boundary page whose failed response carried no data is requested again."""
    from specwalk.listing import list_discussions
    from specwalk.windows import WINDOWS

    info = {"hasNextPage": False, "endCursor": None}
    empty = {"data": {"repository": {"discussions": {"pageInfo": info, "nodes": []}}}}
    runner = SequenceRunner(BAD_GATEWAY, (0, json.dumps(empty).encode(), b""))
    found, _ = list_discussions(GhTransport(runner=runner), "DIC_x", WINDOWS["development"], {})
    assert (found, runner.calls) == ({}, 2)


# --- #77, ADR 0035: no-data retries, stdout_kind and GitHub's generic error

GENERIC = (
    "Something went wrong while executing your query. This may be the result of a timeout, or it"
    " could be a GitHub bug. Please include `ABCD:1234:5678` when reporting this issue."
)
GENERIC_STDERR = f"gh: {GENERIC}".encode()


def body(**fields) -> bytes:
    return json.dumps(fields).encode()


NO_DATA = {
    "empty-stdout": (1, b"", b"gh: HTTP 502: Bad Gateway"),
    "data-null": (1, body(data=None, errors=[{"message": GENERIC}]), GENERIC_STDERR),
    "data-missing": (1, body(errors=[{"message": GENERIC}]), GENERIC_STDERR),
}


@pytest.mark.parametrize("failure", NO_DATA.values(), ids=NO_DATA.keys())
def test_a_boundary_call_retries_a_server_error_that_carried_no_data(sleeps, failure):
    runner = SequenceRunner(failure, OK)
    assert GhTransport(runner=runner).graphql(REGISTERED, {}, single_attempt=True) == {
        "data": {"x": 1}
    }
    assert (runner.calls, sleeps) == (2, [2])


def test_a_boundary_call_aborts_after_three_no_data_failures_in_a_row(sleeps):
    runner = SequenceRunner(*NO_DATA.values(), OK)
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {}, single_attempt=True)
    assert info.value.category == "server_error"
    assert (runner.calls, sleeps) == (3, [2, 4])


MAY_CARRY_DATA = {
    "502-with-data": (1, PARTIAL_PAST_CUTOFF, b"gh: HTTP 502: Bad Gateway"),
    "generic-with-data": (1, body(data={"x": 1}, errors=[{"message": GENERIC}]), GENERIC_STDERR),
    "proxy-page": (1, b"<html>502 Bad Gateway</html>", b""),  # not provably free of data
}


@pytest.mark.parametrize("failure", MAY_CARRY_DATA.values(), ids=MAY_CARRY_DATA.keys())
def test_a_boundary_call_never_retries_a_failure_that_may_carry_data(sleeps, failure):
    runner = SequenceRunner(failure, OK, OK)
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {}, single_attempt=True)
    assert info.value.category == "server_error"
    assert (runner.calls, sleeps) == (1, [])


def test_a_boundary_failure_with_unrecognised_stderr_is_not_retried(sleeps):
    runner = SequenceRunner((1, b"", b"gh: something else broke"), OK)
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {}, single_attempt=True)
    assert info.value.category == "other"
    assert (runner.calls, sleeps) == (1, [])


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr"),
    [
        (1, b"", GENERIC_STDERR),
        (0, body(data=None, errors=[{"message": GENERIC}]), b""),
        (1, body(data=None, errors=[{"message": GENERIC.upper()}]), b"gh: failed"),
    ],
    ids=["stderr", "message-on-exit-0", "message-any-case"],
)
def test_github_s_generic_error_is_a_server_error(sleeps, returncode, stdout, stderr):
    with pytest.raises(TransportError) as info:
        GhTransport(runner=StubRunner(returncode, stdout, stderr)).graphql(REGISTERED, {})
    assert info.value.category == "server_error"


def test_the_generic_error_s_text_is_never_kept(sleeps):
    text = f"{GENERIC} {SENTINEL}"
    runner = StubRunner(1, body(data=None, errors=[{"message": text}]), f"gh: {text}".encode())
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {})
    assert info.value.category == "server_error"
    assert_no_sentinel(SENTINEL, exc=info.value)


@pytest.mark.parametrize(
    ("stdout", "kind"),
    [
        (b"", "empty"),
        (b"  \n", "empty"),
        (body(data=None, errors=[{"message": "x"}]), "json"),
        (body(errors=[]), "json"),
        (body(data={"x": 1}), "json_without_errors"),
        (b"[1]", "json_without_errors"),
        (b"<html>502</html>", "other"),
        (b"\xc3\x28", "other"),  # not UTF-8
    ],
)
def test_every_transport_failure_records_what_stdout_was(stdout, kind):
    with pytest.raises(TransportError) as info:
        GhTransport(runner=StubRunner(1, stdout, b"gh: failed")).graphql(REGISTERED, {})
    assert info.value.stdout_kind == kind


def test_a_failure_where_gh_never_ran_has_no_stdout_kind():
    with pytest.raises(TransportError) as info:
        GhTransport(runner=StubRunner(raises=FileNotFoundError(2, "x", "gh"))).graphql(
            REGISTERED, {}
        )
    assert info.value.stdout_kind is None


# --- #77 review: fail closed on odd bodies; specific categories beat the generic error

DUPLICATE_DATA = b'{"data": {"x": 1}, "data": null}'


def test_a_body_with_a_duplicate_key_is_never_taken_as_free_of_data(sleeps):
    runner = SequenceRunner((1, DUPLICATE_DATA, b"gh: HTTP 502: Bad Gateway"), OK)
    with pytest.raises(TransportError) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {}, single_attempt=True)
    assert (runner.calls, info.value.stdout_kind) == (1, "other")


@pytest.mark.parametrize(
    "output", ['{"data": {"x": 1', object()], ids=["text-output", "unknown-shape"]
)
def test_a_timeout_whose_output_is_not_bytes_is_not_retried(sleeps, output):
    runner = SequenceRunner(subprocess.TimeoutExpired(["gh"], 120, output=output), OK)
    with pytest.raises(TransportTimeout) as info:
        GhTransport(runner=runner).graphql(REGISTERED, {}, single_attempt=True)
    assert (runner.calls, info.value.stdout_kind) == (1, "other")


@pytest.mark.parametrize(
    ("stdout", "stderr", "category"),
    [
        (
            body(data=None, errors=[{"type": "RATE_LIMITED"}, {"message": GENERIC}]),
            b"",
            "rate_limit",
        ),
        (b"", b"gh: HTTP 403 " + GENERIC.encode(), "auth"),
        (body(data=None, errors=[{"type": "NOT_FOUND"}, {"message": GENERIC}]), b"", "not_found"),
    ],
    ids=["rate-limit", "auth", "not-found"],
)
def test_a_specific_category_beats_the_generic_error(sleeps, stdout, stderr, category):
    with pytest.raises(TransportError) as info:
        GhTransport(runner=StubRunner(1, stdout, stderr)).graphql(REGISTERED, {})
    assert info.value.category == category


@pytest.mark.parametrize(
    "stdout",
    [json.dumps({"data": None}).encode("utf-16"), b"\xef\xbb\xbf" + body(data=None)],
    ids=["utf-16", "utf-8-bom"],
)
def test_json_that_is_not_plain_utf_8_is_other(stdout):
    with pytest.raises(TransportError) as info:
        GhTransport(runner=StubRunner(1, stdout, b"gh: failed")).graphql(REGISTERED, {})
    assert (info.value.stdout_kind, info.value.no_data) == ("other", False)


# --- #177: the one shape of a deleted node

GONE = [{"type": "NOT_FOUND"}]
# Raw bytes: a repeated key can't be written from a dict, and the null comes last.
DUPLICATE_NODE = b'{"data": {"node": {"id": "x"}, "node": null}, "errors": [{"type": "NOT_FOUND"}]}'


@pytest.mark.parametrize(
    ("stdout", "null_node"),
    [
        (body(data={"node": None}, errors=GONE), True),
        (body(data={"node": {"id": "D_x"}}, errors=GONE), False),
        (body(data={"node": {}}, errors=GONE), False),
        (body(data={"node": None, "x": 1}, errors=GONE), False),
        (body(data={"other": None}, errors=GONE), False),
        (body(data={}, errors=GONE), False),
        (body(data=None, errors=GONE), False),
        (body(errors=GONE), False),
        (b"[1]", False),
        (b"not json", False),
        (DUPLICATE_NODE, False),
    ],
    ids=[
        "null-node",
        "node",
        "empty-node",
        "null-node-and-more",
        "other-null",
        "empty-data",
        "null-data",
        "no-data",
        "not-a-dict",
        "not-json",
        "duplicate-key",
    ],
)
def test_only_a_null_node_alone_is_marked_as_one(stdout, null_node):
    with pytest.raises(TransportError) as info:
        GhTransport(runner=StubRunner(1, stdout, b"gh: failed")).graphql(REGISTERED, {})
    assert info.value.null_node is null_node


# The registry of query documents (ADR 0036): both transports refuse any other document before
# json.dumps, the retry loop or the runner.
UNREGISTERED = f"query {{ viewer {{ login }} }} # {SENTINEL}"


def _inline(gh):
    return gh.graphql("query { viewer { login } }", {})


def _shadowed(gh):
    _LISTING_QUERY = "query { viewer { login } }"  # shadows the approved listing._LISTING_QUERY
    return gh.graphql(_LISTING_QUERY, {})


def _keyword(gh):
    return gh.graphql(query=UNREGISTERED, variables={})


def _single_attempt(gh):
    return gh.graphql(UNREGISTERED, {}, single_attempt=True)


SENDERS = [_inline, _shadowed, _keyword, _single_attempt]


@pytest.mark.parametrize("send", SENDERS, ids=lambda f: f.__name__.lstrip("_"))
def test_the_real_transport_rejects_an_unregistered_document_before_any_call(send):
    runner = StubRunner(stdout=json.dumps({"data": {"x": 1}}).encode())
    with pytest.raises(UnregisteredQuery):
        send(GhTransport(runner=runner))
    assert runner.calls == []


@pytest.mark.parametrize("send", SENDERS, ids=lambda f: f.__name__.lstrip("_"))
def test_the_fake_rejects_an_unregistered_document_before_recording_it(send):
    fake = FakeGitHub(lambda req: {"data": {}})
    with pytest.raises(UnregisteredQuery):
        send(fake)
    assert fake.requests == []


def test_an_unregistered_document_is_never_retried(sleeps):
    timeout = subprocess.TimeoutExpired(["gh"], 120)
    runner = SequenceRunner(timeout, timeout, timeout)
    with pytest.raises(UnregisteredQuery):
        GhTransport(runner=runner).graphql(UNREGISTERED, {})
    assert (runner.calls, sleeps) == (0, [])


def test_a_call_from_a_main_module_is_rejected(tmp_path):
    main = tmp_path / "synthetic55" / "__main__.py"
    main.parent.mkdir()
    main.write_text('gh.graphql("query { viewer { login } }", {})\n', encoding="utf-8")
    runner = StubRunner()
    with pytest.raises(UnregisteredQuery):
        runpy.run_path(str(main), {"gh": GhTransport(runner=runner)}, run_name="__main__")
    assert runner.calls == []


class _Lookalike(str):
    """Equal to and hashed like a registered document, but a different type."""


@pytest.mark.parametrize(
    "query",
    [[REGISTERED], {"query": REGISTERED}, _Lookalike(REGISTERED)],
    ids=["list", "dict", "str-subclass"],
)
def test_a_query_that_is_not_a_plain_str_is_rejected(query):
    runner = StubRunner()
    with pytest.raises(UnregisteredQuery):  # never TypeError: listing catches that (ADR 0036)
        GhTransport(runner=runner).graphql(query, {})
    assert runner.calls == []
    with pytest.raises(UnregisteredQuery):
        FakeGitHub(lambda req: {"data": {}}).graphql(query, {})


def test_the_rejection_carries_a_fixed_message_and_no_query_text():
    with pytest.raises(UnregisteredQuery) as info:
        GhTransport(runner=StubRunner()).graphql(UNREGISTERED, {})
    assert str(info.value) == "unregistered GraphQL query"
    assert_no_sentinel(SENTINEL, exc=info.value)


def test_the_rejection_is_an_unexpected_error_that_no_transport_handler_catches():
    error = UnregisteredQuery()
    assert not isinstance(error, ValueError | KeyError | TypeError | TransportError)
    assert reason_for(error) == Reason.UNEXPECTED_ERROR


@pytest.mark.parametrize("name", sorted(queries.REGISTRY))
def test_every_registered_document_is_accepted(name):
    # The fake runs the same check; the rest of the suite drives it with every real document.
    specwalk.github._require_registered(queries.REGISTRY[name])
    runner = StubRunner(stdout=json.dumps({"data": {}}).encode())
    assert GhTransport(runner=runner).graphql(queries.REGISTRY[name], {}) == {"data": {}}
    assert len(runner.calls) == 1


def test_the_registry_cannot_be_changed():
    registry: Any = queries.REGISTRY
    with pytest.raises(TypeError):
        registry["m._NEW_QUERY"] = "query { viewer { login } }"
    assert isinstance(queries.DOCUMENTS, frozenset)
    assert queries.DOCUMENTS == frozenset(queries.REGISTRY.values())
