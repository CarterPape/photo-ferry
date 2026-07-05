"""Tests for `settings` — parsing and validating the per-machine TOML config."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from photo_ferry.settings import Settings

if TYPE_CHECKING:
    from pathlib import Path

_FULL = """
card_volume_label = "MyCard"
destination_volume_label = "MyDrive"
destination_subpath = "Photos/Sony"
raw_extension = ".nef"
"""

_MINIMAL = """
card_volume_label = "MyCard"
destination_volume_label = "MyDrive"
"""


def test_from_toml_reads_every_field() -> None:
    settings = Settings.from_toml(_FULL)
    assert settings.card_volume_label == "MyCard"
    assert settings.destination_volume_label == "MyDrive"
    assert settings.destination_subpath == "Photos/Sony"
    assert settings.raw_extension == ".nef"


def test_from_toml_applies_defaults_for_optional_fields() -> None:
    settings = Settings.from_toml(_MINIMAL)
    assert settings.destination_subpath == ""
    assert settings.raw_extension == ".arw"


def test_from_toml_normalizes_extension_without_leading_dot() -> None:
    settings = Settings.from_toml(f'{_MINIMAL}\nraw_extension = "arw"\n')
    assert settings.raw_extension == ".arw"


def test_from_toml_raises_when_a_required_label_is_missing() -> None:
    with pytest.raises(ValueError, match=r"config\.example\.toml") as excinfo:
        Settings.from_toml('destination_volume_label = "MyDrive"\n')
    assert "card_volume_label" in str(excinfo.value)


def test_from_toml_raises_when_a_required_label_is_blank() -> None:
    with pytest.raises(ValueError, match="destination_volume_label"):
        Settings.from_toml('card_volume_label = "MyCard"\ndestination_volume_label = ""\n')


def test_load_reads_a_toml_file(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(_MINIMAL, encoding="utf-8")
    settings = Settings.load(path)
    assert settings.card_volume_label == "MyCard"


def test_load_raises_a_helpful_error_when_absent(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match=r"config\.example\.toml"):
        Settings.load(tmp_path / "missing.toml")
