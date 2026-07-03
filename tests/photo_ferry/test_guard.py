"""Tests for `guard` — the single-instance lock and the pure dispatch core."""

from __future__ import annotations

from typing import TYPE_CHECKING

from photo_ferry.flush import FlushResult
from photo_ferry.guard import run_guard, single_instance
from photo_ferry.intake import IntakeResult

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Never

    from photo_ferry.notify import Notification


def _intake(*, to_brisbane: int = 0, to_staging: int = 0, flagged: int = 0) -> IntakeResult:
    return IntakeResult(
        enumerated=to_brisbane + to_staging + flagged,
        unreadable=0,
        to_brisbane=to_brisbane,
        to_staging=to_staging,
        flagged=flagged,
        flagged_hashes=(),
        dry_run=False,
        ejected=False,
    )


def _flush(*, to_brisbane: int = 0, deduped: int = 0, flagged: int = 0) -> FlushResult:
    return FlushResult(
        enumerated=to_brisbane + deduped + flagged,
        to_brisbane=to_brisbane,
        deduped=deduped,
        flagged=flagged,
        flagged_hashes=(),
        dry_run=False,
        ejected=False,
    )


class _SpyPoster:
    """Records every notification handed to the poster."""

    def __init__(self) -> None:
        self.posted: list[Notification] = []

    def __call__(self, notification: Notification) -> None:
        self.posted.append(notification)

    @property
    def bodies(self) -> list[str]:
        return [n.body for n in self.posted]


def _never_pump() -> Never:  # doubles for both pump thunks — Never assigns to either result type
    msg = "the pump thunk must not be called when its volume is absent"
    raise AssertionError(msg)


def _never_count() -> Never:
    msg = "count_pending must not be called when no pump ran"
    raise AssertionError(msg)


def test_card_only_posts_intake_and_pending() -> None:
    poster = _SpyPoster()
    result = run_guard(
        is_card_present=lambda: True,
        is_brisbane_mounted=lambda: False,
        run_intake=lambda: _intake(to_brisbane=3, to_staging=1),
        run_flush=_never_pump,  # Brisbane absent — flush must not run
        count_pending=lambda: 2,
        poster=poster,
    )
    assert result.ran_intake is True
    assert result.ran_flush is False
    assert result.flush is None
    assert result.pending_locations == 2
    assert result.notifications_posted == 2
    assert poster.bodies == ["✅ Ferried 3 to Brisbane, 1 staged", "📍 2 shoots need locations"]


def test_brisbane_only_posts_flush_and_skips_pending_when_zero() -> None:
    poster = _SpyPoster()
    result = run_guard(
        is_card_present=lambda: False,
        is_brisbane_mounted=lambda: True,
        run_intake=_never_pump,  # card absent — intake must not run
        run_flush=lambda: _flush(to_brisbane=5, deduped=2),
        count_pending=lambda: 0,  # a pump ran but nothing pending — no 📍 banner
        poster=poster,
    )
    assert result.ran_intake is False
    assert result.ran_flush is True
    assert result.intake is None
    assert result.pending_locations == 0
    assert result.notifications_posted == 1
    assert poster.bodies == ["✅ Ferried 7 to Brisbane"]  # to_brisbane + deduped


def test_both_pumps_run_posts_three_banners() -> None:
    poster = _SpyPoster()
    result = run_guard(
        is_card_present=lambda: True,
        is_brisbane_mounted=lambda: True,
        run_intake=lambda: _intake(to_brisbane=2),
        run_flush=lambda: _flush(to_brisbane=1),
        count_pending=lambda: 1,
        poster=poster,
    )
    assert result.ran_intake is True
    assert result.ran_flush is True
    assert result.notifications_posted == 3
    assert poster.bodies == [
        "✅ Ferried 2 to Brisbane",
        "✅ Ferried 1 to Brisbane",
        "📍 1 shoot needs a location",
    ]


def test_neither_present_scans_nothing_and_posts_nothing() -> None:
    poster = _SpyPoster()
    result = run_guard(
        is_card_present=lambda: False,
        is_brisbane_mounted=lambda: False,
        run_intake=_never_pump,
        run_flush=_never_pump,
        count_pending=_never_count,  # asserts count_pending is not called
        poster=poster,
    )
    assert result.ran_intake is False
    assert result.ran_flush is False
    assert result.intake is None
    assert result.flush is None
    assert result.pending_locations == 0
    assert result.notifications_posted == 0
    assert poster.posted == []


def test_flagged_intake_posts_a_warning_banner() -> None:
    poster = _SpyPoster()
    run_guard(
        is_card_present=lambda: True,
        is_brisbane_mounted=lambda: False,
        run_intake=lambda: _intake(to_brisbane=4, flagged=2),
        run_flush=_never_pump,
        count_pending=lambda: 0,
        poster=poster,
    )
    assert poster.bodies == ["⚠️ Ferried 4 to Brisbane, 2 flagged"]


def test_single_instance_acquires_creates_and_releases(tmp_path: Path) -> None:
    lock = tmp_path / "guard.lock"
    with single_instance(lock) as acquired:
        assert acquired is True
        assert lock.exists()
        with single_instance(lock) as contended:  # same path, same process → contention
            assert contended is False
    with single_instance(lock) as reacquired:  # first fd closed → free again
        assert reacquired is True
