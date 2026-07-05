"""
Resolve photo-ferry's on-disk locations into one bundle of concrete paths.

The pumps, the ledger, and the anomaly sink deliberately take every path *injected* so their cores stay hermetic and 100%-testable. This module is the first place the real defaults are materialized: the SQLite ledger and staging tree under `Application Support`, the anomaly log under `Logs`, and the destination/card mounts under `/Volumes`. The `guard` calls `Paths.default(settings)`, `ensure_local_dirs()`, and hands the fields to `Ledger.open`, `open_anomaly_sink`, and the pumps.

Path composition is **base-dir-injected** (`Paths.resolve`), so it is pure and testable, and the only real-filesystem read lives in the thin `Paths.default` wrapper. That injection is also what keeps a future move to a system-level daemon cheap: a LaunchDaemon variant just resolves against `library_dir=Path("/Library")` instead of the user's `~/Library`, with no change to the logic here.

This module does **one** thing: paths. Per-machine values (volume labels, the destination subpath) arrive as a `Settings`, and the OS callables the pumps need (`is_destination_mounted`, `eject`) live in `intake` (`make_destination_probe`, `real_eject`) and are wired by the `guard`, not here.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Self

    from photo_ferry.settings import Settings

_APP_DIR_NAME = "photo-ferry"
"""The per-app subdirectory name under both `Application Support` and `Logs`."""

_DB_FILENAME = "ledger.sqlite"
"""The SQLite ledger filename within the support dir (`ledger.py` itself owns no filename)."""

_STAGING_DIR_NAME = "staging"
"""The internal-disk staging tree, nested under the support dir."""

_LOCK_FILENAME = "guard.lock"
"""The single-instance lock within the support dir (`guard.single_instance` owns no filename)."""

_CONFIG_FILENAME = "config.toml"
"""The per-machine settings file, alongside the ledger under the support dir."""


def default_config_path() -> Path:  # pragma: no cover - reads the real home dir
    """Return the production config path, `~/Library/Application Support/photo-ferry/config.toml`."""
    return Path.home() / "Library" / "Application Support" / _APP_DIR_NAME / _CONFIG_FILENAME


@dataclass(frozen=True)
class Paths:
    """
    Every concrete location photo-ferry reads or writes, resolved once.

    Build with `Paths.default(settings)` in production or `Paths.resolve(...)` against injected base dirs in tests. `db_path` feeds `Ledger.open`; `log_dir` feeds `open_anomaly_sink`; `staging_root`/`dest_dir`/`card_volume` feed the pumps, while `dest_root` feeds only the is-mounted probe.
    """

    support_dir: Path
    """`<library>/Application Support/photo-ferry` — holds the ledger and the staging tree."""

    db_path: Path
    """The SQLite ledger file, `support_dir / "ledger.sqlite"`."""

    staging_root: Path
    """The internal-disk staging tree, `support_dir / "staging"`; the single-copy window until flush."""

    lock_path: Path
    """The single-instance lock, `support_dir / "guard.lock"`; `guard.single_instance` creates it on first open."""

    log_dir: Path
    """`<library>/Logs/photo-ferry` — the anomaly log's directory (the sink owns the filename)."""

    dest_root: Path
    """The destination drive *mount*, `volumes_dir / <destination label>`; used only for the is-mounted probe (`intake.make_destination_probe`), never as the file destination."""

    dest_dir: Path
    """Where ferried shoots are filed — `dest_root / <destination subpath>` (the bare mount when the subpath is empty); the pumps' `dest_root` argument."""

    card_volume: Path
    """The camera card mount, `volumes_dir / <card label>`; intake's source."""

    @classmethod
    def resolve(cls, *, library_dir: Path, volumes_dir: Path, settings: Settings) -> Self:
        """
        Compose every path from the two injected base dirs and `settings`. Pure: no filesystem I/O.

        `library_dir` is the `Library` that holds `Application Support` and `Logs` (the user's `~/Library` by default); `volumes_dir` is where removable/external volumes mount (`/Volumes`). `settings` supplies the volume labels and the destination subpath.
        """
        support_dir = library_dir / "Application Support" / _APP_DIR_NAME
        dest_root = volumes_dir / settings.destination_volume_label
        return cls(
            support_dir=support_dir,
            db_path=support_dir / _DB_FILENAME,
            staging_root=support_dir / _STAGING_DIR_NAME,
            lock_path=support_dir / _LOCK_FILENAME,
            log_dir=library_dir / "Logs" / _APP_DIR_NAME,
            dest_root=dest_root,
            dest_dir=dest_root / settings.destination_subpath,
            card_volume=volumes_dir / settings.card_volume_label,
        )

    @classmethod
    def default(
        cls, settings: Settings
    ) -> Self:  # pragma: no cover - reads the real home / /Volumes
        """Resolve against the logged-in user's `~/Library` and the system `/Volumes`."""
        return cls.resolve(
            library_dir=Path.home() / "Library",
            volumes_dir=Path("/Volumes"),
            settings=settings,
        )

    def ensure_local_dirs(self) -> None:
        """
        Create the internal-disk directories photo-ferry owns, idempotently.

        Covers `support_dir` (so `sqlite3.connect` finds its parent), `staging_root`, and `log_dir`. Deliberately excludes `dest_root`/`dest_dir` (an external mount and its subtree) and `card_volume` (the card) — creating those would write to the boot disk when the volume is absent; the destination subtree is created on demand by `transfer` once the drive is confirmed mounted.
        """
        for directory in (self.support_dir, self.staging_root, self.log_dir):
            directory.mkdir(parents=True, exist_ok=True)
