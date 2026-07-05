"""
photo-ferry's command-line entrypoint — the top-level parser and the real-boundary wiring.

One subcommand: `guard` (the LaunchAgent entrypoint — dispatch to the pumps by what's mounted, hold the single-instance lock, post the `notify` banners). It loads the per-machine `Settings`, resolves `config.Paths.default(settings)`, materializes the local dirs, binds the real OS boundaries (`intake.make_destination_probe`, `intake.real_eject`, `notify.post_via_osascript`), opens the ledger and anomaly sink, and hands the pure `guard.run_guard` core its injected collaborators.

This module is *only* that impure wiring — every function is `# pragma: no cover`. The testable logic lives in `guard.run_guard` and the pumps; here we just plug the real world into their seams. `[project.scripts]` points `photo-ferry` at `main`.
"""

from __future__ import annotations

import argparse

from photo_ferry import (
    config,
    flush,
    guard,
    identify,
    intake,
    notify,
)
from photo_ferry.anomaly import open_anomaly_sink
from photo_ferry.ledger import Ledger
from photo_ferry.settings import Settings


def _cmd_guard(args: argparse.Namespace) -> int:  # pragma: no cover - wires the real OS boundaries
    """Dispatch to the pumps by presence under the single-instance lock (`photo-ferry guard`)."""
    settings = Settings.load(config.default_config_path())
    paths = config.Paths.default(settings)
    paths.ensure_local_dirs()
    probe = intake.make_destination_probe(paths.dest_root)
    sink = open_anomaly_sink(paths.log_dir)
    try:
        with guard.single_instance(paths.lock_path) as acquired:
            if not acquired:
                return 0  # another guard run is already in progress
            with Ledger.open(paths.db_path) as ledger:
                guard.run_guard(
                    is_card_present=lambda: identify.is_camera_card(
                        paths.card_volume, settings.card_volume_label
                    ),
                    is_destination_mounted=probe,
                    run_intake=lambda: intake.run_intake(
                        card_volume=paths.card_volume,
                        card_label=settings.card_volume_label,
                        raw_extension=settings.raw_extension,
                        staging_root=paths.staging_root,
                        destination_root=paths.dest_dir,
                        ledger=ledger,
                        is_destination_mounted=probe,
                        eject=intake.real_eject,
                        anomaly=sink,
                        dry_run=args.dry_run,
                    ),
                    run_flush=lambda: flush.run_flush(
                        staging_root=paths.staging_root,
                        destination_root=paths.dest_dir,
                        raw_extension=settings.raw_extension,
                        ledger=ledger,
                        is_destination_mounted=probe,
                        eject=intake.real_eject,
                        anomaly=sink,
                        dry_run=args.dry_run,
                    ),
                    poster=notify.post_via_osascript,
                )
    finally:
        sink.close()
    return 0


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - top-level argument parsing
    """Parse `photo-ferry guard [--dry-run]` and dispatch to the chosen command."""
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

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover - module entry point, excluded from coverage
    raise SystemExit(main())
