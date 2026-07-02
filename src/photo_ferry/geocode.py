"""
Turn a free-text place name into `Coordinates`, backed by a recent-locations cache.

The read-side counterpart to `gps`'s write side. When a shoot lands with no GPS fix (`gps.shoot_needs_location`), the `locations` CLI asks Carter *where was this?* and hands the free text here; the answer becomes the `Coordinates` that `gps.write_location` backfills into the photos. Two narrow jobs: forward-geocode text → a point via macOS-native **`CLGeocoder`** (Apple Maps, no API key), and remember every resolved place in a small on-disk cache so repeat spots resolve instantly, suggestions are fast, and a place's coordinates stay consistent across reuses.

The real `CLGeocoder` call is the one impure boundary, isolated in `real_geocoder` (`# pragma: no cover`, the `intake.real_eject` precedent). Everything else — the cache and the `resolve` orchestration — takes an injected `Geocoder` callable and stays hermetic. This module knows nothing about the prompt queue, shoot folders, or the ledger; the `locations` CLI bite drives it.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

from photo_ferry.coordinates import Coordinates

if TYPE_CHECKING:
    from pathlib import Path

Geocoder = Callable[[str], Coordinates | None]
"""Free text → `Coordinates`, or `None` when nothing/ambiguous matched. The injectable seam `resolve` calls; `real_geocoder` is the production implementation."""

_NAME_KEY = "name"
_LATITUDE_KEY = "latitude"
_LONGITUDE_KEY = "longitude"


def _normalize(name: str) -> str:
    """
    Fold a place name to its cache key: casefolded, stripped, internal whitespace collapsed.

    So `"Los Gatos Creek Park"` and `"  los  gatos   creek park "` are one entry — a place's coordinates stay consistent across reuses however it's typed. The first-seen display form is what `recent` surfaces; only the lookup key is normalized.
    """
    return " ".join(name.split()).casefold()


@dataclass(frozen=True)
class _CacheEntry:
    """One remembered place: its display name (as first typed) and resolved point."""

    name: str
    coords: Coordinates


class LocationCache:
    """
    A recent-locations cache mapping place names → `Coordinates`, persisted as JSON.

    Path-injected (like `Ledger`) so it stays hermetic. Entries are held most-recent-first: `put` moves a place to the front and rewrites the file, and `recent` reads that order for the CLI's suggestion list. Lookup is normalized (`_normalize`); recency is insertion/update order, so a plain `get` never rewrites the file (a future move-to-front-on-reuse `touch` would be a deliberate add, not a silent gap).
    """

    def __init__(self, path: Path, entries: list[_CacheEntry]) -> None:
        """Wrap the backing `path` and its already-loaded `entries`; prefer `LocationCache.open`."""
        self._path = path
        self._entries = entries

    @classmethod
    def open(cls, path: Path) -> Self:
        """Load the cache at `path`, or start empty when the file doesn't exist yet."""
        entries: list[_CacheEntry] = []
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            entries = [
                _CacheEntry(
                    name=item[_NAME_KEY],
                    coords=Coordinates(
                        latitude=item[_LATITUDE_KEY],
                        longitude=item[_LONGITUDE_KEY],
                    ),
                )
                for item in raw
            ]
        return cls(path, entries)

    def get(self, name: str) -> Coordinates | None:
        """Return the remembered coordinates for `name` (normalized), or `None` if unknown."""
        key = _normalize(name)
        for entry in self._entries:
            if _normalize(entry.name) == key:
                return entry.coords
        return None

    def put(self, name: str, coords: Coordinates) -> None:
        """
        Remember `name`→`coords` at the front, replacing any prior entry for the same place.

        Rewrites the backing file atomically (temp file + `os.replace`) so a crash mid-write never leaves a truncated cache.
        """
        key = _normalize(name)
        kept = [entry for entry in self._entries if _normalize(entry.name) != key]
        self._entries = [_CacheEntry(name=name, coords=coords), *kept]
        self._persist()

    def recent(self, limit: int) -> list[str]:
        """Return up to `limit` display names, most-recent-first, for prompt suggestions."""
        return [entry.name for entry in self._entries[:limit]]

    def _persist(self) -> None:
        """Serialize the entries to the backing path via an atomic temp-file replace."""
        payload = [
            {
                _NAME_KEY: entry.name,
                _LATITUDE_KEY: entry.coords.latitude,
                _LONGITUDE_KEY: entry.coords.longitude,
            }
            for entry in self._entries
        ]
        tmp_path = self._path.with_name(self._path.name + ".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_path, self._path)  # noqa: PTH105 - atomic rename has no pathlib equivalent


def resolve(name: str, *, cache: LocationCache, geocoder: Geocoder) -> Coordinates | None:
    """
    Resolve a place name to `Coordinates`, cache-first, geocoding only on a miss.

    A cache hit returns immediately (the geocoder is never called). On a miss, `geocoder` runs; a successful result is remembered for next time and returned; a `None` result leaves the cache untouched and returns `None` (the caller owns the "couldn't find it, ask again" UX).
    """
    cached = cache.get(name)
    if cached is not None:
        return cached
    coords = geocoder(name)
    if coords is None:
        return None
    cache.put(name, coords)
    return coords


def real_geocoder(
    name: str,
) -> Coordinates | None:  # pragma: no cover - drives the real CLGeocoder network boundary
    """
    Forward-geocode `name` with macOS's `CLGeocoder` (Apple Maps), or `None` if it can't.

    `CLGeocoder` is asynchronous and delivers its result to a completion handler, which only fires while a run loop is turning — and a plain CLI process has none running — so we spin `NSRunLoop` ourselves until the handler signals done or a bounded deadline passes. The first placemark's coordinate wins; no match, an error, or a timeout yields `None`.
    """
    # Imported lazily, inside the boundary: keeps the module importable (and the whole test suite hermetic) without the macOS-only PyObjC frameworks loaded at import time. PyObjC's framework bindings are generated at runtime, so pyright can't see their symbols — the ignores below are that, not real gaps.
    import CoreLocation  # noqa: PLC0415
    from Foundation import (  # noqa: PLC0415
        NSDate,  # pyright: ignore[reportAttributeAccessIssue]
        NSDefaultRunLoopMode,  # pyright: ignore[reportAttributeAccessIssue]
        NSRunLoop,  # pyright: ignore[reportAttributeAccessIssue]
    )

    geocoder = CoreLocation.CLGeocoder.alloc().init()  # pyright: ignore[reportAttributeAccessIssue]
    outcome: dict[str, Coordinates] = {}
    done = {"flag": False}

    def handler(placemarks: object, _error: object) -> None:
        if placemarks:
            coordinate = placemarks[0].location().coordinate()  # pyright: ignore[reportIndexIssue]
            outcome["coords"] = Coordinates(
                latitude=coordinate.latitude,
                longitude=coordinate.longitude,
            )
        done["flag"] = True

    geocoder.geocodeAddressString_completionHandler_(name, handler)

    run_loop = NSRunLoop.currentRunLoop()
    max_ticks = (
        100  # ~10 s at 0.1 s per tick — a generous ceiling so a network hang can't wedge the CLI
    )
    for _ in range(max_ticks):
        if done["flag"]:
            break
        run_loop.runMode_beforeDate_(
            NSDefaultRunLoopMode,
            NSDate.dateWithTimeIntervalSinceNow_(0.1),
        )
    return outcome.get("coords")
