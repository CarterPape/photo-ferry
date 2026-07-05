"""Tests for `flush` — the staging → destination drainer (merge-by-hash, copy → verify → delete)."""

from __future__ import annotations

import datetime
import json
import shutil
from typing import TYPE_CHECKING

from photo_ferry import hashing
from photo_ferry.anomaly import AnomalySink, open_anomaly_sink
from photo_ferry.flush import run_flush
from photo_ferry.ledger import Ledger, Stage

if TYPE_CHECKING:
    from pathlib import Path

_DATE = datetime.date(2024, 6, 15)
_DATE_STR = "2024-06-15"
_FRAGMENT = ("2024", "06", "2024-06-15")
_FIXED = datetime.datetime(2024, 6, 15, 12, 0, tzinfo=datetime.UTC)
_RAW_EXT = ".arw"


def _clock() -> datetime.datetime:
    return _FIXED


def _make_staging(tmp_path: Path, files: dict[str, bytes]) -> tuple[Path, dict[str, Path]]:
    """Build a staging tree; `files` maps a `<date>/<name>`-relative key to its bytes."""
    staging = tmp_path / "staging"
    paths: dict[str, Path] = {}
    for relkey, content in files.items():
        date_str, name = relkey.split("/")
        year, month, _ = date_str.split("-")
        path = staging / year / month / date_str / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        paths[relkey] = path
    return staging, paths


def _place_destination(tmp_path: Path, name: str, content: bytes) -> Path:
    """Drop a file at the destination's canonical path for `_DATE`."""
    path = tmp_path / "destination" / _FRAGMENT[0] / _FRAGMENT[1] / _FRAGMENT[2] / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _seed_staged(
    ledger: Ledger, *, content: bytes, dsc: str, destination_verified: bool = False
) -> str:
    """Record the ledger rows intake would have left for a staged file; return its hash."""
    content_hash = _hash_of(content)
    ledger.record_discovery(
        content_hash=content_hash,
        hash_algo=hashing.DEFAULT_ALGO,
        dsc=dsc,
        capture_date=_DATE,
        byte_size=len(content),
    )
    ledger.mark_stage(content_hash, Stage.STAGED)
    ledger.mark_stage(content_hash, Stage.STAGED_VERIFIED)
    if destination_verified:
        ledger.mark_stage(content_hash, Stage.DESTINATION)
        ledger.mark_stage(content_hash, Stage.DESTINATION_VERIFIED)
    return content_hash


class _Eject:
    """Records the volumes it was asked to eject."""

    def __init__(self) -> None:
        self.calls: list[Path] = []

    def __call__(self, volume: Path) -> None:
        self.calls.append(volume)


class _SpyCopy:
    """A real copy that counts invocations (to prove a dedup/adopt skipped the copy)."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, src: Path, dst: Path) -> None:
        self.calls += 1
        shutil.copy2(src, dst)


class _FlakyCopy:
    """Writes wrong bytes for the first `fail_times` calls, then copies correctly."""

    def __init__(self, fail_times: int) -> None:
        self.fail_times = fail_times
        self.calls = 0

    def __call__(self, src: Path, dst: Path) -> None:
        self.calls += 1
        if self.calls <= self.fail_times:
            dst.write_bytes(b"corrupt")
        else:
            shutil.copy2(src, dst)


def _bad_copy(src: Path, dst: Path) -> None:  # noqa: ARG001 - signature must match the copy seam
    dst.write_bytes(b"corrupt")


def _sink(tmp_path: Path) -> AnomalySink:
    return open_anomaly_sink(tmp_path / "logs", now=_clock)


def _events(tmp_path: Path) -> list[str]:
    log = tmp_path / "logs" / "anomaly.jsonl"
    if not log.exists():
        return []
    return [json.loads(line)["event"] for line in log.read_text(encoding="utf-8").splitlines()]


def _hash_of(content: bytes) -> str:
    import hashlib  # noqa: PLC0415 - local to the test helper

    return hashlib.new(hashing.DEFAULT_ALGO, content).hexdigest()


def test_drains_staged_file_to_destination(tmp_path: Path) -> None:
    staging, paths = _make_staging(
        tmp_path, {f"{_DATE_STR}/DSC0001.ARW": b"photo-1", f"{_DATE_STR}/sidecar.JPG": b"jpg"}
    )
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        _seed_staged(ledger, content=b"photo-1", dsc="DSC0001")
        result = run_flush(
            staging_root=staging,
            destination_root=tmp_path / "destination",
            raw_extension=_RAW_EXT,
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            # No injected clock — exercises flush's default tz-aware UTC stamp.
        )
        entry = ledger.get_by_hash(_hash_of(b"photo-1"))
    sink.close()

    dst = tmp_path / "destination" / _FRAGMENT[0] / _FRAGMENT[1] / _FRAGMENT[2] / "DSC0001.ARW"
    assert result.enumerated == 1  # the .JPG sidecar is not ferriable
    assert result.to_destination == 1
    assert result.ejected is True
    assert eject.calls == [tmp_path / "destination"]
    assert dst.read_bytes() == b"photo-1"
    assert not paths[f"{_DATE_STR}/DSC0001.ARW"].exists()  # deleted from staging
    assert paths[f"{_DATE_STR}/sidecar.JPG"].exists()  # the non-.ARW is left untouched
    assert entry is not None
    assert entry.destination_verified_at is not None


def test_destination_absent_is_a_noop(tmp_path: Path) -> None:
    staging, paths = _make_staging(tmp_path, {f"{_DATE_STR}/DSC0001.ARW": b"photo-1"})
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        _seed_staged(ledger, content=b"photo-1", dsc="DSC0001")
        result = run_flush(
            staging_root=staging,
            destination_root=tmp_path / "destination",
            raw_extension=_RAW_EXT,
            ledger=ledger,
            is_destination_mounted=lambda: False,
            eject=eject,
            anomaly=sink,
            now=_clock,
        )
    sink.close()

    assert result.enumerated == 0
    assert result.ejected is False
    assert eject.calls == []
    assert paths[f"{_DATE_STR}/DSC0001.ARW"].exists()  # staging untouched


def test_merge_by_hash_drops_redundant_staging_copy(tmp_path: Path) -> None:
    staging, paths = _make_staging(tmp_path, {f"{_DATE_STR}/DSC0001.ARW": b"photo-1"})
    spy = _SpyCopy()
    sink, eject = _sink(tmp_path), _Eject()
    destination = _place_destination(tmp_path, "DSC0001.ARW", b"photo-1")
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        _seed_staged(ledger, content=b"photo-1", dsc="DSC0001", destination_verified=True)
        result = run_flush(
            staging_root=staging,
            destination_root=tmp_path / "destination",
            raw_extension=_RAW_EXT,
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            copy=spy,
            now=_clock,
        )
    sink.close()

    assert spy.calls == 0  # already on the destination — never recopied
    assert result.deduped == 1
    assert result.to_destination == 0
    assert result.ejected is True
    assert not paths[f"{_DATE_STR}/DSC0001.ARW"].exists()  # redundant staging copy dropped
    assert destination.read_bytes() == b"photo-1"  # the destination copy untouched


def test_merge_by_hash_recopies_when_destination_copy_missing(tmp_path: Path) -> None:
    staging, paths = _make_staging(tmp_path, {f"{_DATE_STR}/DSC0001.ARW": b"photo-1"})
    spy = _SpyCopy()
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        # Ledger claims destination-verified, but the destination file is gone — staging is the safe copy.
        _seed_staged(ledger, content=b"photo-1", dsc="DSC0001", destination_verified=True)
        result = run_flush(
            staging_root=staging,
            destination_root=tmp_path / "destination",
            raw_extension=_RAW_EXT,
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            copy=spy,
            now=_clock,
        )
    sink.close()

    assert spy.calls == 1  # recopied from staging
    assert result.to_destination == 1
    assert (tmp_path / "destination").joinpath(*_FRAGMENT, "DSC0001.ARW").exists()
    assert not paths[f"{_DATE_STR}/DSC0001.ARW"].exists()


def test_merge_by_hash_flags_collision_when_destination_copy_corrupted(tmp_path: Path) -> None:
    staging, paths = _make_staging(tmp_path, {f"{_DATE_STR}/DSC0001.ARW": b"photo-1"})
    sink, eject = _sink(tmp_path), _Eject()
    destination = _place_destination(tmp_path, "DSC0001.ARW", b"CORRUPTED")
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        # Ledger claims destination-verified, but the file there no longer matches — never overwrite it.
        _seed_staged(ledger, content=b"photo-1", dsc="DSC0001", destination_verified=True)
        result = run_flush(
            staging_root=staging,
            destination_root=tmp_path / "destination",
            raw_extension=_RAW_EXT,
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            now=_clock,
        )
    sink.close()

    assert result.flagged == 1
    assert result.ejected is False
    assert _events(tmp_path) == ["collision"]
    assert paths[f"{_DATE_STR}/DSC0001.ARW"].exists()  # staged copy left safe
    assert destination.read_bytes() == b"CORRUPTED"  # never overwritten


def test_adopts_matching_destination_copy_without_recopy(tmp_path: Path) -> None:
    # The destination already holds the exact file (a prior partial flush) but the ledger never recorded it.
    staging, paths = _make_staging(tmp_path, {f"{_DATE_STR}/DSC0001.ARW": b"photo-1"})
    spy = _SpyCopy()
    sink, eject = _sink(tmp_path), _Eject()
    _place_destination(tmp_path, "DSC0001.ARW", b"photo-1")
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        _seed_staged(ledger, content=b"photo-1", dsc="DSC0001")  # staged-verified, not destination
        result = run_flush(
            staging_root=staging,
            destination_root=tmp_path / "destination",
            raw_extension=_RAW_EXT,
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            copy=spy,
            now=_clock,
        )
        entry = ledger.get_by_hash(_hash_of(b"photo-1"))
    sink.close()

    assert spy.calls == 0  # adopted the existing copy
    assert result.to_destination == 1
    assert not paths[f"{_DATE_STR}/DSC0001.ARW"].exists()
    assert entry is not None
    assert entry.destination_verified_at is not None


def test_collision_leaves_staged_file(tmp_path: Path) -> None:
    staging, paths = _make_staging(tmp_path, {f"{_DATE_STR}/DSC0001.ARW": b"photo-1"})
    sink, eject = _sink(tmp_path), _Eject()
    destination = _place_destination(tmp_path, "DSC0001.ARW", b"different")
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        content_hash = _seed_staged(ledger, content=b"photo-1", dsc="DSC0001")
        result = run_flush(
            staging_root=staging,
            destination_root=tmp_path / "destination",
            raw_extension=_RAW_EXT,
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            now=_clock,
        )
        entry = ledger.get_by_hash(content_hash)
    sink.close()

    assert result.flagged == 1
    assert result.flagged_hashes == (content_hash,)
    assert result.ejected is False
    assert _events(tmp_path) == ["collision"]
    assert paths[f"{_DATE_STR}/DSC0001.ARW"].exists()  # never deleted — staging is the safe copy
    assert destination.read_bytes() == b"different"  # never overwritten
    assert entry is not None
    assert entry.flagged_at is not None


def test_mismatch_retries_then_flags(tmp_path: Path) -> None:
    staging, paths = _make_staging(tmp_path, {f"{_DATE_STR}/DSC0001.ARW": b"photo-1"})
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        content_hash = _seed_staged(ledger, content=b"photo-1", dsc="DSC0001")
        result = run_flush(
            staging_root=staging,
            destination_root=tmp_path / "destination",
            raw_extension=_RAW_EXT,
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            copy=_bad_copy,  # never verifies
            max_attempts=3,
            now=_clock,
        )
        entry = ledger.get_by_hash(content_hash)
    sink.close()

    assert result.flagged == 1
    assert result.ejected is False
    assert eject.calls == []
    assert _events(tmp_path) == ["verify_mismatch"]
    assert paths[f"{_DATE_STR}/DSC0001.ARW"].exists()  # left in staging, never deleted
    assert entry is not None
    assert entry.flagged_at is not None


def test_transient_copy_failure_recovers(tmp_path: Path) -> None:
    staging, paths = _make_staging(tmp_path, {f"{_DATE_STR}/DSC0001.ARW": b"photo-1"})
    flaky = _FlakyCopy(fail_times=1)  # wrong on attempt 1, correct on attempt 2
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        _seed_staged(ledger, content=b"photo-1", dsc="DSC0001")
        result = run_flush(
            staging_root=staging,
            destination_root=tmp_path / "destination",
            raw_extension=_RAW_EXT,
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            copy=flaky,
            now=_clock,
        )
    sink.close()

    assert result.to_destination == 1
    assert flaky.calls == 2
    assert result.flagged == 0
    assert not paths[f"{_DATE_STR}/DSC0001.ARW"].exists()
    assert _events(tmp_path) == []


def test_dry_run_copies_but_never_deletes_or_ejects(tmp_path: Path) -> None:
    staging, paths = _make_staging(tmp_path, {f"{_DATE_STR}/DSC0001.ARW": b"photo-1"})
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        _seed_staged(ledger, content=b"photo-1", dsc="DSC0001")
        result = run_flush(
            staging_root=staging,
            destination_root=tmp_path / "destination",
            raw_extension=_RAW_EXT,
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            dry_run=True,
            now=_clock,
        )
        entry = ledger.get_by_hash(_hash_of(b"photo-1"))
    sink.close()

    assert result.to_destination == 1
    assert result.dry_run is True
    assert result.ejected is False
    assert eject.calls == []
    assert paths[f"{_DATE_STR}/DSC0001.ARW"].exists()  # still in staging
    assert (tmp_path / "destination").joinpath(*_FRAGMENT, "DSC0001.ARW").exists()  # copy made
    assert entry is not None
    assert entry.destination_verified_at is not None  # the copy genuinely verified


def test_eject_disabled_keeps_destination(tmp_path: Path) -> None:
    staging, paths = _make_staging(tmp_path, {f"{_DATE_STR}/DSC0001.ARW": b"photo-1"})
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        _seed_staged(ledger, content=b"photo-1", dsc="DSC0001")
        result = run_flush(
            staging_root=staging,
            destination_root=tmp_path / "destination",
            raw_extension=_RAW_EXT,
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            eject_when_drained=False,
            now=_clock,
        )
    sink.close()

    assert result.to_destination == 1
    assert result.ejected is False  # drained, but eject was disabled
    assert eject.calls == []
    assert not paths[f"{_DATE_STR}/DSC0001.ARW"].exists()  # still drained


def test_unparseable_staging_folder_is_flagged(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    stray = staging / "not-a-date" / "DSC0001.ARW"
    stray.parent.mkdir(parents=True)
    stray.write_bytes(b"photo-1")
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_flush(
            staging_root=staging,
            destination_root=tmp_path / "destination",
            raw_extension=_RAW_EXT,
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            now=_clock,
        )
    sink.close()

    assert result.enumerated == 1
    assert result.flagged == 1
    assert result.ejected is False
    assert _events(tmp_path) == ["unparseable_staging_path"]
    assert stray.exists()  # left where it was


def test_empty_staging_is_a_noop(tmp_path: Path) -> None:
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_flush(
            staging_root=tmp_path / "staging",  # never created
            destination_root=tmp_path / "destination",
            raw_extension=_RAW_EXT,
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            now=_clock,
        )
    sink.close()

    assert result.enumerated == 0
    assert result.ejected is False  # never eject when nothing was drained
    assert eject.calls == []
