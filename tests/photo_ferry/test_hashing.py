"""Tests for `hashing` — streaming content hash of a file."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from photo_ferry import hashing

if TYPE_CHECKING:
    from pathlib import Path


def test_hash_file_matches_hashlib(tmp_path: Path) -> None:
    data = b"a bird in the hand\n" * 1000
    f = tmp_path / "DSC00001.ARW"
    f.write_bytes(data)
    assert hashing.hash_file(f) == hashlib.blake2b(data).hexdigest()


def test_default_algo_is_blake2b() -> None:
    assert hashing.DEFAULT_ALGO == "blake2b"


def test_hash_file_honors_algo_override(tmp_path: Path) -> None:
    data = b"sha256 please"
    f = tmp_path / "DSC00002.ARW"
    f.write_bytes(data)
    assert hashing.hash_file(f, algo="sha256") == hashlib.sha256(data).hexdigest()


def test_empty_file_hashes_to_empty_digest(tmp_path: Path) -> None:
    f = tmp_path / "empty.ARW"
    f.write_bytes(b"")
    assert hashing.hash_file(f) == hashlib.blake2b(b"").hexdigest()
