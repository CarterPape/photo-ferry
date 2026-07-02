"""
Tests for `geocode` — the recent-locations cache and the cache-first `resolve` orchestration.

Everything here is hermetic: `LocationCache` round-trips through a `tmp_path` JSON file, and `resolve` drives an injected fake `Geocoder` so no network is touched. The real `CLGeocoder` boundary (`real_geocoder`) is `# pragma: no cover` — a live network test is a deferred follow-up (see `pape-docs/0005`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from photo_ferry import geocode
from photo_ferry.coordinates import Coordinates

if TYPE_CHECKING:
    from pathlib import Path

_LGCP = Coordinates(latitude=37.24, longitude=-121.95)
_ELSEWHERE = Coordinates(latitude=32.25, longitude=-110.94)


def _failing_geocoder(name: str) -> Coordinates | None:
    msg = f"the geocoder must not be called for {name!r}"
    raise AssertionError(msg)


# --- _normalize (pure) ------------------------------------------------------


def test_normalize_folds_case_and_collapses_whitespace() -> None:
    assert geocode._normalize("  Los  Gatos   Creek Park ") == geocode._normalize(
        "los gatos creek park",
    )


# --- LocationCache ----------------------------------------------------------


def test_open_absent_file_starts_empty(tmp_path: Path) -> None:
    cache = geocode.LocationCache.open(tmp_path / "locations.json")
    assert cache.recent(10) == []
    assert cache.get("anywhere") is None


def test_put_then_get_round_trips(tmp_path: Path) -> None:
    cache = geocode.LocationCache.open(tmp_path / "locations.json")
    cache.put("Los Gatos Creek Park", _LGCP)
    assert cache.get("Los Gatos Creek Park") == _LGCP


def test_get_is_normalized(tmp_path: Path) -> None:
    cache = geocode.LocationCache.open(tmp_path / "locations.json")
    cache.put("Los Gatos Creek Park", _LGCP)
    # Different case + whitespace still finds the same entry.
    assert cache.get("  los  gatos creek   PARK ") == _LGCP


def test_get_miss_returns_none(tmp_path: Path) -> None:
    cache = geocode.LocationCache.open(tmp_path / "locations.json")
    cache.put("Los Gatos Creek Park", _LGCP)
    assert cache.get("Somewhere Else") is None


def test_put_updates_coords_and_moves_to_front(tmp_path: Path) -> None:
    cache = geocode.LocationCache.open(tmp_path / "locations.json")
    cache.put("First", _LGCP)
    cache.put("Second", _ELSEWHERE)
    # Re-putting "First" (normalized) replaces its coords and moves it ahead of "Second".
    cache.put("first", _ELSEWHERE)
    assert cache.get("First") == _ELSEWHERE
    assert cache.recent(10) == ["first", "Second"]


def test_recent_is_most_recent_first_and_truncates(tmp_path: Path) -> None:
    cache = geocode.LocationCache.open(tmp_path / "locations.json")
    cache.put("a", _LGCP)
    cache.put("b", _LGCP)
    cache.put("c", _LGCP)
    assert cache.recent(2) == ["c", "b"]


def test_persistence_survives_reopen(tmp_path: Path) -> None:
    path = tmp_path / "locations.json"
    first = geocode.LocationCache.open(path)
    first.put("Los Gatos Creek Park", _LGCP)
    first.put("Sweetwater Wetlands", _ELSEWHERE)

    reopened = geocode.LocationCache.open(path)
    assert reopened.get("Los Gatos Creek Park") == _LGCP
    assert reopened.get("Sweetwater Wetlands") == _ELSEWHERE
    assert reopened.recent(10) == ["Sweetwater Wetlands", "Los Gatos Creek Park"]


# --- resolve orchestration --------------------------------------------------


def test_resolve_cache_hit_never_calls_geocoder(tmp_path: Path) -> None:
    cache = geocode.LocationCache.open(tmp_path / "locations.json")
    cache.put("Los Gatos Creek Park", _LGCP)
    result = geocode.resolve(
        "los gatos creek park",
        cache=cache,
        geocoder=_failing_geocoder,
    )
    assert result == _LGCP


def test_resolve_miss_geocodes_then_caches(tmp_path: Path) -> None:
    cache = geocode.LocationCache.open(tmp_path / "locations.json")
    calls: list[str] = []

    def geocoder(name: str) -> Coordinates | None:
        calls.append(name)
        return _LGCP

    first = geocode.resolve("Los Gatos Creek Park", cache=cache, geocoder=geocoder)
    assert first == _LGCP
    # Now cached: a second resolve is served without geocoding again.
    second = geocode.resolve("Los Gatos Creek Park", cache=cache, geocoder=_failing_geocoder)
    assert second == _LGCP
    assert calls == ["Los Gatos Creek Park"]


def test_resolve_geocoder_none_leaves_cache_untouched(tmp_path: Path) -> None:
    cache = geocode.LocationCache.open(tmp_path / "locations.json")
    result = geocode.resolve("Nowhere At All", cache=cache, geocoder=lambda _name: None)
    assert result is None
    assert cache.recent(10) == []
