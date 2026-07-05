"""
Recognize the camera card and enumerate the files worth ferrying.

Belt-and-suspenders card identification: act only on a volume whose name **exactly matches the configured card label** and that **also contains a `DCIM/` tree**, so a non-camera disk sharing the label, or a label-match with no photos, can't trigger a destructive run. Within the card, only files with the configured RAW extension are ferriable — the camera's folder/sequence structure is deliberately flattened and ignored (the seq counter rolls mid-shoot, so one day spans several card folders; we bucket by EXIF date instead).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def is_camera_card(volume: Path, card_label: str) -> bool:
    """Return whether `volume` is the camera card: exact-name match on `card_label` **and** a `DCIM/` dir."""
    return volume.name == card_label and (volume / "DCIM").is_dir()


def ferriable_files(volume: Path, raw_suffix: str) -> list[Path]:
    """
    Return every ferriable file under the card's `DCIM/`, recursively, sorted.

    The card's per-folder seq structure is flattened — all files matching `raw_suffix` across all `DCIM/` subfolders come back in one sorted list, since photo-ferry groups by capture date, not by the camera's folders. Matching is case-insensitive; other files (e.g. in-camera `.JPG`) are skipped.
    """
    dcim = volume / "DCIM"
    suffix = raw_suffix.lower()
    return sorted(
        path for path in dcim.rglob("*") if path.is_file() and path.suffix.lower() == suffix
    )


def dsc_stem(path: Path) -> str:
    """Return the filename stem (no suffix), the camera's per-file label."""
    return path.stem
