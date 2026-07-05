"""
photo-ferry — auto-ferry photos from a camera card onto a destination drive, hash-verified.

A macOS background service: plug in the camera's MicroSD card and the destination drive, walk away, and the photos end up filed by capture date on the drive — copied, integrity-verified, deleted from the card, and the drive ejected.

This package holds the safe foundation — the ledger, hashing/verify, date routing, card identification, and EXIF reading — plus both pumps: the **intake pump** (`intake`, the card-emptying copy→verify→delete→eject pump), the **flush pump** (`flush`, the staging→destination drainer with merge-by-hash dedup), the shared **`transfer`** copy→verify→retry primitive they both call, and the thin **anomaly** JSONL sink they feed. On-disk locations are resolved by the `config` path resolver, per-machine values come from `settings`, `notify` posts the macOS status banners, and the LaunchAgent **`guard`** is the entrypoint that dispatches the pumps by what's mounted and posts the banners.
"""
