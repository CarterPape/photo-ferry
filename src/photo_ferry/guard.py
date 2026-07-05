"""
The guard — photo-ferry's LaunchAgent entrypoint core: dispatch by presence, notify, and lock.

A volume mount wakes the guard (`StartOnMount`, `pape-docs/0003` "Trigger and gating"). Its whole job is cheap orchestration: run the **intake** pump iff the card is present, run the **flush** pump iff Brisbane is mounted (either, both, or neither — the two pumps are independent), then post the `notify` banners summarizing what happened. It holds a **single-instance lock** so a mount storm can never spawn overlapping pumps.

Everything here is either the pure dispatch core (`run_guard`) or the lock (`single_instance`), both hermetically unit-tested. The pumps arrive as injected **zero-arg thunks**, not their full signatures: guard dispatches and notifies, it does not re-test the pumps (already 100%-covered). The impure wiring that binds the real boundaries and builds those thunks lives in `cli.py` (`# pragma: no cover`), which is guard's sole production caller. Design: `pape-docs/0007`.

The `IntakeResult`/`FlushResult` → `notify`-scalar mapping lives **here**, at the call site, so `notify` stays pump-agnostic (`pape-docs/0004`/bite 8): intake maps `delivered=to_brisbane, staged=to_staging`; flush maps `delivered=to_brisbane+deduped, staged=0`. A pump that didn't run posts no banner.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

from photo_ferry import notify

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from photo_ferry.flush import FlushResult
    from photo_ferry.intake import IntakeResult


@contextlib.contextmanager
def single_instance(lock_path: Path) -> Iterator[bool]:
    """
    Yield True while holding an exclusive lock on `lock_path`, or False if another run holds it.

    Non-blocking (`LOCK_EX | LOCK_NB`), released when the fd closes. A False yield means a concurrent guard run already owns the lock — the caller exits quietly (a mount storm must never spawn overlapping pumps). The lock is per-open-file-description, so two opens of the same path *in one process* reproduce contention; no subprocess is needed to test the contended branch.
    """
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        os.close(fd)


@dataclass(frozen=True)
class GuardResult:
    """
    The summary of one guard wake: which pumps ran, their results, and what was posted.

    `intake`/`flush` are the pumps' own results (or `None` when that pump didn't run); `notifications_posted` is how many banners the poster received (≤2: intake, flush).
    """

    ran_intake: bool
    ran_flush: bool
    intake: IntakeResult | None
    flush: FlushResult | None
    notifications_posted: int


def run_guard(
    *,
    is_card_present: Callable[[], bool],
    is_brisbane_mounted: Callable[[], bool],
    run_intake: Callable[[], IntakeResult],
    run_flush: Callable[[], FlushResult],
    poster: notify.Poster,
) -> GuardResult:
    """
    Dispatch to the pumps by presence, then post the `notify` banners for whatever ran.

    Runs intake iff a card is present and flush iff Brisbane is mounted — either, both, or neither. Posts one ✅/⚠️ banner per pump that ran; an unrelated mount runs no pump and posts nothing.
    """
    intake_result = run_intake() if is_card_present() else None
    flush_result = run_flush() if is_brisbane_mounted() else None

    posted = 0
    if intake_result is not None:
        poster(
            notify.ferry_summary(
                delivered=intake_result.to_brisbane,
                staged=intake_result.to_staging,
                flagged=intake_result.flagged,
            ),
        )
        posted += 1
    if flush_result is not None:
        poster(
            notify.ferry_summary(
                delivered=flush_result.to_brisbane + flush_result.deduped,
                staged=0,
                flagged=flush_result.flagged,
            ),
        )
        posted += 1

    return GuardResult(
        ran_intake=intake_result is not None,
        ran_flush=flush_result is not None,
        intake=intake_result,
        flush=flush_result,
        notifications_posted=posted,
    )
