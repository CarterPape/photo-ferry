"""
The flush pump — drain internal-disk staging onto the destination drive, hash-verified.

Intake empties the card onto whichever durable target is present *right now*; when the destination drive is absent (or yanked mid-run), files land in internal-disk **staging** instead. This second, independent pump drains that staging tier onto the drive whenever it appears. The two pumps never talk to each other — they coordinate only through the ledger and the filesystem.

For each staged file (intake filed them under `<YYYY>/<MM>/YYYY-MM-DD/`): copy it into the drive's matching date folder, verify the copy by full-content hash on both sides, and **only once verified, delete it from staging** — the same load-bearing safety invariant intake applies at the card hop, now applied at the staging hop. A date that *partly* landed on the drive already (intake started against the drive, then it was yanked, and the rest spilled to staging) is **merged by hash**: a staged file whose content already lives verified on the drive is dropped from staging, never recopied (`ledger.hashes_on_destination`). When staging is fully drained, eject the drive — configurable (`eject_when_drained`, default on), since plug-in-walk-away is the spirit but the drive may stay mounted for other uses.

Per-file isolation mirrors intake: a copy that won't verify, or a name collision against *distinct* content already on the drive, leaves the **staged** file in place (it's the safe copy until the drive has it), flags it in the ledger, logs the `anomaly` sink, and the drain continues. `--dry-run` copies and verifies but never deletes from staging or ejects.

Everything is **injected** for hermetic testing: the ledger, the staging/destination roots, the "is the destination mounted?" probe, the `eject` syscall, and the copy function. The real OS wrappers live in `intake` (`real_eject`, `make_destination_probe`) and are wired by the `guard`, which also owns the single-instance lock.
"""

from __future__ import annotations

import datetime
import enum
import shutil
from dataclasses import dataclass
from typing import TYPE_CHECKING

from photo_ferry import dateroute, hashing, identify, transfer, verify
from photo_ferry.ledger import Stage

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from photo_ferry.anomaly import AnomalySink
    from photo_ferry.ledger import Ledger


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


@dataclass(frozen=True)
class FlushResult:
    """
    The summary of one flush run.

    `to_destination` counts files freshly copied-and-verified onto the destination this run (then deleted from staging, unless `dry_run`); `deduped` counts staged files whose content already lived verified on the destination, so their redundant staging copy was simply dropped (the merge-by-hash path). `flagged_hashes` is the notify seam the `guard` reads, mirroring intake.
    """

    enumerated: int
    to_destination: int
    deduped: int
    flagged: int
    flagged_hashes: tuple[str, ...]
    dry_run: bool
    ejected: bool


class _Outcome(enum.Enum):
    """The disposition of one staged file."""

    TO_DESTINATION = enum.auto()  # freshly copied + verified onto the destination this run.
    DEDUPED = (
        enum.auto()
    )  # already verified on the destination; the redundant staging copy was dropped.
    FLAGGED = enum.auto()


@dataclass(frozen=True)
class _Context:
    """The per-run invariants, bundled so the per-file helpers take one tidy argument."""

    ledger: Ledger
    destination_root: Path
    staging_root: Path
    copy: Callable[[Path, Path], object]
    anomaly: AnomalySink
    dry_run: bool
    max_attempts: int
    algo: str
    clock: Callable[[], datetime.datetime]


def _staged_files(staging_root: Path, raw_suffix: str) -> list[Path]:
    """
    Return every staged file matching `raw_suffix` under `staging_root`, recursively, sorted.

    The staging analogue of `identify.ferriable_files` — but staging has no `DCIM/` and no card identity, it's just intake's `<YYYY>/<MM>/YYYY-MM-DD/` tree. An absent staging root yields an empty list (nothing to drain).
    """
    if not staging_root.is_dir():
        return []
    suffix = raw_suffix.lower()
    return sorted(
        path for path in staging_root.rglob("*") if path.is_file() and path.suffix.lower() == suffix
    )


def _staged_capture_date(src: Path) -> datetime.date | None:
    """
    Return the capture date encoded by staging's leaf folder (`.../YYYY-MM-DD/file.ARW`), or `None`.

    Intake always files staged copies under a `YYYY-MM-DD` leaf, so this parses cleanly in the normal case; `None` signals a stray file under a non-date folder, which flush leaves alone and logs.
    """
    try:
        return datetime.date.fromisoformat(src.parent.name)
    except ValueError:
        return None


def _deliver(
    src: Path, content_hash: str, outcome: _Outcome, ctx: _Context
) -> tuple[_Outcome, str]:
    """
    Stamp destination arrival + verification, then (unless `dry_run`) drop the staging copy.

    Both stage marks are first-write-wins, so the dedup path (already destination-verified) re-stamps nothing; only the staging unlink is real work, and `DESTINATION_VERIFIED` is the standing signal that the staging copy is now redundant — there is deliberately no separate `STAGING_DELETED` stage. The `content_hash` is the file's as-shot identity (photo-ferry never edits a delivered file), so it is both the ledger key and the returned tuple value.
    """
    ctx.ledger.mark_stage(content_hash, Stage.DESTINATION, at=ctx.clock())
    ctx.ledger.mark_stage(content_hash, Stage.DESTINATION_VERIFIED, at=ctx.clock())
    if not ctx.dry_run:
        src.unlink()
    return outcome, content_hash


def _process_file(src: Path, ctx: _Context) -> tuple[_Outcome, str]:
    """
    Drain one staged file onto the destination: merge-by-hash, else copy→verify→deliver.

    Returns the file's outcome and its content hash (the hash is the flag key when the outcome is `FLAGGED`, and harmless otherwise).
    """
    content_hash = hashing.hash_file(src, algo=ctx.algo)
    dsc = identify.dsc_stem(src)
    capture_date = _staged_capture_date(src)
    if capture_date is None:
        ctx.anomaly.error(
            event="unparseable_staging_path",
            path=src,
            detail=f"staging leaf {src.parent.name!r} is not a YYYY-MM-DD date",
        )
        ctx.ledger.mark_stage(content_hash, Stage.FLAGGED, at=ctx.clock())
        return _Outcome.FLAGGED, content_hash

    fragment = dateroute.date_fragment(capture_date)
    dst = ctx.destination_root / fragment / src.name

    # Merge-by-hash: this content is already verified on the destination for its date. Honor verify-before-delete — drop the staging copy only once the physical destination copy proves out; if the ledger claims it but the file is gone or diverged, fall through and recopy from staging (the safe copy).
    if content_hash in ctx.ledger.hashes_on_destination(capture_date) and (
        dst.exists() and verify.verify_identical(src, dst, algo=ctx.algo).identical
    ):
        return _deliver(src, content_hash, _Outcome.DEDUPED, ctx)

    if dst.exists():
        existing_hash = hashing.hash_file(dst, algo=ctx.algo)
        if existing_hash == content_hash:
            # The destination already holds this exact file (a prior partial flush, or intake's own crash between copy and stage-mark) — adopt it, no recopy.
            return _deliver(src, content_hash, _Outcome.TO_DESTINATION, ctx)
        # Distinct content at the same date+name (the camera recycles its seq counter) — never overwrite a real file.
        ctx.anomaly.collision(
            path=src, dsc=dsc, dst=dst, src_hash=content_hash, existing_hash=existing_hash
        )
        ctx.ledger.mark_stage(content_hash, Stage.FLAGGED, at=ctx.clock())
        return _Outcome.FLAGGED, content_hash

    result = transfer.copy_verify(
        src, dst, copy=ctx.copy, algo=ctx.algo, max_attempts=ctx.max_attempts
    )
    if not result.identical:
        ctx.anomaly.verify_mismatch(
            path=src,
            dsc=dsc,
            target="destination",
            src_hash=result.src_hash,
            dst_hash=result.dst_hash,
            attempts=ctx.max_attempts,
        )
        ctx.ledger.mark_stage(content_hash, Stage.FLAGGED, at=ctx.clock())
        return _Outcome.FLAGGED, content_hash

    return _deliver(src, content_hash, _Outcome.TO_DESTINATION, ctx)


def run_flush(  # noqa: PLR0913 - each injected collaborator is a distinct, named, keyword-only seam
    *,
    staging_root: Path,
    destination_root: Path,
    raw_extension: str,
    ledger: Ledger,
    is_destination_mounted: Callable[[], bool],
    eject: Callable[[Path], None],
    anomaly: AnomalySink,
    copy: Callable[[Path, Path], object] = shutil.copy2,
    dry_run: bool = False,
    eject_when_drained: bool = True,
    max_attempts: int = transfer.DEFAULT_MAX_ATTEMPTS,
    algo: str = hashing.DEFAULT_ALGO,
    now: Callable[[], datetime.datetime] | None = None,
) -> FlushResult:
    """
    Drain `staging_root` onto the destination, hash-verified, then eject it if fully drained.

    Does nothing unless the destination is mounted (it must exist — without this guard a `mkdir` under an absent mount would silently write to the boot disk). Returns a `FlushResult` tallying what happened. The destination is ejected only when every enumerated file was delivered-or-deduped this run (`eject_when_drained`, never on a `dry_run`, never on an empty run).
    """
    clock = now or _utcnow
    if not is_destination_mounted():
        return FlushResult(
            enumerated=0,
            to_destination=0,
            deduped=0,
            flagged=0,
            flagged_hashes=(),
            dry_run=dry_run,
            ejected=False,
        )

    files = _staged_files(staging_root, raw_extension)
    ctx = _Context(
        ledger=ledger,
        destination_root=destination_root,
        staging_root=staging_root,
        copy=copy,
        anomaly=anomaly,
        dry_run=dry_run,
        max_attempts=max_attempts,
        algo=algo,
        clock=clock,
    )

    to_destination = deduped = flagged = 0
    flagged_hashes: list[str] = []
    for src in files:
        outcome, content_hash = _process_file(src, ctx)
        if outcome is _Outcome.TO_DESTINATION:
            to_destination += 1
        elif outcome is _Outcome.DEDUPED:
            deduped += 1
        else:
            flagged += 1
            flagged_hashes.append(content_hash)

    ejected = False
    if eject_when_drained and len(files) > 0 and flagged == 0 and not dry_run:
        eject(destination_root)
        ejected = True

    return FlushResult(
        enumerated=len(files),
        to_destination=to_destination,
        deduped=deduped,
        flagged=flagged,
        flagged_hashes=tuple(flagged_hashes),
        dry_run=dry_run,
        ejected=ejected,
    )
