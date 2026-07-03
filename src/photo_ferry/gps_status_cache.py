"""
Memoize each shoot's "needs a location?" verdict, keyed on its files' stat metadata.

`locations.count_pending_locations` powers guard's "📍 N shoots need locations" banner, and it runs on **every** guard wake. To produce the count it scans every date folder across staging and the whole mounted Brisbane archive, shelling out to real `exiftool` once per folder to read GPS status — minutes of work as the archive grows (the cost smell tracked in `pape-docs/0005`). This cache remembers the per-shoot boolean so an unchanged folder skips the `exiftool` spawn entirely; only genuinely-changed folders pay for a re-read.

**Why a per-file stat signature, not directory mtime.** A location backfill edits photos *in place* (`gps.write_location` uses `exiftool -overwrite_original`). On macOS APFS an in-place content edit does **not** bump the containing directory's mtime, so a directory-mtime key would fail to notice a V→A flip and serve a stale "still needs a location" verdict forever. Instead the key is a digest over each `.ARW`'s own `(path, st_size, st_mtime_ns)`: a backfill bumps the file's mtime *and* size, and adding/removing files changes the set — both invalidate. `stat` is metadata-only (microseconds) against the `exiftool` subprocess it replaces, so even statting every Brisbane file is orders of magnitude cheaper than the status quo.

The cache is **disposable and self-healing**: it's a throwaway JSON file under Application Support (`rm` it to force a full re-scan), a corrupt or stale-version file loads as empty, and any verdict it could theoretically miss self-corrects because the drain (`run_locations`) always re-reads and a real backfill changes bytes → the next count recomputes. It knows nothing about `exif`, `gps`, or the ledger — the caller passes in a `compute` thunk, exactly as `geocode.resolve` takes an injected geocoder. Fully hermetic (no `# pragma: no cover`); `stat` runs against real files, the covered `intake.py` precedent.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

_CACHE_VERSION = 1
"""Bump to invalidate every cached verdict wholesale (an old version loads as empty)."""

_VERSION_KEY = "version"
_ENTRIES_KEY = "entries"
_SIGNATURE_KEY = "signature"
_NEEDS_LOCATION_KEY = "needs_location"


@dataclass(frozen=True)
class _Verdict:
    """One shoot's cached answer: the stat `signature` it was computed against and the boolean."""

    signature: str
    needs_location: bool


def _signature(paths: Iterable[Path]) -> str:
    """
    Digest a shoot's identity from its files' stat metadata alone — no content read.

    Each file contributes `(str(path), st_size, st_mtime_ns)`; the list is sorted (so ordering is irrelevant) and hashed. The full path string is deliberate: a date split across staging and Brisbane, or the same date before vs after Brisbane mounts, must produce different signatures so the verdict is never served across those transitions.
    """
    parts = sorted((str(path), (info := path.stat()).st_size, info.st_mtime_ns) for path in paths)
    return hashlib.blake2b(json.dumps(parts).encode("utf-8")).hexdigest()


class GpsStatusCache:
    """
    A per-shoot GPS-status verdict cache, keyed by capture date and a stat signature.

    Path-injected (like `geocode.LocationCache`) so it stays hermetic. Persists per `put` via an atomic temp-file replace, so a crash mid-write never leaves a truncated cache. Prefer `GpsStatusCache.open`.
    """

    def __init__(self, path: Path, entries: dict[str, _Verdict]) -> None:
        """Wrap the backing `path` and its already-loaded `entries`; prefer `GpsStatusCache.open`."""
        self._path = path
        self._entries = entries

    @classmethod
    def open(cls, path: Path) -> Self:
        """Load the cache at `path`, or start empty when the file is absent, corrupt, or a stale version."""
        entries = cls._load(path) if path.exists() else {}
        return cls(path, entries)

    @staticmethod
    def _load(path: Path) -> dict[str, _Verdict]:
        """
        Parse the backing file into verdicts, tolerating any damage by starting empty.

        A truncated/corrupt file, a wrong-shape payload, or a bumped `_CACHE_VERSION` all yield an empty cache — the whole point of a disposable cache is that a bad file costs at most one re-scan, never a crash.
        """
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload[_VERSION_KEY] != _CACHE_VERSION:
                return {}
            return {
                date_str: _Verdict(
                    signature=item[_SIGNATURE_KEY],
                    needs_location=item[_NEEDS_LOCATION_KEY],
                )
                for date_str, item in payload[_ENTRIES_KEY].items()
            }
        except OSError, ValueError, KeyError, TypeError:
            return {}

    def get(self, date_str: str, signature: str) -> bool | None:
        """Return the cached verdict for `date_str` iff its `signature` still matches, else `None` (a miss)."""
        entry = self._entries.get(date_str)
        if entry is None or entry.signature != signature:
            return None
        return entry.needs_location

    def put(self, date_str: str, signature: str, *, needs_location: bool) -> None:
        """Record `date_str`'s verdict against `signature` and rewrite the backing file atomically."""
        self._entries[date_str] = _Verdict(signature=signature, needs_location=needs_location)
        self._persist()

    def _persist(self) -> None:
        """Serialize the versioned envelope to the backing path via an atomic temp-file replace."""
        payload = {
            _VERSION_KEY: _CACHE_VERSION,
            _ENTRIES_KEY: {
                date_str: {
                    _SIGNATURE_KEY: verdict.signature,
                    _NEEDS_LOCATION_KEY: verdict.needs_location,
                }
                for date_str, verdict in self._entries.items()
            },
        }
        tmp_path = self._path.with_name(self._path.name + ".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_path, self._path)  # noqa: PTH105 - atomic rename has no pathlib equivalent


def verdict_for(
    date_str: str,
    paths: list[Path],
    *,
    cache: GpsStatusCache,
    compute: Callable[[], bool],
) -> bool:
    """
    Return `date_str`'s "needs a location?" verdict, cache-first, computing only on a miss.

    Mirrors `geocode.resolve`: a signature hit returns immediately (the expensive `compute` never runs); a miss (a fresh date, or one whose files changed) runs `compute`, records the result against the fresh signature, and returns it. `compute` is invoked synchronously here, so a caller may bind it to this iteration's paths (e.g. via `functools.partial`) without a stale-closure hazard.
    """
    signature = _signature(paths)
    cached = cache.get(date_str, signature)
    if cached is not None:
        return cached
    needs_location = compute()
    cache.put(date_str, signature, needs_location=needs_location)
    return needs_location
