"""Duplicate-tuning scoring and draw (pre-registration section 7.5, 7.9 and the section 16 row of
2026-12-10; ADR 0049, #120). Pure functions: no I/O, no clock, no built-in `hash()`.

Both measures see the same normalised text: the question's title and body, never an answer.
"""

import hashlib
import itertools
import math
import unicodedata
from collections import Counter
from collections.abc import Sequence
from functools import lru_cache
from typing import NamedTuple

from specwalk.attempts import Aborted, Reason, Refused

NORMALISATION = "nfkc-lower-ws1-v1"
PRIME = 2**61 - 1
PERMUTATIONS = 128
SHINGLE_WORDS = 3
MINHASH_PARAMS = {
    "shingle_words": SHINGLE_WORDS,
    "permutations": PERMUTATIONS,
    "prime": PRIME,
    "shingle_hash": "sha256-first-8-bytes-big-endian",
    "coefficients": "sha256(seed|minhash|i): a=1+x mod (p-1), b=y mod p, x,y = bytes 0-8, 8-16",
}
PER_QUINTILE = 20
DRAWN = 5 * PER_QUINTILE


class Thresholds(NamedTuple):
    """The two stage B values (section 7.10). No default: the caller states them."""

    minhash: float
    cosine: float


def similar(minhash: float, cosine_: float, thresholds: Thresholds) -> bool:
    """Either measure at or above its threshold, all four values rounded to 6 places (#173). The
    thresholds are rounded too: a 0.05 grid gives 0.8500000000000001 for 0.85."""
    return round(minhash, 6) >= round(thresholds.minhash, 6) or round(cosine_, 6) >= round(
        thresholds.cosine, 6
    )


def question_text(record: dict) -> str:
    """Title, a blank line, then the body; the answer and replies are never read."""
    question = record["question"]
    return question["title"] + "\n\n" + question["body"]


def normalise(text: str) -> str:
    """NFKC, lowercase, every whitespace run one space, stripped. Code fences stay as they are."""
    return " ".join(unicodedata.normalize("NFKC", text).lower().split())


def shingles(normalised: str) -> set[str]:
    """Word 3-shingles joined by one space; fewer than 3 words is one shingle."""
    words = normalised.split()
    if not words:
        raise Aborted(Reason.TUNING_RECORD_INVALID)
    if len(words) < SHINGLE_WORDS:
        return {" ".join(words)}
    return {" ".join(words[i : i + SHINGLE_WORDS]) for i in range(len(words) - SHINGLE_WORDS + 1)}


def _int8(data: bytes) -> int:
    return int.from_bytes(data, "big")


@lru_cache(maxsize=4)
def _coefficients(seed: str) -> tuple[tuple[int, int], ...]:
    out = []
    for i in range(PERMUTATIONS):
        d = hashlib.sha256(f"{seed}|minhash|{i}".encode()).digest()
        out.append((1 + _int8(d[0:8]) % (PRIME - 1), _int8(d[8:16]) % PRIME))
    return tuple(out)


def signature(seed: str, normalised: str) -> tuple[int, ...]:
    hashes = [_int8(hashlib.sha256(s.encode()).digest()[:8]) for s in shingles(normalised)]
    return tuple(min((a * h + b) % PRIME for h in hashes) for a, b in _coefficients(seed))


def minhash_similarity(u: Sequence[int], v: Sequence[int]) -> float:
    return sum(x == y for x, y in zip(u, v, strict=True)) / PERMUTATIONS


def norm(v: Sequence[float]) -> float:
    total = 0.0
    for x in v:
        total += x * x
    return math.sqrt(total)


def cosine(
    u: Sequence[float], v: Sequence[float], nu: float | None = None, nv: float | None = None
) -> float:
    """Float64, a sequential sum, explicit norms (pass them when known). A zero norm aborts."""
    nu, nv = norm(u) if nu is None else nu, norm(v) if nv is None else nv
    if nu == 0.0 or nv == 0.0:
        raise Aborted(Reason.TUNING_EMBEDDING_INVALID)
    dot = 0.0
    for x, y in zip(u, v, strict=True):
        dot += x * y
    return dot / (nu * nv)


def pairs(ids: Sequence[str]) -> list[tuple[str, str]]:
    """Unordered pairs, the first ID before the second by code point."""
    return list(itertools.combinations(sorted(ids), 2))


def score(minhash: float, cosine_: float) -> float:
    """The larger of the two measures, rounded to 6 places (`round`: ties to even, exact binary)."""
    return round(max(minhash, cosine_), 6)


def quintile(rank: int, n: int) -> int:
    return 5 * rank // n


def _hash(seed: str, a: str, b: str) -> str:
    return hashlib.sha256(f"{seed}|{a}|{b}".encode()).hexdigest()


def ranked(scored: Sequence[dict]) -> list[dict]:
    """Each pair with its `score` and `quintile`, ascending by (score, A, B)."""
    rows = sorted(
        (
            {**p, "score": score(p["minhash"], p["cosine"])}
            for p in scored  # a, b, minhash, cosine
        ),
        key=lambda p: (p["score"], p["a"], p["b"]),
    )
    return [{**p, "quintile": quintile(r, len(rows))} for r, p in enumerate(rows)]


def draw(scored: Sequence[dict], seed: str) -> list[dict]:
    """20 pairs per score quintile, the first by hash within it; in draw order. Refuses when a
    quintile holds fewer than 20 (section 16 row of 2026-12-10)."""
    rows = ranked(scored)
    by_quintile: list[list[dict]] = [[], [], [], [], []]
    for p in rows:
        by_quintile[p["quintile"]].append(p)
    if any(len(q) < PER_QUINTILE for q in by_quintile):
        raise Refused(Reason.TUNING_PAIRS_INSUFFICIENT)
    return [
        p
        for q in by_quintile
        for p in sorted(q, key=lambda p: _hash(seed, p["a"], p["b"]))[:PER_QUINTILE]
    ]


def label_order(drawn: Sequence[dict], seed: str) -> list[dict]:
    """The order the author sees: by hash over all pairs, so it reveals no quintile."""
    return sorted(drawn, key=lambda p: _hash(seed, p["a"], p["b"]))


def quintile_counts(drawn: Sequence[dict]) -> Counter:
    return Counter(p["quintile"] for p in drawn)


def shown(text: str) -> str:
    """Text for the labelling view: Cc, Cf, Zl and Zp characters become `\\uXXXX`, but not LF or
    tab, so nothing in it can move the cursor or hide text."""
    out = []
    for ch in text:
        if ch not in "\n\t" and unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp"):
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
        else:
            out.append(ch)
    return "".join(out)
