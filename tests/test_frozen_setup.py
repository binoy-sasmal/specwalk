import hashlib

import pytest
from conftest import assert_no_sentinel

from specwalk.attempts import Aborted, Reason, Refused
from specwalk.frozen_setup import Phase, require_frozen

RUN = "https://github.com/binoy-sasmal/specwalk/actions/runs/1"
IDENTITIES = b'{"roster": []}\n'
LEGACY = "MDEyOklzc3VlQ29tbWVudDE="  # base64 of "012:IssueComment1": a decodable legacy ID
EDITED = b'{"roster": [1]}\n'


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def stamp(created, files, comment_id="IC_1", author="github-actions"):
    """A protocol-timestamp comment listing `files` (name under manifests/ -> bytes)."""
    lines = [f"{'a' * 64}  docs/pre-registration.md", f"{'c' * 64}  docs/plan.md"]
    lines += [f"{sha(data)}  manifests/{name}" for name, data in files.items()]
    body = (
        "**Protocol timestamp**\n\n"
        f"- Commit: `{'1' * 40}`\n"
        f"- Workflow run: {RUN}\n"
        f"- Run started (UTC): {created}\n\n"
        "```\n" + "\n".join(lines) + "\n```"
    )
    return {"id": comment_id, "author": {"login": author}, "createdAt": created, "body": body}


def write(folder, files):
    for name, data in files.items():
        (folder / name).write_bytes(data)


def assert_refused(capsys, phase, comments, folder, names):
    with pytest.raises(Refused) as info:
        require_frozen(phase, comments, folder)
    assert info.value.reason == Reason.SETUP_NOT_FROZEN
    printed = capsys.readouterr().out.splitlines()
    assert printed == [f"setup output not frozen: manifests/{name}" for name in names]


def test_metadata_phase_records_the_comment_that_froze_identities(tmp_path):
    write(tmp_path, {"identities.json": IDENTITIES})
    comments = [stamp("2026-12-08T10:00:00Z", {"identities.json": IDENTITIES}, "IC_a")]
    one = {"comment_id": "IC_a", "created_at": "2026-12-08T10:00:00Z"}
    assert require_frozen(Phase.METADATA, comments, tmp_path)[0] == {
        "identities.json": {"admitting": one, "attesting": one}
    }


@pytest.mark.parametrize(
    "comments",
    [
        [],
        [stamp("2026-12-08T10:00:00Z", {})],
        [stamp("2026-12-08T10:00:00Z", {"identities.json": IDENTITIES}, author="binoy-sasmal")],
        [stamp("2026-12-08T10:00:00Z", {"identities.json": EDITED})],
        # Frozen once, then superseded on main: the newest comment lists another version.
        [
            stamp("2026-12-08T10:00:00Z", {"identities.json": IDENTITIES}),
            stamp("2026-12-08T11:00:00Z", {"identities.json": EDITED}),
        ],
        # Deleted on main: the newest comment no longer lists it.
        [
            stamp("2026-12-08T10:00:00Z", {"identities.json": IDENTITIES}),
            stamp("2026-12-08T11:00:00Z", {}),
        ],
    ],
    ids=[
        "no-comments",
        "not-listed",
        "other-author",
        "local-edit",
        "superseded",
        "deleted-on-main",
    ],
)
def test_metadata_phase_refuses_unless_the_newest_comment_lists_the_current_hash(
    tmp_path, capsys, comments
):
    write(tmp_path, {"identities.json": IDENTITIES})
    assert_refused(capsys, Phase.METADATA, comments, tmp_path, ["identities.json"])


def test_a_missing_file_is_not_frozen(tmp_path, capsys):
    comments = [stamp("2026-12-08T10:00:00Z", {"identities.json": IDENTITIES})]
    assert_refused(capsys, Phase.METADATA, comments, tmp_path, ["identities.json"])


def test_a_revert_passes_and_records_the_newest_and_the_earliest_comment_with_that_hash(tmp_path):
    write(tmp_path, {"identities.json": IDENTITIES})
    comments = [
        stamp("2026-12-08T12:00:00Z", {"identities.json": IDENTITIES}, "IC_3"),
        stamp("2026-12-08T10:00:00Z", {"identities.json": IDENTITIES}, "IC_1"),
        stamp("2026-12-08T11:00:00Z", {"identities.json": EDITED}, "IC_2"),
    ]
    record, _ = require_frozen(Phase.METADATA, comments, tmp_path)
    assert record["identities.json"] == {
        "admitting": {"comment_id": "IC_3", "created_at": "2026-12-08T12:00:00Z"},
        "attesting": {"comment_id": "IC_1", "created_at": "2026-12-08T10:00:00Z"},
    }


def test_the_attempt_log_and_the_stage_a_summary_are_never_required(tmp_path):
    write(tmp_path, {"identities.json": IDENTITIES, "attempts.jsonl": b"new line\n"})
    comments = [stamp("2026-12-08T10:00:00Z", {"identities.json": IDENTITIES})]
    assert list(require_frozen(Phase.METADATA, comments, tmp_path)[0]) == ["identities.json"]


BOTS = b'{"bots": []}\n'
EMBEDDING = b'{"model": "x"}\n'
RESERVE = b'{"seed": "x"}\n'
NO_OVERRIDE = b'{"override_file": null, "platforms": []}\n'
WITH_OVERRIDE = b'{"override_file": "platform-overrides.json", "platforms": []}\n'
OVERRIDES = b'{"gitea cloud": "gitea"}\n'


def text_setup(platforms=NO_OVERRIDE):
    return {
        "identities.json": IDENTITIES,
        "bots.json": BOTS,
        "platforms.json": platforms,
        "embedding.json": EMBEDDING,
        "reserve-development.json": RESERVE,
    }


def test_text_phase_records_every_required_file_and_no_override_when_none_is_named(tmp_path):
    write(tmp_path, text_setup())
    comments = [stamp("2026-12-08T10:00:00Z", text_setup(), "IC_a")]
    record, _ = require_frozen(Phase.TEXT, comments, tmp_path)
    assert sorted(record) == [
        "bots.json",
        "embedding.json",
        "identities.json",
        "platforms.json",
        "reserve-development.json",
    ]
    assert {r[role]["comment_id"] for r in record.values() for role in r} == {"IC_a"}


def test_the_gate_returns_the_exact_bytes_it_verified(tmp_path):
    files = text_setup(WITH_OVERRIDE) | {"platform-overrides.json": OVERRIDES}
    write(tmp_path, files)
    comments = [stamp("2026-12-08T10:00:00Z", files, "IC_a")]
    _, verified = require_frozen(Phase.TEXT, comments, tmp_path)
    assert verified == files


def test_text_phase_refuses_when_the_named_override_file_is_not_frozen(tmp_path, capsys):
    files = text_setup(WITH_OVERRIDE)
    write(tmp_path, files | {"platform-overrides.json": OVERRIDES})
    comments = [stamp("2026-12-08T10:00:00Z", files)]
    assert_refused(capsys, Phase.TEXT, comments, tmp_path, ["platform-overrides.json"])


def test_text_phase_records_a_frozen_override_file(tmp_path):
    files = text_setup(WITH_OVERRIDE) | {"platform-overrides.json": OVERRIDES}
    write(tmp_path, files)
    comments = [stamp("2026-12-08T10:00:00Z", files, "IC_a")]
    record, _ = require_frozen(Phase.TEXT, comments, tmp_path)
    assert record["platform-overrides.json"]["attesting"]["comment_id"] == "IC_a"


def test_text_phase_refuses_a_missing_platform_list_and_the_metadata_phase_ignores_it(
    tmp_path, capsys
):
    files = text_setup()
    del files["platforms.json"]
    write(tmp_path, files)
    comments = [stamp("2026-12-08T10:00:00Z", files)]
    assert_refused(capsys, Phase.TEXT, comments, tmp_path, ["platforms.json"])
    assert list(require_frozen(Phase.METADATA, comments, tmp_path)[0]) == ["identities.json"]


@pytest.mark.parametrize(
    "platforms",
    [
        b'{"platforms": []}',  # the key is required
        b'{"override_file": "../secrets.json"}',
        b'{"override_file": "sub/overrides.json"}',
        b'{"override_file": "Overrides.json"}',
        b'{"override_file": "overrides.txt"}',
        b'{"override_file": ""}',
        b'{"override_file": ["a.json"]}',
        b'{"override_file": "platforms.json"}',  # a required file is not an override
        b'{"override_file": "bots.json"}',
        b'{"override_file": "reserve-development.json"}',
        b'{"override_file": "text-development.json"}',  # another phase's required file
        b'{"override_file": "tuning-draw-development.json"}',
        b'["override_file"]',
        b"not json",
    ],
    ids=[
        "no-key",
        "parent",
        "subfolder",
        "uppercase",
        "not-json-name",
        "empty",
        "list",
        "itself",
        "required-file",
        "reserve-manifest",
        "text-manifest",
        "draw-manifest",
        "array",
        "garbage",
    ],
)
def test_an_unreadable_override_name_aborts(tmp_path, platforms):
    files = text_setup(platforms)
    write(tmp_path, files)
    comments = [stamp("2026-12-08T10:00:00Z", files)]
    with pytest.raises(ValueError):
        require_frozen(Phase.TEXT, comments, tmp_path)


def test_records_match_on_path_so_identical_files_keep_their_own_comment(tmp_path):
    files = text_setup() | {"embedding.json": BOTS}  # same bytes as bots.json
    write(tmp_path, files)
    comments = [
        stamp("2026-12-08T10:00:00Z", {"bots.json": BOTS}, "IC_1"),
        stamp("2026-12-08T11:00:00Z", files, "IC_2"),
    ]
    record, _ = require_frozen(Phase.TEXT, comments, tmp_path)
    attesting = {name: record[name]["attesting"]["comment_id"] for name in record}
    assert (attesting["bots.json"], attesting["embedding.json"]) == ("IC_1", "IC_2")
    assert {r["admitting"]["comment_id"] for r in record.values()} == {"IC_2"}


def test_a_legacy_comment_id_is_never_recorded(tmp_path):
    write(tmp_path, {"identities.json": IDENTITIES})
    comments = [stamp("2026-12-08T10:00:00Z", {"identities.json": IDENTITIES}, LEGACY)]
    with pytest.raises(Refused) as info:
        require_frozen(Phase.METADATA, comments, tmp_path)
    assert info.value.reason == Reason.LEGACY_NODE_ID


def test_a_legacy_admitting_comment_id_is_never_recorded(tmp_path):
    write(tmp_path, {"identities.json": IDENTITIES})
    comments = [
        stamp("2026-12-08T10:00:00Z", {"identities.json": IDENTITIES}, "IC_1"),
        stamp("2026-12-08T11:00:00Z", {"identities.json": IDENTITIES}, LEGACY),
    ]
    with pytest.raises(Refused) as info:
        require_frozen(Phase.METADATA, comments, tmp_path)
    assert info.value.reason == Reason.LEGACY_NODE_ID


def test_a_malformed_hash_line_in_any_counted_comment_aborts(tmp_path):
    write(tmp_path, {"identities.json": IDENTITIES})
    broken = stamp("2026-12-08T09:00:00Z", {})
    broken["body"] = broken["body"].replace("docs/plan.md", "docs/plan.md\nnot a hash line")
    comments = [broken, stamp("2026-12-08T10:00:00Z", {"identities.json": IDENTITIES})]
    with pytest.raises(ValueError):
        require_frozen(Phase.METADATA, comments, tmp_path)


@pytest.mark.parametrize(
    "edited",
    [b'{"platforms": []}', b"not json", b'{"override_file": "../x.json"}'],
    ids=["key-dropped", "broken-json", "unsafe-name"],
)
def test_a_local_edit_to_a_frozen_platform_list_refuses_even_if_unreadable(
    tmp_path, capsys, edited
):
    files = text_setup(WITH_OVERRIDE) | {"platform-overrides.json": OVERRIDES}
    write(tmp_path, files | {"platforms.json": edited})
    comments = [stamp("2026-12-08T10:00:00Z", files)]
    assert_refused(capsys, Phase.TEXT, comments, tmp_path, ["platforms.json"])


def test_errors_never_quote_the_override_name_or_the_hash_line(tmp_path):
    files = text_setup(b'{"override_file": "SENTINEL-freeze-3b1e"}')
    write(tmp_path, files)
    with pytest.raises(ValueError) as info:
        require_frozen(Phase.TEXT, [stamp("2026-12-08T10:00:00Z", files)], tmp_path)
    assert_no_sentinel("SENTINEL-freeze-3b1e", exc=info.value)
    broken = stamp("2026-12-08T10:00:00Z", {})
    broken["body"] = broken["body"].replace("docs/plan.md", "docs/plan.md\nSENTINEL-freeze-3b1e")
    with pytest.raises(ValueError) as info:
        require_frozen(Phase.METADATA, [broken], tmp_path)
    assert_no_sentinel("SENTINEL-freeze-3b1e", exc=info.value)


@pytest.mark.parametrize(
    "comment_id",
    ["", "xyz", "IC", "IC_"],
    ids=["empty", "arbitrary", "no-underscore", "prefix-only"],
)
def test_a_malformed_cited_comment_id_aborts_rather_than_counting_as_legacy(tmp_path, comment_id):
    write(tmp_path, {"identities.json": IDENTITIES})
    comments = [stamp("2026-12-08T10:00:00Z", {"identities.json": IDENTITIES}, comment_id)]
    with pytest.raises(Aborted) as info:
        require_frozen(Phase.METADATA, comments, tmp_path)
    assert info.value.reason == Reason.TIMESTAMPS_INCOMPLETE


def test_reserve_phase_requires_identities_and_bots_only(tmp_path, capsys):
    files = {"identities.json": IDENTITIES, "bots.json": BOTS}
    write(tmp_path, files)
    record, _ = require_frozen(Phase.RESERVE, [stamp("2026-12-08T10:00:00Z", files)], tmp_path)
    assert sorted(record) == ["bots.json", "identities.json"]
    # negative control: bots unfrozen refuses
    comments = [stamp("2026-12-08T10:00:00Z", {"identities.json": IDENTITIES})]
    assert_refused(capsys, Phase.RESERVE, comments, tmp_path, ["bots.json"])


@pytest.mark.parametrize("present", [True, False], ids=["unstamped", "absent"])
def test_text_phase_refuses_until_the_reserve_manifest_is_frozen(tmp_path, capsys, present):
    files = text_setup()
    write(tmp_path, files)
    if not present:
        (tmp_path / "reserve-development.json").unlink()
    stamped = {n: d for n, d in files.items() if n != "reserve-development.json"}
    comments = [stamp("2026-12-08T10:00:00Z", stamped)]
    expected = ["reserve-development.json"]
    assert_refused(capsys, Phase.TEXT, comments, tmp_path, expected)


@pytest.mark.parametrize(
    ("phase", "names"),
    [
        (
            Phase.TUNING,
            [
                "identities.json",
                "embedding.json",
                "reserve-development.json",
                "text-development.json",
            ],
        ),
        (Phase.PAIR_LABEL, ["identities.json", "tuning-draw-development.json"]),
    ],
)
def test_duplicate_tuning_phases_require_their_files(tmp_path, capsys, phase, names):
    files = {n: b"{}\n" for n in names}
    write(tmp_path, files)
    record, _ = require_frozen(phase, [stamp("2026-12-08T10:00:00Z", files)], tmp_path)
    assert sorted(record) == sorted(names)
    # negative control: the last file left out of the newest comment refuses
    stamped = {n: d for n, d in files.items() if n != names[-1]}
    assert_refused(capsys, phase, [stamp("2026-12-08T10:00:00Z", stamped)], tmp_path, [names[-1]])
