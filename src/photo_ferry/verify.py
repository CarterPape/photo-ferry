"""
Verify that a copy is byte-for-byte identical to its source.

The load-bearing safety invariant (see `pape-docs/0003`): nothing is deleted from
its source until the copy is proven identical by content hash on both sides. This
module is the "are these the same?" primitive both pumps call before any delete;
it knows nothing about deletes, retries, or which file is which — just the compare.

`verify_identical` returns the two diverging hashes, not a bare bool, so the future
anomaly log (`pape-docs/0004`) can record *how* a mismatch failed at zero extra cost.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from photo_ferry import hashing

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class VerifyResult:
    """
    Outcome of a both-sides hash compare.

    `identical` is the answer; `src_hash` and `dst_hash` are the digests that were
    compared, retained so a mismatch can be logged with its diverging hashes.
    """

    identical: bool
    src_hash: str
    dst_hash: str


def verify_identical(src: Path, dst: Path, *, algo: str = hashing.DEFAULT_ALGO) -> VerifyResult:
    """
    Hash both files and report whether they are byte-for-byte identical.

    Both sides are hashed with the same `algo` (default `hashing.DEFAULT_ALGO`).
    """
    src_hash = hashing.hash_file(src, algo=algo)
    dst_hash = hashing.hash_file(dst, algo=algo)
    return VerifyResult(identical=src_hash == dst_hash, src_hash=src_hash, dst_hash=dst_hash)
