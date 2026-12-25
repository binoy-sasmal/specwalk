"""Each case's version, platform and stratum from its question body (pre-registration section 6).

The heading, conflict, stratum and release-tag readings are fixed by the pre-registration
section 16 row of 2026-12-25 on this parser (ADR 0063). Pure: no file, network or console use.
No field text leaves it: a case holds only fixed codes, a version that names a release tag and a
listed platform. A holdout caller never prints strata or cause counts before labels are locked
(section 9).
"""

import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import NamedTuple

from specwalk.attempts import Aborted, Detail, Reason
from specwalk.corpus import CUTOFF, PINNED_SHA
from specwalk.listing import _moment
from specwalk.platforms import FORM, _no_repeats, platform_for

_NUM = r"(?:0|[1-9][0-9]*)"
_VERSION = rf"{_NUM}\.{_NUM}\.{_NUM}"
# A number that may be used: not joined to other text (a prerelease or a tag). `.`, `+`, `-` and
# `_` join only with a letter or digit on their far side; the number itself stays ASCII.
_CANDIDATE = re.compile(rf"(?<![\w.+\-])[._+\-]*[vV]?({_VERSION})(?![._+\-]*[^\W_])")
# Any three-part number, joined or not: an excluded one still counts as a conflict. A longer
# dotted number (an IP address) is not a three-part number.
_MENTION = re.compile(r"(?<![0-9])(?<![0-9]\.)[0-9]+\.[0-9]+\.[0-9]+(?!\.?[0-9])")
_LINES = re.compile(r"\r\n|\r|\n")  # not splitlines(): U+2028 and form feed start no line
# The inputs file cannot predate the pre-registration.
_EARLIEST_EXTRACTION = datetime(2026, 12, 5, tzinfo=UTC)
_KEYS = frozenset(
    {
        "extracted_at",
        "gh_version",
        "specwalk_commit",
        "corpus_sha",
        "form",
        "headings",
        "release_tags",
    }
)


class Stratum(StrEnum):
    PRIMARY = "primary"
    VERSION_UNKNOWN = "version_unknown"
    PLATFORM_UNKNOWN = "platform_unknown"
    POST_CUTOFF_VERSION = "post_cutoff_version"


class Cause(StrEnum):
    """Why a version or a platform is unknown."""

    HEADING_MISSING = "heading_missing"
    HEADING_REPEATED = "heading_repeated"
    NOT_STATED = "not_stated"
    CONFLICTING = "conflicting"
    NO_RELEASE_TAG = "no_release_tag"


class Inputs(NamedTuple):
    version_heading: str
    platform_heading: str
    tags: dict[str, datetime]  # "X.Y.Z" -> creation time


class Case(NamedTuple):
    version: str | None  # an existing release tag; kept when post-cutoff
    post_cutoff: bool
    platform: str | None
    version_cause: Cause | None  # set iff version is None
    platform_cause: Cause | None  # set iff platform is None

    @property
    def minor(self) -> str | None:
        return None if self.version is None else self.version.rsplit(".", 1)[0]

    @property
    def stratum(self) -> Stratum:
        if self.version is None:
            return Stratum.VERSION_UNKNOWN
        if self.platform is None:
            return Stratum.PLATFORM_UNKNOWN
        return Stratum.POST_CUTOFF_VERSION if self.post_cutoff else Stratum.PRIMARY


def _utc(value: object) -> datetime | None:
    moment = _moment(value)
    return moment if moment is not None and moment.utcoffset() == timedelta(0) else None


def _invalid(detail: Detail) -> Aborted:
    return Aborted(Reason.VERSION_INPUTS_INVALID, detail)


def read_inputs(data: bytes) -> Inputs:
    """The form headings and release tags from the version-inputs file; other shapes abort."""
    doc = None
    try:
        doc = json.loads(data, object_pairs_hook=_no_repeats)
    except (ValueError, RecursionError):  # raised below, outside the handler (ADR 0057)
        pass
    if not (isinstance(doc, dict) and set(doc) == _KEYS):
        raise _invalid(Detail.VERSION_INPUTS_MALFORMED)
    extracted = _utc(doc["extracted_at"])
    if not (
        extracted is not None
        and extracted >= _EARLIEST_EXTRACTION
        and all(isinstance(doc[k], str) and doc[k] for k in ("gh_version", "specwalk_commit"))
        and doc["form"] == FORM
    ):
        raise _invalid(Detail.VERSION_INPUTS_MALFORMED)
    if doc["corpus_sha"] != PINNED_SHA:
        raise _invalid(Detail.VERSION_INPUTS_CORPUS_DIFFERS)

    headings = doc["headings"]
    if not (
        isinstance(headings, dict)
        and set(headings) == {"version", "platform"}
        and all(
            isinstance(h, str) and h and h == h.strip() and not _LINES.search(h)
            for h in headings.values()
        )
        and headings["version"] != headings["platform"]
    ):
        raise _invalid(Detail.FORM_HEADINGS_INVALID)

    raw = doc["release_tags"]
    if not (isinstance(raw, dict) and raw):
        raise _invalid(Detail.RELEASE_TAGS_INVALID)
    tags = {}
    for name, value in raw.items():
        created = _utc(value)
        if not (re.fullmatch(_VERSION, name) and created is not None):
            raise _invalid(Detail.RELEASE_TAGS_INVALID)
        tags[name] = created
    # A list cut at the cutoff would turn "post-cutoff version" into "version-unknown".
    if not min(tags.values()) < CUTOFF <= max(tags.values()):
        raise _invalid(Detail.RELEASE_TAGS_ONE_SIDED)
    return Inputs(headings["version"], headings["platform"], tags)


def _field(lines: list[str], label: str) -> tuple[str, None] | tuple[None, Cause]:
    """The text under the one `### label` line, up to the next `### ` line."""
    heading = f"### {label}"
    at = [i for i, line in enumerate(lines) if line.rstrip(" ") == heading]
    if len(at) != 1:
        return None, Cause.HEADING_REPEATED if at else Cause.HEADING_MISSING
    rest = lines[at[0] + 1 :]
    end = next((i for i, line in enumerate(rest) if line.startswith("### ")), len(rest))
    return "\n".join(rest[:end]), None


def _version(field: str, tags: dict[str, datetime]) -> tuple[str, None] | tuple[None, Cause]:
    # Versions stay strings: int() would raise on a huge digit run.
    if len(set(_MENTION.findall(field))) > 1:  # judged first, whether or not any is usable
        return None, Cause.CONFLICTING
    first = _CANDIDATE.search(field)
    if first is None:
        return None, Cause.NOT_STATED
    version = first[1]
    return (version, None) if version in tags else (None, Cause.NO_RELEASE_TAG)


def _resolve(body: str, inputs: Inputs, aliases: dict[str, str | None]) -> Case:
    """One question body's case. Private: the heading check of `stratify` needs the batch."""
    lines = _LINES.split(body)
    version, platform = None, None
    text, version_cause = _field(lines, inputs.version_heading)
    if text is not None:
        version, version_cause = _version(text, inputs.tags)
    text, platform_cause = _field(lines, inputs.platform_heading)
    if text is not None:
        platform = platform_for(text, aliases)
        platform_cause = None if platform else Cause.NOT_STATED
    post_cutoff = version is not None and inputs.tags[version] >= CUTOFF
    return Case(version, post_cutoff, platform, version_cause, platform_cause)


def stratify(bodies: Sequence[str], inputs: Inputs, aliases: dict[str, str | None]) -> list[Case]:
    """One case per question body, in order.

    A whole-window call, made once over the full pool: a heading that occurs in no body of the
    batch means the headings are wrong, and aborts, whichever window it is.
    """
    cases = [_resolve(body, inputs, aliases) for body in bodies]
    if cases:
        for causes, detail in (
            ([c.version_cause for c in cases], Detail.VERSION_HEADING_UNMATCHED),
            ([c.platform_cause for c in cases], Detail.PLATFORM_HEADING_UNMATCHED),
        ):
            if all(cause is Cause.HEADING_MISSING for cause in causes):
                raise Aborted(Reason.FORM_HEADING_UNMATCHED, detail)
    return cases
