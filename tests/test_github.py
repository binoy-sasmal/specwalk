import json
import logging
import subprocess
import traceback
from datetime import UTC, datetime

import pytest

import specwalk.github
from specwalk.attempts import attempt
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


def exception_texts(exc):
    texts = ["".join(traceback.format_exception(exc))]
    while exc is not None:
        texts += [str(exc), repr(exc), repr(exc.args)]
        exc = exc.__cause__ or exc.__context__
    return texts


def assert_no_sentinel(exc, caplog, capsys):
    for text in exception_texts(exc):
        assert SENTINEL not in text
    captured = capsys.readouterr()
    assert SENTINEL not in caplog.text + captured.out + captured.err


def saved_bytes(raw):
    return b"".join(p.read_bytes() for p in raw.rglob("*") if p.is_file())


def test_graphql_posts_query_and_variables_as_utf8_json_on_stdin(tmp_path):
    runner = StubRunner(stdout=json.dumps({"data": {"x": "é ✓"}}, ensure_ascii=False).encode())
    gh = GhTransport(raw_dir=tmp_path, runner=runner)

    assert gh.graphql("query($n: String!) { x }", {"n": "ü"}) == {"data": {"x": "é ✓"}}

    args, stdin = runner.calls[0]
    assert args == ["gh", "api", "graphql", "-H", "X-Github-Next-Global-ID: 1", "--input", "-"]
    assert json.loads(stdin.decode("utf-8")) == {
        "query": "query($n: String!) { x }",
        "variables": {"n": "ü"},
    }


def test_graphql_warnings_go_to_stderr_as_type_and_ids_only(tmp_path, capsys):
    response = {
        "data": {"repository": {"id": "MDEwOlJlcG9zaXRvcnkx"}},
        "extensions": {
            "warnings": [
                {
                    "type": "DEPRECATION",
                    "message": f"legacy ID used {SENTINEL}",
                    "data": {
                        "legacy_global_id": "MDE4OkRpc2N1c3Npb25DYXRlZ29yeTE=",
                        "next_global_id": "DIC_kwDOBJLedM4B6RkB",
                        "note": f"free text {SENTINEL}",
                    },
                    "link": "https://example.invalid/changelog",
                },
                "not a warning object",
            ]
        },
    }
    gh = GhTransport(raw_dir=tmp_path, runner=StubRunner(stdout=json.dumps(response).encode()))

    assert gh.graphql("{ x }", {}) == response  # a warning is not fatal

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        "graphql warning: DEPRECATION legacy_global_id=MDE4OkRpc2N1c3Npb25DYXRlZ29yeTE="
        " next_global_id=DIC_kwDOBJLedM4B6RkB",
        "graphql warning: unreadable",
    ]
    assert SENTINEL not in captured.err


def test_rest_get_decodes_utf8(tmp_path):
    runner = StubRunner(stdout='[{"name": "ō"}]'.encode())
    gh = GhTransport(raw_dir=tmp_path, runner=runner)

    assert gh.rest_get("repos/o/r/contents/docs") == [{"name": "ō"}]
    assert runner.calls[0] == (["gh", "api", "--method", "GET", "repos/o/r/contents/docs"], None)


def test_version_reads_gh_version_line(tmp_path):
    runner = StubRunner(stdout=b"gh version 2.98.0 (2026-08-20)\nhttps://example.invalid\n")
    assert GhTransport(raw_dir=tmp_path, runner=runner).version() == "2.98.0"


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
def test_failure_carries_only_status_and_fixed_message(
    tmp_path, caplog, capsys, returncode, stdout
):
    raw = tmp_path / "raw"
    runner = StubRunner(returncode, stdout, f"gh: {SENTINEL}".encode())
    gh = GhTransport(raw_dir=raw, runner=runner)

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TransportError) as info:
            gh.graphql("{ x }", {})

    assert info.value.returncode == returncode
    assert_no_sentinel(info.value, caplog, capsys)
    assert SENTINEL.encode() in saved_bytes(raw)


@pytest.mark.parametrize(
    ("raised", "error_type", "reason", "raw_saved"),
    [
        (
            subprocess.TimeoutExpired(["gh"], 120, SENTINEL.encode(), SENTINEL.encode()),
            TransportTimeout,
            "transport_timeout",
            True,
        ),
        (
            FileNotFoundError(2, f"not found {SENTINEL}", "gh"),
            TransportError,
            "transport_error",
            False,
        ),
    ],
    ids=["timeout", "gh-missing"],
)
def test_runner_failures_abort_the_attempt_with_a_fixed_reason(
    tmp_path, caplog, capsys, raised, error_type, reason, raw_saved
):
    raw, log = tmp_path / "raw", tmp_path / "attempts.jsonl"
    gh = GhTransport(raw_dir=raw, runner=StubRunner(raises=raised))

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(error_type) as info:
            with attempt(log, lambda: datetime(2026, 1, 1, tzinfo=UTC), "setup"):
                gh.rest_get("repos/o/r")

    outcome = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert (outcome["outcome"], outcome["reason"]) == ("aborted", reason)
    assert_no_sentinel(info.value, caplog, capsys)
    assert (SENTINEL.encode() in saved_bytes(raw)) is raw_saved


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
