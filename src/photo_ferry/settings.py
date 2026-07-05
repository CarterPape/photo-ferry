"""
Load photo-ferry's per-machine settings from a TOML config file.

This module does one thing: settings. It reads the handful of values that differ between users — the two volume labels, the destination subpath, and the RAW extension a given machine ferries. `config.py` turns these (plus the base dirs) into concrete paths, and the pumps and `identify` take the values injected, so this is the one place the real config file is read.

Same impure-boundary discipline as `config.Paths`: `Settings.from_toml` is a pure parse-and-validate of TOML text (hermetically testable), and only the thin `Settings.load` wrapper touches the filesystem.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Self

_DEFAULT_RAW_EXTENSION = ".arw"
"""RAW extension ferried when the config omits one; matched case-insensitively."""

_REQUIRED_KEYS = ("card_volume_label", "destination_volume_label")
"""Keys with no sensible universal default: the volume names photo-ferry must be told."""


@dataclass(frozen=True)
class Settings:
    """
    The per-machine values photo-ferry needs, read once from `config.toml`.

    `card_volume_label`/`destination_volume_label` are the exact `/Volumes` names of the camera card and the durable destination drive. `destination_subpath` is an optional relative path *under* the destination mount (e.g. `"Photos/Sony"`); empty files shoots straight at the mount root. `raw_extension` is the file type ferried off the card, matched case-insensitively.
    """

    card_volume_label: str
    destination_volume_label: str
    destination_subpath: str = ""
    raw_extension: str = _DEFAULT_RAW_EXTENSION

    @classmethod
    def from_toml(cls, text: str) -> Self:
        """
        Parse and validate `config.toml` text into a `Settings`. Pure: no filesystem I/O.

        The two volume labels are required (they have no universal default); a missing or empty one raises `ValueError` naming `config.example.toml`. `destination_subpath` defaults to `""` and `raw_extension` to `".arw"`, normalized to a leading dot.
        """
        data = tomllib.loads(text)
        missing = [key for key in _REQUIRED_KEYS if not str(data.get(key, "")).strip()]
        if missing:
            joined = ", ".join(missing)
            msg = f"config.toml is missing required setting(s): {joined}. See config.example.toml."
            raise ValueError(msg)
        raw_extension = str(data.get("raw_extension") or _DEFAULT_RAW_EXTENSION)
        if not raw_extension.startswith("."):
            raw_extension = f".{raw_extension}"
        return cls(
            card_volume_label=str(data["card_volume_label"]),
            destination_volume_label=str(data["destination_volume_label"]),
            destination_subpath=str(data.get("destination_subpath", "")),
            raw_extension=raw_extension,
        )

    @classmethod
    def load(cls, path: Path) -> Self:
        """
        Read and parse the TOML config at `path` — the impure wrapper over `from_toml`.

        Raises `FileNotFoundError` with a pointer to `config.example.toml` when the config is absent — the expected first-run state until the user copies the example into place.
        """
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            msg = f"No config file at {path}. Copy config.example.toml there and edit it."
            raise FileNotFoundError(msg) from exc
        return cls.from_toml(text)
