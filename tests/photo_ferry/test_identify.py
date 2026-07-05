"""Tests for `identify` — card recognition and ferriable-file enumeration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from photo_ferry import identify

if TYPE_CHECKING:
    from pathlib import Path

_CARD_LABEL = "TestCard"


def _make_card(tmp_path: Path, *, name: str = _CARD_LABEL, with_dcim: bool = True) -> Path:
    volume = tmp_path / name
    volume.mkdir()
    if with_dcim:
        (volume / "DCIM").mkdir()
    return volume


def test_is_camera_card_accepts_named_card_with_dcim(tmp_path: Path) -> None:
    assert identify.is_camera_card(_make_card(tmp_path), _CARD_LABEL) is True


def test_is_camera_card_rejects_wrong_name(tmp_path: Path) -> None:
    assert identify.is_camera_card(_make_card(tmp_path, name="NINTENDO"), _CARD_LABEL) is False


def test_is_camera_card_rejects_label_match_without_dcim(tmp_path: Path) -> None:
    assert identify.is_camera_card(_make_card(tmp_path, with_dcim=False), _CARD_LABEL) is False


def test_ferriable_files_flattens_seq_folders_and_sorts(tmp_path: Path) -> None:
    card = _make_card(tmp_path)
    dcim = card / "DCIM"
    # Two seq folders, as the camera rolls its counter mid-shoot.
    (dcim / "10060620").mkdir()
    (dcim / "10160621").mkdir()
    a = dcim / "10160621" / "DSC09000.ARW"
    b = dcim / "10060620" / "DSC08000.ARW"
    for f in (a, b):
        f.write_bytes(b"raw")

    result = identify.ferriable_files(card, ".arw")

    assert result == [b, a]  # flattened across folders and sorted by path


def test_ferriable_files_ignores_jpg_and_matches_case_insensitively(tmp_path: Path) -> None:
    card = _make_card(tmp_path)
    dcim = card / "DCIM"
    (dcim / "100MSDCF").mkdir()
    arw_upper = dcim / "100MSDCF" / "DSC0001.ARW"
    arw_lower = dcim / "100MSDCF" / "DSC0002.arw"
    jpg = dcim / "100MSDCF" / "DSC0001.JPG"
    for f in (arw_upper, arw_lower, jpg):
        f.write_bytes(b"x")

    result = identify.ferriable_files(card, ".arw")

    assert set(result) == {arw_upper, arw_lower}  # both RAWs, JPG excluded


def test_ferriable_files_empty_when_no_raws(tmp_path: Path) -> None:
    card = _make_card(tmp_path)
    (card / "DCIM" / "DSC0001.JPG").write_bytes(b"x")
    assert identify.ferriable_files(card, ".arw") == []


def test_dsc_stem(tmp_path: Path) -> None:
    assert identify.dsc_stem(tmp_path / "DCIM" / "DSC04171.ARW") == "DSC04171"
