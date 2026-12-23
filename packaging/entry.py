"""Start of the packaged program (PyInstaller): the window, the solver worker or the check used by the build."""

from __future__ import annotations

import multiprocessing
import sys
import time
import traceback
from pathlib import Path


def self_test() -> None:
    """Run what only breaks once packaged: data files, the window, the solver worker, processes and Numba."""
    import numpy as np
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from bowsim.antenna import templates
    from bowsim.core_em.engine import make_engine
    from bowsim.gui import launcher, licenses, plots
    from bowsim.gui.main import MainWindow
    from bowsim.gui.report import write_report
    from bowsim.schema.models import Earthwork, Project, ProjectMeta

    app = QApplication(sys.argv[:1])
    assert not QIcon(str(launcher.icon_path())).pixmap(64, 64).isNull(), "icon"
    assert plots.coastline(), "coastline data"
    assert "GNU GENERAL PUBLIC LICENSE" in licenses.read_text("LICENSE"), "licence text"
    window = MainWindow()
    antenna = templates.build("dipole", (0.0, 0.0, 10.0))
    window.doc.reset(Project(project_meta=ProjectMeta(name="self-test"), antenna=antenna))
    window.doc.edit(lambda p: p.environment.terrain_edits.append(
        Earthwork(id="hill", centre_xy=(300, 0), height_m=20, radius_m=100)))
    failures: list[str] = []
    window._failed = failures.append  # no dialog: nobody is there to close it
    assert window.start_simulation([14.1, 21.2], "balanced", convergence=False), "simulation did not start"
    deadline = time.monotonic() + 600
    while not window.results and not failures and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.05)
    assert not failures, failures
    assert len(window.results) == 2, "no results"
    assert np.isfinite(window.results[0].full.max_gain_dbi)
    assert window.results[0].full.terrain_profiles, "terrain"
    folder = Path(sys.argv[2]).resolve().parent
    write_report(window, folder / "self-test.pdf")
    assert make_engine().run  # the solver is importable
    if sys.platform.startswith("linux"):  # the Windows build machine has no OpenGL to draw with
        window.show()
        window.area.show_view("3d")
        for _ in range(20):
            app.processEvents()
        assert not window.grab().isNull()
    window.doc.saved_revision = window.doc.revision


def main() -> int:
    multiprocessing.freeze_support()  # processes started by the program come back through here
    if sys.argv[1:2] == ["--pynec-worker"]:
        from bowsim.core_em.pynec_engine import main as worker

        return worker(sys.argv[2:])
    if sys.argv[1:2] == ["--self-test"]:  # --self-test LOG: a windowed Windows program has no console
        try:
            self_test()
        except BaseException:
            Path(sys.argv[2]).write_text(traceback.format_exc(), encoding="utf-8")
            return 1
        Path(sys.argv[2]).write_text("self-test passed\n", encoding="utf-8")
        return 0
    from bowsim.gui.main import main as gui

    return gui()


if __name__ == "__main__":
    sys.exit(main())
