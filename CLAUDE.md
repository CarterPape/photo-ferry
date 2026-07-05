# photo-ferry

@CLAUDE.local.md

Plug in the camera's MicroSD card and the destination drive, walk away, and the photos end up filed on the drive — copied, integrity-verified, removed from the card, and the drive ejected. A macOS background service that automates the manual card→drive copy.

photo-ferry is a pure **as-shot** ferry: it files each photo under its EXIF capture date (`YYYY/MM/YYYY-MM-DD/`) and never touches location or other metadata. The ledger is keyed only on the immutable `content_hash`, and `exif` reads only capture time.

## Configuration

Per-machine values — the card's volume label, the destination drive's label, an optional destination subpath, and the RAW extension — live in a TOML file at `~/Library/Application Support/photo-ferry/config.toml`. Copy `config.example.toml` there and edit it. `settings.py` parses it into a frozen `Settings`; `config.Paths.resolve` turns that (plus the base dirs) into concrete paths, and everything downstream takes those paths injected, so the cores stay hermetic and 100%-testable. Adding a new per-machine knob means adding a `Settings` field and threading it through that one seam — nothing else.

⚠️ **Capture time is naive-local, never UTC-shifted.** photo-ferry buckets photos by the camera's wall-clock `DateTimeOriginal`; coercing it through UTC rolls evening shots into the next day's folder (a 9 pm shot lands in the next day). `exif.py` and `dateroute.py` keep it naive on purpose — don't reintroduce a UTC coercion.

## Commands

```sh
uv sync                                    # install/sync deps
uv run ruff check . && uv run ruff format  # lint + format
uv run pyright .                           # type-check
uv run pytest                              # full suite (+ coverage; 100% floor)
uv run pytest -m "not integration"         # skip tests needing the exiftool binary
```

## Wrap-up / deploy: refreshing the running LaunchAgent

photo-ferry runs as a live per-user LaunchAgent installed by `scripts/install-launchagent.sh` (see the README's "Installing the LaunchAgent"). At wrap-up/deploy, refresh it **only as the change demands** — don't reload blindly:

- **Only Python source changed** (the usual case) → **nothing to do.** The `.venv` is an editable install and each mount spawns a fresh `photo-ferry guard`, so new code goes live on the next wake once it's on `main`.
- **The plist template changed** (`launchd/com.photo-ferry.plist.template`) → **re-run `scripts/install-launchagent.sh`.** It regenerates the plist and re-bootstraps launchd (launchd only re-reads the plist on bootstrap). It's a user LaunchAgent in the `gui/` domain, so **no `sudo`**.
- **Deps (`uv.lock`) or `[project.scripts]` changed** → `uv sync` so `.venv` is current; the running job picks it up on the next spawn.

Reloading the running service is really a `/deploy` concern (`/wrap-up` stops at the local merge), but it's noted here so it isn't missed either way.
