"""Tests for `transfer` — the shared copy → verify-by-hash → retry primitive."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from photo_ferry import transfer

if TYPE_CHECKING:
    from pathlib import Path


class _SpyCopy:
    """A real copy that counts invocations."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, src: Path, dst: Path) -> None:
        self.calls += 1
        shutil.copy2(src, dst)


class _FlakyCopy:
    """Writes wrong bytes for the first `fail_times` calls, then copies correctly."""

    def __init__(self, fail_times: int) -> None:
        self.fail_times = fail_times
        self.calls = 0

    def __call__(self, src: Path, dst: Path) -> None:
        self.calls += 1
        if self.calls <= self.fail_times:
            dst.write_bytes(b"corrupt")
        else:
            shutil.copy2(src, dst)


def _bad_copy(src: Path, dst: Path) -> None:  # noqa: ARG001 - signature must match the copy seam
    dst.write_bytes(b"corrupt")


def _src(tmp_path: Path) -> Path:
    src = tmp_path / "src.ARW"
    src.write_bytes(b"photo-1")
    return src


def test_succeeds_on_first_try(tmp_path: Path) -> None:
    src, spy = _src(tmp_path), _SpyCopy()
    result = transfer.copy_verify(src, tmp_path / "dst.ARW", copy=spy)

    assert result.identical is True
    assert spy.calls == 1


def test_recovers_after_transient_failure(tmp_path: Path) -> None:
    src, flaky = _src(tmp_path), _FlakyCopy(fail_times=1)
    result = transfer.copy_verify(src, tmp_path / "dst.ARW", copy=flaky, max_attempts=3)

    assert result.identical is True
    assert flaky.calls == 2  # failed once, then succeeded


def test_gives_up_after_max_attempts_returning_last_diverging(tmp_path: Path) -> None:
    src = _src(tmp_path)
    result = transfer.copy_verify(src, tmp_path / "dst.ARW", copy=_bad_copy, max_attempts=3)

    assert result.identical is False
    assert result.src_hash != result.dst_hash  # the diverging hashes are reported


def test_creates_absent_destination_parent(tmp_path: Path) -> None:
    src = _src(tmp_path)
    dst = tmp_path / "deep" / "nested" / "dst.ARW"
    result = transfer.copy_verify(src, dst, copy=_SpyCopy())

    assert result.identical is True
    assert dst.read_bytes() == b"photo-1"
