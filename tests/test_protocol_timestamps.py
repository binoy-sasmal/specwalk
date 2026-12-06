import pytest

from specwalk.attempts import Reason, Refused
from specwalk.github import FakeGitHub
from specwalk.protocol_timestamps import (
    STAGE_A_COMMIT,
    Timestamp,
    fetch_comments,
    protocol_timestamps,
)

C1, C2, C3 = "1" * 40, "2" * 40, "3" * 40
HASH_A, HASH_B = "a" * 64, "b" * 64
RUN = "https://github.com/binoy-sasmal/specwalk/actions/runs/"


def comment(commit, prereg, created, run_id=1, author="github-actions"):
    body = (
        "**Protocol timestamp**\n\n"
        f"- Commit: `{commit}`\n"
        f"- Workflow run: {RUN}{run_id}\n"
        f"- Run started (UTC): {created}\n\n"
        "```\n"
        f"{prereg}  docs/pre-registration.md\n"
        f"{'c' * 64}  docs/plan.md\n"
        "```"
    )
    return {"author": {"login": author}, "createdAt": created, "body": body}


def ts(commit, prereg, created, run_id=1):
    return Timestamp(commit, f"{RUN}{run_id}", created, prereg)


def test_keeps_the_stage_a_comment_and_each_change_of_the_prereg_hash():
    comments = [
        comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z", 1),
        comment(C1, HASH_B, "2026-12-05T11:00:00Z", 2),
        comment(C2, HASH_B, "2026-12-05T12:00:00Z", 3),  # plan.md only: same hash
    ]
    assert protocol_timestamps(comments) == [
        ts(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z", 1),
        ts(C1, HASH_B, "2026-12-05T11:00:00Z", 2),
    ]


def test_orders_by_creation_time_so_the_earliest_of_a_repeated_hash_wins():
    comments = [
        comment(C2, HASH_B, "2026-12-05T12:00:00Z", 3),
        comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z", 1),
        comment(C1, HASH_B, "2026-12-05T11:00:00Z", 2),
    ]
    assert [t.commit for t in protocol_timestamps(comments)] == [STAGE_A_COMMIT, C1]


def test_a_revert_shows_as_its_own_change():
    comments = [
        comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z"),
        comment(C1, HASH_B, "2026-12-05T11:00:00Z"),
        comment(C2, HASH_A, "2026-12-05T12:00:00Z"),
        comment(C3, HASH_A, "2026-12-05T13:00:00Z"),
    ]
    assert [(t.commit, t.prereg_sha256) for t in protocol_timestamps(comments)] == [
        (STAGE_A_COMMIT, HASH_A),
        (C1, HASH_B),
        (C2, HASH_A),
    ]


def test_ignores_comments_not_written_by_the_actions_bot():
    comments = [
        comment(C1, HASH_B, "2026-12-05T09:00:00Z", author="someone"),
        comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z"),
        {"author": None, "createdAt": "2026-12-05T09:30:00Z", "body": "deleted account"},
        {"author": {"login": "github-actions"}, "createdAt": "2026-12-05T09:40:00Z", "body": "hi"},
    ]
    assert [t.commit for t in protocol_timestamps(comments)] == [STAGE_A_COMMIT]


@pytest.mark.parametrize(
    ("comments", "reason"),
    [
        ([comment(C1, HASH_A, "2026-12-05T10:00:00Z")], Reason.TIMESTAMP_MISSING),
        ([], Reason.TIMESTAMP_MISSING),
        (
            [
                comment(C1, HASH_B, "2026-12-05T09:00:00Z"),
                comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z"),
            ],
            Reason.TIMESTAMP_NOT_FIRST,
        ),
        (
            [
                comment(C1, HASH_A, "2026-12-05T09:00:00Z"),
                comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z"),
            ],
            Reason.TIMESTAMP_NOT_FIRST,
        ),
    ],
    ids=[
        "stage-a-absent",
        "no-comments",
        "earlier-hash-before-stage-a",
        "same-hash-before-stage-a",
    ],
)
def test_refuses_unless_the_stage_a_commit_comes_first(comments, reason):
    with pytest.raises(Refused) as info:
        protocol_timestamps(comments)
    assert info.value.reason == reason


def test_a_malformed_timestamp_comment_is_an_error():
    broken = comment(STAGE_A_COMMIT, HASH_A, "2026-12-05T10:00:00Z")
    broken["body"] = broken["body"].replace("docs/pre-registration.md", "docs/other.md")
    with pytest.raises(ValueError):
        protocol_timestamps([broken])


def test_fetch_comments_pages_through_issue_1():
    pages = [[{"n": 0}, {"n": 1}], [{"n": 2}]]

    def respond(request):
        assert request.variables["owner"] == "binoy-sasmal"
        index = int(request.variables["after"] or 0)
        info = {"hasNextPage": index + 1 < len(pages), "endCursor": str(index + 1)}
        comments = {"pageInfo": info, "nodes": pages[index]}
        return {"data": {"repository": {"issue": {"comments": comments}}}}

    assert fetch_comments(FakeGitHub(respond)) == [{"n": 0}, {"n": 1}, {"n": 2}]
