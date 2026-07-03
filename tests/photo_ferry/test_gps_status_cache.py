"""
Tests for `gps_status_cache` — the mtime-keyed per-shoot GPS-status verdict cache.

Everything here is hermetic: the cache round-trips through a `tmp_path` JSON file and stats real `tmp_path` files, and a spy `compute` stands in for the expensive `exiftool` read so a hit's skip-the-compute contract is directly observable. Staleness is forced deterministically — appending bytes changes `st_size`, `os.utime` bumps `st_mtime_ns` — so no test races the filesystem clock.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

from photo_ferry.gps_status_cache import GpsStatusCache, verdict_for

if TYPE_CHECKING:
    from pathlib import Path

_DATE = "2024-06-24"


class _Compute:
    """A spy `compute` thunk: records how many times it ran and returns a fixed verdict."""

    def __init__(self, *, result: bool) -> None:
        self.result = result
        self.calls = 0

    def __call__(self) -> bool:
        self.calls += 1
        return self.result


def _boom() -> bool:
    """Fail the test if called — proves a cache hit never runs `compute`."""
    msg = "compute must not be called on a cache hit"
    raise AssertionError(msg)


def _photo(tmp_path: Path, name: str, content: bytes = b"raw") -> Path:
    path = tmp_path / name
    path.write_bytes(content)
    return path


# --- open + miss ------------------------------------------------------------


def test_open_absent_file_starts_empty(tmp_path: Path) -> None:
    cache = GpsStatusCache.open(tmp_path / "gps-status.json")
    compute = _Compute(result=True)
    assert verdict_for(_DATE, [_photo(tmp_path, "a.ARW")], cache=cache, compute=compute) is True
    assert compute.calls == 1


def test_verdict_for_miss_persists_to_disk(tmp_path: Path) -> None:
    cache_path = tmp_path / "gps-status.json"
    cache = GpsStatusCache.open(cache_path)
    verdict_for(_DATE, [_photo(tmp_path, "a.ARW")], cache=cache, compute=_Compute(result=True))
    assert cache_path.exists()


# --- hit --------------------------------------------------------------------


def test_verdict_for_hit_skips_compute(tmp_path: Path) -> None:
    cache = GpsStatusCache.open(tmp_path / "gps-status.json")
    photo = _photo(tmp_path, "a.ARW")
    first = verdict_for(_DATE, [photo], cache=cache, compute=_Compute(result=False))
    assert first is False
    # Files untouched → the cached False (which is not None) is served, compute never runs.
    assert verdict_for(_DATE, [photo], cache=cache, compute=_boom) is False


def test_reload_from_disk_hits(tmp_path: Path) -> None:
    cache_path = tmp_path / "gps-status.json"
    photo = _photo(tmp_path, "a.ARW")
    first = GpsStatusCache.open(cache_path)
    verdict_for(_DATE, [photo], cache=first, compute=_Compute(result=True))
    reopened = GpsStatusCache.open(cache_path)
    assert verdict_for(_DATE, [photo], cache=reopened, compute=_boom) is True


# --- staleness --------------------------------------------------------------


def test_stale_signature_on_size_change_recomputes(tmp_path: Path) -> None:
    cache = GpsStatusCache.open(tmp_path / "gps-status.json")
    photo = _photo(tmp_path, "a.ARW", b"raw")
    verdict_for(_DATE, [photo], cache=cache, compute=_Compute(result=True))
    photo.write_bytes(b"raw-with-gps-appended")  # a backfill adds bytes → st_size changes
    recompute = _Compute(result=False)
    assert verdict_for(_DATE, [photo], cache=cache, compute=recompute) is False
    assert recompute.calls == 1


def test_stale_signature_on_mtime_change_recomputes(tmp_path: Path) -> None:
    cache = GpsStatusCache.open(tmp_path / "gps-status.json")
    photo = _photo(tmp_path, "a.ARW", b"raw")
    verdict_for(_DATE, [photo], cache=cache, compute=_Compute(result=True))
    stat = photo.stat()  # bump mtime a full second, size unchanged
    os.utime(photo, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    recompute = _Compute(result=False)
    assert verdict_for(_DATE, [photo], cache=cache, compute=recompute) is False
    assert recompute.calls == 1


def test_signature_reflects_the_path_set(tmp_path: Path) -> None:
    cache = GpsStatusCache.open(tmp_path / "gps-status.json")
    staging = _photo(tmp_path, "staging.ARW")
    verdict_for(_DATE, [staging], cache=cache, compute=_Compute(result=True))
    brisbane = _photo(tmp_path, "brisbane.ARW")
    recompute = _Compute(result=False)  # same date gains a second copy → new signature
    assert verdict_for(_DATE, [staging, brisbane], cache=cache, compute=recompute) is False
    assert recompute.calls == 1


# --- tolerant load ----------------------------------------------------------


def test_corrupt_file_starts_empty(tmp_path: Path) -> None:
    cache_path = tmp_path / "gps-status.json"
    cache_path.write_text("not json {", encoding="utf-8")
    cache = GpsStatusCache.open(cache_path)
    compute = _Compute(result=True)
    assert verdict_for(_DATE, [_photo(tmp_path, "a.ARW")], cache=cache, compute=compute) is True
    assert compute.calls == 1


def test_stale_version_starts_empty(tmp_path: Path) -> None:
    cache_path = tmp_path / "gps-status.json"
    cache_path.write_text(json.dumps({"version": 999, "entries": {}}), encoding="utf-8")
    cache = GpsStatusCache.open(cache_path)
    compute = _Compute(result=True)
    assert verdict_for(_DATE, [_photo(tmp_path, "a.ARW")], cache=cache, compute=compute) is True
    assert compute.calls == 1
