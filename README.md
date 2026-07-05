# photo-ferry

A macOS background service that ferries photos from a camera's MicroSD card to an external drive — copied, hash-verified, deleted from the card, and the drive ejected. Plug in the card and the drive, walk away, and the photos end up filed by capture date on the drive.

## How it runs

photo-ferry is driven by a **LaunchAgent** that wakes on a volume mount (`StartOnMount`). Each wake runs `photo-ferry guard`, which dispatches by what's present: it empties the card if the configured card is mounted (**intake**), drains internal-disk staging onto the destination drive if the drive is mounted (**flush**), then posts a macOS banner summarizing what happened. A single-instance lock keeps a mount storm from spawning overlapping runs.

photo-ferry is a pure **as-shot** ferry: it files each photo under its EXIF capture date (`YYYY/MM/YYYY-MM-DD/`) and never touches location metadata.

## Configuration

Per-machine values live in a TOML file at `~/Library/Application Support/photo-ferry/config.toml`. Copy [`config.example.toml`](config.example.toml) there and edit it:

```toml
card_volume_label = "MyCard"          # exact /Volumes name of the camera card
destination_volume_label = "MyDrive"  # exact /Volumes name of the destination drive
destination_subpath = ""              # optional relative path under the mount; "" = mount root
raw_extension = ".arw"                # RAW file type ferried off the card (case-insensitive)
```

Shoots are always nested in `YYYY/MM/YYYY-MM-DD/` beneath the destination subpath.

## CLI

```sh
photo-ferry guard [--dry-run]      # the LaunchAgent entrypoint: dispatch to the pumps by what's mounted
```

`--dry-run` does everything except the destructive steps: no card/staging deletes and no eject.

## Installing the LaunchAgent

Requires `exiftool` on `PATH` (e.g. `brew install exiftool`) — intake reads each photo's capture time through it.

```sh
uv sync                          # build the .venv (provides the photo-ferry executable)
./scripts/install-launchagent.sh # generate the plist for this machine, symlink it, and bootstrap it
```

The install script fills [`launchd/com.photo-ferry.plist.template`](launchd/com.photo-ferry.plist.template) with this machine's absolute venv path, a log directory under `~/Library/Logs/photo-ferry/`, and a label (`com.photo-ferry` by default; override with `PHOTO_FERRY_LABEL`). It pins an `EnvironmentVariables` `PATH` that includes Homebrew so `exiftool` is found (launchd's minimal job environment omits it), and sets `RunAtLoad` so an already-mounted volume is swept at login too. The generated plist is git-ignored; the installed LaunchAgents entry is a **symlink** back to it, so the running job never drifts from the repo.

Re-run `./scripts/install-launchagent.sh` after editing the template (launchd only re-reads the plist at bootstrap). Pure-Python code changes need nothing — the `.venv` is an editable install and each mount spawns a fresh process, so new code goes live on the next wake.

```sh
# unload:  launchctl bootout gui/$(id -u)/com.photo-ferry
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
