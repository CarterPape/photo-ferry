# photo-ferry

A macOS background service that ferries bird photos from the camera's MicroSD card to the `Brisbane` external SSD — copied, hash-verified, deleted from the card, and the drive ejected. Plug in the card and `Brisbane`, walk away, and the photos end up filed on `Brisbane`. It's the upstream stage for `bird-photo-processor` (`bird-cull`).

## How it runs

photo-ferry is driven by a **LaunchAgent** that wakes on a volume mount (`StartOnMount`). Each wake runs `photo-ferry guard`, which dispatches by what's present: it empties the card if the `Anhinga` card is mounted (**intake**), drains internal-SSD staging onto `Brisbane` if `Brisbane` is mounted (**flush**), then posts a macOS banner summarizing what happened. A single-instance lock keeps a mount storm from spawning overlapping runs.

The banner also reports how many shoots still need a location (📍). Computing that count means checking every shoot across staging and mounted `Brisbane` for a GPS fix, so to keep repeat wakes fast each shoot's verdict is memoized in a **disposable** cache at `~/Library/Application Support/photo-ferry/gps-status.json`, keyed on the files' stat metadata — a changed folder (including one a location backfill just edited) recomputes automatically. Delete that file to force a full re-scan; it's safe to remove at any time.

## CLI

```sh
photo-ferry guard [--dry-run]      # the LaunchAgent entrypoint: dispatch to the pumps by what's mounted
photo-ferry locations [--dry-run]  # interactively backfill GPS for shoots that landed without a fix
```

`--dry-run` does everything except the destructive steps (no card/staging deletes, no eject; `locations` prompts and resolves but writes no EXIF or ledger rows).

## Installing the LaunchAgent

The checked-in plist (`launchd/com.carterpape.photo-ferry.plist`) hard-codes this machine's absolute venv path (launchd's `PATH` is minimal) and `RunAtLoad` so an already-mounted volume is swept at login too.

```sh
cp launchd/com.carterpape.photo-ferry.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.carterpape.photo-ferry.plist
# unload:  launchctl bootout gui/$(id -u)/com.carterpape.photo-ferry
```

Hard crashes land in `~/Library/Logs/photo-ferry/launchd.{out,err}.log`; soft per-file failures are flagged in the ledger, logged to the anomaly sink, and surfaced in the ⚠️ banner.

## Development

```sh
uv sync                                    # install/sync deps
uv run ruff check . && uv run ruff format  # lint + format
uv run pyright .                           # type-check
uv run pytest                              # full suite (+ coverage; 100% floor)
uv run pytest -m "not integration"         # skip tests needing the exiftool binary
```
