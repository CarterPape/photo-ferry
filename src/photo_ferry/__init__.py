"""
photo-ferry — auto-ferry bird photos from the camera card onto Brisbane, hash-verified.

A macOS background service: plug in the **Anhinga** MicroSD card and the **Brisbane** SSD,
walk away, and the photos end up filed by capture date on Brisbane — copied, integrity-verified,
deleted from the card, and the drive ejected. The upstream stage that feeds `bird-cull`.

This package currently holds the safe, non-destructive foundation (see `pape-docs/0005`):
the ledger, hashing/verify, date routing, card identification, and EXIF reading. The pumps,
GPS backfill, and LaunchAgent guard are built in later bites.
"""
