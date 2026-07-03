"""
Post photo-ferry's macOS desktop notifications — the ferry's only user-facing status surface.

The pumps run headless on a volume mount (`pape-docs/0003`, "Trigger and gating"), so a banner is how Carter learns what happened without watching a terminal: a **completion/failure summary** after a ferry wake (✅ when everything verified, ⚠️ when a file was left behind for a look) and the **📍 queue count** of shoots that landed without a GPS fix and still need a location. The future `guard` bite calls these after dispatching the pumps.

Same injection discipline as the rest of the project: the message *formatting* is pure and hermetically tested, and the one impure boundary — handing a title + body to macOS via **`osascript`** — is isolated in `post_via_osascript` (`# pragma: no cover`, the `intake.real_eject` / `geocode.real_geocoder` precedent). `osascript` is the pragmatic poster for a background LaunchAgent: dependency-free, and unlike `UNUserNotificationCenter` it needs no bundled `.app` with a bundle id (which a bare console script hasn't got).

Like `anomaly`, this module **imports nothing from the pumps** and knows no pump logic — its formatters take plain scalar counts, so `guard` maps `IntakeResult`/`FlushResult` → counts at the call site. There is deliberately no handle object: unlike `anomaly`'s `AnomalySink` (which owns a logging handler to open and close), a notification is fire-and-forget, so a bare `Poster` callable is the whole seam.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass

_TITLE = "photo-ferry"  # the app name shown bold atop every banner.


@dataclass(frozen=True)
class Notification:
    """A macOS notification: a bold title line and a body line."""

    title: str
    body: str


Poster = Callable[[Notification], None]
"""Deliver one notification to the desktop — the injectable seam; `post_via_osascript` is production."""


def pending_locations(count: int) -> Notification:
    """
    Summarize the GPS-less-shoot queue: "📍 N shoots need locations" (`pape-docs/0003`).

    `guard` computes `count` by scanning for shoots with no fix and only calls this when it's nonzero, so the plural form is the common case; the singular is handled for correctness.
    """
    body = "📍 1 shoot needs a location" if count == 1 else f"📍 {count} shoots need locations"
    return Notification(title=_TITLE, body=body)


def ferry_summary(*, delivered: int, staged: int, flagged: int) -> Notification:
    """
    Summarize one ferry wake as a single ✅/⚠️ banner — the icon flips to ⚠️ iff anything flagged.

    `delivered` counts files verified onto Brisbane, `staged` files held in internal-SSD staging awaiting flush, `flagged` files left behind for a look. `staged`/`flagged` clauses appear only when nonzero, so a clean Brisbane-direct run reads simply "✅ Ferried N to Brisbane". `guard` maps the pump results to these scalars (intake → delivered=to_brisbane, staged=to_staging; flush → delivered=to_brisbane+deduped, staged=0).
    """
    icon = "⚠️" if flagged else "✅"
    parts = [f"{delivered} to Brisbane"]
    if staged:
        parts.append(f"{staged} staged")
    if flagged:
        parts.append(f"{flagged} flagged")
    return Notification(title=_TITLE, body=f"{icon} Ferried " + ", ".join(parts))


def post_via_osascript(
    notification: Notification,
) -> None:  # pragma: no cover - shells out to osascript
    """
    Post `notification` as a macOS banner via `osascript` — the guard bite wires this in as its `Poster`.

    The title and body are passed as AppleScript run-arguments (`on run {body, title}`), never interpolated into the script source, so no user text can break the quoting or inject AppleScript. `check=False`: a dropped notification must never crash the ferry — the banner is best-effort, the ledger and anomaly log are the durable record.
    """
    # osascript is the trusted macOS scripting tool, resolved from PATH by design (the intake.real_eject precedent).
    command = [
        "osascript",
        "-e",
        "on run {body, title}",
        "-e",
        "display notification body with title title",
        "-e",
        "end run",
        notification.body,
        notification.title,
    ]
    subprocess.run(command, check=False)  # noqa: S603
