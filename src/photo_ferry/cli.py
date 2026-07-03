"""
photo-ferry's command-line entrypoint — the top-level parser and the real-boundary wiring.

Two subcommands: `guard` (the LaunchAgent entrypoint — dispatch to the pumps by what's mounted, hold the single-instance lock, post the `notify` banners) and `locations` (drain the GPS-less-shoot queue interactively). Both share the same shape: resolve `config.Paths.default()`, materialize the local dirs, bind the real OS boundaries (`intake.make_brisbane_probe`, `intake.real_eject`, `notify.post_via_osascript`), open the ledger and anomaly sink, and hand pure cores their injected collaborators.

This module is *only* that impure wiring — every function is `# pragma: no cover`, exactly as `locations.main` was before it moved here (`pape-docs/0007`). The testable logic lives in `guard.run_guard`, `locations.run_locations`, and the pumps; here we just plug the real world into their seams. `[project.scripts]` points `photo-ferry` at `main`.
"""

from __future__ import annotations

import argparse

from photo_ferry import (
    config,
    flush,
    geocode,
    gps_status_cache,
    guard,
    identify,
    intake,
    locations,
    notify,
)
from photo_ferry.anomaly import open_anomaly_sink
from photo_ferry.ledger import Ledger


def _cmd_locations(
    args: argparse.Namespace,
) -> int:  # pragma: no cover - wires the real OS boundaries
    """Drain the GPS-less-shoot queue against the real defaults (`photo-ferry locations`)."""
    paths = config.Paths.default()
    paths.ensure_local_dirs()
    probe = intake.make_brisbane_probe(paths.brisbane_root)
    sink = open_anomaly_sink(paths.log_dir)
    try:
        with Ledger.open(paths.db_path) as ledger:
            locations.run_locations(
                brisbane_root=paths.brisbane_root,
                staging_root=paths.staging_root,
                ledger=ledger,
                cache=geocode.LocationCache.open(paths.locations_cache_path),
                anomaly=sink,
                is_brisbane_mounted=probe,
                dry_run=args.dry_run,
            )
    finally:
        sink.close()
    return 0


def _cmd_guard(args: argparse.Namespace) -> int:  # pragma: no cover - wires the real OS boundaries
    """Dispatch to the pumps by presence under the single-instance lock (`photo-ferry guard`)."""
    paths = config.Paths.default()
    paths.ensure_local_dirs()
    probe = intake.make_brisbane_probe(paths.brisbane_root)
    sink = open_anomaly_sink(paths.log_dir)
    try:
        with guard.single_instance(paths.lock_path) as acquired:
            if not acquired:
                return 0  # another guard run is already in progress
            with Ledger.open(paths.db_path) as ledger:
                guard.run_guard(
                    is_card_present=lambda: identify.is_anhinga(paths.card_volume),
                    is_brisbane_mounted=probe,
                    run_intake=lambda: intake.run_intake(
                        card_volume=paths.card_volume,
                        staging_root=paths.staging_root,
                        brisbane_root=paths.brisbane_root,
                        ledger=ledger,
                        is_brisbane_mounted=probe,
                        eject=intake.real_eject,
                        anomaly=sink,
                        dry_run=args.dry_run,
                    ),
                    run_flush=lambda: flush.run_flush(
                        staging_root=paths.staging_root,
                        brisbane_root=paths.brisbane_root,
                        ledger=ledger,
                        is_brisbane_mounted=probe,
                        eject=intake.real_eject,
                        anomaly=sink,
                        dry_run=args.dry_run,
                    ),
                    count_pending=lambda: locations.count_pending_locations(
                        brisbane_root=paths.brisbane_root,
                        staging_root=paths.staging_root,
                        is_brisbane_mounted=probe,
                        cache=gps_status_cache.GpsStatusCache.open(paths.gps_status_cache_path),
                    ),
                    poster=notify.post_via_osascript,
                )
    finally:
        sink.close()
    return 0


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - top-level argument parsing
    """Parse `photo-ferry <guard|locations> [--dry-run]` and dispatch to the chosen command."""
    parser = argparse.ArgumentParser(prog="photo-ferry")
    subparsers = parser.add_subparsers(dest="command", required=True)

    guard_parser = subparsers.add_parser(
        "guard",
        help="Dispatch to the pumps by what's mounted (the LaunchAgent entrypoint)",
    )
    guard_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run the pumps without deleting from the card/staging or ejecting",
    )
    guard_parser.set_defaults(func=_cmd_guard)

    locations_parser = subparsers.add_parser(
        "locations",
        help="Backfill GPS for shoots that landed without a fix",
    )
    locations_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Prompt and resolve, but never write EXIF or the ledger",
    )
    locations_parser.set_defaults(func=_cmd_locations)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover - module entry point, excluded from coverage
    raise SystemExit(main())
