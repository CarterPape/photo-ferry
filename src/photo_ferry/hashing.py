"""
Content hashing of photo files.

The hash is the file's identity throughout photo-ferry: the ledger is keyed by it, and every copy is verified by comparing both sides' hashes before the source is deleted. Defaults to stdlib `blake2b` — fast, keyless, zero dependencies. **BLAKE3 is the intended future** (decided in `pape-docs/0005`), deferred until its throughput on real RAW files justifies a native dependency; note the swap is not only `DEFAULT_ALGO` — `blake3` isn't a `hashlib` constructor name, so `hash_file` would need a small branch to route to the `blake3` package. The ledger records which algo produced each digest so a later switch leaves old rows verifiable without rehashing the archive.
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

    `algo` is any name `hashlib.file_digest` accepts (a `hashlib` constructor), defaulting to `DEFAULT_ALGO`.
    """
    with path.open("rb") as f:
        return hashlib.file_digest(f, algo).hexdigest()
