"""
Recognize the camera card and enumerate the files worth ferrying.

Belt-and-suspenders card identification (see `pape-docs/0003`): act only on a volume
**named exactly `Anhinga`** that **also contains a `DCIM/` tree**, so a non-camera disk
sharing the label, or a label-match with no photos, can't trigger a destructive run.
Within the card, only RAW `.ARW` files are ferriable — Carter shoots RAW-only, and the
camera's folder/sequence structure is deliberately flattened and ignored (the seq counter
rolls mid-shoot, so one day spans several card folders; we bucket by EXIF date instead).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

ANHINGA_LABEL = "Anhinga"
"""The exact volume name of Carter's birding-rig MicroSD card."""

_RAW_SUFFIX = ".arw"
"""Ferriable RAW extension, matched case-insensitively. `.JPG` and everything else is ignored."""


def is_anhinga(volume: Path) -> bool:
    """Return whether `volume` is the camera card: exact-name match **and** a `DCIM/` dir."""
    return volume.name == ANHINGA_LABEL and (volume / "DCIM").is_dir()


def ferriable_files(volume: Path) -> list[Path]:
    """
    Return every ferriable `.ARW` under the card's `DCIM/`, recursively, sorted.

    The card's per-folder seq structure is flattened — all RAWs across all `DCIM/`
    subfolders come back in one sorted list, since photo-ferry groups by capture date,
    not by the camera's folders. Matching is case-insensitive; non-`.ARW` files (e.g.
    in-camera `.JPG`) are skipped.
    """
    dcim = volume / "DCIM"
    return sorted(
        path for path in dcim.rglob("*") if path.is_file() and path.suffix.lower() == _RAW_SUFFIX
    )


def dsc_stem(path: Path) -> str:
    """Return the `DSC####` filename stem (no suffix), the camera's per-file label."""
    return path.stem
