"""The P1a reserve: which development discussions are held back until P1a (pre-registration
section 7.2; its section 16 row of 2026-12-10 fixes the encoding and the ID form).

Membership depends on the seed and the discussion's node ID alone, so it is fixed before any
text is requested.
"""

import hashlib
import re

from specwalk.collect import _pinned

_SHA = re.compile(r"[0-9a-f]{40}")


def seed(corpus_sha: str) -> str:
    """First 16 lowercase hex characters of SHA-256 of `renovate-prereg-v2|` + the corpus SHA."""
    if not (isinstance(corpus_sha, str) and _SHA.fullmatch(corpus_sha)):
        raise ValueError("corpus SHA must be 40 lowercase hexadecimal characters")
    return hashlib.sha256(f"renovate-prereg-v2|{corpus_sha}".encode()).hexdigest()[:16]


def is_reserved(seed: str, node_id: str) -> bool:
    """SHA-256 of the seed followed directly by the node ID, read as an unsigned big-endian
    integer, is 0 modulo 5."""
    # An internal assertion, not a reason: phase 1's projection already guarantees `D_` IDs, so
    # reaching this is a code defect. The message never carries the ID.
    if not _pinned(node_id, "D_"):
        raise ValueError("not a next-format discussion ID")
    digest = hashlib.sha256((seed + node_id).encode("utf-8")).digest()
    return int.from_bytes(digest, "big") % 5 == 0


def list_sha256(ids: list[str]) -> str:
    """SHA-256 of the IDs sorted by code point, each followed by one LF, as UTF-8 (#104)."""
    return hashlib.sha256("".join(i + "\n" for i in sorted(ids)).encode("utf-8")).hexdigest()
