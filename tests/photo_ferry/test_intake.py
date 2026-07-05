"""Tests for `intake` — the card-emptying pump (copy → verify → delete → eject)."""

from __future__ import annotations

import datetime
import json
import shutil
from typing import TYPE_CHECKING

from photo_ferry import hashing
from photo_ferry.anomaly import AnomalySink, open_anomaly_sink
from photo_ferry.exif import ExifRecord
from photo_ferry.intake import run_intake
from photo_ferry.ledger import Ledger, Stage

if TYPE_CHECKING:
    from collections.abc import Callable, Container
    from pathlib import Path

# Naive-local evening capture — the exact case a UTC shift would roll into the next day's folder.
_CAPTURE = datetime.datetime(2024, 6, 15, 21, 0, 1)  # noqa: DTZ001 - naive on purpose
_FRAGMENT = ("2024", "06", "2024-06-15")
_FIXED = datetime.datetime(2024, 6, 15, 12, 0, tzinfo=datetime.UTC)
_CARD_LABEL = "TestCard"
_RAW_EXT = ".arw"


def _clock() -> datetime.datetime:
    return _FIXED


def _make_card(tmp_path: Path, files: dict[str, bytes]) -> tuple[Path, dict[str, Path]]:
    """Build a fake camera card; `files` maps a `DCIM/`-relative path to its bytes."""
    card = tmp_path / _CARD_LABEL
    paths: dict[str, Path] = {}
    for relname, content in files.items():
        path = card / "DCIM" / relname
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        paths[relname] = path
    (card / "DCIM").mkdir(parents=True, exist_ok=True)  # ensure DCIM/ exists even with no files
    return card, paths


def _reader(
    *,
    unreadable: Container[str] = frozenset(),
    capture: datetime.datetime = _CAPTURE,
) -> Callable[[list[Path]], list[ExifRecord]]:
    """Return a fake `read_exif`: one record per path, minus any name in `unreadable`."""

    def read(paths: list[Path]) -> list[ExifRecord]:
        return [
            ExifRecord(path=path, captured_at=capture)
            for path in paths
            if path.name not in unreadable
        ]

    return read


class _Eject:
    """Records the volumes it was asked to eject."""

    def __init__(self) -> None:
        self.calls: list[Path] = []

    def __call__(self, volume: Path) -> None:
        self.calls.append(volume)


class _MountSeq:
    """Returns a scripted sequence of mount states, holding the last value once exhausted."""

    def __init__(self, values: list[bool]) -> None:
        self._values = values
        self._index = 0

    def __call__(self) -> bool:
        value = self._values[min(self._index, len(self._values) - 1)]
        self._index += 1
        return value


class _SpyCopy:
    """A real copy that counts invocations (to prove a resume skipped the copy)."""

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


def _hash(path: Path) -> str:
    return hashing.hash_file(path)


def test_destination_path(tmp_path: Path) -> None:
    card, paths = _make_card(tmp_path, {"100/DSC01234.ARW": b"photo-1"})
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            # No injected clock — exercises intake's default tz-aware UTC stamp.
        )
        entry = ledger.get_by_hash(_hash_of(b"photo-1"))
    sink.close()

    dst = tmp_path / "destination" / _FRAGMENT[0] / _FRAGMENT[1] / _FRAGMENT[2] / "DSC01234.ARW"
    assert result.to_destination == 1
    assert result.enumerated == 1
    assert result.ejected is True
    assert eject.calls == [card]
    assert dst.read_bytes() == b"photo-1"
    assert not paths["100/DSC01234.ARW"].exists()  # deleted from the card
    assert entry is not None
    assert entry.destination_verified_at is not None
    assert entry.card_deleted_at is not None


def test_staging_path_when_destination_absent(tmp_path: Path) -> None:
    card, paths = _make_card(tmp_path, {"100/DSC01234.ARW": b"photo-1"})
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: False,
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            now=_clock,
        )
        entry = ledger.get_by_hash(_hash_of(b"photo-1"))
    sink.close()

    dst = tmp_path / "staging" / _FRAGMENT[0] / _FRAGMENT[1] / _FRAGMENT[2] / "DSC01234.ARW"
    assert result.to_staging == 1
    assert result.ejected is True
    assert dst.read_bytes() == b"photo-1"
    assert not paths["100/DSC01234.ARW"].exists()
    assert entry is not None
    assert entry.staged_verified_at is not None


def test_destination_yanked_mid_run(tmp_path: Path) -> None:
    card, paths = _make_card(tmp_path, {"100/DSC0001.ARW": b"first", "100/DSC0002.ARW": b"second"})
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=_MountSeq([True, False]),  # yanked after the first file
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            now=_clock,
        )
    sink.close()

    assert result.to_destination == 1
    assert result.to_staging == 1
    assert result.ejected is True
    assert (tmp_path / "destination").joinpath(*_FRAGMENT, "DSC0001.ARW").exists()
    assert (tmp_path / "staging").joinpath(*_FRAGMENT, "DSC0002.ARW").exists()
    assert not paths["100/DSC0001.ARW"].exists()
    assert not paths["100/DSC0002.ARW"].exists()


def test_mismatch_retries_then_flags(tmp_path: Path) -> None:
    card, paths = _make_card(tmp_path, {"100/DSC0001.ARW": b"photo-1"})
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            copy=_bad_copy,  # never verifies
            max_attempts=3,
            now=_clock,
        )
        entry = ledger.get_by_hash(_hash_of(b"photo-1"))
    sink.close()

    assert result.flagged == 1
    assert result.flagged_hashes == (_hash_of(b"photo-1"),)
    assert result.ejected is False
    assert eject.calls == []  # never eject a card with a file still on it
    assert paths["100/DSC0001.ARW"].exists()  # left on the card, never deleted
    assert _events(tmp_path) == ["verify_mismatch"]
    assert entry is not None
    assert entry.flagged_at is not None
    assert entry.card_deleted_at is None


def test_transient_copy_failure_recovers(tmp_path: Path) -> None:
    card, paths = _make_card(tmp_path, {"100/DSC0001.ARW": b"photo-1"})
    sink, eject = _sink(tmp_path), _Eject()
    flaky = _FlakyCopy(fail_times=1)  # wrong on attempt 1, correct on attempt 2
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            copy=flaky,
            now=_clock,
        )
    sink.close()

    assert result.to_destination == 1
    assert flaky.calls == 2
    assert result.flagged == 0
    assert not paths["100/DSC0001.ARW"].exists()
    assert _events(tmp_path) == []


def test_dry_run_copies_but_never_deletes_or_ejects(tmp_path: Path) -> None:
    card, paths = _make_card(tmp_path, {"100/DSC0001.ARW": b"photo-1"})
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            dry_run=True,
            now=_clock,
        )
        entry = ledger.get_by_hash(_hash_of(b"photo-1"))
    sink.close()

    assert result.to_destination == 1
    assert result.dry_run is True
    assert result.ejected is False
    assert eject.calls == []
    assert paths["100/DSC0001.ARW"].exists()  # still on the card
    assert (tmp_path / "destination").joinpath(*_FRAGMENT, "DSC0001.ARW").exists()  # copy made
    assert entry is not None
    assert entry.destination_verified_at is not None  # the copy genuinely verified
    assert entry.card_deleted_at is None  # but the card was never touched


def test_resume_skips_copy_when_verified_copy_present(tmp_path: Path) -> None:
    card, paths = _make_card(tmp_path, {"100/DSC0001.ARW": b"photo-1"})
    content_hash = _hash_of(b"photo-1")
    spy = _SpyCopy()
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        # Pre-seed: a prior run already staged-and-verified this file.
        ledger.record_discovery(
            content_hash=content_hash,
            hash_algo=hashing.DEFAULT_ALGO,
            dsc="DSC0001",
            capture_date=_CAPTURE.date(),
            byte_size=len(b"photo-1"),
        )
        ledger.mark_stage(content_hash, Stage.STAGED)
        ledger.mark_stage(content_hash, Stage.STAGED_VERIFIED)
        staged = tmp_path / "staging" / _FRAGMENT[0] / _FRAGMENT[1] / _FRAGMENT[2] / "DSC0001.ARW"
        staged.parent.mkdir(parents=True)
        staged.write_bytes(b"photo-1")  # the matching, already-verified copy

        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,  # ignored — resume trusts where it already landed
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            copy=spy,
            now=_clock,
        )
    sink.close()

    assert spy.calls == 0  # nothing recopied
    assert result.to_staging == 1
    assert not paths["100/DSC0001.ARW"].exists()  # re-verified, then deleted


def test_resume_skips_copy_when_destination_verified(tmp_path: Path) -> None:
    card, paths = _make_card(tmp_path, {"100/DSC0001.ARW": b"photo-1"})
    content_hash = _hash_of(b"photo-1")
    spy = _SpyCopy()
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        ledger.record_discovery(
            content_hash=content_hash,
            hash_algo=hashing.DEFAULT_ALGO,
            dsc="DSC0001",
            capture_date=_CAPTURE.date(),
            byte_size=len(b"photo-1"),
        )
        ledger.mark_stage(content_hash, Stage.DESTINATION_VERIFIED)
        landed = (
            tmp_path / "destination" / _FRAGMENT[0] / _FRAGMENT[1] / _FRAGMENT[2] / "DSC0001.ARW"
        )
        landed.parent.mkdir(parents=True)
        landed.write_bytes(b"photo-1")
        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: False,  # resume trusts where it landed, not the mount
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            copy=spy,
            now=_clock,
        )
    sink.close()

    assert spy.calls == 0
    assert result.to_destination == 1
    assert not paths["100/DSC0001.ARW"].exists()


def test_resume_recopies_when_prior_copy_missing(tmp_path: Path) -> None:
    card, _ = _make_card(tmp_path, {"100/DSC0001.ARW": b"photo-1"})
    content_hash = _hash_of(b"photo-1")
    spy = _SpyCopy()
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        ledger.record_discovery(
            content_hash=content_hash,
            hash_algo=hashing.DEFAULT_ALGO,
            dsc="DSC0001",
            capture_date=_CAPTURE.date(),
            byte_size=len(b"photo-1"),
        )
        ledger.mark_stage(content_hash, Stage.STAGED_VERIFIED)  # ledger says verified...
        # ...but the staged copy is gone, so intake must re-copy to the current target.
        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            copy=spy,
            now=_clock,
        )
    sink.close()

    assert spy.calls == 1
    assert result.to_destination == 1
    assert (tmp_path / "destination").joinpath(*_FRAGMENT, "DSC0001.ARW").exists()


def test_resume_with_corrupted_prior_copy_flags_collision(tmp_path: Path) -> None:
    card, paths = _make_card(tmp_path, {"100/DSC0001.ARW": b"photo-1"})
    content_hash = _hash_of(b"photo-1")
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        ledger.record_discovery(
            content_hash=content_hash,
            hash_algo=hashing.DEFAULT_ALGO,
            dsc="DSC0001",
            capture_date=_CAPTURE.date(),
            byte_size=len(b"photo-1"),
        )
        ledger.mark_stage(content_hash, Stage.STAGED_VERIFIED)
        staged = tmp_path / "staging" / _FRAGMENT[0] / _FRAGMENT[1] / _FRAGMENT[2] / "DSC0001.ARW"
        staged.parent.mkdir(parents=True)
        staged.write_bytes(b"CORRUPTED")  # prior copy no longer matches
        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: False,  # fresh target lands on the same staging path
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            now=_clock,
        )
    sink.close()

    assert result.flagged == 1
    assert _events(tmp_path) == ["collision"]
    assert paths["100/DSC0001.ARW"].exists()  # never deleted — the card file is the safe copy


def test_adopts_matching_existing_copy_without_recopy(tmp_path: Path) -> None:
    # A prior run copied + verified but crashed before stamping the ledger; the dst matches.
    card, paths = _make_card(tmp_path, {"100/DSC0001.ARW": b"photo-1"})
    spy = _SpyCopy()
    sink, eject = _sink(tmp_path), _Eject()
    dst = tmp_path / "destination" / _FRAGMENT[0] / _FRAGMENT[1] / _FRAGMENT[2] / "DSC0001.ARW"
    dst.parent.mkdir(parents=True)
    dst.write_bytes(b"photo-1")
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            copy=spy,
            now=_clock,
        )
    sink.close()

    assert spy.calls == 0  # adopted the existing copy
    assert result.to_destination == 1
    assert not paths["100/DSC0001.ARW"].exists()


def test_unreadable_file_is_left_on_card(tmp_path: Path) -> None:
    card, paths = _make_card(tmp_path, {"100/DSC0001.ARW": b"good", "100/DSC9999.ARW": b"undated"})
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            read_exif=_reader(unreadable={"DSC9999.ARW"}),
            now=_clock,
        )
    sink.close()

    assert result.enumerated == 2
    assert result.unreadable == 1
    assert result.to_destination == 1
    assert result.ejected is False  # a leftover file blocks the eject
    assert eject.calls == []
    assert paths["100/DSC9999.ARW"].exists()  # the undated file stays put
    assert not paths["100/DSC0001.ARW"].exists()
    assert _events(tmp_path) == ["unreadable"]


def test_empty_card_is_a_noop(tmp_path: Path) -> None:
    card, _ = _make_card(tmp_path, {})  # DCIM/ exists but holds no .ARW
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            read_exif=lambda _paths: [],
            now=_clock,
        )
    sink.close()

    assert result.enumerated == 0
    assert result.ejected is False  # never eject a card we didn't actually empty
    assert eject.calls == []


def test_distinct_files_same_name_flag_a_collision(tmp_path: Path) -> None:
    # The camera recycles its seq counter across DCIM folders → same name, different content.
    card, paths = _make_card(
        tmp_path, {"100MSDCF/DSC0001.ARW": b"first", "101MSDCF/DSC0001.ARW": b"second"}
    )
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            now=_clock,
        )
    sink.close()

    assert result.to_destination == 1  # the first file landed
    assert result.flagged == 1  # the second collided
    assert result.ejected is False
    assert _events(tmp_path) == ["collision"]
    assert not paths["100MSDCF/DSC0001.ARW"].exists()  # first deleted
    assert paths["101MSDCF/DSC0001.ARW"].exists()  # second left on card, never overwritten


def test_sweep_removes_empty_dcim_session_subfolders_after_a_clean_ferry(tmp_path: Path) -> None:
    # Two same-date, differently-named files → one date folder, no collision; both husks empty after.
    card, _paths = _make_card(
        tmp_path, {"100MSDCF/DSC01.ARW": b"one", "101MSDCF/DSC02.ARW": b"two"}
    )
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            now=_clock,
        )
    sink.close()

    assert not (card / "DCIM" / "100MSDCF").exists()  # emptied husk swept
    assert not (card / "DCIM" / "101MSDCF").exists()
    assert (card / "DCIM").is_dir()  # DCIM/ itself is preserved for the camera


def test_sweep_keeps_a_session_folder_that_still_holds_a_file(tmp_path: Path) -> None:
    # An unreadable file is left on the card; its folder must survive the sweep while the clean one goes.
    card, paths = _make_card(tmp_path, {"100MSDCF/DSC01.ARW": b"one", "101MSDCF/DSC02.ARW": b"two"})
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            read_exif=_reader(unreadable={"DSC02.ARW"}),
            now=_clock,
        )
    sink.close()

    assert not (card / "DCIM" / "100MSDCF").exists()  # ferried clean → husk swept
    assert paths["101MSDCF/DSC02.ARW"].exists()  # unreadable file left on card
    assert (card / "DCIM" / "101MSDCF").is_dir()  # so its (non-empty) folder survives


def test_dry_run_leaves_every_dcim_session_subfolder(tmp_path: Path) -> None:
    card, paths = _make_card(tmp_path, {"100MSDCF/DSC01.ARW": b"one"})
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        run_intake(
            card_volume=card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            dry_run=True,
            now=_clock,
        )
    sink.close()

    assert paths["100MSDCF/DSC01.ARW"].exists()  # dry-run keeps the file...
    assert (card / "DCIM" / "100MSDCF").is_dir()  # ...and its husk


def test_non_card_volume_is_ignored(tmp_path: Path) -> None:
    not_card = tmp_path / _CARD_LABEL  # right name, but no DCIM/ → not the card
    not_card.mkdir()
    sink, eject = _sink(tmp_path), _Eject()
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_intake(
            card_volume=not_card,
            card_label=_CARD_LABEL,
            raw_extension=_RAW_EXT,
            staging_root=tmp_path / "staging",
            destination_root=tmp_path / "destination",
            ledger=ledger,
            is_destination_mounted=lambda: True,
            eject=eject,
            anomaly=sink,
            read_exif=_reader(),
            now=_clock,
        )
    sink.close()

    assert result == _zero_result(dry_run=False)
    assert eject.calls == []


def _hash_of(content: bytes) -> str:
    import hashlib  # noqa: PLC0415 - local to the test helper

    return hashlib.new(hashing.DEFAULT_ALGO, content).hexdigest()


def _zero_result(*, dry_run: bool) -> object:
    from photo_ferry.intake import IntakeResult  # noqa: PLC0415 - local to the test helper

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
