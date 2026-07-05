"""
photo-ferry — auto-ferry bird photos from the camera card onto Brisbane, hash-verified.

A macOS background service: plug in the **Anhinga** MicroSD card and the **Brisbane** SSD, walk away, and the photos end up filed by capture date on Brisbane — copied, integrity-verified, deleted from the card, and the drive ejected. The upstream stage that feeds `bird-cull`.

This package holds the safe foundation (see `pape-docs/0005`) — the ledger, hashing/verify, date routing, card identification, and EXIF reading — plus both pumps: the **intake pump** (`intake`, the card-emptying copy→verify→delete→eject pump), the **flush pump** (`flush`, the staging→Brisbane drainer with merge-by-hash dedup), the shared **`transfer`** copy→verify→retry primitive they both call, and the thin **anomaly** JSONL sink they feed. On-disk locations are resolved by the `config` path resolver, `notify` posts the macOS status banners, and the LaunchAgent **`guard`** is the entrypoint that dispatches the pumps by what's mounted and posts the banners. (GPS/location backfill has moved out to the separate `photo-locations` project — see `pape-docs/0012`.)
"""
