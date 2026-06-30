"""
Content hashing of photo files.

The hash is the file's identity throughout photo-ferry: the ledger is keyed by it,
and every copy is verified by comparing both sides' hashes before the source is
deleted. Defaults to stdlib `blake2b` — fast, keyless, zero dependencies. The
BLAKE3-vs-`blake2b` call from `pape-docs/0003` stays open; `DEFAULT_ALGO` is the
single swap point, and the ledger records which algo produced each digest so a
later switch leaves old rows verifiable.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

DEFAULT_ALGO = "blake2b"
"""Hash algorithm name (a `hashlib` constructor name). The one place to change to swap algorithms."""


def hash_file(path: Path, *, algo: str = DEFAULT_ALGO) -> str:
    """
    Return the hex digest of a file's full contents, read in a single streaming pass.

    `algo` is any name `hashlib.file_digest` accepts (a `hashlib` constructor),
    defaulting to `DEFAULT_ALGO`.
    """
    with path.open("rb") as f:
        return hashlib.file_digest(f, algo).hexdigest()
