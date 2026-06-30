"""
photo-ferry — auto-ferry bird photos from the camera card onto Brisbane, hash-verified.

A macOS background service: plug in the **Anhinga** MicroSD card and the **Brisbane** SSD, walk away, and the photos end up filed by capture date on Brisbane — copied, integrity-verified, deleted from the card, and the drive ejected. The upstream stage that feeds `bird-cull`.

This package holds the safe foundation (see `pape-docs/0005`) — the ledger, hashing/verify, date routing, card identification, and EXIF reading — plus the **intake pump** (`intake`, the card-emptying copy→verify→delete→eject pump) and the thin **anomaly** JSONL sink it feeds. The flush pump, GPS backfill, config/path resolver, and LaunchAgent guard are built in later bites.
"""
