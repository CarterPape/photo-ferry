"""Tests for `dateroute` — capture time → `<YYYY>/<MM>/YYYY-MM-DD` fragment."""

import datetime
from pathlib import PurePosixPath

import pytest

from photo_ferry import dateroute


@pytest.mark.parametrize(
    ("capture", "expected"),
    [
        (datetime.date(2026, 6, 29), "2026/06/2026-06-29"),
        (datetime.datetime(2024, 3, 1, 8, 30, 0), "2024/03/2024-03-01"),  # noqa: DTZ001 - naive on purpose
        (datetime.date(2024, 12, 31), "2024/12/2024-12-31"),
    ],
)
def test_date_fragment_structure(capture: datetime.date, expected: str) -> None:
    assert dateroute.date_fragment(capture) == PurePosixPath(expected)


def test_evening_capture_stays_on_its_own_day() -> None:
    # A 9 pm local shot must bucket to that evening's date, never roll forward.
    evening = datetime.datetime(2024, 6, 15, 21, 0, 1)  # noqa: DTZ001 - naive camera wall-clock
    assert dateroute.date_fragment(evening) == PurePosixPath("2024/06/2024-06-15")


def test_datetime_and_date_route_identically() -> None:
    day = datetime.date(2024, 6, 15)
    moment = datetime.datetime(2024, 6, 15, 23, 59, 59)  # noqa: DTZ001 - naive camera wall-clock
    assert dateroute.date_fragment(moment) == dateroute.date_fragment(day)
