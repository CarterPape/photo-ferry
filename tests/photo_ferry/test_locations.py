"""Tests for `locations` — the CLI that drains GPS-less shoots (prompt → geocode → backfill)."""

from __future__ import annotations

import datetime
import hashlib
import json
from typing import TYPE_CHECKING

from photo_ferry import hashing, identify
from photo_ferry.anomaly import AnomalySink, open_anomaly_sink
from photo_ferry.coordinates import Coordinates
from photo_ferry.exif import ExifRecord
from photo_ferry.geocode import LocationCache
from photo_ferry.gps_status_cache import GpsStatusCache
from photo_ferry.ledger import Ledger
from photo_ferry.locations import count_pending_locations, run_locations

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from photo_ferry.geocode import Geocoder

_DATE_STR = "2024-06-24"
_OTHER_DATE_STR = "2024-06-25"
_FIXED = datetime.datetime(2024, 7, 1, 12, 0, tzinfo=datetime.UTC)
_CAPTURE = datetime.datetime(2024, 6, 24, 18, 30)  # noqa: DTZ001 - naive-local wall-clock by design; never UTC-shifted
_COORDS = Coordinates(latitude=37.25, longitude=-121.9)


def _clock() -> datetime.datetime:
    return _FIXED


def _hash_of(content: bytes) -> str:
    return hashlib.new(hashing.DEFAULT_ALGO, content).hexdigest()


def _photo(root: Path, date_str: str, name: str, content: bytes) -> Path:
    """Write a photo at `<root>/YYYY/MM/date_str/name` and return its path."""
    year, month, _ = date_str.split("-")
    path = root / year / month / date_str / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _seed(ledger: Ledger, path: Path, *, capture_date: datetime.date) -> str:
    """Record the discovery row intake would have left for `path`; return its content hash."""
    content = path.read_bytes()
    content_hash = _hash_of(content)
    ledger.record_discovery(
        content_hash=content_hash,
        hash_algo=hashing.DEFAULT_ALGO,
        dsc=identify.dsc_stem(path),
        capture_date=capture_date,
        byte_size=len(content),
    )
    return content_hash


class _ScriptedAsk:
    """Answers a queued list of prompt responses; records the `(prompt, suggestions)` it saw."""

    def __init__(self, *answers: str) -> None:
        self._answers = list(answers)
        self.calls: list[tuple[str, list[str]]] = []

    def __call__(self, prompt: str, suggestions: list[str]) -> str:
        self.calls.append((prompt, list(suggestions)))
        return self._answers.pop(0)


def _raising_ask(prompt: str, suggestions: list[str]) -> str:  # noqa: ARG001 - must match the ask seam
    msg = "ask must not be called for this shoot"
    raise AssertionError(msg)


def _geocoder(mapping: dict[str, Coordinates]) -> Geocoder:
    def geocode(name: str) -> Coordinates | None:
        return mapping.get(name)

    return geocode


def _failing_geocoder(name: str) -> Coordinates | None:  # noqa: ARG001 - must match the Geocoder seam
    msg = "geocoder must not be called on a cache hit"
    raise AssertionError(msg)


def _reader(
    *,
    gps_by_path: dict[Path, str | None] | None = None,
    unreadable: frozenset[Path] = frozenset(),
) -> Callable[[list[Path]], list[ExifRecord]]:
    """Build a fake `read_exif`: void by default, `unreadable` paths dropped (as the real one does)."""

    def read(paths: list[Path]) -> list[ExifRecord]:
        records: list[ExifRecord] = []
        for path in paths:
            if path in unreadable:
                continue
            status = (gps_by_path or {}).get(path, "V")
            records.append(ExifRecord(path=path, captured_at=_CAPTURE, gps_status=status))
        return records

    return read


def _gps_cache(tmp_path: Path) -> GpsStatusCache:
    """Open a fresh, empty verdict cache backed by a per-test `tmp_path` file."""
    return GpsStatusCache.open(tmp_path / "gps-status.json")


class _CountingReader:
    """Wraps a fake `read_exif`, counting invocations — so a cache hit's skip is observable."""

    def __init__(self, reader: Callable[[list[Path]], list[ExifRecord]]) -> None:
        self._reader = reader
        self.calls = 0

    def __call__(self, paths: list[Path]) -> list[ExifRecord]:
        self.calls += 1
        return self._reader(paths)


class _SpyWrite:
    """Records write calls and simulates the in-place edit by mutating the files' bytes."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[Path], Coordinates]] = []

    def __call__(self, paths: list[Path], coords: Coordinates) -> None:
        self.calls.append((list(paths), coords))
        for path in paths:
            path.write_bytes(path.read_bytes() + b"-gps")  # post-edit bytes differ from as-shot


class _RaisingWrite:
    """Fails the write for photos under `fail_leaf`; edits the rest (proves per-shoot isolation)."""

    def __init__(self, fail_leaf: str) -> None:
        self.fail_leaf = fail_leaf
        self.calls: list[tuple[list[Path], Coordinates]] = []

    def __call__(self, paths: list[Path], coords: Coordinates) -> None:
        self.calls.append((list(paths), coords))
        if any(path.parent.name == self.fail_leaf for path in paths):
            msg = "exiftool boom"
            raise RuntimeError(msg)
        for path in paths:
            path.write_bytes(path.read_bytes() + b"-gps")


def _sink(tmp_path: Path) -> AnomalySink:
    return open_anomaly_sink(tmp_path / "logs", now=_clock)


def _events(tmp_path: Path) -> list[str]:
    log = tmp_path / "logs" / "anomaly.jsonl"
    if not log.exists():
        return []
    return [json.loads(line)["event"] for line in log.read_text(encoding="utf-8").splitlines()]


def _cache(tmp_path: Path) -> LocationCache:
    return LocationCache.open(tmp_path / "locations.json")


def test_backfills_void_shoot_and_records_both_hashes(tmp_path: Path) -> None:
    date = datetime.date.fromisoformat(_DATE_STR)
    staging = tmp_path / "staging"
    photo_a = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    photo_b = _photo(staging, _DATE_STR, "DSC0002.ARW", b"raw-b")
    ask, write, sink, cache = (
        _ScriptedAsk("Los Gatos Creek Park"),
        _SpyWrite(),
        _sink(tmp_path),
        _cache(tmp_path),
    )
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        hash_a = _seed(ledger, photo_a, capture_date=date)
        hash_b = _seed(ledger, photo_b, capture_date=date)
        result = run_locations(
            brisbane_root=tmp_path / "brisbane",
            staging_root=staging,
            ledger=ledger,
            cache=cache,
            anomaly=sink,
            is_brisbane_mounted=lambda: False,
            ask=ask,
            emit=lambda _msg: None,
            geocoder=_geocoder({"Los Gatos Creek Park": _COORDS}),
            read_exif=_reader(),
            write_location=write,
            # No injected clock — exercises the _utcnow default.
        )
        entry_a = ledger.get_by_hash(hash_a)
        entry_b = ledger.get_by_hash(hash_b)
    sink.close()

    assert result.enumerated == 1
    assert result.backfilled == 1
    assert len(write.calls) == 1
    written_paths, written_coords = write.calls[0]
    assert set(written_paths) == {photo_a, photo_b}  # every photo in the folder, one batch
    assert written_coords == _COORDS
    assert entry_a is not None
    assert entry_a.gps_written_at is not None
    assert entry_a.written_hash is not None
    assert entry_a.written_hash != hash_a  # records the post-edit bytes, not the as-shot hash
    assert entry_b is not None
    assert entry_b.written_hash is not None
    assert cache.recent(5) == ["Los Gatos Creek Park"]  # the resolved name is now a suggestion


def test_shoot_with_a_fix_is_skipped(tmp_path: Path) -> None:
    date = datetime.date.fromisoformat(_DATE_STR)
    staging = tmp_path / "staging"
    photo = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    write, sink = _SpyWrite(), _sink(tmp_path)
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        _seed(ledger, photo, capture_date=date)
        result = run_locations(
            brisbane_root=tmp_path / "brisbane",
            staging_root=staging,
            ledger=ledger,
            cache=_cache(tmp_path),
            anomaly=sink,
            is_brisbane_mounted=lambda: False,
            ask=_raising_ask,  # a fix is present, so we must never prompt
            emit=lambda _msg: None,
            geocoder=_geocoder({}),
            read_exif=_reader(gps_by_path={photo: "A"}),
            write_location=write,
            now=_clock,
        )
    sink.close()

    assert result.already_located == 1
    assert result.backfilled == 0
    assert write.calls == []


def test_cache_hit_skips_the_geocoder(tmp_path: Path) -> None:
    date = datetime.date.fromisoformat(_DATE_STR)
    staging = tmp_path / "staging"
    photo = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    cache = _cache(tmp_path)
    cache.put("Ocean Beach", _COORDS)  # pre-seed so resolve hits the cache
    write, sink = _SpyWrite(), _sink(tmp_path)
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        _seed(ledger, photo, capture_date=date)
        result = run_locations(
            brisbane_root=tmp_path / "brisbane",
            staging_root=staging,
            ledger=ledger,
            cache=cache,
            anomaly=sink,
            is_brisbane_mounted=lambda: False,
            ask=_ScriptedAsk("Ocean Beach"),
            emit=lambda _msg: None,
            geocoder=_failing_geocoder,  # must not be called
            read_exif=_reader(),
            write_location=write,
            now=_clock,
        )
    sink.close()

    assert result.backfilled == 1
    assert len(write.calls) == 1


def test_geocode_miss_then_hit_reasks(tmp_path: Path) -> None:
    date = datetime.date.fromisoformat(_DATE_STR)
    staging = tmp_path / "staging"
    photo = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    ask = _ScriptedAsk("Nowheresville", "Alviso Marina")
    emitted: list[str] = []
    write, sink = _SpyWrite(), _sink(tmp_path)
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        _seed(ledger, photo, capture_date=date)
        result = run_locations(
            brisbane_root=tmp_path / "brisbane",
            staging_root=staging,
            ledger=ledger,
            cache=_cache(tmp_path),
            anomaly=sink,
            is_brisbane_mounted=lambda: False,
            ask=ask,
            emit=emitted.append,
            geocoder=_geocoder({"Alviso Marina": _COORDS}),  # "Nowheresville" → None
            read_exif=_reader(),
            write_location=write,
            now=_clock,
        )
    sink.close()

    assert result.backfilled == 1
    assert len(ask.calls) == 2  # missed once, re-asked
    assert any("Couldn't find" in message for message in emitted)


def test_empty_answer_defers_the_shoot(tmp_path: Path) -> None:
    date = datetime.date.fromisoformat(_DATE_STR)
    staging = tmp_path / "staging"
    photo = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    write, sink = _SpyWrite(), _sink(tmp_path)
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        _seed(ledger, photo, capture_date=date)
        result = run_locations(
            brisbane_root=tmp_path / "brisbane",
            staging_root=staging,
            ledger=ledger,
            cache=_cache(tmp_path),
            anomaly=sink,
            is_brisbane_mounted=lambda: False,
            ask=_ScriptedAsk("   "),  # whitespace → defer
            emit=lambda _msg: None,
            geocoder=_geocoder({}),
            read_exif=_reader(),
            write_location=write,
            now=_clock,
        )
    sink.close()

    assert result.skipped == 1
    assert result.backfilled == 0
    assert write.calls == []


def test_dry_run_resolves_but_never_writes_or_stamps(tmp_path: Path) -> None:
    date = datetime.date.fromisoformat(_DATE_STR)
    staging = tmp_path / "staging"
    photo = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    cache = _cache(tmp_path)
    write, sink = _SpyWrite(), _sink(tmp_path)
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        content_hash = _seed(ledger, photo, capture_date=date)
        result = run_locations(
            brisbane_root=tmp_path / "brisbane",
            staging_root=staging,
            ledger=ledger,
            cache=cache,
            anomaly=sink,
            is_brisbane_mounted=lambda: False,
            ask=_ScriptedAsk("Shoreline Lake"),
            emit=lambda _msg: None,
            geocoder=_geocoder({"Shoreline Lake": _COORDS}),
            read_exif=_reader(),
            write_location=write,
            dry_run=True,
            now=_clock,
        )
        entry = ledger.get_by_hash(content_hash)
    sink.close()

    assert result.backfilled == 1
    assert result.dry_run is True
    assert write.calls == []  # no EXIF write on a dry run
    assert entry is not None
    assert entry.gps_written_at is None  # no ledger stamp
    assert entry.written_hash is None
    assert cache.recent(5) == ["Shoreline Lake"]  # resolve still caches (accepted side effect)


def test_write_failure_is_flagged_and_the_run_continues(tmp_path: Path) -> None:
    date = datetime.date.fromisoformat(_DATE_STR)
    other = datetime.date.fromisoformat(_OTHER_DATE_STR)
    staging = tmp_path / "staging"
    bad = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    good = _photo(staging, _OTHER_DATE_STR, "DSC0009.ARW", b"raw-b")
    write, sink = _RaisingWrite(fail_leaf=_DATE_STR), _sink(tmp_path)
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        bad_hash = _seed(ledger, bad, capture_date=date)
        good_hash = _seed(ledger, good, capture_date=other)
        result = run_locations(
            brisbane_root=tmp_path / "brisbane",
            staging_root=staging,
            ledger=ledger,
            cache=_cache(tmp_path),
            anomaly=sink,
            is_brisbane_mounted=lambda: False,
            ask=_ScriptedAsk("Coyote Hills", "Coyote Hills"),
            emit=lambda _msg: None,
            geocoder=_geocoder({"Coyote Hills": _COORDS}),
            read_exif=_reader(),
            write_location=write,
            now=_clock,
        )
        bad_entry = ledger.get_by_hash(bad_hash)
        good_entry = ledger.get_by_hash(good_hash)
    sink.close()

    assert result.backfilled == 1
    assert result.flagged == 1
    assert result.flagged_dates == (_DATE_STR,)
    assert _events(tmp_path) == ["gps_write_failed"]
    assert bad_entry is not None
    assert bad_entry.gps_written_at is None  # the failed shoot was not stamped
    assert good_entry is not None
    assert good_entry.gps_written_at is not None


def test_file_without_ledger_row_logs_and_still_backfills(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    photo = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    write, sink = _SpyWrite(), _sink(tmp_path)
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        # Deliberately NOT seeded — the file has no ledger row.
        result = run_locations(
            brisbane_root=tmp_path / "brisbane",
            staging_root=staging,
            ledger=ledger,
            cache=_cache(tmp_path),
            anomaly=sink,
            is_brisbane_mounted=lambda: False,
            ask=_ScriptedAsk("Baylands"),
            emit=lambda _msg: None,
            geocoder=_geocoder({"Baylands": _COORDS}),
            read_exif=_reader(),
            write_location=write,
            now=_clock,
        )
    sink.close()

    assert result.backfilled == 1  # the write succeeded
    assert len(write.calls) == 1
    assert _events(tmp_path) == ["gps_written_no_ledger_row"]
    assert photo.read_bytes().endswith(b"-gps")


def test_empty_queue_is_a_noop(tmp_path: Path) -> None:
    sink = _sink(tmp_path)
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_locations(
            brisbane_root=tmp_path / "brisbane",  # mounted but empty
            staging_root=tmp_path / "staging",  # never created
            ledger=ledger,
            cache=_cache(tmp_path),
            anomaly=sink,
            is_brisbane_mounted=lambda: True,
            ask=_raising_ask,
            emit=lambda _msg: None,
            geocoder=_geocoder({}),
            read_exif=_reader(),
            write_location=_SpyWrite(),
            now=_clock,
        )
    sink.close()

    assert result.enumerated == 0


def test_brisbane_not_mounted_scans_only_staging(tmp_path: Path) -> None:
    date = datetime.date.fromisoformat(_DATE_STR)
    staging = tmp_path / "staging"
    brisbane = tmp_path / "brisbane"
    staged = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    brisbane_only = _photo(brisbane, _OTHER_DATE_STR, "DSC0009.ARW", b"raw-b")
    write, sink = _SpyWrite(), _sink(tmp_path)
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        _seed(ledger, staged, capture_date=date)
        result = run_locations(
            brisbane_root=brisbane,
            staging_root=staging,
            ledger=ledger,
            cache=_cache(tmp_path),
            anomaly=sink,
            is_brisbane_mounted=lambda: False,  # Brisbane absent — its folders are invisible
            ask=_ScriptedAsk("Rancho San Antonio"),
            emit=lambda _msg: None,
            geocoder=_geocoder({"Rancho San Antonio": _COORDS}),
            read_exif=_reader(),
            write_location=write,
            now=_clock,
        )
    sink.close()

    assert result.enumerated == 1  # only the staging shoot
    assert result.backfilled == 1
    written_paths = write.calls[0][0]
    assert staged in written_paths
    assert brisbane_only not in written_paths  # the Brisbane-only shoot was never seen


def test_date_split_across_both_roots_is_one_prompt(tmp_path: Path) -> None:
    date = datetime.date.fromisoformat(_DATE_STR)
    staging = tmp_path / "staging"
    brisbane = tmp_path / "brisbane"
    on_staging = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    on_brisbane = _photo(brisbane, _DATE_STR, "DSC0002.ARW", b"raw-b")
    ask, write, sink = _ScriptedAsk("Don Edwards Refuge"), _SpyWrite(), _sink(tmp_path)
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        hash_s = _seed(ledger, on_staging, capture_date=date)
        hash_b = _seed(ledger, on_brisbane, capture_date=date)
        result = run_locations(
            brisbane_root=brisbane,
            staging_root=staging,
            ledger=ledger,
            cache=_cache(tmp_path),
            anomaly=sink,
            is_brisbane_mounted=lambda: True,
            ask=ask,
            emit=lambda _msg: None,
            geocoder=_geocoder({"Don Edwards Refuge": _COORDS}),
            read_exif=_reader(),
            write_location=write,
            now=_clock,
        )
        entry_s = ledger.get_by_hash(hash_s)
        entry_b = ledger.get_by_hash(hash_b)
    sink.close()

    assert result.enumerated == 1  # one shoot, though split across two roots
    assert len(ask.calls) == 1  # prompted once
    assert set(write.calls[0][0]) == {on_staging, on_brisbane}  # both copies written
    assert entry_s is not None
    assert entry_s.written_hash is not None
    assert entry_b is not None
    assert entry_b.written_hash is not None


def test_all_unreadable_shoot_is_flagged(tmp_path: Path) -> None:
    date = datetime.date.fromisoformat(_DATE_STR)
    staging = tmp_path / "staging"
    photo = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    sink = _sink(tmp_path)
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        _seed(ledger, photo, capture_date=date)
        result = run_locations(
            brisbane_root=tmp_path / "brisbane",
            staging_root=staging,
            ledger=ledger,
            cache=_cache(tmp_path),
            anomaly=sink,
            is_brisbane_mounted=lambda: False,
            ask=_raising_ask,  # nothing readable to locate — never prompt
            emit=lambda _msg: None,
            geocoder=_geocoder({}),
            read_exif=_reader(unreadable=frozenset({photo})),
            write_location=_SpyWrite(),
            now=_clock,
        )
    sink.close()

    assert result.flagged == 1
    assert result.flagged_dates == (_DATE_STR,)
    assert _events(tmp_path) == ["unreadable_shoot"]


def test_non_date_leaf_and_jpg_are_ignored(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    stray = staging / "not-a-date" / "DSC0001.ARW"
    stray.parent.mkdir(parents=True)
    stray.write_bytes(b"raw")
    _photo(staging, _DATE_STR, "sidecar.JPG", b"jpg")  # non-.ARW in a valid date folder
    sink = _sink(tmp_path)
    with Ledger.open(tmp_path / "ledger.sqlite") as ledger:
        result = run_locations(
            brisbane_root=tmp_path / "brisbane",
            staging_root=staging,
            ledger=ledger,
            cache=_cache(tmp_path),
            anomaly=sink,
            is_brisbane_mounted=lambda: False,
            ask=_raising_ask,
            emit=lambda _msg: None,
            geocoder=_geocoder({}),
            read_exif=_reader(),
            write_location=_SpyWrite(),
            now=_clock,
        )
    sink.close()

    assert result.enumerated == 0


def test_count_pending_counts_a_void_shoot(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    photo = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    count = count_pending_locations(
        brisbane_root=tmp_path / "brisbane",
        staging_root=staging,
        is_brisbane_mounted=lambda: False,
        cache=_gps_cache(tmp_path),
        read_exif=_reader(gps_by_path={photo: "V"}),
    )
    assert count == 1


def test_count_pending_excludes_a_located_shoot(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    photo = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    count = count_pending_locations(
        brisbane_root=tmp_path / "brisbane",
        staging_root=staging,
        is_brisbane_mounted=lambda: False,
        cache=_gps_cache(tmp_path),
        read_exif=_reader(gps_by_path={photo: "A"}),  # already has a fix
    )
    assert count == 0


def test_count_pending_excludes_an_all_unreadable_shoot(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    photo = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    count = count_pending_locations(
        brisbane_root=tmp_path / "brisbane",
        staging_root=staging,
        is_brisbane_mounted=lambda: False,
        cache=_gps_cache(tmp_path),
        read_exif=_reader(unreadable=frozenset({photo})),  # records falsy → not a location gap
    )
    assert count == 0


def test_count_pending_gates_brisbane_on_the_mount(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    brisbane = tmp_path / "brisbane"
    _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    _photo(brisbane, _OTHER_DATE_STR, "DSC0009.ARW", b"raw-b")
    unmounted = count_pending_locations(
        brisbane_root=brisbane,
        staging_root=staging,
        is_brisbane_mounted=lambda: False,
        cache=_gps_cache(tmp_path),
        read_exif=_reader(),  # every readable photo is void
    )
    mounted = count_pending_locations(
        brisbane_root=brisbane,
        staging_root=staging,
        is_brisbane_mounted=lambda: True,
        cache=_gps_cache(tmp_path),
        read_exif=_reader(),
    )
    assert unmounted == 1  # staging only
    assert mounted == 2  # staging + Brisbane


def test_count_pending_hits_cache_on_second_call(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    photo = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    cache = _gps_cache(tmp_path)
    reader = _CountingReader(_reader(gps_by_path={photo: "V"}))
    first = count_pending_locations(
        brisbane_root=tmp_path / "brisbane",
        staging_root=staging,
        is_brisbane_mounted=lambda: False,
        cache=cache,
        read_exif=reader,
    )
    second = count_pending_locations(
        brisbane_root=tmp_path / "brisbane",
        staging_root=staging,
        is_brisbane_mounted=lambda: False,
        cache=cache,
        read_exif=reader,
    )
    assert first == 1
    assert second == 1
    assert reader.calls == 1  # the untouched folder was served from cache the second time


def test_count_pending_recomputes_after_a_backfill(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    photo = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    cache = _gps_cache(tmp_path)
    gps_by_path: dict[Path, str | None] = {photo: "V"}
    before = count_pending_locations(
        brisbane_root=tmp_path / "brisbane",
        staging_root=staging,
        is_brisbane_mounted=lambda: False,
        cache=cache,
        read_exif=_reader(gps_by_path=gps_by_path),
    )
    photo.write_bytes(b"raw-a-with-gps")  # a real backfill adds bytes and flips V→A
    gps_by_path[photo] = "A"
    after = count_pending_locations(
        brisbane_root=tmp_path / "brisbane",
        staging_root=staging,
        is_brisbane_mounted=lambda: False,
        cache=cache,
        read_exif=_reader(gps_by_path=gps_by_path),
    )
    assert before == 1
    assert after == 0  # changed bytes → new signature → re-read sees the fix


def test_count_pending_recomputes_when_a_date_gains_a_brisbane_copy(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    brisbane = tmp_path / "brisbane"
    staged = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    mirrored = _photo(brisbane, _DATE_STR, "DSC0001.ARW", b"raw-a")  # same date, a Brisbane copy
    cache = _gps_cache(tmp_path)
    reader = _CountingReader(_reader(gps_by_path={staged: "V", mirrored: "V"}))
    unmounted = count_pending_locations(
        brisbane_root=brisbane,
        staging_root=staging,
        is_brisbane_mounted=lambda: False,
        cache=cache,
        read_exif=reader,
    )
    calls_after_unmounted = reader.calls
    mounted = count_pending_locations(
        brisbane_root=brisbane,
        staging_root=staging,
        is_brisbane_mounted=lambda: True,
        cache=cache,
        read_exif=reader,
    )
    assert unmounted == 1  # one shoot, staging copy only
    assert mounted == 1  # still one shoot (same date), now with the Brisbane copy too
    assert reader.calls > calls_after_unmounted  # grown path set → new signature → re-read


def test_count_pending_caches_all_unreadable_as_not_pending(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    photo = _photo(staging, _DATE_STR, "DSC0001.ARW", b"raw-a")
    cache = _gps_cache(tmp_path)
    reader = _CountingReader(_reader(unreadable=frozenset({photo})))
    first = count_pending_locations(
        brisbane_root=tmp_path / "brisbane",
        staging_root=staging,
        is_brisbane_mounted=lambda: False,
        cache=cache,
        read_exif=reader,
    )
    second = count_pending_locations(
        brisbane_root=tmp_path / "brisbane",
        staging_root=staging,
        is_brisbane_mounted=lambda: False,
        cache=cache,
        read_exif=reader,
    )
    assert first == 0
    assert second == 0
    assert reader.calls == 1  # the not-pending verdict for an unreadable folder is cached too
