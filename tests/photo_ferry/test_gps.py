"""
Tests for `gps` — the GPS-less-shoot policy and the native EXIF backfill recipe.

The pure `shoot_needs_location` policy and `_backfill_tags` recipe are covered hermetically; `write_location`'s orchestration mocks the exiftool boundary. One `integration`-marked test round-trips through a real `exiftool` to lock the recipe end to end — including that a backfill flips `V`→`A` and carries `MANUAL` but no synthesized GPS timestamps.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest import mock

import pytest

from photo_ferry import exif, gps

# A minimal valid 1x1 JPEG — just enough for exiftool to write EXIF tags onto.
_MINIMAL_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707"
    "07090908"
    "0a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c"
    "30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc400140001"
    "00000000000000000000000000000000ffc4001410010000000000000000000000000000"
    "0000ffda0008010100003f00d2cf20ffd9",
)


def _record(gps_status: str | None) -> exif.ExifRecord:
    """Make an `ExifRecord` whose only field under test here is `gps_status`."""
    return exif.ExifRecord(
        path=Path("DSC00001.ARW"),
        captured_at=mock.sentinel.captured_at,
        gps_status=gps_status,
    )


# --- shoot_needs_location policy (pure) ------------------------------------


def test_needs_location_when_every_photo_is_void() -> None:
    assert gps.shoot_needs_location([_record("V"), _record("V")]) is True


def test_no_location_needed_when_any_photo_has_a_fix() -> None:
    # A single "A" amid voids and absent tags means the day's location is known.
    records = [_record("V"), _record(None), _record("A")]
    assert gps.shoot_needs_location(records) is False


def test_needs_location_when_status_absent_on_all() -> None:
    assert gps.shoot_needs_location([_record(None), _record(None)]) is True


def test_needs_location_for_empty_shoot() -> None:
    assert gps.shoot_needs_location([]) is True


# --- _backfill_tags recipe (pure) ------------------------------------------


def test_backfill_tags_northern_eastern_hemisphere() -> None:
    tags = gps._backfill_tags(gps.Coordinates(latitude=32.25, longitude=110.94))
    assert tags["EXIF:GPSLatitude"] == 32.25
    assert tags["EXIF:GPSLatitudeRef"] == "N"
    assert tags["EXIF:GPSLongitude"] == 110.94
    assert tags["EXIF:GPSLongitudeRef"] == "E"


def test_backfill_tags_southern_western_hemisphere_uses_magnitude() -> None:
    tags = gps._backfill_tags(gps.Coordinates(latitude=-33.87, longitude=-70.66))
    # The GPS IFD stores unsigned magnitude + a hemisphere ref char.
    assert tags["EXIF:GPSLatitude"] == 33.87
    assert tags["EXIF:GPSLatitudeRef"] == "S"
    assert tags["EXIF:GPSLongitude"] == 70.66
    assert tags["EXIF:GPSLongitudeRef"] == "W"


def test_backfill_tags_zero_on_the_line_is_positive_hemisphere() -> None:
    # Exercises the `>= 0` branch for both axes (equator / prime meridian).
    tags = gps._backfill_tags(gps.Coordinates(latitude=0.0, longitude=0.0))
    assert tags["EXIF:GPSLatitudeRef"] == "N"
    assert tags["EXIF:GPSLongitudeRef"] == "E"


def test_backfill_tags_marks_synthetic_fix_without_timestamps() -> None:
    tags = gps._backfill_tags(gps.Coordinates(latitude=32.25, longitude=110.94))
    assert tags["EXIF:GPSStatus"] == "A"  # flipped from V
    assert tags["EXIF:GPSProcessingMethod"] == "MANUAL"
    assert tags["EXIF:GPSMeasureMode"] == "2"
    assert tags["EXIF:GPSMapDatum"] == "WGS-84"
    # The load-bearing absence: a backfill records where, never a fabricated when.
    assert "EXIF:GPSTimeStamp" not in tags
    assert "EXIF:GPSDateStamp" not in tags


# --- write_location orchestration (exiftool boundary mocked) ----------------


def test_write_location_batches_recipe_with_overwrite_original() -> None:
    paths = [Path("a.ARW"), Path("b.ARW")]
    coords = gps.Coordinates(latitude=32.25, longitude=110.94)
    with mock.patch.object(gps.exiftool, "ExifToolHelper") as helper_cls:
        gps.write_location(paths, coords)

    set_tags = helper_cls.return_value.__enter__.return_value.set_tags
    set_tags.assert_called_once_with(
        ["a.ARW", "b.ARW"],
        gps._backfill_tags(coords),
        params=["-overwrite_original"],
    )


def test_write_location_empty_paths_never_opens_exiftool() -> None:
    with mock.patch.object(gps.exiftool, "ExifToolHelper") as helper_cls:
        gps.write_location([], gps.Coordinates(latitude=0.0, longitude=0.0))
    helper_cls.assert_not_called()


# --- real-exiftool integration lock ----------------------------------------


@pytest.mark.integration
def test_write_location_backfills_void_fix_natively(tmp_path: Path) -> None:
    if shutil.which("exiftool") is None:
        pytest.skip("exiftool not on PATH")

    img = tmp_path / "DSC09999.JPG"
    img.write_bytes(_MINIMAL_JPEG)
    with exif.exiftool.ExifToolHelper() as et:
        et.set_tags([str(img)], {"EXIF:GPSStatus": "V"}, params=["-overwrite_original"])

    gps.write_location([img], gps.Coordinates(latitude=32.25, longitude=-110.94))

    with exif.exiftool.ExifToolHelper() as et:
        (tags,) = et.get_tags(
            [str(img)],
            tags=[
                "EXIF:GPSStatus",
                "EXIF:GPSLatitude",
                "EXIF:GPSLatitudeRef",
                "EXIF:GPSLongitude",
                "EXIF:GPSLongitudeRef",
                "EXIF:GPSProcessingMethod",
                "EXIF:GPSTimeStamp",
                "EXIF:GPSDateStamp",
            ],
        )

    assert tags["EXIF:GPSStatus"] == "A"  # the void fix is now active
    assert tags["EXIF:GPSLatitude"] == pytest.approx(32.25, abs=1e-4)
    assert tags["EXIF:GPSLatitudeRef"] == "N"
    assert tags["EXIF:GPSLongitude"] == pytest.approx(110.94, abs=1e-4)
    assert tags["EXIF:GPSLongitudeRef"] == "W"
    assert tags["EXIF:GPSProcessingMethod"] == "MANUAL"
    # No synthesized GPS measurement time — the keys never get written.
    assert "EXIF:GPSTimeStamp" not in tags
    assert "EXIF:GPSDateStamp" not in tags
