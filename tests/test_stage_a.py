import json
from datetime import UTC, datetime

import pytest

from specwalk import cli
from specwalk.attempts import Aborted, Reason, Refused
from specwalk.corpus import PINNED_SHA
from specwalk.github import FakeGitHub, TransportError, TransportTimeout
from specwalk.stage_a import setup

OTHER = "0" * 40
HEAD = "f" * 40
SENTINEL = "SENTINEL-stage-a-5d0e"


def clock():
    return datetime(2026, 12, 5, tzinfo=UTC)


def history_fake(head: str, commits: dict[str, tuple[str, list[str]]], page_size=2) -> FakeGitHub:
    """Serves the default branch head, then the head's history in pages."""
    nodes = [
        {"oid": sha, "committedDate": date, "parents": {"nodes": [{"oid": p} for p in parents]}}
        for sha, (date, parents) in commits.items()
    ]

    def respond(request):
        if "defaultBranchRef" in request.target:
            return {"data": {"repository": {"defaultBranchRef": {"target": {"oid": head}}}}}
        assert request.variables["oid"] == head
        start = int(request.variables["after"] or 0)
        end = start + page_size
        page = {
            "pageInfo": {"hasNextPage": end < len(nodes), "endCursor": str(end)},
            "nodes": nodes[start:end],
        }
        return {"data": {"repository": {"object": {"history": page}}}}

    return FakeGitHub(respond)


def entries(manifests):
    lines = (manifests / "attempts.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def test_setup_proceeds_when_both_readings_give_the_pinned_sha(tmp_path, capsys):
    gh = history_fake(
        HEAD,
        {
            HEAD: ("2026-06-03T00:00:00Z", ["c"]),
            "c": ("2026-06-01T01:00:00+01:00", [PINNED_SHA]),  # exactly the cutoff
            PINNED_SHA: ("2026-06-01T00:59:59+01:00", ["a"]),  # one second before it
            "a": ("2026-05-20T00:00:00Z", []),
        },
    )

    assert setup(gh, clock, tmp_path) == 0

    out = capsys.readouterr().out
    assert HEAD in out and PINNED_SHA in out
    assert [p.name for p in tmp_path.iterdir()] == ["attempts.jsonl"]
    assert entries(tmp_path)[-1]["outcome"] == "completed"
    history_requests = [r for r in gh.requests if "history" in r.target]
    assert len(history_requests) == 2  # paged
    for request in gh.requests:  # metadata only, full history: no messages, no date filter
        for word in ("message", "author", "since", "until"):
            assert word not in request.target


@pytest.mark.parametrize(
    ("commits", "first_parent", "by_date"),
    [
        (  # a merge with a later-dated side branch
            {
                HEAD: ("2026-06-02T00:00:00Z", [PINNED_SHA, OTHER]),
                PINNED_SHA: ("2026-05-20T00:00:00Z", ["a"]),
                OTHER: ("2026-05-31T00:00:00Z", ["a"]),
                "a": ("2026-05-01T00:00:00Z", []),
            },
            PINNED_SHA,
            OTHER,
        ),
        (  # a non-monotonic committer date
            {
                HEAD: ("2026-06-02T00:00:00Z", [PINNED_SHA]),
                PINNED_SHA: ("2026-05-10T00:00:00Z", [OTHER]),
                OTHER: ("2026-05-25T00:00:00Z", []),
            },
            PINNED_SHA,
            OTHER,
        ),
    ],
    ids=["later-dated-side-branch", "non-monotonic"],
)
def test_setup_stops_and_shows_both_shas_when_readings_disagree(
    tmp_path, capsys, commits, first_parent, by_date
):
    with pytest.raises(Refused) as info:
        setup(history_fake(HEAD, commits), clock, tmp_path)

    assert info.value.reason == Reason.CORPUS_READINGS_DISAGREE
    out = capsys.readouterr().out
    assert first_parent in out and by_date in out
    assert [p.name for p in tmp_path.iterdir()] == ["attempts.jsonl"]
    assert (entries(tmp_path)[-1]["outcome"], entries(tmp_path)[-1]["reason"]) == (
        "refused",
        "corpus_readings_disagree",
    )


def test_setup_stops_when_both_readings_agree_on_another_sha(tmp_path, capsys):
    gh = history_fake(
        HEAD,
        {HEAD: ("2026-06-02T00:00:00Z", [OTHER]), OTHER: ("2026-05-31T00:00:00Z", [])},
    )

    with pytest.raises(Refused) as info:
        setup(gh, clock, tmp_path)

    assert info.value.reason == Reason.CORPUS_NOT_PINNED
    assert OTHER in capsys.readouterr().out
    assert [p.name for p in tmp_path.iterdir()] == ["attempts.jsonl"]


def test_setup_shows_the_first_parent_sha_when_the_date_reading_ties(tmp_path, capsys):
    gh = history_fake(
        HEAD,
        {
            HEAD: ("2026-06-02T00:00:00Z", [PINNED_SHA, OTHER]),
            PINNED_SHA: ("2026-05-31T00:00:00Z", []),
            OTHER: ("2026-05-31T01:00:00+01:00", []),  # the same instant
        },
    )

    with pytest.raises(Refused) as info:
        setup(gh, clock, tmp_path)

    assert info.value.reason == Reason.CORPUS_DATE_TIE
    assert PINNED_SHA in capsys.readouterr().out
    assert [p.name for p in tmp_path.iterdir()] == ["attempts.jsonl"]


def test_setup_aborts_on_a_committer_date_without_an_offset(tmp_path):
    gh = history_fake(
        HEAD,
        {HEAD: ("2026-06-02T00:00:00Z", [PINNED_SHA]), PINNED_SHA: ("2026-05-31T00:00:00", [])},
    )

    with pytest.raises(ValueError):
        setup(gh, clock, tmp_path)

    assert (entries(tmp_path)[-1]["outcome"], entries(tmp_path)[-1]["reason"]) == (
        "aborted",
        "unexpected_error",
    )


def test_setup_shows_the_head_before_paging_the_history(tmp_path, capsys):
    def respond(request):
        if "defaultBranchRef" in request.target:
            return {"data": {"repository": {"defaultBranchRef": {"target": {"oid": HEAD}}}}}
        raise TransportError(1)

    with pytest.raises(TransportError):
        setup(FakeGitHub(respond), clock, tmp_path)

    assert HEAD in capsys.readouterr().out


def test_setup_aborts_when_the_walk_leaves_the_fetched_history(tmp_path):
    gh = history_fake(HEAD, {HEAD: ("2026-06-02T00:00:00Z", [PINNED_SHA])})

    with pytest.raises(Aborted):
        setup(gh, clock, tmp_path)

    assert (entries(tmp_path)[-1]["outcome"], entries(tmp_path)[-1]["reason"]) == (
        "aborted",
        "corpus_history_incomplete",
    )
    assert [p.name for p in tmp_path.iterdir()] == ["attempts.jsonl"]


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (Aborted(Reason.CORPUS_HISTORY_INCOMPLETE), "corpus_history_incomplete"),
        (TransportTimeout(), "transport_timeout"),
        (TransportError(1), "transport_error"),
        (ValueError(SENTINEL), "unexpected_error"),
        (KeyboardInterrupt(), "interrupted"),
    ],
)
def test_cli_reports_an_aborted_run_by_its_code_and_keeps_the_traceback_out_of_the_console(
    monkeypatch, capsys, tmp_path, error, code
):
    def fail(*args):
        raise error

    monkeypatch.setattr(cli, "setup", fail)
    monkeypatch.setattr(cli, "ERRORS_DIR", tmp_path)

    assert cli.main(["stage-a", "setup"]) == 1

    captured = capsys.readouterr()
    console = captured.out + captured.err
    (record,) = tmp_path.iterdir()
    assert console.strip() == f"aborted: {code} (error record: {record.name})"
    assert "Traceback" in record.read_text(encoding="utf-8")
    assert SENTINEL not in console


def test_cli_reports_a_refusal_by_its_code(monkeypatch, capsys):
    def refuse(*args):
        raise Refused(Reason.CORPUS_NOT_PINNED)

    monkeypatch.setattr(cli, "setup", refuse)

    assert cli.main(["stage-a", "setup"]) == 1
    assert "corpus_not_pinned" in capsys.readouterr().err
