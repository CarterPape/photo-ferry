"""
The copy → verify-by-hash → retry primitive shared by both pumps.

Intake (card→target) and flush (staging→destination) need the identical inner loop: copy a source onto a destination, verify the copy is byte-for-byte identical by content hash, and retry a few times before giving up. This module is that one thing — the hash-verified transfer *attempt* — with zero knowledge of which disks are involved, the ledger's stages, or what to do on failure. The callers own routing, the ledger, and the isolate-and-flag policy; this just answers "did the copy prove out?".

The verify re-hashes the *source* on every pass — a deliberate fresh integrity read immediately before any delete the caller may do, never waste.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from photo_ferry import hashing, verify

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from photo_ferry.verify import VerifyResult

DEFAULT_MAX_ATTEMPTS = 3


def copy_verify(
    src: Path,
    dst: Path,
    *,
    copy: Callable[[Path, Path], object],
    algo: str = hashing.DEFAULT_ALGO,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> VerifyResult:
    """
    Copy `src`→`dst` and verify by hash, retrying up to `max_attempts`; return the final result.

    Returns the first identical result, or the last (still-diverging) one if every attempt failed. The destination's parent is created as needed. `verify_identical` re-hashes `src` each pass — a deliberate fresh integrity read immediately before any delete the caller may do, not waste.
    """
    result = None
    for _attempt in range(max_attempts):
        dst.parent.mkdir(parents=True, exist_ok=True)
        copy(src, dst)
        result = verify.verify_identical(src, dst, algo=algo)
        if result.identical:
            return result
    if result is None:  # pragma: no cover - max_attempts is always >= 1
        msg = "max_attempts must be at least 1"
        raise ValueError(msg)
    return result
