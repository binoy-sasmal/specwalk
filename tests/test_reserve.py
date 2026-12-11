"""The P1a reserve (pre-registration section 7.2 and its section 16 row of 2026-12-10).

Synthetic IDs only. The expected values are computed here with hashlib from the row's wording.
"""

import hashlib
import json

import pytest
from conftest import assert_no_sentinel
from test_stage_a import clock

from specwalk import reserve
from specwalk.attempts import Command, attempt
from specwalk.corpus import PINNED_SHA

SEED = "36081b4e1b6c4f23"  # sha256("renovate-prereg-v2|" + PINNED_SHA)[:16], computed once by hand
RESERVED, POOL, POOL_ALT = "D_kwDOtest20", "D_kwDOtest0", "D_kwDOtest3"


def reading(seed: str, node_id: str) -> int:
    """The row's wording: SHA-256 of seed followed directly by the ID, as an unsigned big-endian
    integer."""
    return int.from_bytes(hashlib.sha256((seed + node_id).encode("utf-8")).digest(), "big")


def test_seed_matches_the_quoted_formula():
    expected = hashlib.sha256(("renovate-prereg-v2|" + PINNED_SHA).encode("utf-8")).hexdigest()[:16]
    assert reserve.seed(PINNED_SHA) == expected == SEED


@pytest.mark.parametrize("node_id", [RESERVED, POOL, POOL_ALT])
def test_is_reserved_matches_int_of_hexdigest_mod_5(node_id):
    expected = int(hashlib.sha256((SEED + node_id).encode()).hexdigest(), 16) % 5 == 0
    assert reserve.is_reserved(SEED, node_id) is expected is (reading(SEED, node_id) % 5 == 0)


def test_the_vectors_include_one_reserved_and_one_not():
    assert reserve.is_reserved(SEED, RESERVED) and not reserve.is_reserved(SEED, POOL)


def test_a_wrong_reading_of_the_formula_flips_a_vector():
    """Negative controls: each wrong reading disagrees with the formula on at least one vector.

    Byte order is not one of them: 256 is 1 modulo 5, so a little-endian reading gives the same
    residue for every digest. The row's wording fixes big-endian anyway.
    """
    vectors = [RESERVED, POOL, POOL_ALT]
    right = [reserve.is_reserved(SEED, v) for v in vectors]

    def little(v):
        digest = hashlib.sha256((SEED + v).encode()).digest()
        return int.from_bytes(digest, "little") % 5 == 0

    assert [little(v) for v in vectors] == right  # indistinguishable, so no control here
    no_pipe = hashlib.sha256(("renovate-prereg-v2" + PINNED_SHA).encode()).hexdigest()[:16]
    long_seed = hashlib.sha256(("renovate-prereg-v2|" + PINNED_SHA).encode()).hexdigest()[:17]
    short_seed = hashlib.sha256(("renovate-prereg-v2|" + PINNED_SHA).encode()).hexdigest()[:15]
    for wrong in (no_pipe, long_seed, short_seed):
        assert [reading(wrong, v) % 5 == 0 for v in vectors] != right
    reversed_order = [
        int.from_bytes(hashlib.sha256((v + SEED).encode()).digest(), "big") % 5 == 0
        for v in vectors
    ]
    assert reversed_order != right  # the ID must follow the seed
    first_eight = [
        int.from_bytes(hashlib.sha256((SEED + v).encode()).digest()[:8], "big") % 5 == 0
        for v in vectors
    ]
    assert first_eight != right  # a digest truncated before reading is another formula


@pytest.mark.parametrize("node_id", ["MDEwOkRpc2N1c3Npb24x", "", "DC_x", "D_", "d_x"])
def test_a_non_discussion_id_is_an_internal_assertion(node_id):
    with pytest.raises(ValueError, match="^not a next-format discussion ID$") as info:
        reserve.is_reserved(SEED, node_id)
    assert node_id not in str(info.value) or node_id == ""


def test_a_planted_bad_id_is_logged_as_unexpected_error_and_never_shown(tmp_path):
    """Not end to end: `text._rebuilt` already rejects a non-`D_` ID as `metadata_node_invalid`
    before the reserve is asked, so the assertion is reached only by a code defect."""
    planted = "SENTINEL-legacy-id"
    log = tmp_path / "attempts.jsonl"
    with pytest.raises(ValueError) as info:
        with attempt(log, clock, Command.COLLECT_TEXT):
            reserve.is_reserved(SEED, planted)
    last = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert (last["outcome"], last["reason"]) == ("aborted", "unexpected_error")
    assert_no_sentinel(planted, exc=info.value, folder=tmp_path)


def test_about_a_fifth_of_10000_invented_ids_are_reserved():
    count = sum(reserve.is_reserved(SEED, f"D_invented{i}") for i in range(10_000))
    assert 1_800 <= count <= 2_200


@pytest.mark.parametrize(
    "sha", [PINNED_SHA.upper(), PINNED_SHA[:39], PINNED_SHA + "0", "", "z" * 40]
)
def test_an_uppercase_or_short_corpus_sha_is_rejected(sha):
    with pytest.raises(ValueError):
        reserve.seed(sha)


def test_list_sha256_is_sha256_of_code_point_sorted_lf_terminated_ids():
    expected = hashlib.sha256(b"D_B\nD_a\nD_b\n").hexdigest()
    assert reserve.list_sha256(["D_b", "D_B", "D_a"]) == expected
    assert reserve.list_sha256([]) == hashlib.sha256(b"").hexdigest()
    for wrong in (b"D_b\nD_B\nD_a\n", b"D_B\nD_a\nD_b", b"D_B,D_a,D_b", b"D_a\nD_B\nD_b\n"):
        assert hashlib.sha256(wrong).hexdigest() != expected
