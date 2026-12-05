import json
import logging
import subprocess
import traceback

import pytest

from specwalk.github import FakeGitHub, GhTransport, Request, TransportError

SENTINEL = "SENTINEL-gh-91c2"


class StubRunner:
    """Stands in for subprocess.run: records calls, returns canned bytes."""

    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.result = (returncode, stdout, stderr)
        self.calls = []

    def __call__(self, args, input=None):
        self.calls.append((args, input))
        code, out, err = self.result
        return subprocess.CompletedProcess(args, code, out, err)


def exception_texts(exc):
    texts = ["".join(traceback.format_exception(exc))]
    while exc is not None:
        texts += [str(exc), repr(exc), repr(exc.args)]
        exc = exc.__cause__ or exc.__context__
    return texts


def test_graphql_posts_query_and_variables_as_utf8_json_on_stdin(tmp_path):
    runner = StubRunner(stdout=json.dumps({"data": {"x": "é ✓"}}, ensure_ascii=False).encode())
    gh = GhTransport(raw_dir=tmp_path, runner=runner)

    assert gh.graphql("query($n: String!) { x }", {"n": "ü"}) == {"data": {"x": "é ✓"}}

    args, stdin = runner.calls[0]
    assert args == ["gh", "api", "graphql", "--input", "-"]
    assert json.loads(stdin.decode("utf-8")) == {
        "query": "query($n: String!) { x }",
        "variables": {"n": "ü"},
    }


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
    ],
    ids=["nonzero-exit", "invalid-json", "invalid-utf8"],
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
    for text in exception_texts(info.value):
        assert SENTINEL not in text
    captured = capsys.readouterr()
    assert SENTINEL not in caplog.text + captured.out + captured.err
    saved = b"".join(p.read_bytes() for p in raw.rglob("*") if p.is_file())
    assert SENTINEL.encode() in saved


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
