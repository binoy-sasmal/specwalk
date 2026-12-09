import json
import re
from datetime import UTC, datetime

import pytest
from conftest import assert_no_sentinel

from specwalk import attempts, cli, paths, stage_a
from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.corpus import PINNED_SHA
from specwalk.github import FakeGitHub, TransportError, TransportTimeout
from specwalk.protocol_timestamps import STAGE_A_COMMIT
from specwalk.stage_a import setup

OTHER = "0" * 40
HEAD = "f" * 40
SENTINEL = "SENTINEL-stage-a-5d0e"
SPECWALK_COMMIT = "5" * 40
CLARIFICATION_COMMIT = "0821afb4d950c999c19ff1a038842fce218cf1ac"
PREREG_A, PREREG_B = "a" * 64, "b" * 64
RUNS = "https://github.com/binoy-sasmal/specwalk/actions/runs/"
GOOD_HISTORY = {
    HEAD: ("2026-06-02T00:00:00Z", [PINNED_SHA]),
    PINNED_SHA: ("2026-05-31T00:00:00Z", []),
}
# Synthetic roster file (ADR-0006): same layout as the real one, invented logins.
ABOUT_US = """# About us

### Maintainers

- [@maint-a](https://github.com/maint-a)
- [@maint-b](https://github.com/maint-b)

### Maintainers for features

- [@feature-c](https://github.com/feature-c)
"""
OWNERS = {"maint-a": 11, "maint-b": 22}


def clock():
    return datetime(2026, 12, 5, tzinfo=UTC)


def clean():
    return SPECWALK_COMMIT


def timestamp_comment(commit, prereg, runner_time, created, run_id):
    body = (
        "**Protocol timestamp**\n\n"
        f"- Commit: `{commit}`\n"
        f"- Workflow run: {RUNS}{run_id}\n"
        f"- Run started (UTC): {runner_time}\n\n"
        f"```\n{prereg}  docs/pre-registration.md\n{'c' * 64}  docs/plan.md\n```"
    )
    return {
        "id": f"IC_{run_id}",
        "author": {"login": "github-actions"},
        "createdAt": created,
        "body": body,
    }


GOOD_COMMENTS = [
    timestamp_comment(
        STAGE_A_COMMIT, PREREG_A, "2026-12-05T16:59:54Z", "2026-12-05T17:00:01Z", 111
    ),
    timestamp_comment(
        CLARIFICATION_COMMIT, PREREG_B, "2026-12-05T18:44:21Z", "2026-12-05T18:44:30Z", 222
    ),
    timestamp_comment(OTHER, PREREG_B, "2026-12-05T18:44:47Z", "2026-12-05T18:44:55Z", 333),
]


def setup_fake(
    head: str = HEAD,
    commits: dict[str, tuple[str, list[str]]] = GOOD_HISTORY,
    page_size=2,
    categories=("Ideas", "Request Help"),
    repository_id="R_repo",
    owners=OWNERS,
    comments=GOOD_COMMENTS,
) -> FakeGitHub:
    """Serves every query setup makes, healthy unless an argument says otherwise."""
    nodes = [
        {
            "oid": sha,
            "committedDate": date,
            "parents": {"totalCount": len(parents), "nodes": [{"oid": p} for p in parents]},
        }
        for sha, (date, parents) in commits.items()
    ]

    def respond(request):
        query = request.target
        if "defaultBranchRef" in query:
            return {"data": {"repository": {"defaultBranchRef": {"target": {"oid": head}}}}}
        if "history(" in query:
            assert request.variables["oid"] == head
            start = int(request.variables["after"] or 0)
            end = start + page_size
            page = {
                "pageInfo": {"hasNextPage": end < len(nodes), "endCursor": str(end)},
                "nodes": nodes[start:end],
            }
            return {"data": {"repository": {"object": {"history": page}}}}
        if "discussionCategories" in query:
            found = [{"id": f"DIC_{i}", "name": name} for i, name in enumerate(categories)]
            page = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": found}
            return {"data": {"repository": {"id": repository_id, "discussionCategories": page}}}
        if "expression" in query:
            assert request.variables["expression"] == f"{PINNED_SHA}:docs/usage/about-us.md"
            blob = {"__typename": "Blob", "text": ABOUT_US, "isTruncated": False}
            return {"data": {"repository": {"object": blob}}}
        if "repositoryOwner" in query:
            account = owners.get(request.variables["login"])
            owner = account and {"__typename": "User", "databaseId": account}
            return {"data": {"repositoryOwner": owner}}
        if "issue(" in query:
            page = {
                "totalCount": len(comments),
                "pageInfo": {"hasNextPage": False, "endCursor": None},
                "nodes": comments,
            }
            return {"data": {"repository": {"issue": {"id": "I_1", "comments": page}}}}
        raise AssertionError("unexpected query")

    return FakeGitHub(respond, version="2.99.0")


def history_fake(head: str, commits: dict[str, tuple[str, list[str]]]) -> FakeGitHub:
    return setup_fake(head, commits)


# Local first-parent history matching GOOD_COMMENTS: OTHER only changed plan.md.
GOOD_PREREG_HISTORY = [
    (STAGE_A_COMMIT, PREREG_A),
    (CLARIFICATION_COMMIT, PREREG_B),
    (OTHER, PREREG_B),
]


def good_history(commit):
    assert commit == SPECWALK_COMMIT  # checked against the commit the manifests record
    return GOOD_PREREG_HISTORY


def run_setup(gh, manifests, history=good_history):
    return setup(gh, clock, manifests, code_state=clean, history=history)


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

    assert run_setup(gh, tmp_path) == 0

    out = capsys.readouterr().out
    assert HEAD in out and PINNED_SHA in out
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "attempts.jsonl",
        "identities.json",
        "stage-a.md",
    ]
    assert entries(tmp_path)[-1]["outcome"] == "completed"
    commit_requests = [r for r in gh.requests if "history" in r.target]
    assert len(commit_requests) == 2  # paged
    commit_requests.append(gh.requests[0])  # the default branch head
    for request in commit_requests:  # metadata only, full history: no messages, no date filter
        for word in ("message", "author", "since", "until"):
            assert word not in request.target


SHARED = {
    "extracted_at": "2026-12-05T00:00:00Z",
    "gh_version": "2.99.0",
    "specwalk_commit": SPECWALK_COMMIT,
    "corpus_sha": PINNED_SHA,
}


def test_setup_records_the_identities(tmp_path):
    assert run_setup(setup_fake(), tmp_path) == 0

    identities = json.loads((tmp_path / "identities.json").read_text(encoding="utf-8"))
    assert identities == SHARED | {
        "repository_node_id": "R_repo",
        "category_node_id": "DIC_1",
        "roster": {"maint-a": 11, "maint-b": 22},
    }


def test_setup_writes_the_stage_a_summary_from_issue_1(tmp_path):
    assert run_setup(setup_fake(), tmp_path) == 0

    lines = (tmp_path / "stage-a.md").read_text(encoding="utf-8").splitlines()
    assert (
        "| Commit | Workflow run | Runner time at hash step (UTC) | Comment created (UTC) "
        "| `docs/pre-registration.md` SHA-256 |"
    ) in lines
    rows = [line for line in lines if line.startswith("| `")]
    assert rows == [  # the third comment repeats the second's pre-registration hash
        f"| `{STAGE_A_COMMIT}` (stage A) | {RUNS}111 | 2026-12-05T16:59:54Z "
        f"| 2026-12-05T17:00:01Z | `{PREREG_A}` |",
        f"| `{CLARIFICATION_COMMIT}` | {RUNS}222 | 2026-12-05T18:44:21Z "
        f"| 2026-12-05T18:44:30Z | `{PREREG_B}` |",
    ]


def test_every_manifest_carries_the_shared_fields(tmp_path):
    assert run_setup(setup_fake(), tmp_path) == 0

    for name in ("identities.json", "stage-a.md"):
        text = (tmp_path / name).read_text(encoding="utf-8")
        for value in SHARED.values():
            assert value in text, (name, value)


def test_setup_refuses_a_dirty_worktree_before_any_call(tmp_path):
    def dirty():
        raise Refused(Reason.WORKTREE_DIRTY)

    gh = setup_fake()
    with pytest.raises(Refused):
        setup(gh, clock, tmp_path, code_state=dirty)

    assert gh.requests == []
    assert [p.name for p in tmp_path.iterdir()] == ["attempts.jsonl"]
    assert entries(tmp_path)[-1]["reason"] == "worktree_dirty"


@pytest.mark.parametrize(
    ("fake", "code"),
    [
        (lambda: setup_fake(categories=("Ideas",)), "category_not_unique"),
        (lambda: setup_fake(categories=("Request Help", "Request Help")), "category_not_unique"),
        (lambda: setup_fake(repository_id="MDEwOlJlcG9zaXRvcnkx"), "legacy_node_id"),
        (lambda: setup_fake(owners={"maint-a": 11}), "roster_unresolved"),
        (lambda: setup_fake(comments=GOOD_COMMENTS[1:]), "timestamp_missing"),
    ],
    ids=[
        "no-category",
        "two-categories",
        "legacy-repository-id",
        "unresolved-login",
        "no-stage-a-timestamp",
    ],
)
def test_setup_stops_with_nothing_written(tmp_path, fake, code):
    with pytest.raises(Refused):
        run_setup(fake(), tmp_path)

    assert [p.name for p in tmp_path.iterdir()] == ["attempts.jsonl"]
    assert (entries(tmp_path)[-1]["outcome"], entries(tmp_path)[-1]["reason"]) == (
        "refused",
        code,
    )


def test_setup_refuses_rows_that_disagree_with_local_history_with_nothing_written(tmp_path):
    def history(commit):  # a later pre-registration change no comment covers
        return [*GOOD_PREREG_HISTORY, ("7" * 40, "e" * 64)]

    with pytest.raises(Refused):
        run_setup(setup_fake(), tmp_path, history)

    assert [p.name for p in tmp_path.iterdir()] == ["attempts.jsonl"]
    outcome = entries(tmp_path)[-1]
    assert (outcome["outcome"], outcome["reason"], outcome["detail"]) == (
        "refused",
        "timestamp_history_mismatch",
        "missing_row",
    )


def test_setup_refuses_a_lying_plan_only_comment_the_summary_would_drop(tmp_path):
    lying = timestamp_comment("9" * 40, PREREG_B, "2026-12-05T19:00:00Z", "2026-12-05T19:00:05Z", 4)

    with pytest.raises(Refused):
        run_setup(setup_fake(comments=[*GOOD_COMMENTS, lying]), tmp_path)

    assert [p.name for p in tmp_path.iterdir()] == ["attempts.jsonl"]
    outcome = entries(tmp_path)[-1]
    assert (outcome["reason"], outcome["detail"]) == (
        "timestamp_history_mismatch",
        "commit_outside_run",
    )


def test_setup_aborts_on_incomplete_local_history_with_nothing_written(tmp_path):
    def history(commit):
        raise Aborted(Reason.LOCAL_HISTORY_INCOMPLETE, Detail.SHALLOW_REPOSITORY)

    with pytest.raises(Aborted):
        run_setup(setup_fake(), tmp_path, history)

    assert [p.name for p in tmp_path.iterdir()] == ["attempts.jsonl"]
    outcome = entries(tmp_path)[-1]
    assert (outcome["outcome"], outcome["reason"], outcome["detail"]) == (
        "aborted",
        "local_history_incomplete",
        "shallow_repository",
    )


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
        run_setup(history_fake(HEAD, commits), tmp_path)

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
        run_setup(gh, tmp_path)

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
        run_setup(gh, tmp_path)

    assert info.value.reason == Reason.CORPUS_DATE_TIE
    assert PINNED_SHA in capsys.readouterr().out
    assert [p.name for p in tmp_path.iterdir()] == ["attempts.jsonl"]


def test_setup_aborts_on_a_committer_date_without_an_offset(tmp_path):
    gh = history_fake(
        HEAD,
        {HEAD: ("2026-06-02T00:00:00Z", [PINNED_SHA]), PINNED_SHA: ("2026-05-31T00:00:00", [])},
    )

    with pytest.raises(ValueError):
        run_setup(gh, tmp_path)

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
        run_setup(FakeGitHub(respond), tmp_path)

    assert HEAD in capsys.readouterr().out


@pytest.mark.parametrize(
    ("head", "commits", "detail"),
    [
        (HEAD, {PINNED_SHA: ("2026-05-31T00:00:00Z", [])}, "head_missing"),
        (HEAD, {HEAD: ("2026-06-02T00:00:00Z", [PINNED_SHA])}, "parent_missing"),
        # The audit's probe (F03): only the pinned commit, naming a parent that is absent.
        # Both readings would give the pinned SHA without looking past it.
        (PINNED_SHA, {PINNED_SHA: ("2026-05-31T00:00:00Z", [OTHER])}, "parent_missing"),
        (  # a later-dated commit the head can't reach: a bad fetch, not a disagreement
            HEAD,
            {
                HEAD: ("2026-06-02T00:00:00Z", [PINNED_SHA]),
                PINNED_SHA: ("2026-05-30T00:00:00Z", []),
                OTHER: ("2026-05-31T00:00:00Z", []),
            },
            "unreachable_commit",
        ),
    ],
    ids=["head-missing", "walk-leaves-history", "audit-probe-pinned-only", "unreachable-commit"],
)
def test_setup_aborts_before_either_reading_when_the_history_is_incomplete(
    tmp_path, capsys, head, commits, detail
):
    with pytest.raises(Aborted):
        run_setup(history_fake(head, commits), tmp_path)

    assert "reading" not in capsys.readouterr().out
    outcome = entries(tmp_path)[-1]
    assert (outcome["outcome"], outcome["reason"], outcome["detail"]) == (
        "aborted",
        "corpus_history_incomplete",
        detail,
    )
    assert [p.name for p in tmp_path.iterdir()] == ["attempts.jsonl"]


# One word that is neither a commit ID nor a valid login; SENTINEL's hyphens fit the pattern.
WORD = "SENTINEL_33"


def assert_aborted_unseen(tmp_path, capsys, exc, code):
    """Aborted with `code`, nothing written but the log, and WORD shown nowhere."""
    assert (exc.reason, entries(tmp_path)[-1]["outcome"]) == (code, "aborted")
    assert [p.name for p in tmp_path.iterdir()] == ["attempts.jsonl"]
    assert_no_sentinel(WORD, exc=exc, capsys=capsys, folder=tmp_path)


def test_setup_aborts_on_a_malformed_head_before_printing_or_paging_it(tmp_path, capsys):
    gh = setup_fake(head=WORD)

    with pytest.raises(Aborted) as info:
        run_setup(gh, tmp_path)

    assert len(gh.requests) == 1  # the head query only
    assert_aborted_unseen(tmp_path, capsys, info.value, Reason.COMMIT_ID_MALFORMED)


@pytest.mark.parametrize(
    "head",
    ["F" * 40, "f" * 39, "f" * 41, "f" * 40 + "\n", "g" * 40, None, 7],
    ids=["uppercase", "short", "long", "trailing-newline", "not-hex", "null", "number"],
)
def test_setup_aborts_on_any_commit_id_but_40_lowercase_hex(tmp_path, head):
    gh = setup_fake(head=head)

    with pytest.raises(Aborted) as info:
        run_setup(gh, tmp_path)

    assert (info.value.reason, len(gh.requests)) == (Reason.COMMIT_ID_MALFORMED, 1)


@pytest.mark.parametrize(
    "commits",
    [
        {HEAD: ("2026-06-02T00:00:00Z", [WORD]), WORD: ("2026-05-31T00:00:00Z", [])},
        {  # the first-parent reading is well formed; the later-dated side branch is not
            HEAD: ("2026-06-02T00:00:00Z", [PINNED_SHA, WORD]),
            PINNED_SHA: ("2026-05-20T00:00:00Z", []),
            WORD: ("2026-05-31T00:00:00Z", []),
        },
    ],
    ids=["first-parent-reading", "date-reading"],
)
def test_setup_aborts_on_a_malformed_reading_before_printing_or_comparing_it(
    tmp_path, capsys, commits
):
    with pytest.raises(Aborted) as info:
        run_setup(history_fake(HEAD, commits), tmp_path)

    assert_aborted_unseen(tmp_path, capsys, info.value, Reason.COMMIT_ID_MALFORMED)


def test_setup_aborts_on_a_malformed_roster_login_without_showing_it(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(stage_a, "parse_roster", lambda text: ["maint-a", WORD])

    with pytest.raises(Aborted) as info:
        run_setup(setup_fake(), tmp_path)

    assert_aborted_unseen(tmp_path, capsys, info.value, Reason.ROSTER_LOGIN_MALFORMED)


@pytest.mark.parametrize("where", ["head", "login"])
def test_cli_keeps_a_malformed_value_out_of_the_console_and_every_file(
    monkeypatch, capsys, tmp_path, where
):
    if where == "login":
        monkeypatch.setattr(stage_a, "parse_roster", lambda text: ["maint-a", WORD])
    gh = setup_fake(head=WORD if where == "head" else HEAD)
    monkeypatch.setattr(cli, "GhTransport", lambda **options: gh)
    monkeypatch.setattr(cli, "setup", lambda gh: run_setup(gh, tmp_path / "manifests"))
    monkeypatch.setattr(paths, "ERRORS_DIR", tmp_path / "errors")

    assert cli.main(["stage-a", "setup"]) == 1

    captured = capsys.readouterr()
    (record,) = (tmp_path / "errors").iterdir()
    code = "commit_id_malformed" if where == "head" else "roster_login_malformed"
    assert WORD not in captured.out + captured.err
    assert captured.err.strip() == f"aborted: {code} (error record: {record.name})"
    assert_no_sentinel(WORD, folder=tmp_path)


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
    monkeypatch.setattr(paths, "ERRORS_DIR", tmp_path)

    assert cli.main(["stage-a", "setup"]) == 1

    captured = capsys.readouterr()
    console = captured.out + captured.err
    (record,) = tmp_path.iterdir()
    assert console.strip() == f"aborted: {code} (error record: {record.name})"
    lines = record.read_text(encoding="utf-8").splitlines()
    kind = type(error)
    assert lines[0] == f"exception {kind.__module__}.{kind.__qualname__}"
    frames = [line for line in lines if line.startswith("  frame ")]
    assert re.fullmatch(r"  frame specwalk\.cli:main:\d+", frames[0])
    assert re.fullmatch(r"  frame test_stage_a:fail:\d+", frames[-1])
    assert SENTINEL not in console + " ".join(lines)


def test_cli_error_record_keeps_a_transport_failure_category(monkeypatch, capsys, tmp_path):
    def fail(*args):
        raise TransportError(
            1,
            category="rate_limit",
            graphql_errors=("RATE_LIMITED", "unknown"),
            failure_kind="nonzero_exit",
            stdout_kind="json",
        )

    monkeypatch.setattr(cli, "setup", fail)
    monkeypatch.setattr(paths, "ERRORS_DIR", tmp_path)

    assert cli.main(["stage-a", "setup"]) == 1

    (record,) = tmp_path.iterdir()
    assert record.read_text(encoding="utf-8").splitlines()[:2] == [
        "exception specwalk.github.TransportError",
        "  category=rate_limit graphql_errors=RATE_LIMITED,unknown"
        " exit_status=1 failure_kind=nonzero_exit stdout_kind=json",
    ]


def test_cli_error_record_shows_null_for_a_missing_exit_status_and_kind(monkeypatch, tmp_path):
    def fail(*args):
        raise TransportError(None)

    monkeypatch.setattr(cli, "setup", fail)
    monkeypatch.setattr(paths, "ERRORS_DIR", tmp_path)
    cli.main(["stage-a", "setup"])
    (record,) = tmp_path.iterdir()
    assert record.read_text(encoding="utf-8").splitlines()[1] == (
        "  category=other graphql_errors= exit_status=null failure_kind=null stdout_kind=null"
    )


def test_cli_prints_a_fixed_line_when_the_error_record_cannot_be_written(
    monkeypatch, capsys, caplog, tmp_path
):
    def fail(*args):
        raise ValueError(SENTINEL)

    blocker = tmp_path / "errors"
    blocker.write_text("not a folder", encoding="utf-8")
    monkeypatch.setattr(cli, "setup", fail)
    monkeypatch.setattr(paths, "ERRORS_DIR", blocker)

    assert cli.main(["stage-a", "setup"]) == 1

    captured = capsys.readouterr()
    assert (captured.out + captured.err).strip() == (
        "aborted: unexpected_error (error record: unavailable)"
    )
    assert_no_sentinel(SENTINEL, caplog=caplog, folder=tmp_path)


def test_cli_keeps_the_sentinel_out_when_the_attempt_log_write_fails(
    monkeypatch, capsys, caplog, tmp_path
):
    real_append, calls = attempts._append, []

    def append_then_fail(log, entry):
        calls.append(entry)
        if len(calls) == 2:
            raise OSError(f"disk full {SENTINEL}")
        real_append(log, entry)

    def fail(*args):
        with attempts.attempt(tmp_path / "attempts.jsonl", clock, attempts.Command.STAGE_A_SETUP):
            raise ValueError(SENTINEL)

    monkeypatch.setattr(attempts, "_append", append_then_fail)
    monkeypatch.setattr(cli, "setup", fail)
    monkeypatch.setattr(paths, "ERRORS_DIR", tmp_path / "errors")

    assert cli.main(["stage-a", "setup"]) == 1

    captured = capsys.readouterr()
    (record,) = (tmp_path / "errors").iterdir()
    assert (captured.out + captured.err).strip() == (
        f"aborted: unexpected_error (error record: {record.name})"
    )
    lines = record.read_text(encoding="utf-8").splitlines()
    kinds = [line for line in lines if line.startswith("exception")]
    assert kinds == ["exception builtins.OSError", "exception builtins.ValueError"]
    assert_no_sentinel(SENTINEL, caplog=caplog, folder=tmp_path)


def test_cli_prints_a_fixed_line_when_interrupted_while_writing_the_record(
    monkeypatch, capsys, tmp_path
):
    def fail(*args):
        raise ValueError(SENTINEL)

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "setup", fail)
    monkeypatch.setattr(paths, "ERRORS_DIR", tmp_path)
    monkeypatch.setattr(cli, "_error_lines", interrupt)

    assert cli.main(["stage-a", "setup"]) == 1

    captured = capsys.readouterr()
    assert (captured.out + captured.err).strip() == (
        "aborted: unexpected_error (error record: unavailable)"
    )


def test_cli_reports_a_refusal_by_its_code(monkeypatch, capsys):
    def refuse(*args):
        raise Refused(Reason.CORPUS_NOT_PINNED)

    monkeypatch.setattr(cli, "setup", refuse)

    assert cli.main(["stage-a", "setup"]) == 1
    assert "corpus_not_pinned" in capsys.readouterr().err
