import builtins
import io
import json
import logging
import os
import subprocess
from datetime import UTC, datetime

import pytest
from conftest import assert_no_sentinel, exception_texts

import specwalk.github
from specwalk.attempts import Command, attempt
from specwalk.github import FakeGitHub, GhTransport, Request, TransportError, TransportTimeout

SENTINEL = "SENTINEL-gh-91c2"
REAL_RUN_GH = specwalk.github._run_gh  # captured before the autouse guard replaces it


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

    assert gh.graphql("query($n: String!) { x }", {"n": "ü"}) == {"data": {"x": "é ✓"}}

    args, stdin = runner.calls[0]
    assert args == ["gh", "api", "graphql", "-H", "X-Github-Next-Global-ID: 1", "--input", "-"]
    assert json.loads(stdin.decode("utf-8")) == {
        "query": "query($n: String!) { x }",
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
    assert gh.graphql("{ x }", {}) == response  # a warning is not fatal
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
    gh.graphql("{ x }", {})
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
    ("returncode", "stdout"),
    [
        (1, f'{{"errors": [{{"message": "{SENTINEL}"}}]}}'.encode()),
        (0, f"not json {SENTINEL}".encode()),
        (0, SENTINEL.encode() + b"\xff\xfe"),
        (0, f'{{"data": null, "errors": [{{"message": "{SENTINEL}"}}]}}'.encode()),
        (0, f'{{"data": {{"x": 1}}, "errors": [{{"message": "{SENTINEL}"}}]}}'.encode()),
    ],
    ids=["nonzero-exit", "invalid-json", "invalid-utf8", "graphql-errors", "partial-result"],
)
def test_failure_carries_only_status_and_fixed_message(caplog, capsys, returncode, stdout):
    runner = StubRunner(returncode, stdout, f"gh: {SENTINEL}".encode())
    gh = GhTransport(runner=runner)

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TransportError) as info:
            gh.graphql("{ x }", {})

    assert info.value.returncode == returncode
    assert_no_sentinel(SENTINEL, exc=info.value, caplog=caplog, capsys=capsys)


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
        gh.graphql("{ x }", {})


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

    assert fake.graphql("{ a }", {"n": 1}) == {"op": "graphql"}
    assert fake.rest_get("repos/o/r") == {"op": "rest_get"}
    assert fake.requests == [
        Request("graphql", "{ a }", {"n": 1}),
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
    ("raised", "category"),
    [
        (subprocess.TimeoutExpired(["gh"], 120, SENTINEL.encode(), SENTINEL.encode()), "timeout"),
        (FileNotFoundError(2, "not found", "gh"), "other"),
    ],
    ids=["timeout", "gh-missing"],
)
def test_runner_failures_have_a_fixed_category(raised, category):
    with pytest.raises(TransportError) as info:
        GhTransport(runner=StubRunner(raises=raised)).rest_get("repos/o/r")
    assert info.value.category == category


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
        GhTransport(runner=runner).graphql("{ x }", {})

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
        GhTransport(runner=runner).graphql("{ x }", {})

    assert info.value.category == category


@pytest.mark.parametrize(
    "fields",
    [{"category": SENTINEL}, {"graphql_errors": (SENTINEL,)}],
    ids=["category", "graphql-errors"],
)
def test_transport_error_accepts_only_its_closed_sets(fields):
    with pytest.raises(ValueError) as info:
        TransportError(1, **fields)
    assert_no_sentinel(SENTINEL, exc=info.value)
