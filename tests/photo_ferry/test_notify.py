"""
Tests for `notify` — the pure macOS-notification formatters.

Everything here is hermetic: the formatters are pure `int → Notification`, so no `osascript`, no subprocess, no desktop is touched. The real poster (`post_via_osascript`) is `# pragma: no cover` — a live banner test joins the deferred integration follow-ups next to `intake.real_eject` / `geocode.real_geocoder` (see `pape-docs/0005`).
"""

from __future__ import annotations

from photo_ferry import notify

# --- pending_locations ------------------------------------------------------


def test_pending_locations_singular() -> None:
    note = notify.pending_locations(1)
    assert note.title == "photo-ferry"
    assert note.body == "📍 1 shoot needs a location"


def test_pending_locations_plural() -> None:
    note = notify.pending_locations(2)
    assert note.title == "photo-ferry"
    assert note.body == "📍 2 shoots need locations"


# --- ferry_summary ----------------------------------------------------------


def test_ferry_summary_clean_brisbane_direct() -> None:
    # No staging, nothing flagged: the ✅ Brisbane-direct happy path.
    note = notify.ferry_summary(delivered=12, staged=0, flagged=0)
    assert note.body == "✅ Ferried 12 to Brisbane"


def test_ferry_summary_with_staging() -> None:
    # Some files spilled to staging (Brisbane absent for part of the run) — still ✅.
    note = notify.ferry_summary(delivered=9, staged=3, flagged=0)
    assert note.body == "✅ Ferried 9 to Brisbane, 3 staged"


def test_ferry_summary_flagged_flips_icon() -> None:
    # A flagged file makes the whole wake a ⚠️ and adds a flagged clause.
    note = notify.ferry_summary(delivered=5, staged=0, flagged=1)
    assert note.body == "⚠️ Ferried 5 to Brisbane, 1 flagged"


def test_ferry_summary_staged_and_flagged() -> None:
    # Both optional clauses present, in order: staged then flagged.
    note = notify.ferry_summary(delivered=4, staged=2, flagged=1)
    assert note.title == "photo-ferry"
    assert note.body == "⚠️ Ferried 4 to Brisbane, 2 staged, 1 flagged"
