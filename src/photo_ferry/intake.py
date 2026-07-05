"""
The intake pump — empty the camera card onto the best durable target, hash-verified.

This is where photo-ferry's destructive I/O begins. For each ferriable file on the card: read its capture date, pick a target **per file** (the destination drive if mounted right now, else internal-disk staging — so a mid-run drive yank simply spills the rest to staging), copy it into `target/<YYYY>/<MM>/YYYY-MM-DD/`, verify the copy by full-content hash on both sides, and **only once verified, delete it from the card** (the load-bearing safety invariant). When the card is fully emptied, eject it.

Mismatch is isolated per file: a copy that won't verify after a few attempts is **left on the card**, flagged in the ledger, and logged to the `anomaly` sink — and the pump keeps going. One bad file never blocks the card. A `--dry-run` does everything but the delete and eject, for a first-run confidence period.

Everything is **injected** so the pump is hermetically testable: the ledger instance, the staging/destination roots, the "is the destination mounted?" probe, the `eject` syscall, the EXIF reader, and the copy function. The two genuinely-untestable OS touchpoints (`diskutil eject`, the real mount probe) have `# pragma: no cover` wrapper bodies the `guard` wires up; the single-instance lock also belongs to that guard entrypoint, not here.
"""

from __future__ import annotations

import contextlib
import datetime
import enum
import shutil
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING

from photo_ferry import dateroute, exif, hashing, identify, transfer, verify
from photo_ferry.ledger import Stage

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from photo_ferry.anomaly import AnomalySink
    from photo_ferry.exif import ExifRecord
    from photo_ferry.ledger import Ledger, LedgerEntry


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


@dataclass(frozen=True)
class IntakeResult:
    """
    The summary of one intake run.

    `to_destination`/`to_staging` count files verified at that target **this run** (and deleted from the card, unless `dry_run`). `flagged_hashes` is the notify seam — the later `guard` bite reads it to surface "N files need a look" without intake depending on the notification subsystem.
    """

    enumerated: int
    unreadable: int
    to_destination: int
    to_staging: int
    flagged: int
    flagged_hashes: tuple[str, ...]
    dry_run: bool
    ejected: bool


class _Outcome(enum.Enum):
    """The disposition of a single readable file (the unreadable case is handled before dispatch)."""

    TO_DESTINATION = enum.auto()
    TO_STAGING = enum.auto()
    FLAGGED = enum.auto()


@dataclass(frozen=True)
class _Target:
    """A copy destination plus the ledger stages and tally bucket it implies."""

    root: Path
    arrived: Stage
    verified: Stage
    outcome: _Outcome
    label: str  # "destination" | "staging" — the anomaly-log target name.


@dataclass(frozen=True)
class _Context:
    """The per-run invariants, bundled so the per-file helpers take one tidy argument."""

    ledger: Ledger
    destination_root: Path
    staging_root: Path
    is_destination_mounted: Callable[[], bool]
    copy: Callable[[Path, Path], object]
    anomaly: AnomalySink
    dry_run: bool
    max_attempts: int
    algo: str
    clock: Callable[[], datetime.datetime]


def _destination_target(ctx: _Context) -> _Target:
    return _Target(
        ctx.destination_root,
        Stage.DESTINATION,
        Stage.DESTINATION_VERIFIED,
        _Outcome.TO_DESTINATION,
        "destination",
    )


def _staging_target(ctx: _Context) -> _Target:
    return _Target(
        ctx.staging_root, Stage.STAGED, Stage.STAGED_VERIFIED, _Outcome.TO_STAGING, "staging"
    )


def _resumed_target(entry: LedgerEntry, ctx: _Context) -> _Target | None:
    """
    Return the target a prior run already verified this file onto, or `None` if it never landed.

    Resume trusts where the file *already* is, not where the card is plugged in now — re-routing a staged copy to the destination is the flush pump's job, never intake's.
    """
    if entry.destination_verified_at is not None:
        return _destination_target(ctx)
    if entry.staged_verified_at is not None:
        return _staging_target(ctx)
    return None


def _fresh_target(ctx: _Context) -> _Target:
    """Pick this file's target by probing the destination **now** — the drive if mounted, else staging."""
    return _destination_target(ctx) if ctx.is_destination_mounted() else _staging_target(ctx)


def _deliver(src: Path, content_hash: str, target: _Target, ctx: _Context) -> tuple[_Outcome, str]:
    """
    Stamp arrival + verification, then (unless `dry_run`) delete the card original and stamp it.

    All stage marks are first-write-wins, so a resumed delivery re-stamps nothing; only the delete is genuinely repeated work and it's guarded by the card file's existence.
    """
    ctx.ledger.mark_stage(content_hash, target.arrived, at=ctx.clock())
    ctx.ledger.mark_stage(content_hash, target.verified, at=ctx.clock())
    if not ctx.dry_run:
        src.unlink()
        ctx.ledger.mark_stage(content_hash, Stage.CARD_DELETED, at=ctx.clock())
    return target.outcome, content_hash


def _process_file(src: Path, record: ExifRecord, ctx: _Context) -> tuple[_Outcome, str]:
    """
    Ferry one readable file: discover, (maybe resume), pick target, copy→verify→deliver.

    Returns the file's outcome and its content hash (the hash is the flag key when the outcome is `FLAGGED`, and harmless otherwise).
    """
    capture = record.captured_at  # naive-local wall-clock — never coerced to UTC.
    content_hash = hashing.hash_file(src, algo=ctx.algo)
    dsc = identify.dsc_stem(src)
    entry = ctx.ledger.record_discovery(
        content_hash=content_hash,
        hash_algo=ctx.algo,
        dsc=dsc,
        capture_date=capture.date(),
        byte_size=src.stat().st_size,
        at=ctx.clock(),
    )
    fragment = dateroute.date_fragment(capture)

    resumed = _resumed_target(entry, ctx)
    if resumed is not None:
        prior_dst = resumed.root / fragment / src.name
        if prior_dst.exists() and verify.verify_identical(src, prior_dst, algo=ctx.algo).identical:
            return _deliver(src, content_hash, resumed, ctx)

    target = _fresh_target(ctx)
    dst = target.root / fragment / src.name
    if dst.exists():
        existing_hash = hashing.hash_file(dst, algo=ctx.algo)
        if existing_hash == content_hash:
            # Already copied (a crash between copy and stage-mark, or a prior dry-run) — adopt it.
            return _deliver(src, content_hash, target, ctx)
        # Distinct content at the same date+name (the camera reset its seq counter across DCIM folders). Deliberate policy: flag it and leave it on the card — never overwrite a real file, and never silently auto-rename. The card won't eject until the clash is resolved by hand.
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
            target=target.label,
            src_hash=result.src_hash,
            dst_hash=result.dst_hash,
            attempts=ctx.max_attempts,
        )
        ctx.ledger.mark_stage(content_hash, Stage.FLAGGED, at=ctx.clock())
        return _Outcome.FLAGGED, content_hash

    return _deliver(src, content_hash, target, ctx)


def _sweep_empty_dcim_dirs(card_volume: Path) -> None:
    """
    Remove each now-empty DCIM session subfolder the camera left behind, keeping `DCIM/` itself.

    After intake carries a card's files off, the camera's session subfolders (`10060620/`, `10160621/`, …) linger as empty husks and accumulate across shoots. `rmdir` refuses a non-empty directory, so a session folder still holding a flagged or unreadable file intake deliberately left behind is skipped for free — no emptiness check, and never a recursive delete that could wipe unferried frames. A stray file directly under `DCIM/` raises the same `OSError` and is likewise left alone.
    """
    for child in sorted((card_volume / "DCIM").iterdir()):
        # `rmdir` raises on a non-empty dir (a flagged/unreadable file lives here), a stray file, or an already-gone child — all cases we want to leave untouched.
        with contextlib.suppress(OSError):
            child.rmdir()


def run_intake(  # noqa: PLR0913 - each injected collaborator is a distinct, named, keyword-only seam
    *,
    card_volume: Path,
    card_label: str,
    raw_extension: str,
    staging_root: Path,
    destination_root: Path,
    ledger: Ledger,
    is_destination_mounted: Callable[[], bool],
    eject: Callable[[Path], None],
    anomaly: AnomalySink,
    read_exif: Callable[[list[Path]], list[ExifRecord]] = exif.read_exif,
    copy: Callable[[Path, Path], object] = shutil.copy2,
    dry_run: bool = False,
    max_attempts: int = transfer.DEFAULT_MAX_ATTEMPTS,
    algo: str = hashing.DEFAULT_ALGO,
    now: Callable[[], datetime.datetime] | None = None,
) -> IntakeResult:
    """
    Empty `card_volume` onto the destination-or-staging, hash-verified, then eject it if fully cleared.

    Belt-and-suspenders: does nothing unless `card_volume` is the camera card (name matches `card_label` + a `DCIM/` dir). Files with no parseable capture date are left on the card and logged `unreadable` (they also keep the card from ejecting — the intended "look at me" signal). Returns an `IntakeResult` tallying what happened. The card is ejected only when every enumerated file was verified-and-deleted this run (never on a `dry_run`, never on an already-empty card).

    After the per-file loop (and outside `dry_run`), every now-empty DCIM session subfolder is swept off the card so the camera's husks don't accumulate; a folder still holding a flagged/unreadable file survives the sweep, and `DCIM/` itself is always preserved.
    """
    clock = now or _utcnow
    if not identify.is_camera_card(card_volume, card_label):
        return IntakeResult(
            enumerated=0,
            unreadable=0,
            to_destination=0,
            to_staging=0,
            flagged=0,
            flagged_hashes=(),
            dry_run=dry_run,
            ejected=False,
        )

    paths = identify.ferriable_files(card_volume, raw_extension)
    by_path = {record.path: record for record in read_exif(paths)}
    ctx = _Context(
        ledger=ledger,
        destination_root=destination_root,
        staging_root=staging_root,
        is_destination_mounted=is_destination_mounted,
        copy=copy,
        anomaly=anomaly,
        dry_run=dry_run,
        max_attempts=max_attempts,
        algo=algo,
        clock=clock,
    )

    unreadable = to_destination = to_staging = flagged = 0
    flagged_hashes: list[str] = []
    for src in paths:
        record = by_path.get(src)
        if record is None:
            anomaly.unreadable(path=src)
            unreadable += 1
            continue
        outcome, content_hash = _process_file(src, record, ctx)
        if outcome is _Outcome.TO_DESTINATION:
            to_destination += 1
        elif outcome is _Outcome.TO_STAGING:
            to_staging += 1
        else:
            flagged += 1
            flagged_hashes.append(content_hash)

    if not dry_run:
        _sweep_empty_dcim_dirs(card_volume)

    ejected = False
    if len(paths) > 0 and unreadable == 0 and flagged == 0 and not dry_run:
        eject(card_volume)
        ejected = True

    return IntakeResult(
        enumerated=len(paths),
        unreadable=unreadable,
        to_destination=to_destination,
        to_staging=to_staging,
        flagged=flagged,
        flagged_hashes=tuple(flagged_hashes),
        dry_run=dry_run,
        ejected=ejected,
    )


def real_eject(volume: Path) -> None:  # pragma: no cover - shells out to the diskutil binary
    """Eject `volume` via `diskutil` — the guard bite wires this in as intake's `eject`."""
    # diskutil is the trusted macOS volume tool, resolved from PATH by design.
    subprocess.run(["diskutil", "eject", str(volume)], check=True)  # noqa: S603, S607


def make_destination_probe(
    destination_root: Path,
) -> Callable[[], bool]:  # pragma: no cover - real mount probe wired by the guard
    """Build the real "is the destination mounted?" probe — true iff `destination_root` exists on disk."""

    def probe() -> bool:
        return destination_root.exists()

    return probe
