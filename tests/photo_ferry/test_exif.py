"""
Tests for `exif` — naive-local capture time + raw GPS status.

The pure `_parse_timestamp` logic and the `read_exif` orchestration are covered hermetically (mocking the exiftool boundary). One `integration`-marked test runs against a real `exiftool` to lock the end-to-end naive-local-time contract.
"""

from __future__ import annotations

import datetime
import shutil
from pathlib import Path
from unittest import mock

import pytest

from photo_ferry import dateroute, exif

# A minimal valid 1x1 JPEG — just enough for exiftool to write EXIF tags onto.
_MINIMAL_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707"
    "07090908"
    "0a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c"
    "30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc400140001"
    "00000000000000000000000000000000ffc4001410010000000000000000000000000000"
    "0000ffda0008010100003f00d2cf20ffd9",
)


# --- pure parse-helper tests (no exiftool) ---------------------------------


def test_parse_timestamp_naive_no_subsec() -> None:
    dt = exif._parse_timestamp("2024:06:15 21:00:01", "")
    assert dt == datetime.datetime(2024, 6, 15, 21, 0, 1)  # noqa: DTZ001 - naive on purpose
    assert dt is not None
    assert dt.tzinfo is None  # the load-bearing assertion: never timezone-shifted


def test_parse_timestamp_with_subsec_milliseconds() -> None:
    dt = exif._parse_timestamp("2024:06:15 21:00:01", "456")
    assert dt is not None
    assert dt.microsecond == 456000


def test_parse_timestamp_subsec_truncated_to_microseconds() -> None:
    dt = exif._parse_timestamp("2024:06:15 21:00:01", "1234567")
    assert dt is not None
    assert dt.microsecond == 123456


def test_parse_timestamp_empty_date_returns_none() -> None:
    assert exif._parse_timestamp("", "123") is None


def test_parse_timestamp_bad_format_returns_none() -> None:
    assert exif._parse_timestamp("not-a-date", "") is None


def test_parse_timestamp_nondigit_subsec_falls_back_to_whole_second() -> None:
    dt = exif._parse_timestamp("2024:06:15 21:00:01", "abc")
    assert dt == datetime.datetime(2024, 6, 15, 21, 0, 1)  # noqa: DTZ001 - naive on purpose


# --- read_exif orchestration (exiftool boundary mocked) --------------------


def _patch_get_tags(tag_dicts: list[dict[str, object]]) -> mock._patch[mock.MagicMock]:
    patcher = mock.patch.object(exif.exiftool, "ExifToolHelper")
    helper_cls = patcher.start()
    helper_cls.return_value.__enter__.return_value.get_tags.return_value = tag_dicts
    return patcher


def test_read_exif_empty_paths_short_circuits() -> None:
    assert exif.read_exif([]) == []


def test_read_exif_builds_records_and_skips_unparseable() -> None:
    paths = [Path("a.ARW"), Path("b.ARW"), Path("c.ARW")]
    tag_dicts: list[dict[str, object]] = [
        {"EXIF:DateTimeOriginal": "2024:06:15 21:00:01", "EXIF:GPSStatus": "V"},
        {"EXIF:DateTimeOriginal": "2024:06:16 08:00:00"},  # no GPSStatus → None
        {},  # no DateTimeOriginal → skipped entirely
    ]
    patcher = _patch_get_tags(tag_dicts)
    try:
        records = exif.read_exif(paths)
    finally:
        patcher.stop()

    assert len(records) == 2
    assert records[0].path == Path("a.ARW")
    assert records[0].captured_at == datetime.datetime(2024, 6, 15, 21, 0, 1)  # noqa: DTZ001 - naive
    assert records[0].gps_status == "V"
    assert records[1].gps_status is None


# --- real-exiftool integration lock ----------------------------------------


@pytest.mark.integration
def test_read_exif_keeps_evening_shot_on_its_local_day(tmp_path: Path) -> None:
    if shutil.which("exiftool") is None:
        pytest.skip("exiftool not on PATH")

    img = tmp_path / "DSC09999.JPG"
    img.write_bytes(_MINIMAL_JPEG)
    with exif.exiftool.ExifToolHelper() as et:
        et.set_tags(
            [str(img)],
            {"EXIF:DateTimeOriginal": "2024:06:15 21:00:01", "EXIF:GPSStatus": "V"},
            params=["-overwrite_original"],
        )

    records = exif.read_exif([img])

    assert len(records) == 1
    record = records[0]
    # The crux: the evening capture stays on June 15 with no tzinfo, whatever the host zone.
    assert record.captured_at == datetime.datetime(2024, 6, 15, 21, 0, 1)  # noqa: DTZ001 - naive
    assert record.captured_at.tzinfo is None
    assert record.gps_status == "V"
    assert dateroute.date_fragment(record.captured_at).name == "2024-06-15"
