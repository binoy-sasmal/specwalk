"""Audit A06 (#150): a fixed code raised by the collection modules keeps no other exception, so
`__context__` can't hold the input it was parsing. Synthetic input and invented IDs only."""

import json

import pytest
from conftest import assert_no_sentinel
from test_collect_text import RAW_NAME, WORLD, Run, abort_of
from test_corpus import node, pages_fake
from test_listing import HITS, PINNED, search_page
from test_tuning import POOL_NAME, SEED, World, drawn

from specwalk import cli, listing, paths, platforms, search, text, tuning
from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.corpus import fetch_history
from specwalk.github import FakeGitHub
from specwalk.text import _sha256
from specwalk.windows import WINDOWS

SENTINEL = "SENTINEL-ctx-150"
DEEP = b"[" * 100_000  # a RecursionError, which is not a ValueError
ATTEMPT = "a" * 32


def leaves_nothing(call) -> tuple:
    """The (reason, detail) `call` raises, after checking that no other exception came with it."""
    with pytest.raises((Aborted, Refused)) as info:
        call()
    error = info.value
    # `__context__ is None` is the check that bites: `from None` only hides it from display
    assert error.__context__ is None and error.__cause__ is None
    return error.reason, error.detail


def bytes_file(tmp_path, data: bytes):
    path = tmp_path / "planted"
    path.write_bytes(data)
    return path


def bad_pager(tmp_path, monkeypatch):
    fetch_history(pages_fake(([node("h", [])], True, None)), "h")


def bad_connection(tmp_path, monkeypatch):
    listing._connection({"data": None})


def bad_lookup(tmp_path, monkeypatch):
    def respond(request):
        if request.target == search._SEARCH_QUERY:
            month = request.variables["query"].split("created:")[1][:7]
            mine = [h for h in HITS if h["createdAt"].startswith(month)]
            return search_page(len(mine), mine)
        return {"data": None}

    listing.check_against_search(FakeGitHub(respond), PINNED, WINDOWS["development"], {}, {})


def bad_search(tmp_path, monkeypatch):
    search.find_discussions(FakeGitHub(lambda r: {"data": None}), WINDOWS["development"], {})


def bad_form(tmp_path, monkeypatch):
    platforms.form_options("body: [")


def bad_overrides(tmp_path, monkeypatch):
    platforms._overrides(bytes_file(tmp_path, b"not json"))


def bad_bots(tmp_path, monkeypatch, data=b"not json"):
    text._bots(data)


def bad_phase_1_manifest(tmp_path, monkeypatch, data=None):
    if data is not None:  # else the file is missing
        (tmp_path / text.PHASE_MANIFEST).write_bytes(data)
    text._listed_by_phase_1(tmp_path, ATTEMPT)


def bad_record(tmp_path, monkeypatch):
    text._rebuilt({})


def bad_raw_metadata(tmp_path, monkeypatch, data=b"not json"):
    text._raw_metadata(data, WINDOWS["development"], "DIC_x", 0, [])


def missing_raw_file(tmp_path, monkeypatch):
    run = Run(tmp_path, WORLD, no_raw=True)
    assert not (paths.RAW_DIR / "metadata" / RAW_NAME).exists()
    raise abort_of(run)


def bad_reserve(tmp_path, monkeypatch, data=b"not json"):
    text._frozen_reserve(data, {"corpus_sha": "0" * 40}, ATTEMPT, "r.json", b"")


def missing_pool(tmp_path, monkeypatch):
    tuning._read_pool({"file": "p.json", "sha256": "0" * 64}, True)


def bad_pool(tmp_path, monkeypatch, data=b"not json"):
    folder = paths.RAW_DIR / "text"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / POOL_NAME).write_bytes(data)
    tuning._read_pool({"file": POOL_NAME, "sha256": _sha256(data)}, True)


def bad_text_manifest(tmp_path, monkeypatch, data=b"not json"):
    tuning._text_manifest(data)


def bad_embedding_record(tmp_path, monkeypatch, data=b"not json"):
    tuning._embedding_revision(data)


def bad_draw_manifest(tmp_path, monkeypatch, data=b"not json"):
    tuning._draw_manifest(data, SEED)


def unreadable_labels(tmp_path, monkeypatch):
    tuning._labels(tmp_path, set())  # a folder at the path: an OSError that is not "not found"


def bad_label_line(tmp_path, monkeypatch, data=b"not json"):
    tuning._labels(bytes_file(tmp_path, data + b"\n"), set())


def missing_draw_file(tmp_path, monkeypatch):
    w = drawn(tmp_path)
    w.draw_path().unlink()
    w.label(["q"])


def bad_draw_file(tmp_path, monkeypatch, data=b"not json"):
    w = drawn(tmp_path)
    w.draw_path().write_bytes(data)
    manifest = w.draw_manifest()
    manifest["draw"]["sha256"] = _sha256(data)
    (w.manifests / tuning.DRAW_MANIFEST).write_bytes(json.dumps(manifest).encode())
    w.label(["q"])


# one row per rewritten site, then the code it must still raise
SITES = {
    "corpus pager": (bad_pager, Reason.CORPUS_HISTORY_INCOMPLETE, Detail.BAD_PAGER),
    "listing connection": (bad_connection, Reason.LISTING_RESPONSE_INVALID, None),
    "listing lookup": (bad_lookup, Reason.LISTING_RESPONSE_INVALID, None),
    "search fetch": (bad_search, Reason.SEARCH_RESPONSE_INVALID, None),
    "platform form": (bad_form, Reason.PLATFORM_FORM_UNPARSEABLE, None),
    "platform overrides": (bad_overrides, Reason.PLATFORM_OVERRIDE_INVALID, None),
    "bots": (bad_bots, Reason.BOTS_INVALID, Detail.BOTS_MALFORMED),
    "phase 1 manifest": (
        bad_phase_1_manifest,
        Reason.METADATA_RAW_UNBOUND,
        Detail.PHASE1_MANIFEST_DIFFERS,
    ),
    "raw record": (bad_record, Reason.METADATA_NODE_INVALID, None),
    "raw metadata": (bad_raw_metadata, Reason.METADATA_NODE_INVALID, None),
    "raw file": (missing_raw_file, Reason.METADATA_RAW_UNBOUND, Detail.RAW_FILE_MISSING),
    "reserve": (bad_reserve, Reason.RESERVE_UNBOUND, Detail.RESERVE_MALFORMED),
    "pool file": (missing_pool, Reason.TUNING_INPUT_UNBOUND, Detail.POOL_FILE_MISSING),
    "pool parse": (bad_pool, Reason.TUNING_RECORD_INVALID, None),
    "text manifest": (
        bad_text_manifest,
        Reason.TUNING_INPUT_UNBOUND,
        Detail.TEXT_MANIFEST_MALFORMED,
    ),
    "embedding record": (
        bad_embedding_record,
        Reason.TUNING_INPUT_UNBOUND,
        Detail.EMBEDDING_MALFORMED,
    ),
    "draw manifest": (
        bad_draw_manifest,
        Reason.TUNING_DRAW_UNBOUND,
        Detail.DRAW_MANIFEST_MALFORMED,
    ),
    "labels file": (unreadable_labels, Reason.TUNING_LABELS_INVALID, None),
    "label line": (bad_label_line, Reason.TUNING_LABELS_INVALID, None),
    "draw file": (missing_draw_file, Reason.TUNING_DRAW_UNBOUND, Detail.DRAW_FILE_MISSING),
    "draw parse": (bad_draw_file, Reason.TUNING_DRAW_UNBOUND, Detail.DRAW_PAIRS_INVALID),
}


@pytest.mark.parametrize("name", SITES)
def test_each_site_raises_its_code_and_keeps_no_exception(name, tmp_path, monkeypatch):
    plant, reason, detail = SITES[name]
    assert leaves_nothing(lambda: plant(tmp_path, monkeypatch)) == (reason, detail)


# --- input nested past the parser's depth takes the same code as other malformed JSON

JSON_SITES = (
    "bots",
    "phase 1 manifest",
    "raw metadata",
    "reserve",
    "pool parse",
    "text manifest",
    "embedding record",
    "draw manifest",
    "label line",
    "draw parse",
)


@pytest.mark.parametrize("name", JSON_SITES)
def test_deeply_nested_json_takes_the_code_of_malformed_json(name, tmp_path, monkeypatch):
    plant, reason, detail = SITES[name]
    assert leaves_nothing(lambda: plant(tmp_path, monkeypatch, data=DEEP)) == (reason, detail)


# --- the text itself, by kind of leak. A response shape and a code turned into a code carry no
# text: their rows above are the check.


def pool_bad_json(tmp_path, monkeypatch):
    bad_pool(tmp_path, monkeypatch, data=b'[{"body": "' + SENTINEL.encode())


def pool_bad_utf8(tmp_path, monkeypatch):
    bad_pool(tmp_path, monkeypatch, data=b'[{"body": "' + SENTINEL.encode() + b'\xff"}]')


def pool_path(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RAW_DIR", tmp_path / SENTINEL)
    missing_pool(tmp_path, monkeypatch)


def corpus_form(tmp_path, monkeypatch):
    platforms.form_options(f"body: [{SENTINEL}")


@pytest.mark.parametrize("plant", [pool_bad_json, pool_bad_utf8, pool_path, corpus_form])
def test_no_sentinel_comes_with_the_code(plant, tmp_path, monkeypatch):
    with pytest.raises((Aborted, Refused)) as info:
        plant(tmp_path, monkeypatch)
    error = info.value
    assert error.__context__ is None and error.__cause__ is None
    assert SENTINEL not in repr(error.args)
    assert_no_sentinel(SENTINEL, exc=error)


def test_from_none_would_have_kept_the_text():
    # the negative control for the checks above, over the same bytes: the old form
    data = b'[{"body": "' + SENTINEL.encode()
    with pytest.raises(Aborted) as info:
        try:
            json.loads(data)
        except ValueError:
            raise Aborted(Reason.TUNING_RECORD_INVALID) from None
    context = info.value.__context__
    assert isinstance(context, json.JSONDecodeError) and SENTINEL in context.doc
    assert_no_sentinel(SENTINEL, exc=info.value)  # ... which this alone would not have seen


def test_a_draw_over_a_bad_pool_leaves_one_exception_to_record(tmp_path):
    w = World(tmp_path)
    data = b'[{"body": "' + SENTINEL.encode()
    (paths.RAW_DIR / "text" / POOL_NAME).write_bytes(data)
    w.text_manifest["text"]["pool"]["sha256"] = _sha256(data)
    with pytest.raises(Aborted) as info:
        w.draw()
    error = info.value
    assert error.reason == Reason.TUNING_RECORD_INVALID
    assert error.__context__ is None and error.__cause__ is None
    lines = cli._error_lines(error)
    assert [line for line in lines if line.startswith("exception ")] == [
        "exception specwalk.attempts.Aborted"
    ]
    assert SENTINEL not in "".join(lines)
