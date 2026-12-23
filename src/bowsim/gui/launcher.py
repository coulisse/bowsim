"""The program's icon, and its entry in the Linux applications menu."""

from __future__ import annotations

import os
import shutil
import sys
from importlib import resources
from pathlib import Path

from bowsim import paths

NAME = "bowsim"  # also the desktop file name, which is how Wayland desktops find the icon of a window


def icon_path() -> Path:
    return Path(str(resources.files("bowsim.gui") / "data" / "bowsim.svg"))


def command() -> tuple[str, str]:
    """The program to start and its arguments: the AppImage, the packaged executable or this interpreter."""
    if paths.FROZEN:
        return os.environ.get("APPIMAGE") or sys.executable, ""
    return sys.executable, "-m bowsim.gui.main "


def desktop_entry(program: str, arguments: str = "-m bowsim.gui.main ") -> str:
    quoted = program.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return ("[Desktop Entry]\nType=Application\nName=BowSim\nComment=HF antenna simulator\n"
            f'Exec="{quoted}" {arguments}%f\nIcon={NAME}\nTerminal=false\n'
            f"Categories=Science;HamRadio;\nStartupWMClass={NAME}\n")


def install_launcher(data_home: Path | None = None) -> Path:
    """Add BowSim, with its icon, to the applications menu of the current user (Linux)."""
    if data_home is None and not sys.platform.startswith("linux"):
        raise OSError("the launcher can be installed on Linux only; on Windows make a shortcut to bowsim-gui")
    data = data_home or Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    icons = data / "icons/hicolor/scalable/apps"
    applications = data / "applications"
    icons.mkdir(parents=True, exist_ok=True)
    applications.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(icon_path(), icons / f"{NAME}.svg")
    entry = applications / f"{NAME}.desktop"
    entry.write_text(desktop_entry(*command()), encoding="utf-8")
    return entry
