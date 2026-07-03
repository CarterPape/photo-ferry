"""
Resolve photo-ferry's on-disk locations into one bundle of concrete paths.

Bites 1-3 (ledger, the two pumps, the anomaly sink) deliberately take every path *injected* so their cores stay hermetic and 100%-testable (see `pape-docs/0005`). This module is the first place the real defaults are materialized: the SQLite ledger, staging tree, and recent-locations cache under `Application Support`, the anomaly log under `Logs`, and the `Brisbane`/`Anhinga` mounts under `/Volumes`. The future `guard` bite calls `Paths.default()`, `ensure_local_dirs()`, and hands the fields to `Ledger.open`, `open_anomaly_sink`, and the pumps.

Path composition is **base-dir-injected** (`Paths.resolve`), so it is pure and testable, and the only real-filesystem read lives in the thin `Paths.default` wrapper (the `intake.real_eject` precedent). That injection is also what keeps a future move to a system-level daemon cheap: a LaunchDaemon variant just resolves against `library_dir=Path("/Library")` instead of the user's `~/Library`, with no change to the logic here (the design fork itself is captured in `pape-docs/0006`).

This module does **one** thing: paths. The OS callables the pumps need (`is_brisbane_mounted`, `eject`) already live in `intake` (`make_brisbane_probe`, `real_eject`) and are wired by the `guard` bite, not here.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from photo_ferry import identify

if TYPE_CHECKING:
    from typing import Self

BRISBANE_LABEL = "Brisbane"
"""The exact volume name of Carter's `Brisbane` external SSD (the ferry destination)."""

_APP_DIR_NAME = "photo-ferry"
"""The per-app subdirectory name under both `Application Support` and `Logs`."""

_DB_FILENAME = "ledger.sqlite"
"""The SQLite ledger filename within the support dir (`ledger.py` itself owns no filename)."""

_STAGING_DIR_NAME = "staging"
"""The internal-SSD staging tree, nested under the support dir (Carter-chosen location)."""

_CACHE_FILENAME = "locations.json"
"""The recent-locations cache within the support dir (`geocode.LocationCache` owns no filename)."""

_GPS_STATUS_CACHE_FILENAME = "gps-status.json"
"""The GPS-status verdict cache within the support dir (`gps_status_cache` owns no filename)."""

_LOCK_FILENAME = "guard.lock"
"""The single-instance lock within the support dir (`guard.single_instance` owns no filename)."""


@dataclass(frozen=True)
class Paths:
    """
    Every concrete location photo-ferry reads or writes, resolved once.

    Build with `Paths.default()` in production or `Paths.resolve(...)` against injected base dirs in tests. `db_path` feeds `Ledger.open`; `log_dir` feeds `open_anomaly_sink`; `staging_root`/`brisbane_root`/`card_volume` feed the pumps.
    """

    support_dir: Path
    """`<library>/Application Support/photo-ferry` — holds the ledger and the staging tree."""

    db_path: Path
    """The SQLite ledger file, `support_dir / "ledger.sqlite"`."""

    staging_root: Path
    """The internal-SSD staging tree, `support_dir / "staging"`; the single-copy window until flush."""

    locations_cache_path: Path
    """The recent-locations cache, `support_dir / "locations.json"`; feeds `geocode.LocationCache.open`."""

    gps_status_cache_path: Path
    """The GPS-status verdict cache, `support_dir / "gps-status.json"`; feeds `gps_status_cache.GpsStatusCache.open`. Disposable/mtime-keyed — safe to delete to force a full re-scan."""

    lock_path: Path
    """The single-instance lock, `support_dir / "guard.lock"`; `guard.single_instance` creates it on first open."""

    log_dir: Path
    """`<library>/Logs/photo-ferry` — the anomaly log's directory (the sink owns the filename)."""

    brisbane_root: Path
    """The `Brisbane` SSD mount, `volumes_dir / "Brisbane"`; the durable ferry destination."""

    card_volume: Path
    """The `Anhinga` card mount, `volumes_dir / "Anhinga"`; intake's source."""

    @classmethod
    def resolve(cls, *, library_dir: Path, volumes_dir: Path) -> Self:
        """
        Compose every path from the two injected base dirs. Pure: no filesystem I/O.

        `library_dir` is the `Library` that holds `Application Support` and `Logs` (the user's `~/Library` by default); `volumes_dir` is where removable/external volumes mount (`/Volumes`).
        """
        support_dir = library_dir / "Application Support" / _APP_DIR_NAME
        return cls(
            support_dir=support_dir,
            db_path=support_dir / _DB_FILENAME,
            staging_root=support_dir / _STAGING_DIR_NAME,
            locations_cache_path=support_dir / _CACHE_FILENAME,
            gps_status_cache_path=support_dir / _GPS_STATUS_CACHE_FILENAME,
            lock_path=support_dir / _LOCK_FILENAME,
            log_dir=library_dir / "Logs" / _APP_DIR_NAME,
            brisbane_root=volumes_dir / BRISBANE_LABEL,
            card_volume=volumes_dir / identify.ANHINGA_LABEL,
        )

    @classmethod
    def default(cls) -> Self:  # pragma: no cover - reads the real home dir / /Volumes
        """Resolve against the logged-in user's `~/Library` and the system `/Volumes`."""
        return cls.resolve(library_dir=Path.home() / "Library", volumes_dir=Path("/Volumes"))

    def ensure_local_dirs(self) -> None:
        """
        Create the internal-SSD directories photo-ferry owns, idempotently.

        Covers `support_dir` (so `sqlite3.connect` finds its parent), `staging_root`, and `log_dir`. Deliberately excludes `brisbane_root` (an external mount) and `card_volume` (the card) — creating those would write to the boot disk when the volume is absent.
        """
        for directory in (self.support_dir, self.staging_root, self.log_dir):
            directory.mkdir(parents=True, exist_ok=True)
