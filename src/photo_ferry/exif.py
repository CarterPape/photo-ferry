"""
Batch-read the EXIF photo-ferry needs: capture time.

The one integration boundary in the foundation — it shells out to `exiftool` (via `pyexiftool`) over a single persistent process for the whole batch. It reads only `DateTimeOriginal` (+ sub-second) to route a photo to its capture-date folder. (GPS-fix detection lives in the separate `photo-locations` project now — see `pape-docs/0012`.)

⚠️ Capture time is kept **naive local wall-clock** — exactly as the camera wrote it. We never `.astimezone(UTC)` it: coercing a naive evening timestamp through the host's local zone to UTC rolls it into the next calendar day and files it under the wrong date. That is a real, shipped bug in the sibling project (`bird-photo-processor` pape-doc `0199`); photo-ferry must not repeat it.
"""

from __future__ import annotations

import datetime
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

import exiftool

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

_DATETIME_ORIGINAL = "EXIF:DateTimeOriginal"
_SUBSEC_TIME_ORIGINAL = "EXIF:SubSecTimeOriginal"

_MICROSECOND_DIGITS = 6
"""EXIF SubSecTimeOriginal is a fraction-of-a-second string; left-justify to microseconds."""


@dataclass(frozen=True)
class ExifRecord:
    """
    The EXIF facts photo-ferry routes on, for one photo.

    `captured_at` is the camera's **naive local** `DateTimeOriginal` (sub-second precision when available), never timezone-shifted.
    """

    path: Path
    captured_at: datetime.datetime


def _parse_timestamp(date_str: str, subsec_str: str) -> datetime.datetime | None:
    """
    Parse `DateTimeOriginal` (+ sub-second) into a **naive local** datetime.

    `DateTimeOriginal` format: `'2024:06:15 21:00:01'`. `SubSecTimeOriginal` is a fractional-second string like `'456'` (= 456 ms). Returns `None` if the date string is empty or unparseable. Crucially, the result carries **no tzinfo** — it is wall-clock time as the camera recorded it.
    """
    if not date_str:
        return None
    try:
        dt = datetime.datetime.strptime(date_str, "%Y:%m:%d %H:%M:%S")  # noqa: DTZ007 - naive on purpose; camera wall-clock must not be UTC-shifted
    except ValueError:
        return None

    subsec_str = subsec_str.strip()
    if subsec_str:
        padded = subsec_str[:_MICROSECOND_DIGITS].ljust(_MICROSECOND_DIGITS, "0")
        try:
            dt = dt.replace(microsecond=int(padded))
        except ValueError:
            return dt
    return dt


def read_exif(paths: list[Path]) -> list[ExifRecord]:
    """
    Batch-read EXIF for `paths`, returning one `ExifRecord` per readable photo.

    Uses a single persistent `exiftool` process. Files whose `DateTimeOriginal` can't be parsed are skipped with a warning rather than aborting the batch — a dropped file simply isn't ferried (it stays on the card), which is safe by default; reconciling enumerated-vs-read files is the (deferred) pump's job.
    """
    if not paths:
        return []

    with exiftool.ExifToolHelper() as et:
        tag_dicts = et.get_tags(
            [str(path) for path in paths],
            tags=[_DATETIME_ORIGINAL, _SUBSEC_TIME_ORIGINAL],
        )

    records: list[ExifRecord] = []
    for path, tags in zip(paths, tag_dicts, strict=True):
        captured_at = _parse_timestamp(
            str(tags.get(_DATETIME_ORIGINAL, "")),
            str(tags.get(_SUBSEC_TIME_ORIGINAL, "")),
        )
        if captured_at is None:
            logger.warning("Skipping %s: no parseable DateTimeOriginal", path.name)
            continue
        records.append(ExifRecord(path=path, captured_at=captured_at))
    return records
