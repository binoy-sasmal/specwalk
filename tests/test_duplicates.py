"""Duplicate-tuning scoring and draw (#120, ADR 0049). Synthetic data only."""

import hashlib
import os
import subprocess
import sys

import pytest

from specwalk import duplicates
from specwalk.attempts import Aborted, Reason, Refused

SEED = "0123456789abcdef"


def test_normalise_applies_nfkc_lowercase_and_collapses_whitespace():
    assert duplicates.normalise("Ｆｏｏ  BAR\n\n\tﬁx") == "foo bar fix"


def test_normalise_keeps_code_fences_as_markers():
    assert duplicates.normalise("a\n```yaml\nKey: V\n```") == "a ```yaml key: v ```"


def test_question_text_uses_title_and_body_only():
    record = {
        "question": {"title": "T-SENT", "body": "B-SENT"},
        "answer": {"body": "A-SENT"},
        "replies": [{"body": "R-SENT"}],
    }
    text = duplicates.question_text(record)
    assert text == "T-SENT\n\nB-SENT"
    assert "A-SENT" not in text and "R-SENT" not in text


def test_shingles_are_word_trigrams():
    assert duplicates.shingles("a b c d") == {"a b c", "b c d"}
    assert duplicates.shingles("a b") == {"a b"}  # shorter than 3: one shingle
    with pytest.raises(Aborted) as info:
        duplicates.shingles("")
    assert info.value.reason == Reason.TUNING_RECORD_INVALID


def test_signature_is_stable_and_has_128_slots():
    sig = duplicates.signature(SEED, "one two three four")
    assert len(sig) == 128 and sig == duplicates.signature(SEED, "one two three four")
    assert sig != duplicates.signature("f" * 16, "one two three four")
    p = duplicates.PRIME
    d = hashlib.sha256(f"{SEED}|minhash|0".encode()).digest()
    a, b = 1 + int.from_bytes(d[:8], "big") % (p - 1), int.from_bytes(d[8:16], "big") % p
    hs = [
        int.from_bytes(hashlib.sha256(s.encode()).digest()[:8], "big")
        for s in ("one two three", "two three four")
    ]
    assert sig[0] == min((a * h + b) % p for h in hs)  # the definition, spelled out again


def test_signature_ignores_pythonhashseed():
    code = (
        "from specwalk import duplicates as d;"
        f"print(d.signature('{SEED}', 'alpha beta gamma delta')[:3])"
    )
    outs = {
        subprocess.run(
            [sys.executable, "-c", code],
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for seed in ("1", "2")
    }
    assert len(outs) == 1


def test_minhash_identical_is_one_disjoint_is_zero():
    s = duplicates.signature(SEED, "a b c d e f")
    assert duplicates.minhash_similarity(s, s) == 1.0
    t = duplicates.signature(SEED, "u v w x y z")
    assert duplicates.minhash_similarity(s, t) == 0.0


def test_cosine_parallel_orthogonal_and_scaled():
    assert duplicates.cosine([1.0, 0.0], [2.0, 0.0]) == pytest.approx(1.0)
    assert duplicates.cosine([1.0, 0.0], [0.0, 3.0]) == 0.0
    assert duplicates.cosine([1.0, 1.0], [1.0, 0.0]) == pytest.approx(2**-0.5)


def test_cosine_zero_vector_aborts():
    with pytest.raises(Aborted) as info:
        duplicates.cosine([0.0, 0.0], [1.0, 0.0])
    assert info.value.reason == Reason.TUNING_EMBEDDING_INVALID


def test_pairs_are_unordered_with_a_first_by_code_point():
    assert duplicates.pairs(["D_a", "D_B"]) == [("D_B", "D_a")]
    assert len(duplicates.pairs(["D_1", "D_2", "D_3", "D_4"])) == 6


def test_score_is_max_of_both_rounded_to_6_places():
    assert duplicates.score(0.3, 0.7) == 0.7
    assert duplicates.score(0.81234567, 0.5) == 0.812346


def pair(a, b, minhash=0.0, cosine=0.0):
    return {"a": a, "b": b, "minhash": minhash, "cosine": cosine}


def test_rank_tie_after_rounding_breaks_on_a_then_b():
    rows = duplicates.ranked([pair("D_z", "D_zz", 0.1234561), pair("D_a", "D_b", 0.1234564)])
    # raw scores would put D_z first; rounded, both are 0.123456 and the ID decides
    assert [r["a"] for r in rows] == ["D_a", "D_z"]


def test_quintile_is_floor_5r_over_n():
    assert [duplicates.quintile(r, 99) for r in (19, 20, 79, 80)] == [0, 1, 3, 4]


def world(n):
    """n pairs with distinct scores, IDs D_p000.. in score order."""
    return [pair(f"D_p{i:04d}", f"D_q{i:04d}", i / (n + 1)) for i in range(n)]


def test_draw_100_pairs_draws_20_per_quintile():
    drawn = duplicates.draw(world(100), SEED)
    assert len(drawn) == 100
    assert dict(duplicates.quintile_counts(drawn)) == dict.fromkeys(range(5), 20)
    assert [p["quintile"] for p in drawn] == sorted(p["quintile"] for p in drawn)


def test_draw_99_pairs_refuses_tuning_pairs_insufficient():
    with pytest.raises(Refused) as info:
        duplicates.draw(world(99), SEED)  # the last quintile holds 19
    assert info.value.reason == Reason.TUNING_PAIRS_INSUFFICIENT


def test_draw_105_takes_first_20_per_quintile_by_hash():
    scored = world(105)
    drawn = duplicates.draw(scored, SEED)
    assert len(drawn) == 100
    rows = duplicates.ranked(scored)
    for q in range(5):
        members = [p for p in rows if p["quintile"] == q]
        expect = sorted(members, key=lambda p: duplicates._hash(SEED, p["a"], p["b"]))[:20]
        assert [p for p in drawn if p["quintile"] == q] == expect


def test_draw_hash_is_seed_pipe_a_pipe_b():
    expected = hashlib.sha256(b"0123456789abcdef|D_a1|D_a2").hexdigest()
    assert duplicates._hash(SEED, "D_a1", "D_a2") == expected
    wrong = hashlib.sha256(b"0123456789abcdef\\|D_a1\\|D_a2").hexdigest()  # negative control
    assert duplicates._hash(SEED, "D_a1", "D_a2") != wrong


def test_label_order_ignores_quintile():
    drawn = duplicates.draw(world(100), SEED)
    order = duplicates.label_order(drawn, SEED)
    assert sorted(map(id, order)) == sorted(map(id, drawn))
    assert order != drawn
    keys = [duplicates._hash(SEED, p["a"], p["b"]) for p in order]
    assert keys == sorted(keys)


def test_shown_escapes_control_format_and_line_separators_but_not_lf_or_tab():
    out = duplicates.shown("\x1b[2J a\u2028b\u2029c\u202e\n\td")
    assert out == "\\u001b[2J a\\u2028b\\u2029c\\u202e\n\td"


# --- similarity against the thresholds (#173) ---


@pytest.mark.parametrize(
    ("minhash", "cos", "expected"),
    [(0.6, 0.0, True), (0.0, 0.9, True), (0.4, 0.7, False), (64 / 128, 0.0, True),
     (63 / 128, 0.0, False), (0.0, 0.8, True)],
)  # fmt: skip
def test_similar_is_either_measure_at_or_above_its_threshold(minhash, cos, expected):
    assert duplicates.similar(minhash, cos, duplicates.Thresholds(0.5, 0.8)) is expected


def test_similar_rounds_to_6_places():
    thresholds = duplicates.Thresholds(0.85, 0.85)
    assert duplicates.similar(0.8499996, 0.0, thresholds)
    assert duplicates.similar(0.0, 0.8499996, thresholds)
    assert not duplicates.similar(0.8499994, 0.8499994, thresholds)


def test_similar_rounds_the_thresholds_too():
    step = 17 * 0.05  # 0.8500000000000001, as a grid of 0.05 steps gives it
    assert duplicates.similar(0.85, 0.0, duplicates.Thresholds(step, 1.0))
    assert duplicates.similar(0.0, 0.85, duplicates.Thresholds(1.0, step))


def test_equal_normalised_text_is_similar_at_the_strictest_threshold():
    strictest = duplicates.Thresholds(1.0, 1.0)

    def minhash(a: str, b: str) -> float:
        u, v = (duplicates.signature(SEED, duplicates.normalise(t)) for t in (a, b))
        return duplicates.minhash_similarity(u, v)

    assert duplicates.similar(minhash("One two  THREE four", "one two three\nfour"), 0.0, strictest)
    assert not duplicates.similar(
        minhash("one two three four", "one two three five"), 0.0, strictest
    )
