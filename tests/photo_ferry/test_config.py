"""Tests for `config` — the base-dir-injected path resolver."""

from __future__ import annotations

from typing import TYPE_CHECKING

from photo_ferry import identify
from photo_ferry.config import BRISBANE_LABEL, Paths

if TYPE_CHECKING:
    from pathlib import Path


def _resolve(tmp_path: Path) -> Paths:
    return Paths.resolve(library_dir=tmp_path / "Library", volumes_dir=tmp_path / "Volumes")


def test_resolve_places_support_dir_under_application_support(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    assert paths.support_dir == tmp_path / "Library" / "Application Support" / "photo-ferry"


def test_resolve_nests_db_and_staging_in_support_dir(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    assert paths.db_path == paths.support_dir / "ledger.sqlite"
    assert paths.staging_root == paths.support_dir / "staging"
    assert paths.locations_cache_path == paths.support_dir / "locations.json"
    assert paths.gps_status_cache_path == paths.support_dir / "gps-status.json"
    assert paths.lock_path == paths.support_dir / "guard.lock"


def test_resolve_places_log_dir_under_logs(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    assert paths.log_dir == tmp_path / "Library" / "Logs" / "photo-ferry"


def test_resolve_places_volumes_by_label(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    assert paths.brisbane_root == tmp_path / "Volumes" / BRISBANE_LABEL
    assert paths.card_volume == tmp_path / "Volumes" / identify.ANHINGA_LABEL


def test_resolve_does_no_io(tmp_path: Path) -> None:
    _resolve(tmp_path)
    assert not (tmp_path / "Library").exists()


def test_ensure_local_dirs_creates_the_internal_ssd_dirs(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    paths.ensure_local_dirs()
    assert paths.support_dir.is_dir()
    assert paths.staging_root.is_dir()
    assert paths.log_dir.is_dir()


def test_ensure_local_dirs_leaves_external_mounts_alone(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    paths.ensure_local_dirs()
    assert not paths.brisbane_root.exists()
    assert not paths.card_volume.exists()


def test_ensure_local_dirs_is_idempotent(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    paths.ensure_local_dirs()
    paths.ensure_local_dirs()
    assert paths.support_dir.is_dir()
