"""Tests for `verify` — both-sides hash compare before any delete."""

from __future__ import annotations

from typing import TYPE_CHECKING

from photo_ferry import verify

if TYPE_CHECKING:
    from pathlib import Path


def test_identical_files_verify(tmp_path: Path) -> None:
    data = b"matching bytes" * 100
    src = tmp_path / "src.ARW"
    dst = tmp_path / "dst.ARW"
    src.write_bytes(data)
    dst.write_bytes(data)

    result = verify.verify_identical(src, dst)

    assert result.identical is True
    assert result.src_hash == result.dst_hash


def test_differing_files_report_diverging_hashes(tmp_path: Path) -> None:
    src = tmp_path / "src.ARW"
    dst = tmp_path / "dst.ARW"
    src.write_bytes(b"the original photo")
    dst.write_bytes(b"the original photX")  # one byte off — a corrupt copy

    result = verify.verify_identical(src, dst)

    assert result.identical is False
    assert result.src_hash != result.dst_hash  # both diverging hashes retained for the anomaly log


def test_verify_honors_algo_override(tmp_path: Path) -> None:
    data = b"same"
    src = tmp_path / "src.ARW"
    dst = tmp_path / "dst.ARW"
    src.write_bytes(data)
    dst.write_bytes(data)

    result = verify.verify_identical(src, dst, algo="sha256")

    assert result.identical is True
