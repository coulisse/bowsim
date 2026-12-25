"""Build the AppImage (Linux) or the setup program (Windows) into dist/.

uv run --group packaging python packaging/build.py
Needs appimagetool (Linux, or APPIMAGETOOL=path) or Inno Setup 6 (Windows).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST, WORK = ROOT / "dist", ROOT / "build"
ICON = ROOT / "src/bowsim/gui/data/bowsim.svg"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def render_icon() -> tuple[Path, Path]:
    """PNG and ICO versions of the SVG icon."""
    from PIL import Image
    from PySide6.QtGui import QGuiApplication, QIcon

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QGuiApplication.instance() or QGuiApplication([])
    WORK.mkdir(exist_ok=True)
    png, ico = WORK / "bowsim.png", WORK / "bowsim.ico"
    if not QIcon(str(ICON)).pixmap(256, 256).save(str(png)):
        raise RuntimeError("cannot render the icon")
    Image.open(png).save(ico, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    del app
    return png, ico


def freeze(ico: Path) -> Path:
    import PyInstaller.__main__

    licences = [f"--add-data={ROOT / name}{os.pathsep}bowsim/licenses" for name in ("LICENSE", "THIRD_PARTY_LICENSES.md")]
    PyInstaller.__main__.run([
        str(ROOT / "packaging/entry.py"), "--name=bowsim", "--noconfirm", "--clean", "--windowed", f"--icon={ico}",
        f"--distpath={WORK / 'frozen'}", f"--workpath={WORK / 'pyinstaller'}", f"--specpath={WORK}",
        "--collect-all=bowsim", "--copy-metadata=bowsim", "--collect-all=PyNEC", "--collect-all=rasterio", "--collect-data=pyvista",
        "--collect-data=plotly", "--collect-data=skrf", "--collect-data=pyproj", "--collect-data=qtawesome",
        "--collect-submodules=vtkmodules", *licences])
    return WORK / "frozen/bowsim"


def appimage(folder: Path, png: Path) -> Path:
    from bowsim.gui.launcher import desktop_entry

    appdir = WORK / "BowSim.AppDir"
    shutil.rmtree(appdir, ignore_errors=True)
    shutil.copytree(folder, appdir / "usr/bin", symlinks=True)
    entry = desktop_entry("bowsim", "").replace('Exec="bowsim"', "Exec=bowsim")
    (appdir / "bowsim.desktop").write_text(entry, encoding="utf-8")
    shutil.copy(ICON, appdir / "bowsim.svg")
    shutil.copy(png, appdir / ".DirIcon")
    (appdir / "AppRun").symlink_to("usr/bin/bowsim")
    out = DIST / f"BowSim-{VERSION}-x86_64.AppImage"
    tool = os.environ.get("APPIMAGETOOL", "appimagetool")
    subprocess.run([tool, str(appdir), str(out)], check=True,
                   env={**os.environ, "ARCH": "x86_64", "APPIMAGE_EXTRACT_AND_RUN": "1"})
    return out


def setup_program(folder: Path, ico: Path) -> Path:
    compiler = shutil.which("iscc") or r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    subprocess.run([compiler, f"/DVersion={VERSION}", f"/DSource={folder}", f"/DIconFile={ico}", f"/O{DIST}",
                    str(ROOT / "packaging/bowsim.iss")], check=True)
    return DIST / f"BowSim-{VERSION}-setup.exe"


def main() -> None:
    DIST.mkdir(exist_ok=True)
    png, ico = render_icon()
    folder = freeze(ico)
    print(setup_program(folder, ico) if sys.platform == "win32" else appimage(folder, png))


if __name__ == "__main__":
    main()
