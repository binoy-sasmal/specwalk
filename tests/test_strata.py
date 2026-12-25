"""Version, platform and stratum from a question body (pre-registration section 6).

Every label, platform and version here is invented.
"""

import ast
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import assert_no_sentinel

from specwalk import strata
from specwalk.attempts import Aborted, Detail, Reason
from specwalk.corpus import PINNED_SHA
from specwalk.platforms import FORM
from specwalk.strata import Case, Cause, Inputs, Stratum, read_inputs, stratify

SENTINEL = "SENTINEL-strata-5c1e"
VERSION = "Which bot version?"
PLATFORM = "Where does it run?"
BEFORE = datetime(2026, 5, 31, 23, 59, 59, tzinfo=UTC)
CUTOFF = datetime(2026, 6, 1, tzinfo=UTC)
TAGS = dict.fromkeys(["1.2.3", "1.2.4", "1.3.0", "42.0.0", "43.2.1", "43.3.0"], BEFORE) | {
    "2.0.0": CUTOFF
}
INPUTS = Inputs(VERSION, PLATFORM, TAGS)
ALIASES: dict[str, str | None] = {
    "hubhost.com": "hubhost",
    "hubhost enterprise server": "hubhost",
    "labhost (.com or self-hosted)": "labhost",
    "other (please specify)": None,
}


def body(version="1.2.3", platform="HubHost.com", other="Some description.") -> str:
    return (
        f"### {VERSION}\n\n{version}\n\n### {PLATFORM}\n\n{platform}\n\n"
        f"### Anything else\n\n{other}\n"
    )


GOOD = body()
GOOD_CASE = Case("1.2.3", False, "hubhost", None, None)


def resolve(text: str, inputs: Inputs = INPUTS) -> Case:
    return strata._resolve(text, inputs, ALIASES)


def test_a_complete_form_is_primary():
    case = resolve(GOOD)

    assert case == GOOD_CASE
    assert (case.minor, case.stratum) == ("1.2", Stratum.PRIMARY)


def test_only_the_form_fields_are_read():
    elsewhere = "1.3.0 on LabHost (.com or self-hosted)"

    assert resolve(body(other=elsewhere)) == GOOD_CASE
    moved = resolve(body("1.3.0", "LabHost (.com or self-hosted)"))
    assert (moved.version, moved.platform) == ("1.3.0", "labhost")


AXES = [(VERSION, "version"), (PLATFORM, "platform")]


@pytest.mark.parametrize(("label", "axis"), AXES)
def test_a_missing_or_renamed_heading_makes_that_axis_unknown(label, axis):
    case = resolve(GOOD.replace(f"### {label}", "### A renamed field"))

    assert getattr(case, axis) is None
    assert getattr(case, f"{axis}_cause") == Cause.HEADING_MISSING
    assert case == GOOD_CASE._replace(**{axis: None, f"{axis}_cause": Cause.HEADING_MISSING})


@pytest.mark.parametrize(("label", "axis"), AXES)
@pytest.mark.parametrize("repeat", ["### {}", "```\n### {}\n```"], ids=["plain", "fenced"])
def test_a_repeated_heading_makes_that_axis_unknown(label, axis, repeat):
    case = resolve(body(other=repeat.format(label)))

    assert case == GOOD_CASE._replace(**{axis: None, f"{axis}_cause": Cause.HEADING_REPEATED})


@pytest.mark.parametrize(
    ("line", "found"),
    [
        (f"## {VERSION}", False),
        (f"### {VERSION.lower()}", False),
        (f"### {VERSION} (required)", False),
        (f" ### {VERSION}", False),
        (f"### {VERSION}   ", True),  # trailing spaces only
        (f"### {VERSION}\t", False),
        (f"### {VERSION}  \t", False),
        (f"### {VERSION}\u00a0", False),
        (f"### {VERSION}\u3000", False),
    ],
)
def test_a_heading_must_match_exactly(line, found):
    case = resolve(GOOD.replace(f"### {VERSION}", line))

    assert case.version_cause == (None if found else Cause.HEADING_MISSING)


def test_the_field_ends_at_the_next_heading_even_if_renamed():
    text = f"### {VERSION}\n\n1.2.3\n\n### Logs\n\n1.3.0\n"

    assert resolve(text).version == "1.2.3"
    assert resolve(text.replace("### Logs", "Logs")).version_cause == Cause.CONFLICTING  # control


@pytest.mark.parametrize("newline", ["\r\n", "\r"])
def test_every_line_ending_gives_the_same_case(newline):
    assert resolve(GOOD.replace("\n", newline)) == resolve(GOOD) == GOOD_CASE


@pytest.mark.parametrize("separator", ["\u2028", "\x0c"])
def test_a_unicode_line_separator_does_not_start_a_heading(separator):
    assert resolve(body(other=f"note{separator}### {VERSION}")) == GOOD_CASE
    control = resolve(body(other=f"note\n### {VERSION}"))
    assert control.version_cause == Cause.HEADING_REPEATED


NOT_STATED, CONFLICTING, NO_TAG = Cause.NOT_STATED, Cause.CONFLICTING, Cause.NO_RELEASE_TAG


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        ("1.2.3", "1.2.3"),
        ("v1.2.3", "1.2.3"),
        ("V1.2.3", "1.2.3"),
        ("`1.2.3`", "1.2.3"),
        ("I run 1.2.3.", "1.2.3"),
        ("img:1.2.3", "1.2.3"),
        ("@1.2.3", "1.2.3"),
        ("1.2.3@sha256:abc", "1.2.3"),
        ("https://example.invalid/releases/tag/1.2.3", "1.2.3"),
        ("1.2.3 and 1.2.3", "1.2.3"),
        ("1.2.3-full (1.2.3)", "1.2.3"),
        ("1.2.3 (was 1.2.4)", CONFLICTING),
        ("1.2.3, 1.3.0", CONFLICTING),
        ("upgraded from 42.0.0 to 43.2.1-full", CONFLICTING),
        ("43.2.1 -43.3.0", CONFLICTING),
        ("43.2.1...43.3.0", CONFLICTING),
        ("1.2.4-next.1, before that 1.2.3", CONFLICTING),
        ("1.2.3 9.9.9", CONFLICTING),  # though one has no tag
        ("1.2.3-full 1.2.4-full", CONFLICTING),  # though neither is usable
        ("01.2.3 and 2026.05.31", CONFLICTING),
        ("\u00e91.2.3", NOT_STATED),  # any letter or digit joins, not only ASCII
        ("1.2.3\u00e9", NOT_STATED),
        ("\u72481.2.3", NOT_STATED),  # a CJK letter
        ("1.2.3\u7248", NOT_STATED),
        ("\uff141.2.3", NOT_STATED),  # a fullwidth digit
        ("1.2.3\u0664", NOT_STATED),  # an Arabic-Indic digit
        ("1.2.3--beta", NOT_STATED),  # a run of joiners still joins
        ("1.2.3-_rc", NOT_STATED),
        ("1.2.3.-x", NOT_STATED),
        ("1.2.3+-b1", NOT_STATED),
        ("1.2.3...", "1.2.3"),  # punctuation with nothing joined after it
        ("1.2.3... then it broke", "1.2.3"),
        ("1.2.3- ", "1.2.3"),
        ("**1.2.3**", "1.2.3"),
        ("(1.2.3)", "1.2.3"),
        ("1.2.3\u3002", "1.2.3"),  # an ideographic full stop
        ("\u7248\u672c 1.2.3 \u7248", "1.2.3"),
        ("1.2.3 on 10.0.0.1", "1.2.3"),  # a longer dotted number is not a three-part number
        ("1.2.3 on 10.0.10.12", "1.2.3"),  # nor through a shorter last group
        ("1.2.3 on 192.168.1.1", "1.2.3"),  # nor from inside its first group
        ("10.0.0.1, then 1.2.3", "1.2.3"),
        ("1.2.3, now 1.2.4.", CONFLICTING),  # a full stop does not make a number longer
        ("1.2.3 (2026.05.31)", CONFLICTING),  # a dotted date counts, leading zeros and all
        ("1.2.3-next.1", NOT_STATED),
        ("1.2.3-full", NOT_STATED),
        ("1.2.3+b1", NOT_STATED),
        ("1.2.3rc1", NOT_STATED),
        ("renovate-1.2.3", NOT_STATED),
        ("v.1.2.3", NOT_STATED),
        ("version1.2.3", NOT_STATED),
        ("_1.2.3_", "1.2.3"),  # nothing on the far side, so nothing is joined
        ("__1.2.3__", "1.2.3"),
        ("_v1.2.3_", "1.2.3"),
        ("1.2.3_", "1.2.3"),
        ("-1.2.3", "1.2.3"),
        ("+1.2.3", "1.2.3"),
        (".1.2.3", "1.2.3"),
        ("...1.2.3", "1.2.3"),
        ("foo_1.2.3", NOT_STATED),  # text on the far side joins
        ("x--1.2.3", NOT_STATED),
        ("a+1.2.3", NOT_STATED),
        ("1.2.3_x", NOT_STATED),
        ("_1.2.3-beta_", NOT_STATED),
        (".10.0.0.1", NOT_STATED),
        ("1.2.3~rc1", "1.2.3"),  # the closed list of joiners: not a tilde
        ("1.2.3\u2011beta", "1.2.3"),  # nor a look-alike hyphen
        ("", NOT_STATED),
        ("_No response_", NOT_STATED),
        ("latest", NOT_STATED),
        ("1.2", NOT_STATED),
        ("1.2.x", NOT_STATED),
        ("10.0.0.1", NOT_STATED),
        ("01.2.3", NOT_STATED),
        ("\uff11.\uff12.\uff13", NOT_STATED),  # fullwidth digits
        ("9.9.9", NO_TAG),
        pytest.param(f"1.{'9' * 5000}.3", NO_TAG, id="huge-component"),
    ],
)
def test_version_from_the_field(field, expected):
    case = resolve(body(version=field))

    if isinstance(expected, Cause):
        assert (case.version, case.minor, case.version_cause) == (None, None, expected)
    else:
        assert (case.version, case.version_cause) == (expected, None)


@pytest.mark.parametrize(
    ("created", "post_cutoff", "stratum"),
    [
        (BEFORE, False, Stratum.PRIMARY),
        (CUTOFF, True, Stratum.POST_CUTOFF_VERSION),
        (datetime(2026, 6, 1, 0, 0, 1, tzinfo=UTC), True, Stratum.POST_CUTOFF_VERSION),
    ],
)
def test_the_cutoff_boundary(created, post_cutoff, stratum):
    case = resolve(GOOD, INPUTS._replace(tags={"1.2.3": created}))

    assert (case.version, case.minor) == ("1.2.3", "1.2")
    assert (case.post_cutoff, case.stratum) == (post_cutoff, stratum)


@pytest.mark.parametrize(
    ("field", "platform"),
    [
        ("HubHost.com", "hubhost"),
        ("HubHost Enterprise Server", "hubhost"),
        ("Other (please specify)", None),
        ("", None),
        ("_No response_", None),
        ("UnlistedHost", None),
        ("hubhost", None),  # a bare module name is not an option
        ("HubHost.com\nand a second line", None),
    ],
)
def test_platform_from_the_field(field, platform):
    case = resolve(body(platform=field))

    assert case.platform == platform
    assert case.platform_cause == (None if platform else Cause.NOT_STATED)


@pytest.mark.parametrize(
    ("version", "platform", "stratum"),
    [
        ("1.2.3", "HubHost.com", Stratum.PRIMARY),
        ("1.2.3", "", Stratum.PLATFORM_UNKNOWN),
        ("", "HubHost.com", Stratum.VERSION_UNKNOWN),
        ("", "", Stratum.VERSION_UNKNOWN),
        ("2.0.0", "HubHost.com", Stratum.POST_CUTOFF_VERSION),
        ("2.0.0", "", Stratum.PLATFORM_UNKNOWN),
    ],
)
def test_stratum_precedence(version, platform, stratum):
    case = resolve(body(version, platform))

    assert case.stratum == stratum
    assert (case.version_cause is None) == bool(version)  # both axes are kept
    assert (case.platform_cause is None) == bool(platform)


def test_every_case_gets_one_stratum_in_order():
    bodies = [GOOD, body(version=""), body(platform=""), body(version="2.0.0"), GOOD]

    cases = stratify(bodies, INPUTS, ALIASES)

    assert [c.stratum for c in cases] == [
        Stratum.PRIMARY,
        Stratum.VERSION_UNKNOWN,
        Stratum.PLATFORM_UNKNOWN,
        Stratum.POST_CUTOFF_VERSION,
        Stratum.PRIMARY,
    ]


@pytest.mark.parametrize(
    ("label", "detail"),
    [
        (VERSION, Detail.VERSION_HEADING_UNMATCHED),
        (PLATFORM, Detail.PLATFORM_HEADING_UNMATCHED),
    ],
)
def test_a_heading_found_in_no_body_aborts(label, detail):
    renamed = GOOD.replace(f"### {label}", "### A renamed field")

    with pytest.raises(Aborted) as info:
        stratify([renamed, renamed], INPUTS, ALIASES)

    assert (info.value.reason, info.value.detail) == (Reason.FORM_HEADING_UNMATCHED, detail)
    assert len(stratify([renamed, GOOD], INPUTS, ALIASES)) == 2  # the control: one body matches
    repeated = body(other=f"### {label}")  # found, though unusable
    assert len(stratify([repeated], INPUTS, ALIASES)) == 1


def test_an_empty_batch_gives_no_cases():
    assert stratify([], INPUTS, ALIASES) == []


LEAKY = [
    body(f"{SENTINEL} 1.2.3", "HubHost.com", SENTINEL),
    body(f"{SENTINEL} 2.0.0", SENTINEL, SENTINEL),
    body(SENTINEL, SENTINEL, SENTINEL),
    body(f"{SENTINEL} 1.2.3 1.3.0", SENTINEL, SENTINEL),
    body(f"{SENTINEL} 9.9.9", SENTINEL, SENTINEL),
    body(SENTINEL, SENTINEL, f"{SENTINEL}\n### {VERSION}\n### {PLATFORM}"),
    body(SENTINEL, SENTINEL, SENTINEL).replace(f"### {VERSION}", f"### {SENTINEL}"),
]


def test_no_field_text_leaks(capsys, caplog):
    cases = stratify(LEAKY, INPUTS, ALIASES)
    with pytest.raises(Aborted) as info:
        stratify([SENTINEL], INPUTS, ALIASES)

    assert {c.version_cause for c in cases} == {None, *Cause}  # every cause was reached
    assert_no_sentinel(SENTINEL, exc=info.value, capsys=capsys, caplog=caplog)
    assert SENTINEL not in repr(cases)
    assert "9.9.9" not in repr(cases)  # a number with no tag is text, not a version
    with pytest.raises(AssertionError):  # the control: a planted leak is seen
        assert_no_sentinel(SENTINEL, exc=ValueError(SENTINEL))


def _outputs(source: str) -> set[str]:
    """Names through which a module could print, log or write."""
    tree = ast.parse(source)
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    return names & {"print", "open", "logging", "sys", "warnings"}


def test_the_module_prints_nothing():
    assert _outputs(Path(strata.__file__).read_text(encoding="utf-8")) == set()
    assert _outputs("import logging\nprint(open('x'))") == {"logging", "print", "open"}  # control


def document(**changes) -> dict:
    return {
        "extracted_at": "2026-12-25T10:00:00Z",
        "gh_version": "2.99.0",
        "specwalk_commit": "a" * 40,
        "corpus_sha": PINNED_SHA,
        "form": FORM,
        "headings": {"version": VERSION, "platform": PLATFORM},
        "release_tags": {"1.2.3": "2026-05-31T23:59:59Z", "2.0.0": "2026-06-01T00:00:00Z"},
    } | changes


def test_read_inputs_accepts_a_good_document():
    assert read_inputs(json.dumps(document()).encode()) == Inputs(
        VERSION, PLATFORM, {"1.2.3": BEFORE, "2.0.0": CUTOFF}
    )


def test_extraction_at_the_earliest_allowed_time_is_accepted():
    read_inputs(json.dumps(document(extracted_at="2026-12-05T00:00:00+00:00")).encode())


def refused_inputs(data: bytes) -> Aborted:
    with pytest.raises(Aborted) as info:
        read_inputs(data)
    assert info.value.reason == Reason.VERSION_INPUTS_INVALID
    assert info.value.__context__ is None
    assert_no_sentinel(SENTINEL, exc=info.value)
    return info.value


# A valid document with one tag planted twice: only the repeat can abort it.
REPEATED_TAG = (
    json.dumps(document(gh_version=SENTINEL))
    .replace('"release_tags": {', '"release_tags": {"1.2.3": "2026-06-01T00:00:00Z", ')
    .encode()
)


def test_the_planted_tag_is_only_a_repeat():
    assert REPEATED_TAG.count(b'"1.2.3"') == 2
    assert json.loads(REPEATED_TAG) == document(gh_version=SENTINEL)


@pytest.mark.parametrize(
    "data",
    [
        f"{{{SENTINEL}".encode(),
        REPEATED_TAG,
        b"\xff\xfe\x00",
        b"[" * 100_000,
        b"[]",
    ],
    ids=["not-json", "duplicate-key", "not-utf8", "too-deep", "not-an-object"],
)
def test_read_inputs_aborts_on_bytes_it_cannot_parse(data):
    assert refused_inputs(data).detail == Detail.VERSION_INPUTS_MALFORMED


def _tags(name: str, value: object) -> dict:
    return {"release_tags": document()["release_tags"] | {name: value}}


def _headings(**changes) -> dict:
    return {"headings": document()["headings"] | changes}


TIME = "2026-05-01T00:00:00Z"
DEFECTS = {
    Detail.VERSION_INPUTS_MALFORMED: {
        "extra-key": {SENTINEL: 1},
        "gh-version-not-text": {"gh_version": 2},
        "commit-empty": {"specwalk_commit": ""},
        "extracted-at-not-text": {"extracted_at": 1},
        "extracted-at-naive": {"extracted_at": "2026-12-25T10:00:00"},
        "extracted-at-not-utc": {"extracted_at": "2026-12-25T10:00:00+01:00"},
        "extracted-at-too-early": {"extracted_at": "2026-12-04T23:59:59Z"},
        "wrong-form": {"form": SENTINEL},
    },
    Detail.VERSION_INPUTS_CORPUS_DIFFERS: {"corpus": {"corpus_sha": "0" * 40}},
    Detail.FORM_HEADINGS_INVALID: {
        "not-an-object": {"headings": [VERSION, PLATFORM]},
        "missing": {"headings": {"version": VERSION}},
        "extra": _headings(**{SENTINEL: "x"}),
        "not-text": _headings(version=1),
        "empty": _headings(version=""),
        "padded": _headings(platform=f" {PLATFORM}"),
        "multi-line": _headings(version="Which\nbot?"),
        "carriage-return": _headings(version="Which\rbot?"),
        "equal": _headings(version=PLATFORM),
    },
    Detail.RELEASE_TAGS_INVALID: {
        "not-an-object": {"release_tags": ["1.2.3"]},
        "empty": {"release_tags": {}},
        "v-prefix": _tags("v1.2.3", TIME),
        "prerelease": _tags("1.2.3-next.1", TIME),
        "trailing-newline": _tags("1.2.4\n", TIME),
        "naive": _tags("1.2.4", "2026-05-01T00:00:00"),
        "not-utc": _tags("1.2.4", "2026-05-01T00:00:00+01:00"),
        "not-text": _tags("1.2.4", 1),
    },
    Detail.RELEASE_TAGS_ONE_SIDED: {
        "all-before": {"release_tags": {"1.2.3": "2026-05-31T23:59:59Z"}},
        "all-after": {"release_tags": {"2.0.0": "2026-06-01T00:00:00Z"}},
    },
}


@pytest.mark.parametrize(
    ("changes", "detail"),
    [
        pytest.param(changes, detail, id=f"{detail.value}-{name}")
        for detail, rows in DEFECTS.items()
        for name, changes in rows.items()
    ],
)
def test_read_inputs_aborts_on_each_defect(changes, detail):
    assert refused_inputs(json.dumps(document(**changes)).encode()).detail == detail


@pytest.mark.parametrize("key", list(document()))
def test_read_inputs_aborts_on_each_missing_key(key):
    doc = document()
    del doc[key]

    assert refused_inputs(json.dumps(doc).encode()).detail == Detail.VERSION_INPUTS_MALFORMED
