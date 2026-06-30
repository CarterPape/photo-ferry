"""
Detect GPS-less shoots and backfill native EXIF GPS coordinates into them.

The write-side mirror of `exif`'s read side. The A6700 has no built-in GPS — it geotags over Bluetooth from a phone app, and a shoot where the app never connected lands with `GPSStatus = V` (Measurement Void) and an empty GPS IFD. This module does two narrow things: it answers *"does this shoot need a location prompt?"* (`shoot_needs_location`), and it writes a chosen coordinate back into the photos' native EXIF GPS IFD (`write_location`) so anything that reads location — `bird-cull` downstream — reads a backfill identically to a camera-measured fix.

It knows nothing about queues, geocoding, or the ledger: enumerating GPS-less date folders, turning free text into coordinates, stamping `Stage.GPS_WRITTEN`, and per-file isolation all belong to the `locations` CLI bite that drives this one.

🛰️ **Backfills are marked synthetic, and carry no fake measurement time.** Every written fix stamps `GPSProcessingMethod = "MANUAL"` — the camera/app path leaves that tag absent, so its mere presence cleanly discriminates an ex-post-facto backfill from an original measurement. We deliberately do **not** synthesize `GPSTimeStamp`/`GPSDateStamp`: those are conventionally UTC, and deriving them from the camera's naive-local `DateTimeOriginal` would reintroduce exactly the timezone-shift bug photo-ferry exists to avoid (sibling bug, `bird-photo-processor` pape-doc `0199`). A backfill records *where*, never a fabricated *when*.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import exiftool

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from photo_ferry.exif import ExifRecord

GPS_FIX = "A"
"""`GPSStatus` "Measurement Active" — the only positive signal that a photo already has a real fix."""

GPS_VOID = "V"
"""`GPSStatus` "Measurement Void" — the camera wrote a stub GPS IFD but no coordinates landed."""

_GPS_LATITUDE = "EXIF:GPSLatitude"
_GPS_LATITUDE_REF = "EXIF:GPSLatitudeRef"
_GPS_LONGITUDE = "EXIF:GPSLongitude"
_GPS_LONGITUDE_REF = "EXIF:GPSLongitudeRef"
_GPS_MEASURE_MODE = "EXIF:GPSMeasureMode"
_GPS_MAP_DATUM = "EXIF:GPSMapDatum"
_GPS_STATUS = "EXIF:GPSStatus"
_GPS_PROCESSING_METHOD = "EXIF:GPSProcessingMethod"

_MEASURE_MODE_2D = "2"
"""`GPSMeasureMode` 2 = "2-dimensional measurement" — what the camera-native fixes carry."""

_MAP_DATUM_WGS84 = "WGS-84"
_PROCESSING_METHOD_MANUAL = "MANUAL"
"""Stamped on every backfill — present ⇒ synthetic, absent ⇒ original camera measurement."""


@dataclass(frozen=True)
class Coordinates:
    """
    A WGS-84 location as signed decimal degrees, as `geocode` produces and the GPS IFD stores.

    `latitude` is positive north / negative south; `longitude` is positive east / negative west. The EXIF GPS IFD instead stores an unsigned magnitude plus a hemisphere ref char, so `write_location` splits the sign off into `GPSLatitudeRef`/`GPSLongitudeRef`.
    """

    latitude: float
    longitude: float


def shoot_needs_location(records: Iterable[ExifRecord]) -> bool:
    """
    Decide whether a shoot needs a location prompt: True iff none of its photos already has a fix.

    The camera always writes a GPS IFD, so the truth is in `GPSStatus` — any single photo with `GPS_FIX` ("A") means the day's location is already captured in-band and we leave it alone. An empty iterable (or one where every photo is `V`/absent) carries no fix and so returns True.
    """
    return not any(record.gps_status == GPS_FIX for record in records)


def _backfill_tags(coords: Coordinates) -> dict[str, object]:
    """
    Build the empirically-derived EXIF GPS recipe that fills a void fix natively (`0003`).

    Writes magnitude + hemisphere ref (the camera-native GPS IFD encoding), sets a 2-D measure mode and the WGS-84 datum, flips `GPSStatus` `V`→`A`, and marks the fix `MANUAL`. No `GPSTimeStamp`/`GPSDateStamp` — a backfill records where, not a fabricated when.
    """
    return {
        _GPS_LATITUDE: abs(coords.latitude),
        _GPS_LATITUDE_REF: "N" if coords.latitude >= 0 else "S",
        _GPS_LONGITUDE: abs(coords.longitude),
        _GPS_LONGITUDE_REF: "E" if coords.longitude >= 0 else "W",
        _GPS_MEASURE_MODE: _MEASURE_MODE_2D,
        _GPS_MAP_DATUM: _MAP_DATUM_WGS84,
        _GPS_STATUS: GPS_FIX,
        _GPS_PROCESSING_METHOD: _PROCESSING_METHOD_MANUAL,
    }


def write_location(paths: list[Path], coords: Coordinates) -> None:
    """
    Write `coords` into every photo in `paths` in one persistent exiftool batch.

    The same coordinate goes to every file — a date folder is one shoot is one location. Runs against the already-verified canonical copy (Brisbane, or staging if not yet flushed), never the card, so it never endangers an original. `-overwrite_original` edits in place rather than leaving `_original` backups littering Brisbane.
    """
    if not paths:
        return
    with exiftool.ExifToolHelper() as et:
        et.set_tags(
            [str(path) for path in paths],
            _backfill_tags(coords),
            params=["-overwrite_original"],
        )
