"""Tests for `config` — the base-dir-and-settings-injected path resolver."""

from __future__ import annotations

from typing import TYPE_CHECKING

from photo_ferry.config import Paths
from photo_ferry.settings import Settings

if TYPE_CHECKING:
    from pathlib import Path

_SETTINGS = Settings(
    card_volume_label="TestCard",
    destination_volume_label="TestDrive",
    destination_subpath="Archive/CameraBody",
    raw_extension=".arw",
)


def _resolve(tmp_path: Path, settings: Settings = _SETTINGS) -> Paths:
    return Paths.resolve(
        library_dir=tmp_path / "Library",
        volumes_dir=tmp_path / "Volumes",
        settings=settings,
    )


def test_resolve_places_support_dir_under_application_support(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    assert paths.support_dir == tmp_path / "Library" / "Application Support" / "photo-ferry"


def test_resolve_nests_db_and_staging_in_support_dir(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    assert paths.db_path == paths.support_dir / "ledger.sqlite"
    assert paths.staging_root == paths.support_dir / "staging"
    assert paths.lock_path == paths.support_dir / "guard.lock"


def test_resolve_places_log_dir_under_logs(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    assert paths.log_dir == tmp_path / "Library" / "Logs" / "photo-ferry"


def test_resolve_places_volumes_by_configured_label(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    assert paths.dest_root == tmp_path / "Volumes" / "TestDrive"
    assert paths.card_volume == tmp_path / "Volumes" / "TestCard"


def test_resolve_files_into_the_configured_subtree_under_the_mount(tmp_path: Path) -> None:
    # dest_dir is the file destination (the configured subtree), distinct from dest_root (the bare mount used only for the is-mounted probe).
    paths = _resolve(tmp_path)
    assert paths.dest_dir == paths.dest_root / "Archive" / "CameraBody"


def test_resolve_files_at_the_bare_mount_when_subpath_empty(tmp_path: Path) -> None:
    settings = Settings(card_volume_label="TestCard", destination_volume_label="TestDrive")
    paths = _resolve(tmp_path, settings)
    assert paths.dest_dir == paths.dest_root


def test_resolve_does_no_io(tmp_path: Path) -> None:
    _resolve(tmp_path)
    assert not (tmp_path / "Library").exists()


def test_ensure_local_dirs_creates_the_internal_disk_dirs(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    paths.ensure_local_dirs()
    assert paths.support_dir.is_dir()
    assert paths.staging_root.is_dir()
    assert paths.log_dir.is_dir()


def test_ensure_local_dirs_leaves_external_mounts_alone(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    paths.ensure_local_dirs()
    assert not paths.dest_root.exists()
    assert not paths.card_volume.exists()


def test_ensure_local_dirs_is_idempotent(tmp_path: Path) -> None:
    paths = _resolve(tmp_path)
    paths.ensure_local_dirs()
    paths.ensure_local_dirs()
    assert paths.support_dir.is_dir()
