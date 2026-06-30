# photo-ferry

Plug in the camera's MicroSD card and the `Brisbane` external HDD, walk away, and the photos end up filed on `Brisbane` — copied, integrity-verified, removed from the card, and the drive ejected. A macOS background service that automates the manual card→`Brisbane` copy Carter does by hand today.

photo-ferry is the **upstream stage** for `bird-photo-processor` (`/Users/carterpape/Developer/bird-photo-processor`, the `bird-cull` CLI): it produces the unresolved shoot folders on `Brisbane` that `bird-cull` then consumes, building directly off the standard storage locations documented in that project's `CLAUDE.md`. Per the `0003` design, those folders are grouped by EXIF capture date as `YYYY-MM-DD` (the `<seq>` is dropped) — a coordinated change `bird-cull` must be taught.

## Design and build state

The design lives in the pape-docs: `0003` is the v1 design spec (two-pump ferry + GPS hole-filling) and `0004` the provenance/ledger design; `0001`/`0002` are the founding ideas they supersede. **Before building, read `pape-docs/0005`** — the living build-state tracker of what's already built and the next bite in dependency order. `pape-docs/0000` indexes them all.

Currently built (100% covered): bite 1 — the safe foundation (`ledger`, `hashing`/`verify`, `dateroute`, `identify`, `exif`); and bite 2 — the **`intake` pump** (card-emptying copy→verify→delete→eject, per-file Brisbane-or-staging target, `--dry-run`, per-file mismatch isolation) and the thin **`anomaly`** JSONL sink it feeds. Paths and the two OS touchpoints (eject, mount probe) are injected, so intake is hermetic; the real wrappers are `# pragma: no cover` for the `guard` bite. Not built yet (see `0005`): the `flush` pump, the `config`/path resolver, the single-instance lock, GPS backfill, and the LaunchAgent `guard`.

⚠️ **Capture time is naive-local, never UTC-shifted.** photo-ferry buckets photos by the camera's wall-clock `DateTimeOriginal`; coercing it through UTC rolls evening shots into the next day's folder. That's a real shipped bug in the sibling (`bird-photo-processor` pape-doc `0199`) — don't reintroduce it here.

## Commands

```sh
uv sync                                    # install/sync deps
uv run ruff check . && uv run ruff format  # lint + format
uv run pyright .                           # type-check
uv run pytest                              # full suite (+ coverage; 100% floor)
uv run pytest -m "not integration"         # skip tests needing the exiftool binary
```
