# photo-ferry

Plug in the camera's MicroSD card and the `Brisbane` external HDD, walk away, and the photos end up filed on `Brisbane` — copied, integrity-verified, removed from the card, and the drive ejected. A macOS background service that automates the manual card→`Brisbane` copy Carter does by hand today.

photo-ferry is the **upstream stage** for `bird-photo-processor` (`/Users/carterpape/Developer/bird-photo-processor`, the `bird-cull` CLI): it produces the unresolved shoot folders on `Brisbane` that `bird-cull` then consumes, building directly off the standard storage locations documented in that project's `CLAUDE.md`. Per the `0003` design, those folders are grouped by EXIF capture date as `YYYY-MM-DD` (the `<seq>` is dropped) — a coordinated change `bird-cull` must be taught.

## Design and build state

The design lives in the pape-docs: `0003` is the v1 design spec (two-pump ferry + GPS hole-filling) and `0004` the provenance/ledger design; `0001`/`0002` are the founding ideas they supersede. **Before building, read `pape-docs/0005`** — the living build-state tracker of what's already built and the next bite in dependency order. `pape-docs/0000` indexes them all.

Currently built (100% covered): bite 1 — the safe foundation (`ledger`, `hashing`/`verify`, `dateroute`, `identify`, `exif`); bite 2 — the **`intake` pump** (card-emptying copy→verify→delete→eject, per-file Brisbane-or-staging target, `--dry-run`, per-file mismatch isolation) and the thin **`anomaly`** JSONL sink it feeds; and bite 3 — the **`flush` pump** (staging→Brisbane drainer: merge-by-hash dedup via `ledger.hashes_on_brisbane`, verify-before-delete from staging, configurable Brisbane eject, `--dry-run`, per-file isolation) plus the shared **`transfer`** copy→verify→retry primitive both pumps call. Paths and the OS touchpoints (eject, mount probe) are injected, so both pumps are hermetic; the real wrappers (`intake.real_eject`, `intake.make_brisbane_probe`, reused by flush) are `# pragma: no cover` for the `guard` bite. And bite 4 — the **`config`/paths resolver** (`Paths.resolve`/`default`/`ensure_local_dirs`): base-dir-injected so the pure composition stays 100%-covered and a future system-level daemon is a one-line wrapper swap (see `0006`); resolves the ledger db, anomaly log dir, staging root (under Application Support), and the `Brisbane`/`Anhinga` mounts. And bite 5 — the **`gps` module** (location backfill): `shoot_needs_location` (pure policy: needs a prompt iff no photo has `GPSStatus == "A"`) + `write_location` (one exiftool batch writes a `Coordinates` natively into a date folder's GPS IFD — magnitude+ref, `GPSMeasureMode=2`, flip `GPSStatus V→A`, stamp `GPSProcessingMethod="MANUAL"`); deliberately knows nothing about queues/geocoding/the ledger, and writes **no** `GPSTimeStamp`/`GPSDateStamp` (synthesizing them from naive-local time would reintroduce the UTC date-roll bug — `MANUAL` is the sole synthetic marker). And bite 6 — the **`geocode` module** (free text → coordinates + recent-locations cache): the shared **`Coordinates`** value type, extracted into its own `coordinates` module so `geocode` (producer) and `gps` (writer) both import it; a path-injected JSON `LocationCache` (normalized keys, most-recent-first suggestions, atomic writes); a cache-first `resolve` that geocodes only on a miss; and `real_geocoder` (`# pragma: no cover`), which drives macOS `CLGeocoder` over PyObjC — the one impure boundary, injected everywhere else so the core stays hermetic. `config` now also resolves the cache path (`locations.json`). Not built yet (see `0005`): the single-instance lock, the `locations` CLI + `notify` chain that ties `geocode`+`gps` together, and the LaunchAgent `guard`.

⚠️ **Capture time is naive-local, never UTC-shifted.** photo-ferry buckets photos by the camera's wall-clock `DateTimeOriginal`; coercing it through UTC rolls evening shots into the next day's folder. That's a real shipped bug in the sibling (`bird-photo-processor` pape-doc `0199`) — don't reintroduce it here.

## Commands

```sh
uv sync                                    # install/sync deps
uv run ruff check . && uv run ruff format  # lint + format
uv run pyright .                           # type-check
uv run pytest                              # full suite (+ coverage; 100% floor)
uv run pytest -m "not integration"         # skip tests needing the exiftool binary
```
