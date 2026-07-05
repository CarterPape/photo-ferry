# photo-ferry

Plug in the camera's MicroSD card and the `Brisbane` external HDD, walk away, and the photos end up filed on `Brisbane` — copied, integrity-verified, removed from the card, and the drive ejected. A macOS background service that automates the manual card→`Brisbane` copy Carter does by hand today.

photo-ferry is the **upstream stage** for `bird-photo-processor` (`/Users/carterpape/Developer/bird-photo-processor`, the `bird-cull` CLI): it produces the unresolved shoot folders on `Brisbane` that `bird-cull` then consumes, building directly off the standard storage locations documented in that project's `CLAUDE.md`. Those folders are grouped by EXIF capture date as `YYYY-MM-DD` (the `<seq>` is dropped) — a coordinated change `bird-cull` must be taught.

## Design and build state

The design, the living build-state tracker (**read it before building** — it records what's already built and the next bite in dependency order), and current follow-up work all live in the pape-docs. **`pape-docs/0000` indexes them all.**

📍 **Location enrichment lives elsewhere now.** photo-ferry once also backfilled GPS onto GPS-less shoots; that concern was extracted into the separate **`photo-locations`** project (`/Users/carterpape/Developer/photo-locations`) — see archived pape-doc `0012` for the extraction. So photo-ferry is a pure as-shot ferry: the ledger is keyed only on the immutable `content_hash` (no `written_hash`/`GPS_WRITTEN` — those moved with the code that writes them), `exif` reads only capture time, and there's no `locations` subcommand or pending-locations banner. **Design principle to preserve the split:** the location tool only ever tags files fully flushed onto `Brisbane`, never staging files. One known coexistence hazard (an external tool mutating Brisbane bytes can make `intake` flag a false collision on re-ingest) is documented as an open follow-up in **photo-locations** pape-doc `0011`.

⚠️ **Capture time is naive-local, never UTC-shifted.** photo-ferry buckets photos by the camera's wall-clock `DateTimeOriginal`; coercing it through UTC rolls evening shots into the next day's folder. That's a real shipped bug in the sibling (`bird-photo-processor` pape-doc `0199`) — don't reintroduce it here.

## Commands

```sh
uv sync                                    # install/sync deps
uv run ruff check . && uv run ruff format  # lint + format
uv run pyright .                           # type-check
uv run pytest                              # full suite (+ coverage; 100% floor)
uv run pytest -m "not integration"         # skip tests needing the exiftool binary
```
