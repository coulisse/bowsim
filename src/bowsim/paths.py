"""Where BowSim keeps its files: stations, antennas and downloaded data, each in its own folder."""

from __future__ import annotations

import sys
from pathlib import Path

from platformdirs import user_data_dir

# True inside the Windows installer and AppImage builds (PyInstaller): there is no Python to call and no source file.
FROZEN = bool(getattr(sys, "frozen", False))


def data_directory() -> Path:
    """``~/.local/share/bowsim`` on Linux, ``%LOCALAPPDATA%\\bowsim`` on Windows."""
    return Path(user_data_dir("bowsim", appauthor=False))


def stations_directory(base: Path | None = None) -> Path:
    return (base or data_directory()) / "stations"


def antennas_directory(base: Path | None = None) -> Path:
    return (base or data_directory()) / "antennas"
