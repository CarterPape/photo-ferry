"""
photo-ferry — auto-ferry bird photos from the camera card onto Brisbane, hash-verified.

A macOS background service: plug in the **Anhinga** MicroSD card and the **Brisbane** SSD, walk away, and the photos end up filed by capture date on Brisbane — copied, integrity-verified, deleted from the card, and the drive ejected. The upstream stage that feeds `bird-cull`.

This package holds the safe foundation (see `pape-docs/0005`) — the ledger, hashing/verify, date routing, card identification, and EXIF reading — plus both pumps: the **intake pump** (`intake`, the card-emptying copy→verify→delete→eject pump), the **flush pump** (`flush`, the staging→Brisbane drainer with merge-by-hash dedup), the shared **`transfer`** copy→verify→retry primitive they both call, and the thin **anomaly** JSONL sink they feed. Location backfill is split across `gps` (write the native EXIF GPS recipe), `coordinates` (the shared `Coordinates` value type), and `geocode` (free text → coordinates via `CLGeocoder` + the recent-locations cache), resolved onto disk by the `config` path resolver. The `locations` CLI, `notify`, and the LaunchAgent guard are built in later bites.
"""
