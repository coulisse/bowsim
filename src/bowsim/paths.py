"""Where BowSim keeps its files: stations and antennas in the user's documents, downloaded data apart."""

from __future__ import annotations

import sys
from pathlib import Path

from platformdirs import user_data_dir, user_documents_dir

# True inside the Windows installer and AppImage builds (PyInstaller): there is no Python to call and no source file.
FROZEN = bool(getattr(sys, "frozen", False))


def data_directory() -> Path:
    """``~/.local/share/bowsim`` on Linux, ``%LOCALAPPDATA%\\bowsim`` on Windows."""
    return Path(user_data_dir("bowsim", appauthor=False))


def documents_directory() -> Path:
    """``BowSim`` in the documents folder of the user, whatever it is called in their language."""
    return Path(user_documents_dir()) / "BowSim"


ANTENNA_SUFFIX = ".bwa"
STATION_SUFFIX = ".bws"


def stations_directory(base: Path | None = None) -> Path:
    return (base or documents_directory()) / "Stations"


def antennas_directory(base: Path | None = None) -> Path:
    return (base or documents_directory()) / "Antennas"
