"""BowSim main window: one workspace with tree, 3D and 2D views, properties and results."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDockWidget,
    QGridLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStatusBar,
    QTableWidget,
    QTreeWidget,
    QWidget,
)

from bowsim import paths, units, version
from bowsim.gui import dialogs, environment, launcher, theme
from bowsim.gui import items as scene
from bowsim.gui.actions import ActionsMixin
from bowsim.gui.advisor import AdvisorDialog
from bowsim.gui.canvas import Canvas, link, unlink, wall_angle
from bowsim.gui.compare import CompareView
from bowsim.gui.document import LAYERS, Document
from bowsim.gui.drawing import DrawingMixin
from bowsim.gui.files import FilesMixin
from bowsim.gui.panels import SETTINGS_NODES, PanelsMixin
from bowsim.gui.plots import LineChart, PatternChart
from bowsim.gui.results import ResultsMixin
from bowsim.gui.site_data import SiteDataMixin
from bowsim.gui.tiles import TileSource
from bowsim.gui.view3d import View3D
from bowsim.gui.viewarea import ViewArea
from bowsim.gui.worker import Simulation
from bowsim.gui.workspace import Workspaces
from bowsim.schema.station import adopt_old_files


class StatusBar(QStatusBar):
    """A status bar with a fixed place on the left, which messages of any length leave where it is.

    Qt's own temporary messages hide the widgets on that side, so they get a label beside it.
    """

    def __init__(self, fixed: QLabel) -> None:
        super().__init__()
        self.text = QLabel()
        self.text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.addWidget(fixed)
        self.addWidget(self.text, 1)
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.text.clear)

    def showMessage(self, message: str, timeout: int = 0) -> None:
        self.text.setText(message)
        self.timer.stop()
        if timeout:
            self.timer.start(timeout)

    def currentMessage(self) -> str:
        return self.text.text()


class MainWindow(Workspaces, PanelsMixin, ResultsMixin, FilesMixin, DrawingMixin, SiteDataMixin, ActionsMixin, QMainWindow):
    def __init__(self, document: Document | None = None) -> None:
        super().__init__()
        self.doc = document or Document()
        self.tool = "select"
        self.results: list = []
        self.pinned: list = []
        self.result_revision = -1
        self.issues: list = []
        self.mechanics = None
        self.worker: Simulation | None = None
        self.band_limits = dict(dialogs.BAND_LIMITS)
        self.settings = QSettings("BowSim", "BowSim")
        self.align_views = self.settings.value("align_views", True, type=bool)
        self._wall_angle: tuple = (None, 0.0)
        stored_unit = str(self.settings.value("length_unit", "m"))
        units.set_unit(stored_unit if stored_unit in units.UNITS else "m")
        theme.apply(str(self.settings.value("theme", "system")))
        self.tiles: TileSource | None = None
        self.download: environment.Download | None = None
        self._dem: tuple | None = None
        self._auto_mapped: set = set()
        self._auto_fetched: set = set()
        self._auto_download = False
        self.resize(1500, 950)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.layers = QWidget()
        grid = QGridLayout(self.layers)
        self.layer_boxes = {}
        for row, layer in enumerate(LAYERS):
            show, lock = QCheckBox(layer.capitalize()), QCheckBox("Lock")
            show.setChecked(True)
            show.toggled.connect(lambda v, n=layer: self.doc.set_layer(n, visible=v))
            lock.toggled.connect(lambda v, n=layer: self.doc.set_layer(n, locked=v))
            grid.addWidget(show, row, 0)
            grid.addWidget(lock, row, 1)
            self.layer_boxes[layer] = (show, lock)
        self.properties = QScrollArea()
        self.properties.setWidgetResizable(True)

        self.view3d = View3D(self.doc, self)
        self.views = {name: Canvas(self.doc, self, name) for name in ("plan", "front", "side")}
        self.summary = QTableWidget()
        self.patterns = PatternChart(self)
        self.charts = {k: LineChart(self, k) for k in ("swr", "rx", "losses", "currents", "terrain", "world")}
        self.report = QListWidget()
        self.comparison = CompareView(self)
        self.problems = QListWidget()
        self.stale = QLabel("The model changed after this simulation: the results are STALE.")
        self.stale.setStyleSheet("background:#ffcc80; color:black; padding:4px; font-weight:bold")
        self.frequency = dialogs.QComboBox()
        self.frequency.setToolTip("The simulated frequency shown in the result views")
        self.frequency.currentIndexChanged.connect(lambda _: self.show_results())

        # One working area: the drawing views and the result views share it (optionally side by side).
        self.area = ViewArea()
        for name, title, widget in (("plan", "Plan / map", self.views["plan"]), ("3d", "3D", self.view3d),
                                    ("front", "Front", self.views["front"]), ("side", "Side", self.views["side"])):
            self.area.add(name, title, widget, "draw")
        for name, title, widget in (("pattern", "Pattern", self.patterns),
                                    ("terrain", "Terrain", self.charts["terrain"]),
                                    ("world", "World map", self.charts["world"]),
                                    ("swr", "SWR", self.charts["swr"]), ("rx", "R/X", self.charts["rx"]),
                                    ("losses", "Losses", self.charts["losses"]),
                                    ("currents", "Currents", self.charts["currents"]),
                                    ("summary", "Summary", self.summary),
                                    ("compare", "Compare", self.comparison),
                                    ("assumptions", "Assumptions", self.report),
                                    ("checks", "Checks", self.problems)):
            self.area.add(name, title, widget, "results")
        self.area.set_secondary("3d")
        self.area.quad_names = ("plan", "front", "side", "3d")
        self.area.quad_titles = ("[Top] Plan", "[Front]", "[Right] Side", "[Isometric] 3D")
        self.area.header.addWidget(self.stale)
        self.area.add_to_bar(self.frequency)
        self.setCentralWidget(self.area)

        self.tree.setMinimumWidth(180)
        self.layers.setMaximumHeight(230)
        self.properties.setMinimumWidth(260)
        self.docks: dict[str, QDockWidget] = {}
        for key, title, widget, area in (("properties", "Properties", self.properties, Qt.DockWidgetArea.RightDockWidgetArea),
                                         ("project", "Project", self.tree, Qt.DockWidgetArea.RightDockWidgetArea),
                                         ("layers", "Layers", self.layers, Qt.DockWidgetArea.RightDockWidgetArea)):
            dock = QDockWidget(title, self)
            dock.setObjectName(key)
            dock.setWidget(widget)
            self.addDockWidget(area, dock)
            self.docks[key] = dock
        self.tabifyDockWidget(self.docks["project"], self.docks["layers"])  # one column, not three
        self.docks["project"].raise_()
        self.resizeDocks([self.docks["properties"], self.docks["project"]], [380, 400], Qt.Orientation.Vertical)
        self.area.changed.connect(self._views_changed)

        self.progress = QProgressBar()
        self.progress.setMaximumWidth(220)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel_simulation)
        self.cursor_label = QLabel()
        self.workspace_label = QLabel()  # which antenna or station is being edited
        self.env_label = QLabel()  # downloads in progress or failed
        self.download_bar = QProgressBar()
        self.download_bar.setRange(0, 0)  # busy: the servers do not announce a size
        self.download_bar.setMaximumWidth(100)
        self.download_bar.hide()
        self.setStatusBar(StatusBar(self.workspace_label))
        for widget in (self.env_label, self.download_bar, self.cursor_label, self.progress, self.cancel_button):
            self.statusBar().addPermanentWidget(widget)
        self.progress.hide()
        self.cancel_button.hide()
        self._actions()

        self.check_timer = QTimer(self)
        self.check_timer.setSingleShot(True)
        self.check_timer.setInterval(150)
        self.check_timer.timeout.connect(self.check_model)
        self.tree.itemSelectionChanged.connect(self._tree_selected)
        for canvas in self.views.values():
            canvas.cursor_moved.connect(self.cursor_label.setText)
        self.doc.changed.connect(self._changed)
        self.doc.saved.connect(self._title)
        self.doc.saved.connect(lambda: self.doc.path and self.station is None and self._remember(self.doc.path))
        self.doc.selection_changed.connect(self._selection_changed)
        self.doc.message.connect(lambda m: self.statusBar().showMessage(m, 8000))
        self.doc.changed.connect(self.update_environment_status)
        self.patterns.angles_changed.connect(self.view3d.refresh)
        self.patterns.angles_changed.connect(self.comparison.refresh)
        self.patterns.angles_changed.connect(self.charts["terrain"].refresh)
        self.patterns.angles_changed.connect(self.charts["world"].refresh)
        self._changed()
        self._selection_changed()
        self.check_model()
        self.show_results()

    def set_theme(self, mode: str) -> None:
        """Only stored: restyling open windows (native 3D view included) has taken down GNOME Shell."""
        self.settings.setValue("theme", mode)
        self.statusBar().showMessage("The theme will be applied the next time BowSim starts.", 8000)

    def toggle_align(self) -> None:
        self.align_views = self.align_action.isChecked()
        self.settings.setValue("align_views", self.align_views)
        for canvas in self.views.values():
            canvas.cancel()
            canvas.fit()

    def view_angle(self) -> float:
        """How far the 2D views are turned from north, to stand square to the walls of your house."""
        if not self.align_views:
            return 0.0
        house = next((b for b in self.doc.project.environment.buildings if b.is_host), None)
        if house is None:
            return 0.0
        key = tuple(map(tuple, house.footprint_xy))
        if self._wall_angle[0] != key:
            self._wall_angle = (key, wall_angle(key))
        return self._wall_angle[1]

    def toggle_full_screen(self) -> None:
        full = Qt.WindowState.WindowFullScreen
        on = self.fullscreen_action.isChecked()
        self.menuBar().setVisible(not on)
        self.main_bar.setVisible(not on)
        state = self.windowState()  # keeps "maximized", to come back to it
        self.setWindowState(state | full if on else state & ~full)
        if on:
            self.doc.message.emit("Full screen: F11 shows the menus and the toolbar again")

    def find_antennas(self) -> None:
        constraints = self.doc.project.constraints
        if not constraints.zones and not constraints.anchors:
            QMessageBox.information(self, "Find antennas", "First say where the antenna may go: in the Station "
                                    "workspace draw one or more antenna areas (and, if you like, the property "
                                    "boundary and anchor points), then save the station.")
            return
        AdvisorDialog(self).exec()

    # --- buildings --------------------------------------------------------
    def _station_data_locked(self) -> bool:
        if self.station is None and self.doc.project.project_meta.station_id:
            self.doc.message.emit("This belongs to the station: edit it in the Station workspace")
            return True
        return False

    def fit(self) -> None:
        for canvas in self.views.values():
            canvas.fit()
        self.view3d.fit_view()

    RECENT_MAX = 10

    def about(self) -> None:
        QMessageBox.about(
            self, "About BowSim",
            f"<b>BowSim {version.label(version.installed())}</b><br>"
            "HF antenna simulator and optimiser (NEC-2).<br><br>"
            "Author: Corrado Gerbaldo, IU1BOW.<br>"
            "This software was developed with the assistance of generative AI (Claude, by Anthropic): code, "
            "tests and documentation were largely AI-generated, and results are not independently validated "
            "unless stated.<br><br>Project page: "
            "<a href='https://github.com/coulisse/bowsim'>github.com/coulisse/bowsim</a><br>"
            "Licence: GPL-3.0-or-later (Help ▸ Licence).")

    def _views_changed(self) -> None:
        shown = self.area.shown()
        drawing = [self.views[n] for n in ("plan", "front", "side")]
        if self.area.is_quad() != drawing[0].linked():
            if self.area.is_quad():
                link(drawing)
                QTimer.singleShot(0, drawing[0].fit)  # once the cells have their size
                self.doc.message.emit("2D Drawing: place a wire point in Top, then click Front or Right on its "
                                      "dotted line to set its height")
            else:
                unlink(drawing)
            self.view3d.set_compact(self.area.is_quad())
        self.precision_bar.setVisible(any(n in self.area.names("draw") for n in shown))
        self.frequency.setVisible(bool(self.results) and any(n in self.area.names("results") for n in shown))

    # --- synchronisation --------------------------------------------------
    def _changed(self) -> None:
        self._title()
        self.refresh_workspace()
        existing = {i.ref for i in scene.items(self.doc.project)}
        existing |= {(k, 0) for k, _ in SETTINGS_NODES}
        existing |= {("line", i) for i in range(len(self.doc.project.antenna.lines))}
        self.doc.selection = [r for r in self.doc.selection if r in existing]
        self._fill_tree()
        self._fill_properties()
        self.stale.setVisible(bool(self.results) and self.result_revision != self.doc.revision)
        self.check_timer.start()
        QTimer.singleShot(0, self.sync_altitude)
        QTimer.singleShot(0, self.auto_station_data)

    def _title(self) -> None:
        kind = "station " if self.station else ""
        file = f" [{Path(self.doc.path).name}]" if self.doc.path else ""
        self.setWindowTitle(
            f"BowSim {version.label(version.installed())}: {kind}{self.doc.project.project_meta.name}{file}{' *' if self.doc.dirty else ''}")

    def closeEvent(self, event) -> None:
        if not self.leave_station() or not self._confirm_discard():
            event.ignore()
            return
        self.cancel_simulation()
        if self.worker:
            self.worker.wait(5000)
        if self.download:
            self.download.wait(100_000)
        self.view3d.close_view()
        event.accept()


def main() -> int:
    if sys.argv[1:] == ["--install-launcher"]:
        try:
            print(f"Added to the applications menu: {launcher.install_launcher()}")
        except OSError as error:
            print(f"bowsim-gui: {error}", file=sys.stderr)
            return 1
        return 0
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(launcher.NAME)
    app.setApplicationDisplayName("BowSim")
    app.setDesktopFileName(launcher.NAME)
    app.setWindowIcon(QIcon(str(launcher.icon_path())))
    try:
        adopt_old_files(paths.data_directory(), paths.documents_directory())
    except OSError as error:  # the old files are still there to be opened by hand
        print(f"bowsim-gui: the files of an earlier version could not be copied: {error}", file=sys.stderr)
    window = MainWindow()
    if len(sys.argv) > 1:
        window.open(sys.argv[1])
    window.show()
    QTimer.singleShot(0, window.fit)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
