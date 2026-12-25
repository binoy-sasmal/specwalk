"""The sample-size gates (pre-registration section 8; #174). Pure functions: no I/O, no clock.

A minimum judged on complete data refuses; incomplete input aborts (ADR 0068). Counting is separate
from judging, so a development caller can record the count before the refusal.
"""

from collections.abc import Sequence

from specwalk.attempts import Aborted, Detail, Reason, Refused
from specwalk.grouping import Group, representative

DEVELOPMENT_MINIMUM = 40
JUDGEABILITY_SAMPLE = 20
JUDGEABLE_MINIMUM = 10
HOLDOUT_MINIMUM = 25


def primary_groups(kept: Sequence[Group], out: Sequence[Group], cases: int) -> int:
    """How many of the `kept` groups are primary: those whose representative is.

    `kept` and `out` (quarantined or removed) are every group of one side. `cases` is that side's
    size from an independent source (the text manifest's counts), never the length of the input."""
    groups = [*kept, *out]
    ids = [m.id for g in groups for m in g]
    if not (all(groups) and len(ids) == cases == len(set(ids))):
        raise Aborted(Reason.GATE_INPUT_INVALID, Detail.GATE_CASES_DIFFER)
    return sum(representative(g).primary for g in kept)


def require_development_minimum(primary: int) -> None:
    if primary < DEVELOPMENT_MINIMUM:
        raise Refused(Reason.DEVELOPMENT_MINIMUM_NOT_MET)


def require_judgeability(judgeable: Sequence[bool]) -> None:
    """Takes all 20 judgements, even when 10 are already judgeable."""
    if len(judgeable) != JUDGEABILITY_SAMPLE or not all(type(j) is bool for j in judgeable):
        raise Aborted(Reason.GATE_INPUT_INVALID, Detail.JUDGEMENTS_INVALID)
    if sum(judgeable) < JUDGEABLE_MINIMUM:
        raise Refused(Reason.JUDGEABILITY_GATE_NOT_MET)


def require_holdout_minimum(primary: int) -> None:
    """No count is recorded: before labels are locked, section 9 allows only pass or fail."""
    if primary < HOLDOUT_MINIMUM:
        raise Refused(Reason.HOLDOUT_MINIMUM_NOT_MET)
