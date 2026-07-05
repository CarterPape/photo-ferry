# photo-ferry

A macOS background service that ferries bird photos from the camera's MicroSD card to the `Brisbane` external SSD — copied, hash-verified, deleted from the card, and the drive ejected. Plug in the card and `Brisbane`, walk away, and the photos end up filed on `Brisbane`. It's the upstream stage for `bird-photo-processor` (`bird-cull`).

## How it runs

photo-ferry is driven by a **LaunchAgent** that wakes on a volume mount (`StartOnMount`). Each wake runs `photo-ferry guard`, which dispatches by what's present: it empties the card if the `Anhinga` card is mounted (**intake**), drains internal-SSD staging onto `Brisbane` if `Brisbane` is mounted (**flush**), then posts a macOS banner summarizing what happened. A single-instance lock keeps a mount storm from spawning overlapping runs.

photo-ferry is a pure **as-shot** ferry: it files each photo under its EXIF capture date (`YYYY/MM/YYYY-MM-DD/`) and never touches location metadata. GPS backfill for GPS-less shoots was split out into the separate `photo-locations` project.

## CLI

```sh
photo-ferry guard [--dry-run]      # the LaunchAgent entrypoint: dispatch to the pumps by what's mounted
```

`--dry-run` does everything except the destructive steps: no card/staging deletes and no eject.

## Installing the LaunchAgent

The checked-in plist (`launchd/com.carterpape.photo-ferry.plist`) pins everything launchd's minimal job environment would otherwise miss: the absolute venv path for the executable, an `EnvironmentVariables` `PATH` that includes Homebrew (`/opt/homebrew/bin`) so the `exiftool` binary is found (without it `intake` dies on the first file), and `RunAtLoad` so an already-mounted volume is swept at login too.

```sh
ln -sf "$(pwd)/launchd/com.carterpape.photo-ferry.plist" ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.carterpape.photo-ferry.plist
# reload after editing the plist:  launchctl bootout gui/$(id -u)/com.carterpape.photo-ferry && launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.carterpape.photo-ferry.plist
# unload:  launchctl bootout gui/$(id -u)/com.carterpape.photo-ferry
```

The LaunchAgents entry is a **symlink** back to the checked-in plist, so the installed job never drifts from the repo. Note that launchd reads the plist into memory at `bootstrap` time: editing the plist still needs a reload (`bootout` + `bootstrap`) for the change to take effect. Pure-Python code changes need nothing — the venv is an editable install (`.venv` points at `src/`) and each mount spawns a fresh process, so new code goes live on the next wake.

Hard crashes land in `~/Library/Logs/photo-ferry/launchd.{out,err}.log`; soft per-file failures are flagged in the ledger, logged to the anomaly sink, and surfaced in the ⚠️ banner.

## Development

```sh
uv sync                                    # install/sync deps
uv run ruff check . && uv run ruff format  # lint + format
uv run pyright .                           # type-check
uv run pytest                              # full suite (+ coverage; 100% floor)
uv run pytest -m "not integration"         # skip tests needing the exiftool binary
```
