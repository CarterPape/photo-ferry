"""
The `locations` CLI — drain the GPS-less-shoot queue, tying `geocode` + `gps` together.

The A6700 geotags over Bluetooth from a phone app; a shoot where the app never connected lands with `GPSStatus = V` and no coordinates (`pape-docs/0003`). `gps` can detect and backfill such a shoot and `geocode` can turn free text into a point, but nothing yet *drives* them. This module is that driver: it enumerates GPS-less date folders across staging and Brisbane, asks Carter *"where was this?"* per shoot (with recent-location suggestions), forward-geocodes the answer, writes the coordinate into every photo in the folder, and records provenance in the ledger.

It's photo-ferry's first CLI and its first user-facing I/O — but the same injection discipline as the pumps keeps it hermetic: the terminal (`ask`/`emit`), the geocoder, the EXIF reader, and the GPS writer are all injected callables whose only real implementations are thin `# pragma: no cover` wrappers. The unit of isolation is the **date folder (shoot)**: a geocode failure, a write failure, or an unreadable folder is flagged, logged to the `anomaly` sink, and the drain moves on.

**Idempotency rests on the `V`→`A` flip, not the ledger.** A successful backfill flips `GPSStatus` to `A`, so a re-scan finds the fix and returns `ALREADY_LOCATED` with no prompt. Because a backfill mutates the file (its content hash changes), the delivered copy's provenance is preserved by the ledger's two-hash model: the as-shot `content_hash` stays the primary key, and `set_written_hash` records the post-edit bytes so a later `flush` still traces the file back to its row.
"""

from __future__ import annotations

import datetime
import enum
import functools
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from photo_ferry import exif, geocode, gps, gps_status_cache, hashing
from photo_ferry.ledger import Stage

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from photo_ferry.anomaly import AnomalySink
    from photo_ferry.coordinates import Coordinates
    from photo_ferry.ledger import Ledger

_RAW_SUFFIX = ".arw"  # the ferriable extension intake/flush filed; matched case-insensitively.
_DEFAULT_SUGGESTIONS = 5  # how many recent locations to offer as prompt hints.


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


@dataclass(frozen=True)
class LocationsResult:
    """
    The summary of one locations-drain run.

    Every scanned date folder maps to exactly one outcome, so `enumerated == already_located + backfilled + skipped + flagged`. `flagged_dates` is the notify seam (mirroring intake/flush `flagged_hashes`): the future guard/notify bite reads it to surface "N shoots still need a look" without this module depending on the notification subsystem.
    """

    enumerated: int
    already_located: int
    backfilled: int
    skipped: int
    flagged: int
    flagged_dates: tuple[str, ...]
    dry_run: bool


class _Outcome(enum.Enum):
    """The disposition of one date folder (one shoot)."""

    ALREADY_LOCATED = (
        enum.auto()
    )  # some photo already has a fix — left alone (the idempotency path).
    BACKFILLED = enum.auto()  # coordinates written (or, on a dry run, would have been).
    SKIPPED = enum.auto()  # Carter deferred this shoot (empty answer).
    FLAGGED = enum.auto()  # geocode/write failure, or no readable photo in the folder.


@dataclass(frozen=True)
class _Context:
    """The per-run invariants, bundled so the per-shoot helpers take one tidy argument."""

    ledger: Ledger
    cache: geocode.LocationCache
    anomaly: AnomalySink
    ask: Callable[[str, list[str]], str]
    emit: Callable[[str], None]
    geocoder: geocode.Geocoder
    read_exif: Callable[[list[Path]], list[exif.ExifRecord]]
    write_location: Callable[[list[Path], Coordinates], None]
    suggestion_limit: int
    dry_run: bool
    algo: str
    clock: Callable[[], datetime.datetime]


def _leaf_date(path: Path) -> datetime.date | None:
    """
    Return the capture date encoded by a file's leaf folder (`.../YYYY-MM-DD/x.ARW`), or `None`.

    Both roots use intake's `<YYYY>/<MM>/YYYY-MM-DD/` tree, so the parent folder name parses cleanly in the normal case; a file under a non-date folder yields `None` and is ignored (locations never touches folders outside the date model).
    """
    try:
        return datetime.date.fromisoformat(path.parent.name)
    except ValueError:
        return None


def _scan_root(root: Path) -> Iterator[tuple[datetime.date, Path]]:
    """
    Yield `(shoot_date, path)` for every ferriable `.ARW` under `root`, sorted, date-keyed.

    The locations analogue of `flush._staged_files` (mirrored, not imported — those are private and return a flat list). An absent root (an unmounted Brisbane, or an uncreated staging tree) yields nothing; non-`.ARW` files and non-date leaves are skipped.
    """
    if not root.is_dir():
        return
    for path in sorted(root.rglob("*")):
        if not (path.is_file() and path.suffix.lower() == _RAW_SUFFIX):
            continue
        shoot_date = _leaf_date(path)
        if shoot_date is not None:
            yield shoot_date, path


def _enumerate_shoots(
    *,
    brisbane_root: Path,
    staging_root: Path,
    is_brisbane_mounted: Callable[[], bool],
) -> dict[datetime.date, list[Path]]:
    """
    Aggregate every date folder's `.ARW` paths across staging and (if mounted) Brisbane.

    Staging is always scanned; Brisbane only when mounted — the same guard flush uses so a scan never reads an absent mount. Aggregating by capture date means a shoot split across both roots (the partial-flush case) collapses to **one** shoot: one prompt, and every physical copy of that date gets written.
    """
    roots = [staging_root]
    if is_brisbane_mounted():
        roots.append(brisbane_root)
    shoots: dict[datetime.date, list[Path]] = defaultdict(list)
    for root in roots:
        for shoot_date, path in _scan_root(root):
            shoots[shoot_date].append(path)
    return shoots


def _needs_location(
    *,
    paths: list[Path],
    read_exif: Callable[[list[Path]], list[exif.ExifRecord]],
) -> bool:
    """Read a shoot's EXIF and return whether it still lacks a GPS fix (all-unreadable → not pending)."""
    records = read_exif(paths)
    return bool(records) and gps.shoot_needs_location(records)


def count_pending_locations(
    *,
    brisbane_root: Path,
    staging_root: Path,
    is_brisbane_mounted: Callable[[], bool],
    cache: gps_status_cache.GpsStatusCache,
    read_exif: Callable[[list[Path]], list[exif.ExifRecord]] = exif.read_exif,
) -> int:
    """
    Count shoots (across staging + mounted Brisbane) that still have no GPS fix.

    The number guard's "📍 N shoots need locations" banner reports. Reuses the same date-folder scan `run_locations` drains, so the count and the drain never disagree. An all-unreadable folder (`records` falsy) is *not* counted — it's a flagged anomaly the drain surfaces separately, not a "needs a location" shoot.

    Each shoot's verdict is memoized in `cache` keyed on its files' stat signature (`gps_status_cache`), so an unchanged folder skips the expensive per-folder `read_exif` on the next guard wake. This makes the count a **write** path — it persists the disposable `gps-status.json` — not the pure read its name implies.
    """
    shoots = _enumerate_shoots(
        brisbane_root=brisbane_root,
        staging_root=staging_root,
        is_brisbane_mounted=is_brisbane_mounted,
    )
    return sum(
        1
        for shoot_date, paths in shoots.items()
        if gps_status_cache.verdict_for(
            shoot_date.isoformat(),
            paths,
            cache=cache,
            compute=functools.partial(_needs_location, paths=paths, read_exif=read_exif),
        )
    )


def _prompt_until_resolved(shoot_date: datetime.date, ctx: _Context) -> Coordinates | None:
    """
    Ask "where was this?" with recent-location suggestions, resolving the answer to a point.

    Re-asks on a geocode miss (a name Apple Maps couldn't place); an empty/whitespace answer returns `None` so Carter can defer the shoot — the escape hatch that keeps the loop from wedging. A resolved name is cached by `geocode.resolve`, so it becomes a suggestion next time.
    """
    suggestions = ctx.cache.recent(ctx.suggestion_limit)
    prompt = f"📍 Where was the shoot on {shoot_date.isoformat()}?"
    while True:
        answer = ctx.ask(prompt, suggestions)
        if not answer.strip():
            return None
        coords = geocode.resolve(answer, cache=ctx.cache, geocoder=ctx.geocoder)
        if coords is not None:
            return coords
        ctx.emit(f"Couldn't find {answer!r} — try again (or press enter to skip).")


def _record_backfill(pre_hashes: dict[Path, str], ctx: _Context) -> None:
    """
    Stamp `GPS_WRITTEN` and record each backfilled file's post-edit bytes in the ledger.

    Keyed on the **pre-write** hash (which equals the file's discovery/primary-key hash — computed before the write, since the write changes the bytes). A file with no ledger row is logged and skipped, never fatal: the write already succeeded, we simply can't record provenance for an untracked file. Iterates the *unique* pre-write hashes, so byte-identical duplicates in one shoot are recorded once.
    """
    representative: dict[str, Path] = {}
    for path, old_hash in pre_hashes.items():
        representative.setdefault(old_hash, path)
    for old_hash, path in representative.items():
        if ctx.ledger.get_by_hash(old_hash) is None:
            ctx.anomaly.error(
                event="gps_written_no_ledger_row",
                path=path,
                detail=f"backfilled {path.name} has no ledger row for hash {old_hash}",
            )
            continue
        new_hash = hashing.hash_file(path, algo=ctx.algo)
        ctx.ledger.set_written_hash(old_hash, new_hash)
        ctx.ledger.mark_stage(old_hash, Stage.GPS_WRITTEN, at=ctx.clock())


def _process_shoot(shoot_date: datetime.date, paths: list[Path], ctx: _Context) -> _Outcome:
    """
    Backfill one date folder: read EXIF → needs-location? → prompt → resolve → write → record.

    Per-shoot isolation: an all-unreadable folder or a write failure is flagged and logged, and the caller moves to the next shoot. `read_exif` silently drops unreadable files, so the writable set is taken from the *records*, never zipped against `paths`.
    """
    records = ctx.read_exif(paths)
    if not records:
        ctx.anomaly.error(
            event="unreadable_shoot",
            path=paths[0],
            detail=f"no readable photo in the {shoot_date.isoformat()} folder",
        )
        return _Outcome.FLAGGED
    if not gps.shoot_needs_location(records):
        return _Outcome.ALREADY_LOCATED  # a fix is already in-band; the idempotency path.

    coords = _prompt_until_resolved(shoot_date, ctx)
    if coords is None:
        return _Outcome.SKIPPED

    writable = [record.path for record in records]
    # Hash *before* the write: -overwrite_original changes the bytes, so this is the last moment the on-disk hash still equals the ledger's as-shot primary key.
    pre_hashes = {path: hashing.hash_file(path, algo=ctx.algo) for path in writable}

    if ctx.dry_run:
        ctx.emit(f"[dry-run] would backfill {shoot_date.isoformat()} → {coords}")
        return _Outcome.BACKFILLED

    try:
        ctx.write_location(writable, coords)
    except Exception as exc:  # noqa: BLE001 - per-shoot isolation: one folder's exiftool failure must never abort the drain, and its failure surface isn't enumerable.
        ctx.anomaly.error(
            event="gps_write_failed",
            path=writable[0],
            detail=f"{shoot_date.isoformat()}: {exc}",
        )
        return _Outcome.FLAGGED
    _record_backfill(pre_hashes, ctx)
    return _Outcome.BACKFILLED


def _ask_tty(prompt: str, suggestions: list[str]) -> str:  # pragma: no cover - real terminal I/O
    """Show any recent-location suggestions, then read Carter's free-text answer from stdin."""
    if suggestions:
        print("Recent locations:")  # noqa: T201 - the CLI's user-facing prompt output
        for index, name in enumerate(suggestions, start=1):
            print(f"  {index}. {name}")  # noqa: T201 - the CLI's user-facing prompt output
    return input(f"{prompt} ")


def _emit_stdout(message: str) -> None:  # pragma: no cover - real terminal I/O
    """Print a progress/summary line to stdout."""
    print(message)  # noqa: T201 - the CLI's user-facing progress output


def run_locations(  # noqa: PLR0913 - each injected collaborator is a distinct, named, keyword-only seam
    *,
    brisbane_root: Path,
    staging_root: Path,
    ledger: Ledger,
    cache: geocode.LocationCache,
    anomaly: AnomalySink,
    is_brisbane_mounted: Callable[[], bool],
    ask: Callable[[str, list[str]], str] = _ask_tty,
    emit: Callable[[str], None] = _emit_stdout,
    geocoder: geocode.Geocoder = geocode.real_geocoder,
    read_exif: Callable[[list[Path]], list[exif.ExifRecord]] = exif.read_exif,
    write_location: Callable[[list[Path], Coordinates], None] = gps.write_location,
    suggestion_limit: int = _DEFAULT_SUGGESTIONS,
    dry_run: bool = False,
    algo: str = hashing.DEFAULT_ALGO,
    now: Callable[[], datetime.datetime] | None = None,
) -> LocationsResult:
    """
    Drain the GPS-less-shoot queue: for each date folder with no fix, prompt, geocode, backfill.

    Enumerates shoots across staging and (if mounted) Brisbane, aggregated by capture date. Writes the resolved coordinate into every photo in a folder and stamps `Stage.GPS_WRITTEN`; a shoot with a fix already is left untouched. Per-shoot isolation, and `--dry-run` prompts + resolves but never writes EXIF or the ledger. Returns a `LocationsResult` tallying what happened.
    """
    clock = now or _utcnow
    ctx = _Context(
        ledger=ledger,
        cache=cache,
        anomaly=anomaly,
        ask=ask,
        emit=emit,
        geocoder=geocoder,
        read_exif=read_exif,
        write_location=write_location,
        suggestion_limit=suggestion_limit,
        dry_run=dry_run,
        algo=algo,
        clock=clock,
    )

    shoots = _enumerate_shoots(
        brisbane_root=brisbane_root,
        staging_root=staging_root,
        is_brisbane_mounted=is_brisbane_mounted,
    )

    already_located = backfilled = skipped = flagged = 0
    flagged_dates: list[str] = []
    for shoot_date in sorted(shoots):
        outcome = _process_shoot(shoot_date, shoots[shoot_date], ctx)
        if outcome is _Outcome.ALREADY_LOCATED:
            already_located += 1
        elif outcome is _Outcome.BACKFILLED:
            backfilled += 1
        elif outcome is _Outcome.SKIPPED:
            skipped += 1
        else:
            flagged += 1
            flagged_dates.append(shoot_date.isoformat())

    emit(f"📍 backfilled {backfilled}; {skipped + flagged} still need a look")
    return LocationsResult(
        enumerated=len(shoots),
        already_located=already_located,
        backfilled=backfilled,
        skipped=skipped,
        flagged=flagged,
        flagged_dates=tuple(flagged_dates),
        dry_run=dry_run,
    )
