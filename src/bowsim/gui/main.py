"""BowSim main window: one workspace with tree, 3D and 2D views, properties and results."""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import numpy as np
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDockWidget,
    QFileDialog,
    QGridLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QToolTip,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bowsim import paths, units, version
from bowsim.antenna import mechanics
from bowsim.core_em.deck import read_deck, write_deck
from bowsim.core_em.engine import PYNEC, EngineError, NecEngine, make_engine
from bowsim.core_em.export import export_all
from bowsim.core_em.mesher import mesh
from bowsim.core_em.roof import ridge_through
from bowsim.core_em.validator import check_project
from bowsim.gui import dialogs, environment, icons, launcher, theme, tiles
from bowsim.gui import items as scene
from bowsim.gui.advisor import AdvisorDialog
from bowsim.gui.building_editor import BuildingEditor
from bowsim.gui.canvas import COLOURS, PIXELS, Canvas, link, unlink, wall_angle
from bowsim.gui.compare import CompareView, run_label
from bowsim.gui.document import LAYERS, Document
from bowsim.gui.forms import ModelForm, ground_picker, replace_form
from bowsim.gui.licenses import LicenseDialog
from bowsim.gui.mappicker import PositionPicker
from bowsim.gui.palette import ToolPalette
from bowsim.gui.plots import LineChart, PatternChart
from bowsim.gui.report import write_report
from bowsim.gui.tiles import TileSource
from bowsim.gui.unitspin import LengthSpin, choose_unit
from bowsim.gui.view3d import View3D
from bowsim.gui.viewarea import ViewArea
from bowsim.gui.worker import Simulation
from bowsim.gui.workspace import ANTENNA_LAYERS, STATION_LAYERS, Workspaces
from bowsim.schema.footprint import contains, ensure_roof, mark_house, nearest_on_outline
from bowsim.schema.models import AntennaLine, Source, Tap
from bowsim.schema.station import adopt_old_files, for_saving, load_antenna
from bowsim.terrain_gis import enu
from bowsim.terrain_gis.dem import ATTRIBUTION as DEM_CREDIT
from bowsim.terrain_gis.dem import Dem
from bowsim.terrain_gis.osm import ATTRIBUTION as OSM_CREDIT
from bowsim.terrain_gis.osm import merge

TOOLS = [  # id, menu text, hint
    ("origin", "Set station on map", "Click the place on the map where the station reference point is"),
    ("select", "Select / drag", "Click to select, drag handles to reshape, Ctrl adds to the selection"),
    ("measure", "Measure", "Click two points"),
    ("building", "Building", "Click the corners; Enter, double-click or right-click to close and extrude"),
    ("pv", "Solar panel (PV)", "Select a building first, click the corners of the photovoltaic panel on its roof, press Enter"),
    ("downpipe", "Downpipe", "Click on a wall of a building: the downpipe snaps to the nearest wall"),
    ("ridge", "Roof ridge", "In plan view, click the two ends of the ridge over a building"),
    ("fence", "Fence / gate", "Click the points, press Enter; select it to set height and material"),
    ("pool", "Pool", "Click the corners, press Enter"),
    ("earthwork", "Hill or hollow", "Click the centre, then give the height (negative = hollow) and radius; the slope, an island that stays as it was (a raised house) and the exact values are in the properties"),
    ("tree", "Tree", "Click the position"),
    ("pole", "Metal pole", "Click the position"),
    ("overhead_line", "Overhead line", "Click the points, press Enter"),
    ("anchor", "Anchor point", "Click the position (height = working height)"),
    ("box", "Forbidden volume", "Click two opposite corners"),
    ("zone", "Antenna area", "Click the corners of a garden or roof where supports may stand, press Enter"),
    ("boundary", "Property boundary", "Click the corners of your property, press Enter; no wire goes outside"),
    ("shack", "Shack", "Click the position"),
    ("cable", "Cable route", "Click from the shack to the feedpoint, press Enter"),
    ("wire", "Antenna wire", "Click start and end; snapping to a node or anchor connects to it"),
    ("feed", "Feedpoint", "Click on a conductor"),
    ("coil", "Coil", "Click on a conductor"),
    ("trap", "Trap", "Click on a conductor"),
    ("capacitor", "Capacitor", "Click on a conductor"),
    ("resistor", "Resistor", "Click on a conductor"),
    ("source", "Extra source", "Click on a conductor"),
    ("stub", "Stub", "Click on a conductor"),
    ("choke", "Choke", "Click on the cable"),
    ("radial", "Ground radial", "Click where the radial ends; it starts at the shack end of the cable"),
]

TOOL_KIND = {  # the kind of object a tool creates: its colour is the one of the selection
    "building": "building", "ridge": "building", "pv": "pv", "downpipe": "downpipe", "fence": "feature", "pool": "feature",
    "earthwork": "earthwork", "tree": "obstacle", "pole": "obstacle", "overhead_line": "obstacle", "box": "box", "anchor": "anchor",
    "zone": "zone", "boundary": "boundary", "shack": "shack", "cable": "cable", "choke": "choke",
    "radial": "radial", "wire": "conductor", "feed": "feed", "coil": "load", "trap": "load", "capacitor": "load", "resistor": "load",
    "source": "source"}

TOOL_GROUPS = [  # palette and Draw menu: title, tool ids
    ("Select", ["select", "measure"]),
    ("Station place", ["origin", "shack"]),
    ("Buildings", ["building", "ridge", "pv", "downpipe", "fence", "pool"]),
    ("Surroundings", ["earthwork", "tree", "pole", "overhead_line", "box"]),
    ("Where the antenna may go", ["anchor", "zone", "boundary"]),
    ("Feed line", ["cable", "choke", "radial"]),
    ("Antenna", ["wire", "feed", "coil", "trap", "capacitor", "resistor", "source", "stub"]),
]

ANTENNA_FILES = "BowSim antennas (*.bwa *.json);;All files (*)"


def with_suffix(path: str, suffix: str) -> str:
    """A file name typed without an extension gets ours; some file dialogs do not add it."""
    return path + suffix if path and not Path(path).suffix else path


DOWNPIPE_REACH_M = 4.0  # a click farther than this from every wall is not a downpipe

SETTINGS_NODES = [("meta", "Project"), ("ground", "Ground"), ("station", "Station, ATU and ground system"),
                  ("cable", "Coaxial cable"), ("feed", "Feed, balun/unun and matching line")]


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


class MainWindow(Workspaces, QMainWindow):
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

    # --- actions ----------------------------------------------------------
    def _action(self, menu, text, slot, shortcut=None, toolbar=None) -> QAction:
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
            self.addAction(action)  # shortcuts keep working while full screen hides the menu bar
        action.triggered.connect(lambda _=False: slot())
        menu.addAction(action)
        if toolbar:
            toolbar.addAction(action)
        return action

    def _actions(self) -> None:
        bar = self.main_bar = QToolBar("Main")
        bar.setObjectName("main")
        bar.setMovable(False)
        self.addToolBar(bar)
        menu = self.menuBar()

        # File: files only.
        file = menu.addMenu("&File")
        file.setToolTipsVisible(True)
        self._action(file, "New antenna…", self.new, "Ctrl+N")
        open_action = self._action(file, "Open antenna…", self.open, "Ctrl+O")
        save_action = self.save_action = self._action(file, "Save antenna", self.save, "Ctrl+S")
        antenna_files = [self._action(file, "Save antenna as…", lambda: self.save(True)),
                         self._action(file, "Save a standalone copy (with the station inside)…", self.save_standalone)]
        file.addSeparator()
        antenna_files.append(self._action(file, "Import antenna (.nec)…", self.import_nec))
        antenna_files.append(self._action(file, "Export antenna (.nec)…", self.export_nec))
        antenna_files.append(self._action(file, "Export simulation results (CSV, JSON, PNG, HTML)…", self.export_results))
        antenna_files.append(self._action(file, "Export report (PDF, HTML)…", self.export_report))
        file.addSeparator()
        self.recent_menu = file.addMenu("Open recent antenna")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        file.addSeparator()
        self._action(file, "Quit", self.close, "Ctrl+Q")

        edit = menu.addMenu("&Edit")
        self.undo_action = self._action(edit, "Undo", self.doc.undo, "Ctrl+Z")
        self.redo_action = self._action(edit, "Redo", self.doc.redo, "Ctrl+Shift+Z")
        self.detach_action = self._action(edit, "Detach wires at node", self.detach_wires)
        edit.addSeparator()
        self._action(edit, "Delete", self.delete_selection, "Delete")
        self._action(edit, "Move / rotate / copy…", self.transform, "Ctrl+M")

        # Station: everything about the place.
        stations = menu.addMenu("S&tation")
        workspaces = QActionGroup(self)
        self.station_action = self._action(stations, "Work on the station", self.open_station_workspace)
        antenna = QMenu("&Antenna", self)
        self.antenna_action = self._action(antenna, "Work on the antenna", self.open_antenna_workspace)
        antenna.addSeparator()
        for action in (self.station_action, self.antenna_action):
            action.setCheckable(True)
            workspaces.addAction(action)
        stations.addSeparator()
        stations.setToolTipsVisible(True)
        self._action(stations, "Open station…", self.show_stations).setToolTip(
            "A station is the place (house, terrain, obstacles), kept in your station list")
        self.save_station_action = self._action(stations, "Save station", self.save_station)
        self.save_station_action.setToolTip("Store the place in your station list; no file to choose")
        self.change_station_action = self._action(stations, "Change station of this antenna…", self.change_station)
        self._action(stations, "Create station from this antenna file…", self.station_from_project)
        self._action(stations, "Import station…", self.import_station)
        self._action(stations, "Export station…", self.export_station)
        stations.addSeparator()
        buildings = [self._action(stations, "Edit building…", self.edit_building, "Ctrl+E"),
                     self._action(stations, "New building…", self.new_building),
                     self._action(stations, "This is my house / not my house", self.toggle_house)]
        stations.addSeparator()
        self.station_only_actions = [*buildings,
            self._action(stations, "Position on the map…", self.position_dialog),
            self._action(stations, "Altitude above sea level…", self.altitude_dialog),
            self._action(stations, "Download terrain and buildings…", self.download_dialog),
            self._action(stations, "Load elevation GeoTIFF…", self.load_geotiff),
            self._action(stations, "Remove elevation data", lambda: self.doc.edit(
                lambda p: setattr(p.environment, "dem_geotiff_path", None)))]
        self.map_action = self._action(stations, "Map background (OpenStreetMap, online)", self.toggle_map)
        self.map_action.setCheckable(True)

        # Antenna and Simulate.
        menu.addMenu(antenna)
        self.antenna_only_actions = [
            self._action(antenna, "Insert template…", self.insert_template, "Ctrl+T"),
            self._action(antenna, "Find antennas for my bands…", self.find_antennas, "Ctrl+F"), *antenna_files]
        self.find_action = self.antenna_only_actions[1]
        run = menu.addMenu("Si&mulate")
        self.simulate_action = self._action(run, "Simulate…", self.simulate_dialog, "F5")
        self.antenna_only_actions.append(self.simulate_action)
        self._action(run, "Cancel", self.cancel_simulation)
        run.addSeparator()
        self._action(run, "Keep results for comparison", self.pin_results)
        self._action(run, "Clear comparison", self.clear_pinned)

        # Draw: the same tools as the palette, in groups.
        draw = menu.addMenu("&Draw")
        group = QActionGroup(self)
        self.tool_actions = {}
        hints = {t: (text, hint) for t, text, hint in TOOLS}
        palette_groups = []
        for title, tools in TOOL_GROUPS:
            if palette_groups:
                draw.addSeparator()
            draw.addSection(title)
            actions = []
            for tool in tools:
                text, hint = hints[tool]
                action = self._action(draw, text, lambda t=tool: self.set_tool(t), "Esc" if tool == "select" else None)
                action.setCheckable(True)
                action.setStatusTip(hint)
                action.setToolTip(f"{text}: {hint}")
                group.addAction(action)
                self.tool_actions[tool] = action
                actions.append(action)
            palette_groups.append((title, actions))
        self.tool_actions["select"].setChecked(True)
        for tool, action in self.tool_actions.items():  # in the colour the object takes when selected
            action.setIcon(icons.icon(tool, COLOURS[TOOL_KIND[tool]] if tool in TOOL_KIND else None))
        self.palette = ToolPalette(palette_groups)
        dock = QDockWidget("Tools", self)
        dock.setObjectName("tools")
        dock.setWidget(self.palette)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
        self.docks["tools"] = dock

        # View: what is shown and where.
        view = menu.addMenu("&View")
        for number, name in enumerate(self.area.names(), start=1):
            action = self._action(view, self.area.title(name), lambda n=name: self.area.show_view(n),
                                  f"Ctrl+{number}" if number <= 9 else None)
            action.setStatusTip("Show this view in the working area")
        view.addSeparator()
        self.fullscreen_action = self._action(view, "Full screen", self.toggle_full_screen, "F11")
        self.fullscreen_action.setCheckable(True)
        self._action(view, "2D Drawing (four views)", lambda: self.area.set_quad(not self.area.is_quad()), "F4")
        self._action(view, "Two views side by side", lambda: self.area.set_two_views(not self.area.two_views()),
                     "Ctrl+\\")
        self.align_action = self._action(view, "Align 2D views to house walls", self.toggle_align)
        self.align_action.setCheckable(True)
        self.align_action.setChecked(self.align_views)
        self.align_action.setStatusTip("Turn the plan and the elevations so your house stands square on the screen")
        fit_action = self._action(view, "Fit all", self.fit, "Ctrl+0")
        view.addSeparator()
        panels = view.addMenu("Panels")
        for dock in self.docks.values():
            panels.addAction(dock.toggleViewAction())
        settings = menu.addMenu("&Settings")
        lengths = settings.addMenu("Length unit")
        group = QActionGroup(self)
        for key, name in units.UNITS.items():
            action = QAction(name.capitalize(), self, checkable=True, checked=units.unit() == key)
            action.triggered.connect(lambda _=False, k=key: self.set_length_unit(k))
            group.addAction(action)
            lengths.addAction(action)
        looks = settings.addMenu("Theme (applied at next start)")
        look_group = QActionGroup(self)
        for key, name in theme.MODES.items():
            action = QAction(name, self, checkable=True, checked=theme.mode() == key)
            action.triggered.connect(lambda _=False, k=key: self.set_theme(k))
            look_group.addAction(action)
            looks.addAction(action)
        self.auto_data_action = self._action(settings, "Get terrain and map automatically", self.set_auto_data)
        self.auto_data_action.setCheckable(True)
        self.auto_data_action.setChecked(
            self.settings.value("auto_station_data", environment.AUTO_DATA_DEFAULT, type=bool))
        self._action(settings, "Map tile URL…", self.choose_tile_url)
        self._action(settings, "NEC-2 solver…", self.choose_solver)
        help_ = menu.addMenu("&Help")
        self._action(help_, "About BowSim", self.about)
        self._action(help_, "Data sources and attribution", lambda: QMessageBox.information(
            self, "Attribution", f"{OSM_CREDIT}\n\n{DEM_CREDIT}"))
        self._action(help_, "Licence", lambda: LicenseDialog(self).exec())

        # One toolbar: where am I, files, history, the two main jobs.
        bar.addAction(self.station_action)
        bar.addAction(self.antenna_action)
        bar.addSeparator()
        bar.addAction(open_action)
        bar.addAction(save_action)
        bar.addSeparator()
        bar.addAction(self.undo_action)
        bar.addAction(self.redo_action)
        bar.addSeparator()
        bar.addAction(self.find_action)
        bar.addAction(self.simulate_action)
        bar.addSeparator()
        bar.addAction(fit_action)
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        for key, action in (("open", open_action), ("save", save_action), ("undo", self.undo_action),
                            ("redo", self.redo_action), ("find", self.find_action),
                            ("simulate", self.simulate_action), ("fit", fit_action)):
            action.setIcon(icons.icon(key))
        for key, action in (("station", self.station_action), ("antenna", self.antenna_action)):
            action.setIcon(icons.icon(key, colour_on="white"))
            bar.widgetForAction(action).setStyleSheet(
                "QToolButton { padding:4px 12px; } QToolButton:checked { background:#1565c0; color:white; "
                "font-weight:bold; }")

        # Precision row, under the drawing views.
        precision = self.precision_bar = QToolBar("Precision")
        precision.setObjectName("precision")
        precision.setMovable(False)
        self.addToolBar(Qt.ToolBarArea.BottomToolBarArea, precision)
        self.snap_box = QCheckBox("Snap")
        self.snap_box.setChecked(True)
        self.grid_box, self.height_box = LengthSpin(), LengthSpin()
        self.grid_box.setRange(0.01, 10)
        self.grid_box.setValue(0.5)
        self.height_box.setRange(0, 500)
        self.height_box.setValue(8.0)
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("x,y[,z]  @dx,dy[,dz]  @len<az[,dz]")
        self.entry.setMaximumWidth(230)
        self.entry.returnPressed.connect(self.numeric_entry)
        self.grid_box.valueChanged.connect(lambda _: [v.update() for v in self.views.values()])
        for widget in (self.snap_box, QLabel(" Grid "), self.grid_box, QLabel(" Working height "),
                       self.height_box, QLabel(" Enter point "), self.entry):
            precision.addWidget(widget)

    # --- environment ------------------------------------------------------
    def _tile_source(self) -> TileSource:
        if self.tiles is None:
            self.tiles = TileSource(self.tile_url())
            self.tiles.arrived.connect(self._tile_arrived)
            self.tiles.requested.connect(self.update_environment_status, Qt.ConnectionType.QueuedConnection)
        return self.tiles

    def set_theme(self, mode: str) -> None:
        """Only stored: restyling open windows (native 3D view included) has taken down GNOME Shell."""
        self.settings.setValue("theme", mode)
        self.statusBar().showMessage("The theme will be applied the next time BowSim starts.", 8000)

    def tile_url(self) -> str:
        url = str(self.settings.value("tile_url", tiles.URL))
        return url if tiles.valid_url(url) else tiles.URL

    def choose_tile_url(self) -> None:
        text, ok = QInputDialog.getText(
            self, "Map tile URL", "Template with {z}, {x} and {y} (empty: OpenStreetMap standard).\n"
            "Follow the usage policy of the server you choose.", text=self.tile_url())
        if not ok:
            return
        text = text.strip() or tiles.URL
        if not tiles.valid_url(text):
            QMessageBox.warning(self, "Map tile URL", "The URL must start with http:// or https:// and contain "
                                "{z}, {x} and {y}.")
            return
        self.settings.setValue("tile_url", text)
        if self.tiles:
            self.tiles.set_url(text)
        self.doc.message.emit(f"Map tiles from {text}")

    def map_source(self) -> TileSource | None:
        return self.tiles if self.map_action.isChecked() else None

    def toggle_map(self) -> None:
        if self.map_action.isChecked():
            if self.doc.project.project_meta.origin_wgs84 is None and not self.position_dialog():
                self.map_action.setChecked(False)
            else:
                self._tile_source()
            if self.tiles:
                self.tiles.failed.clear()
        for canvas in self.views.values():
            canvas.update()
        self.view3d.refresh()
        self.update_environment_status()

    def update_environment_status(self) -> None:
        if self.download and self.download.isRunning():
            self.env_label.setText("Downloading elevation/buildings…")
            self.download_bar.show()
            return
        self.download_bar.hide()
        source = self.map_source()  # only what is happening or went wrong, not what is already there
        self.env_label.setText(source.status() if source and (source.pending or source.failed) else "")

    def _tile_arrived(self) -> None:
        self.update_environment_status()
        self.views["plan"].update()
        if not self.tiles.pending:
            self.view3d.refresh()

    def dem(self) -> Dem | None:
        path = self.doc.project.environment.dem_geotiff_path
        origin = self.doc.project.project_meta.origin_wgs84
        if not path or origin is None:
            return None
        key = (path, origin.lat, origin.lon)
        if not self._dem or self._dem[0] != key:
            try:
                self._dem = (key, Dem(path, origin.lat, origin.lon))
            except Exception as error:  # unreadable or foreign raster
                self._dem = (key, None)
                self.doc.message.emit(f"Elevation data: {error}")
        return self._dem[1]

    def altitude_from_data(self) -> float | None:
        dem = self.dem()
        return None if dem is None else round(dem.ground_alt, 1)

    def altitude_dialog(self) -> None:
        origin = self.doc.project.project_meta.origin_wgs84
        if origin is None and not self.position_dialog():
            return
        origin = self.doc.project.project_meta.origin_wgs84
        dialog = environment.AltitudeDialog(self, origin.alt_m, self.altitude_from_data())
        if dialog.exec():
            value = round(dialog.altitude.value(), 1)
            self.doc.edit(lambda p: setattr(p.project_meta.origin_wgs84, "alt_m", value))

    def sync_altitude(self) -> None:
        """A station without an altitude takes it from its elevation data (the user may overwrite it)."""
        origin = self.doc.project.project_meta.origin_wgs84
        if self.station is None or origin is None or origin.alt_m != 0.0:
            return
        value = self.altitude_from_data()
        if value:
            self.doc.edit(lambda p: setattr(p.project_meta.origin_wgs84, "alt_m", value))
            self.doc.message.emit(f"Station altitude {units.fmt(value, 5)} from the elevation data; "
                                  "change it in Station > Altitude above sea level")

    def position_dialog(self) -> bool:
        origin = self.doc.project.project_meta.origin_wgs84
        dialog = PositionPicker(self, self._tile_source(), (origin.lat, origin.lon) if origin else None)
        if not dialog.exec():
            return False
        lat, lon = dialog.position()
        if not self.doc.edit(lambda p: environment.set_origin(p, lat, lon)):
            return False
        if (not self.auto_data_action.isChecked() and self.station is not None
                and not self.doc.project.environment.dem_geotiff_path):
            self.map_action.setChecked(True)
            self.toggle_map()
            QTimer.singleShot(0, self.download_dialog)
        return True

    def set_auto_data(self) -> None:
        on = self.auto_data_action.isChecked()
        self.settings.setValue("auto_station_data", on)
        if on:
            self._auto_mapped.clear()
            self._auto_fetched.clear()
            self.auto_station_data()

    def auto_station_data(self) -> None:
        """Show the map and fetch the missing terrain of a positioned station, once for each place."""
        origin = self.doc.project.project_meta.origin_wgs84
        # a linked antenna cannot change its station's data
        if not self.auto_data_action.isChecked() or origin is None or self.linked():
            return
        place = (origin.lat, origin.lon)
        if place not in self._auto_mapped:
            self._auto_mapped.add(place)
            if not self.map_action.isChecked():
                self.map_action.setChecked(True)
                self.toggle_map()
        if self.download and self.download.isRunning():
            return
        env = self.doc.project.environment
        if env.dem_geotiff_path:
            self._auto_fetched.add(place)  # removing it afterwards must not bring it back
        elif place not in self._auto_fetched:
            self._auto_fetched.add(place)
            imported = any(b.source == "openstreetmap" for b in env.buildings)
            self.start_download(environment.TERRAIN_KM,
                                None if imported else environment.BUILDINGS_M, automatic=True)

    def download_dialog(self) -> None:
        if self.doc.project.project_meta.origin_wgs84 is None and not self.position_dialog():
            return
        dialog = environment.DownloadDialog(self)
        if dialog.exec():
            self.start_download(dialog.terrain_km.value() if dialog.terrain.isChecked() else None,
                                dialog.radius.value() if dialog.buildings.isChecked() else None)

    def start_download(self, terrain_km: float | None, radius_m: float | None, automatic: bool = False) -> None:
        if self.download and self.download.isRunning():
            self.doc.message.emit("A download is already running")
            return
        origin = self.doc.project.project_meta.origin_wgs84
        self.download = environment.Download(origin.lat, origin.lon, terrain_km, radius_m)
        place = (origin.lat, origin.lon)
        self.download.succeeded.connect(lambda path, buildings: self._downloaded(place, path, buildings))
        self._auto_download = automatic
        self.download.failed.connect(self._download_failed)
        self.download.finished.connect(self.update_environment_status)
        self.download.finished.connect(self.auto_station_data)  # the station may have moved meanwhile
        self.download.start()
        self.update_environment_status()

    def _download_failed(self, message: str) -> None:
        if self._auto_download:  # nobody asked: no dialog in the way, e.g. when offline
            self.doc.message.emit(f"Download failed, use Station > Download terrain and buildings: {message}")
        else:
            QMessageBox.warning(self, "Download", message)

    def _downloaded(self, place, path, buildings) -> None:
        origin = self.doc.project.project_meta.origin_wgs84
        if origin is None or (origin.lat, origin.lon) != place:
            self.doc.message.emit("The station moved during the download: the data was discarded")
            return

        def apply(project):
            if path:
                project.environment.dem_geotiff_path = path
            if buildings is not None:
                project.environment.buildings = merge(project.environment.buildings, buildings)
                mark_house(project.environment.buildings)

        self.doc.edit(apply)
        guessed = sum("height" in b.estimated for b in buildings or [])
        self.statusBar().showMessage(
            f"Terrain {'loaded' if path else 'not loaded'}; {len(buildings or [])} buildings from "
            f"OpenStreetMap, {guessed} with ESTIMATED height. {OSM_CREDIT}", 15000)

    def load_geotiff(self) -> None:
        if self.doc.project.project_meta.origin_wgs84 is None and not self.position_dialog():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Elevation data", "", "GeoTIFF (*.tif *.tiff)")
        if path:
            self.set_elevation_file(path)

    def set_elevation_file(self, path: str) -> None:
        origin = self.doc.project.project_meta.origin_wgs84
        try:
            Dem(path, origin.lat, origin.lon)
        except Exception as error:
            QMessageBox.warning(self, "Elevation data", str(error))
            return
        self.doc.edit(lambda p: setattr(p.environment, "dem_geotiff_path", path))

    def set_origin_from_map(self, x: float, y: float) -> None:
        origin = self.doc.project.project_meta.origin_wgs84
        if origin is None:
            self.position_dialog()
            return
        lat, lon = enu.to_latlon(origin.lat, origin.lon, x, y)
        if self.doc.edit(lambda p: environment.set_origin(p, round(float(lat), 6), round(float(lon), 6))):
            self.views["plan"].centre = np.array([0.0, 0.0])  # the clicked place is the new origin
            self.set_tool("select")
            house = any(b.is_host for b in self.doc.project.environment.buildings)
            self.doc.message.emit("Station moved" + (" onto your house" if house else
                                  ": no building under this point, draw it with New building"))

    # --- canvas interface -------------------------------------------------
    def snapping(self) -> bool:
        return self.snap_box.isChecked()

    def grid_step(self) -> float:
        return self.grid_box.value()

    def work_height(self) -> float:
        return 0.0 if self.tool in ("building", "ridge", "earthwork", "zone", "boundary", "fence", "pool", "tree", "pole", "downpipe", "box", "radial") \
            else self.height_box.value()

    def set_tool(self, tool: str) -> None:
        for canvas in self.views.values():
            canvas.cancel()
        self.tool = tool
        self.tool_actions[tool].setChecked(True)
        self.statusBar().showMessage(next(h for t, _, h in TOOLS if t == tool))

    def _ask(self, title: str, value: float) -> float | None:
        """A number in the unit shown: a length written ``(m)`` in the title is asked for in the chosen unit."""
        length = "(m)" in title
        text = units.relabel(title)
        scale = units.per_metre() if length else 1.0
        number, ok = QInputDialog.getDouble(self, text, text, value * scale, -1000 * scale, 1000 * scale, 2)
        return number / scale if ok else None

    def _edit_and_select(self, make) -> None:
        created = []
        if self.doc.edit(lambda p: created.append(make(p))) and created:
            self.doc.select(created[0])

    def click(self, canvas: Canvas, point: np.ndarray, anchor: str | None, pos=None) -> None:
        tool = self.tool
        xyz = tuple(round(float(v), 3) for v in point)
        if tool == "origin":
            if canvas.projection == "plan":
                self.set_origin_from_map(float(point[0]), float(point[1]))
            else:
                self.doc.message.emit("Click on the plan view")
        elif tool == "earthwork":
            height = self._ask("Height of the hill (m); negative for a hollow", 3.0)
            radius = None if height is None else self._ask("Radius (m)", 25.0)
            if radius:
                self._edit_and_select(lambda p: scene.add_earthwork(p, xyz, height, abs(radius)))
        elif tool in ("tree", "pole", "anchor"):
            make = scene.add_anchor if tool == "anchor" else None
            self._edit_and_select(lambda p: make(p, xyz) if make else
                                  scene.add_obstacle(p, tool, [(xyz[0], xyz[1], 0.0)]))
        elif tool == "shack":
            self.doc.edit(lambda p: setattr(p.rf_station, "shack_xyz", xyz))
        elif tool == "radial":
            self._edit_and_select(lambda p: scene.add_radial(p, xyz))
        elif tool == "downpipe":
            self._place_downpipe(xyz)
        elif tool in ("feed", "coil", "trap", "capacitor", "resistor", "source", "stub", "choke"):
            self._place_on_wire(canvas, tool, point, pos)
        elif tool == "ridge" and canvas.projection != "plan":
            self.doc.message.emit("Draw the roof ridge in the plan view")
        else:  # multi-click tools
            canvas.points.append(np.array(xyz))
            canvas.anchors_hit.append(anchor)
            if tool in ("measure", "wire", "box", "ridge") and len(canvas.points) == 2:
                self.finish(canvas)

    def _draw_ridge(self, p, q) -> None:
        middle = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
        building = next((b for b in self.doc.project.environment.buildings
                         if contains(b.footprint_xy, *middle)), None)
        if building is None:
            self.doc.message.emit("Draw the ridge over a building")
            return

        def apply(project):
            b = next(x for x in project.environment.buildings if x.id == building.id)
            roof = b.roof
            if roof.type not in ("gable", "shed"):
                roof.type = "gable"
            if (roof.ridge_height_m or 0.0) <= b.eave_height_m:
                roof.ridge_height_m = b.eave_height_m + 2.0
            for name, value in ridge_through(b, p, q).items():
                setattr(roof, name, value)

        if self.doc.edit(apply):
            roof = next(x for x in self.doc.project.environment.buildings if x.id == building.id).roof
            self.doc.message.emit(f"{roof.type.capitalize()} roof of {building.id}: ridge at "
                                  f"{units.fmt(roof.ridge_height_m, 4)} (change the height in the building editor)")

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

    def raise_node(self, point, z: float) -> bool:
        """Set the height of the antenna node just drawn at ``point``, unless it joins several wires."""
        antenna = self.doc.project.antenna
        index = next((i for i, n in enumerate(antenna.nodes) if np.allclose(n.xyz, point, atol=2e-3)), None)
        if index is None:
            return False
        node = antenna.nodes[index]
        if sum(node.id in (c.from_, c.to) for c in antenna.conductors) != 1:
            return False
        xyz = (node.xyz[0], node.xyz[1], round(z, 3))
        return self.doc.edit(lambda p: setattr(p.antenna.nodes[index], "xyz", xyz))

    def _place_downpipe(self, xyz) -> None:
        """A downpipe stands on a wall: click near one and it snaps to the nearest wall of the nearest building."""
        selected = next((r for r in self.doc.selection if r[0] == "building"), None)
        buildings = self.doc.project.environment.buildings
        found = [(nearest_on_outline(b.footprint_xy, xyz[:2]), b.id) for b in buildings
                 if selected is None or b.id == selected[1]]
        if not found:
            self.doc.message.emit("There is no building: draw one first")
            return
        (spot, distance), identifier = min(found, key=lambda f: f[0][1])
        if distance > DOWNPIPE_REACH_M:
            self.doc.message.emit(f"Click on a wall: the nearest one is {units.fmt(distance, 3)} away")
            return
        self.doc.edit(lambda p: scene.model_of(p, ("building", identifier)).downpipes_xy.append(spot))
        self.doc.message.emit(f"Downpipe added on {identifier}")

    def _place_on_wire(self, canvas, tool, point, pos) -> None:
        wanted = "cable" if tool == "choke" else "conductor"
        item = None
        if pos is not None:
            hidden = self.doc.hidden
            others = {l for l in LAYERS if l != scene.LAYER_OF[wanted]}
            self.doc.hidden = hidden | others
            item = canvas.pick(pos)[0]
            self.doc.hidden = hidden
        if item is None or item.ref[0] not in (wanted, "node", "feed", "load", "choke", "source"):
            # Fall back to the nearest wire to the given point.
            candidates = [i for i in scene.items(self.doc.project) if i.ref[0] == wanted]
            item = min(candidates, key=lambda i: _distance(point, i.points), default=None)
        elif item.ref[0] != wanted:
            candidates = [i for i in scene.items(self.doc.project) if i.ref[0] == wanted]
            item = min(candidates, key=lambda i: _distance(point, i.points), default=None)
        if item is None:
            self.doc.message.emit("There is nothing to attach to: draw the wire or cable first")
            return
        if tool == "choke":
            self._edit_and_select(lambda p: scene.add_choke(p, point))
            return
        a, b = item.points
        h, v = {"plan": (0, 1), "front": (0, 2), "side": (1, 2)}[canvas.projection]
        d = (b - a)[[h, v]]
        t = float(np.clip((point - a)[[h, v]] @ d / max(d @ d, 1e-9), 0, 1))
        conductor = item.ref[1]
        tap = Tap(conductor_id=conductor, position_norm=round(t, 3))

        def make(p):
            if tool == "feed":
                p.antenna.feed.conductor_id, p.antenna.feed.position_norm = conductor, round(t, 3)
                return ("feed", 0)
            if tool == "source":
                p.antenna.sources.append(Source(at=tap))
                return ("source", len(p.antenna.sources) - 1)
            if tool == "stub":
                name = scene.next_id("stub_", [l.id for l in p.antenna.lines])
                p.antenna.lines.append(AntennaLine(id=name, z0_ohm=450, length_m=5.0, start=tap))
                return ("line", len(p.antenna.lines) - 1)
            return scene.add_load(p, tool, conductor, t)

        self._edit_and_select(make)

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

    def _editor(self, identifier: str) -> BuildingEditor:
        return BuildingEditor(self, identifier)

    def edit_building(self, identifier: str | None = None) -> None:
        """Open the editor on the given building, else on the selected one, else on the user's house."""
        if self._station_data_locked():
            return
        buildings = self.doc.project.environment.buildings
        identifier = identifier or next((r[1] for r in self.doc.selection if r[0] == "building"), None) \
            or next((b.id for b in buildings if b.is_host), None)
        if identifier is None:
            self.doc.message.emit("Select a building first, or use New building")
            return
        self._editor(identifier).exec()

    def new_building(self) -> None:
        if not self._station_data_locked():
            editor = self._editor("")
            editor.new_building()
            editor.exec()

    def toggle_house(self, identifier: str | None = None) -> None:
        identifier = identifier or next((r[1] for r in self.doc.selection if r[0] == "building"), None)
        if identifier is None:
            self.doc.message.emit("Select a building first")
            return

        def apply(project):
            b = scene.model_of(project, ("building", identifier))
            b.is_host = not b.is_host

        self.doc.edit(apply)

    def building_menu(self, identifier: str) -> QMenu:
        menu = QMenu(self)
        house = scene.model_of(self.doc.project, ("building", identifier)).is_host
        menu.addAction("Edit building…").triggered.connect(lambda _=False: self.edit_building(identifier))
        menu.addAction("Not my house" if house else "This is my house").triggered.connect(
            lambda _=False: self.toggle_house(identifier))
        return menu

    def _selected_building(self):
        ref = next((r for r in self.doc.selection if r[0] == "building"), None)
        if ref is None:
            self.doc.message.emit("Select a building first")
        return ref

    def drop_node(self, node_id: str, xyz, anchor_id=None, to_screen=None, cursor=None, pixels: float = PIXELS) -> None:
        """A node was dragged and released, in a drawing view or in 3D."""
        node = wire = None
        if cursor is not None and self.snapping():
            node, wire = scene.drop_target(self.doc.project, node_id, to_screen, cursor, pixels)
        if self.doc.edit(lambda p: scene.drop_node(p, node_id, xyz, anchor_id, node, wire)) and (node or wire):
            self.doc.select(("node", node or node_id))
            self.doc.message.emit("Wires joined (Undo, or Edit > Detach wires at node, to separate them)")

    def detach_wires(self) -> None:
        nodes = [key for kind, key in self.doc.selection if kind == "node"]
        if len(nodes) != 1:
            self.doc.message.emit("Select one node where wires meet")
            return
        self.doc.edit(lambda p: scene.detach(p, nodes[0]))

    def finish(self, canvas: Canvas) -> None:
        tool, points, anchors = self.tool, canvas.points, canvas.anchors_hit
        canvas.points, canvas.anchors_hit = [], []
        # A double-click also delivers two presses at the same place.
        keep = [i for i, p in enumerate(points) if i == 0 or np.linalg.norm(p - points[i - 1]) > 1e-6]
        points, anchors = [points[i] for i in keep], [anchors[i] for i in keep]
        xyz = [tuple(round(float(v), 3) for v in p) for p in points]
        if tool == "measure" and len(points) == 2:
            d = points[1] - points[0]
            self.doc.message.emit(f"Distance {units.fmt(float(np.linalg.norm(d)), 5)} (horizontal {units.fmt(float(np.hypot(*d[:2])), 5)}, "
                                  f"height {'+' if d[2] >= 0 else '-'}{units.fmt(abs(float(d[2])), 5)}, azimuth {np.degrees(np.arctan2(d[0], d[1])) % 360:.1f}°)")
        elif tool == "building" and len(points) >= 3:
            eave = self._ask("Eave height (m)", 6.0)
            if eave is not None:
                self._edit_and_select(lambda p: scene.add_building(p, [q[:2] for q in xyz], eave))
        elif tool == "ridge" and len(points) == 2:
            self._draw_ridge(xyz[0], xyz[1])
        elif tool == "zone" and len(points) >= 3:
            height = self._ask("Highest antenna point in this area, above ground (m)", 10.0)
            if height is not None:
                self._edit_and_select(lambda p: scene.add_zone(p, [q[:2] for q in xyz], height))
        elif tool == "boundary" and len(points) >= 3:
            self._edit_and_select(lambda p: scene.set_boundary(p, [q[:2] for q in xyz]))
        elif (tool == "fence" and len(points) >= 2) or (tool == "pool" and len(points) >= 3):
            self._edit_and_select(lambda p: scene.add_feature(p, tool, [q[:2] for q in xyz]))
        elif tool == "pv" and len(points) >= 3 and (building := self._selected_building()):
            z = self._ask("Height of the PV panel (m)", scene.model_of(self.doc.project, building).eave_height_m + 0.3)
            if z is not None:
                self.doc.edit(lambda p: scene.model_of(p, building).roof.pv_polygons_3d.append(
                    [(q[0], q[1], z) for q in xyz]))
        elif tool == "box" and len(points) == 2:
            low = self._ask("Bottom of the volume (m)", 0.0)
            high = None if low is None else self._ask("Top of the volume (m)", 5.0)
            if high is not None:
                self._edit_and_select(lambda p: scene.add_box(p, xyz[0], xyz[1], low, high))
        elif tool == "overhead_line" and len(points) >= 2:
            self._edit_and_select(lambda p: scene.add_obstacle(p, tool, xyz))
        elif tool == "cable" and len(points) >= 2:
            self._edit_and_select(lambda p: scene.set_cable(p, xyz))
        elif tool == "wire" and len(points) >= 2:
            self._edit_and_select(lambda p: scene.add_wire(p, list(zip(xyz[:2], anchors[:2]))))
        canvas.update()

    def numeric_entry(self) -> None:
        """Add a point by coordinates, or relative to the last one as @dx,dy[,dz] or @length<azimuth[,dz]."""
        canvas = next((c for c in self.views.values() if c.points), self.views["plan"])
        text = self.entry.text().strip()
        try:
            if text.startswith("@") and "<" not in text:
                offset = [units.from_display(float(v)) for v in text[1:].split(",")]
                if len(offset) not in (2, 3):
                    raise ValueError
                point = canvas.points[-1] + (offset if len(offset) == 3 else [*offset, 0.0])
            elif text.startswith("@"):
                length, rest = text[1:].split("<")
                azimuth, *dz = rest.split(",")
                last = canvas.points[-1]
                a = np.radians(float(azimuth))
                length, dz = units.from_display(float(length)), [units.from_display(float(v)) for v in dz]
                point = last + [length * np.sin(a), length * np.cos(a), dz[0] if dz else 0.0]
            else:
                values = [units.from_display(float(v)) for v in text.split(",")]
                if len(values) not in (2, 3):
                    raise ValueError
                point = np.array(values if len(values) == 3 else [*values, self.work_height()], float)
        except (ValueError, IndexError):
            hint = "Type x,y[,z]; after a first point also @dx,dy[,dz] or @length<azimuth[,dz]"
            self.doc.message.emit(hint)
            QToolTip.showText(self.entry.mapToGlobal(self.entry.rect().topLeft()), hint, self.entry)
            return
        if self.tool == "select":
            selected = [r for r in self.doc.selection if r[0] in ("node", "anchor", "shack")]
            if selected:
                self.doc.edit(lambda p: scene.set_vertex(p, selected[0], 0, point))
        else:
            self.click(canvas, point, None)
            canvas.update()
        self.entry.clear()

    # --- edit commands ----------------------------------------------------
    def delete_selection(self) -> None:
        refs = list(self.doc.selection)
        order = sorted(refs, key=lambda r: r[1] if isinstance(r[1], int) else 0, reverse=True)
        fed = ("conductor", self.doc.project.antenna.feed.conductor_id)
        order.sort(key=lambda r: r == fed)  # last, so that a whole antenna can be deleted in one go
        if refs and self.doc.edit(lambda p: [scene.delete(p, r) for r in order]):
            self.doc.select()

    def transform(self) -> None:
        dialog = dialogs.TransformDialog(self)
        if dialog.exec():
            offset = (dialog.dx.value(), dialog.dy.value(), dialog.dz.value())
            self.doc.edit(lambda p: scene.transform(p, self.doc.selection, offset, dialog.angle.value(),
                                                    dialog.copy.isChecked()))

    def insert_template(self) -> None:
        anchors = self.doc.project.constraints.anchors
        dialog = dialogs.TemplateDialog(self, anchors, (0.0, 0.0, self.height_box.value()))
        if not dialog.exec():
            return
        try:
            antenna = dialog.build()
        except ValueError as error:
            QMessageBox.warning(self, "Template", str(error))
            return
        self.doc.edit(lambda p: setattr(p, "antenna", antenna))

    def fit(self) -> None:
        for canvas in self.views.values():
            canvas.fit()
        self.view3d.fit_view()

    # --- files ------------------------------------------------------------
    def _confirm_discard(self) -> bool:
        if not self.doc.dirty:
            return True
        answer = QMessageBox.question(self, "Unsaved changes", "Discard the unsaved changes?")
        return answer == QMessageBox.StandardButton.Yes

    def new(self) -> None:
        if not self.leave_station():
            return
        if self.library().all():
            self.show_stations(for_new_antenna=True)
        else:
            self._clear_results()
            self.new_antenna(None)

    def open(self, path: str | None = None) -> None:
        if not self.leave_station():
            return
        if path is None:
            if not self._confirm_discard():
                return
            path, _ = QFileDialog.getOpenFileName(
                self, "Open antenna", str(paths.antennas_directory(environment.documents_directory())), ANTENNA_FILES)
        if path:
            try:
                project, problem = load_antenna(path, self.library())
            except (ValueError, OSError) as error:
                QMessageBox.warning(self, "Open antenna", str(error))
                return
            self._clear_results()
            self.doc.reset(project, path)
            self._remember(path)
            if problem:
                self.doc.message.emit(problem)
                QMessageBox.warning(self, "Station not found", problem)
            self.fit()

    RECENT_MAX = 10

    def recent_files(self) -> list[str]:
        value = self.settings.value("recent_files", [])
        return [str(p) for p in ([value] if isinstance(value, str) else value or [])]

    def _remember(self, path: str) -> None:
        paths_ = [path, *(p for p in self.recent_files() if p != path)][:self.RECENT_MAX]
        self.settings.setValue("recent_files", paths_)

    def _fill_recent(self) -> None:
        self.recent_menu.clear()
        existing = [p for p in self.recent_files() if Path(p).exists()]
        for path in existing:
            action = self.recent_menu.addAction(Path(path).name)
            action.setToolTip(path)
            action.setStatusTip(path)
            action.triggered.connect(lambda _=False, p=path: self.open_recent(p))
        if not existing:
            self.recent_menu.addAction("(none)").setEnabled(False)
        else:
            self.recent_menu.addSeparator()
            self.recent_menu.addAction("Clear list").triggered.connect(
                lambda: self.settings.setValue("recent_files", []))

    def open_recent(self, path: str) -> None:
        if self.leave_station() and self._confirm_discard():
            self.open(path)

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

    def save(self, save_as: bool = False) -> None:
        if self.station is not None:
            self.save_station()
            return
        path = self.doc.path
        if save_as or not path:
            folder = paths.antennas_directory(environment.documents_directory())
            folder.mkdir(parents=True, exist_ok=True)
            name = self.doc.project.project_meta.name.strip().replace("/", "_") or "antenna"
            path, _ = QFileDialog.getSaveFileName(self, "Save antenna", str(folder / f"{name}{paths.ANTENNA_SUFFIX}"),
                                                  ANTENNA_FILES)
            path = with_suffix(path, paths.ANTENNA_SUFFIX)
        if path:
            self._write(path, standalone=False)

    def save_standalone(self) -> None:
        """A copy that carries its station inside, to open on another computer."""
        folder = paths.antennas_directory(environment.documents_directory())
        folder.mkdir(parents=True, exist_ok=True)
        name = self.doc.project.project_meta.name.strip().replace("/", "_") or "antenna"
        path, _ = QFileDialog.getSaveFileName(self, "Save a standalone copy",
                                              str(folder / f"{name}_standalone{paths.ANTENNA_SUFFIX}"), ANTENNA_FILES)
        path = with_suffix(path, paths.ANTENNA_SUFFIX)
        if path:
            self._write(path, standalone=True)

    def _write(self, path: str, standalone: bool) -> None:
        station_id = self.doc.project.project_meta.station_id
        linked = bool(station_id) and self.library().get(station_id) is not None
        try:
            if standalone:
                self.doc.project.save(path)
                self.doc.message.emit(f"Standalone copy written to {path}")
            else:
                self.doc.save(path, for_saving(self.doc.project) if linked else None)
        except OSError as error:
            QMessageBox.warning(self, "Save project", str(error))

    def import_nec(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import .nec", "", "NEC decks (*.nec)")
        if not path:
            return
        try:
            antenna, _, warnings = read_deck(Path(path).read_text(encoding="utf-8", errors="replace"))
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Import .nec", str(error))
            return
        self.doc.edit(lambda p: setattr(p, "antenna", antenna))
        self.fit()
        if warnings:
            QMessageBox.information(self, "Import .nec", "\n".join(warnings[:30]))

    def export_nec(self) -> None:
        f, ok = QInputDialog.getDouble(self, "Export .nec", "Frequency (MHz)", 14.1, 1, 30, 4)
        if not ok:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export .nec", "model.nec", "NEC decks (*.nec)")
        if path:
            try:
                model = mesh(self.doc.project, f)
                Path(path).write_text(write_deck(model, f, self.doc.project.environment.ground_type),
                                      encoding="ascii")
            except (ValueError, OSError) as error:
                QMessageBox.warning(self, "Export .nec", str(error))

    def export_results(self) -> None:
        if not self.results:
            QMessageBox.information(self, "Export", "Run a simulation first.")
            return
        if self.result_revision != self.doc.revision and QMessageBox.question(
                self, "Export", "The results are stale. Export them anyway?") != QMessageBox.StandardButton.Yes:
            return
        directory = QFileDialog.getExistingDirectory(self, "Export results to folder")
        if directory:
            export_all(directory, self.results, self.patterns.elevation.value(), self.patterns.azimuth.value())

    # --- simulation -------------------------------------------------------
    def choose_solver(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("NEC-2 solver")
        box.setText("BowSim solves with PyNEC, built in. You may use the external nec2++ program instead.")
        built_in = box.addButton("Use PyNEC", QMessageBox.ButtonRole.AcceptRole)
        external = box.addButton("Choose nec2++…", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is built_in:
            self.settings.setValue("nec2", PYNEC)
        elif box.clickedButton() is external:
            path, _ = QFileDialog.getOpenFileName(self, "Locate the nec2++ executable")
            if path:
                self.settings.setValue("nec2", path)

    def solver(self) -> str | None:
        """The stored solver setting: a path to nec2++, ``pynec``, or None (environment variable, then PyNEC)."""
        stored = self.settings.value("nec2")
        return stored if stored == PYNEC or (stored and Path(stored).exists()) else None

    def engine(self) -> NecEngine:
        return make_engine(self.solver())

    def simulate_dialog(self) -> None:
        dialog = dialogs.SimulateDialog(self, self.doc.project.project_meta.quality_preset, self.band_limits,
                                        self.doc.project.project_meta.gain_tolerance)
        if not dialog.exec():
            return
        try:
            frequencies = dialog.selected()
        except ValueError as error:
            QMessageBox.warning(self, "Simulate", str(error))
            return
        self.band_limits = dialog.band_limits()
        tolerance = dialog.tolerance.value()
        if tolerance != self.doc.project.project_meta.gain_tolerance:
            self.doc.edit(lambda p: setattr(p.project_meta, "gain_tolerance", tolerance))
        self.start_simulation(frequencies, dialog.preset.currentText(), dialog.convergence.isChecked())

    def start_simulation(self, frequencies: list[float], preset: str, convergence: bool = True) -> bool:
        if self.worker and self.worker.isRunning():
            self.doc.message.emit("A simulation is already running")
            return False
        try:
            engine = self.engine()
        except EngineError as error:
            QMessageBox.warning(self, "Solver", f"{error}\nUse Settings > NEC-2 solver.")
            return False
        revision = self.doc.revision
        self.worker = Simulation(self.doc.project.model_copy(deep=True), frequencies, preset, engine, convergence)
        self.worker.progress.connect(lambda done, total: (self.progress.setMaximum(total),
                                                          self.progress.setValue(done)))
        self.worker.succeeded.connect(lambda results: self._finished(results, revision))
        self.worker.failed.connect(self._failed)
        self.worker.cancelled.connect(lambda: self.doc.message.emit("Simulation cancelled"))
        self.worker.finished.connect(lambda: (self.progress.hide(), self.cancel_button.hide()))
        self.progress.setRange(0, len(frequencies))
        self.progress.setValue(0)
        self.progress.show()
        self.cancel_button.show()
        self.worker.start()
        return True

    def cancel_simulation(self) -> None:
        if self.worker:
            self.worker.cancel()

    def _failed(self, message: str) -> None:
        self.doc.message.emit("Simulation failed")
        QMessageBox.warning(self, "Simulation failed", message)

    def _finished(self, results: list, revision: int) -> None:
        first = results and not self.results
        self.results, self.result_revision = results, revision
        self.frequency.blockSignals(True)
        self.frequency.clear()
        self.frequency.addItems([f"Results at {r.f_mhz:g} MHz" for r in results])
        self.frequency.blockSignals(False)
        self.show_results()
        if first and not any(n in self.area.names("results") for n in self.area.shown()):
            self.area.set_secondary("pattern")  # the new results appear next to the antenna
            self.area.set_two_views(True)

    def _clear_results(self) -> None:
        self.cancel_simulation()
        self._finished([], -1)

    def current_result(self):
        index = self.frequency.currentIndex()
        return self.results[index] if 0 <= index < len(self.results) else None

    def pin_results(self) -> None:
        """Keep the whole run, to compare it with later ones and with other antennas."""
        if not self.results:
            self.doc.message.emit("Run a simulation first")
            return
        name = Path(self.doc.path).stem if self.doc.path else self.doc.project.project_meta.name
        label = run_label([n for n, _ in self.pinned], name)
        self.pinned += [(label, r) for r in self.results]
        self.doc.message.emit(f"Kept for comparison: {label}")
        self.show_results()

    def clear_pinned(self) -> None:
        self.pinned = []
        self.show_results()

    def export_report(self) -> None:
        path, chosen = QFileDialog.getSaveFileName(self, "Export report", "report.pdf",
                                                   "PDF (*.pdf);;Web page (*.html)")
        if not path:
            return
        if not Path(path).suffix:
            path += ".html" if "html" in chosen else ".pdf"
        try:
            write_report(self, path)
        except OSError as error:
            QMessageBox.warning(self, "Export report", str(error))
            return
        self.doc.message.emit(f"Report written to {path}")

    def cut_angles(self) -> tuple[float, float]:
        patterns = getattr(self, "patterns", None)
        return (patterns.elevation.value(), patterns.azimuth.value()) if patterns else (20.0, 0.0)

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

    def show_results(self) -> None:
        for name in self.area.names("results"):
            self.area.set_enabled(name, bool(self.results) or name == "checks" or (name == "compare" and bool(self.pinned)))
        self._views_changed()
        self.stale.setVisible(bool(self.results) and self.result_revision != self.doc.revision)
        self._summary()
        self.patterns.refresh()
        self.comparison.refresh()
        for chart in self.charts.values():
            chart.refresh()
        self.report.clear()
        r = self.current_result()
        if r:
            s = r.full
            self.report.addItems([f"INCLUDED  {i['id']}: {i['method']} ({i['parts']})" for i in s.included])
            self.report.addItems([f"EXCLUDED  {i['id']}: {i['reason']}" for i in s.excluded])
            self.report.addItems([f"WARNING  {w}" for w in s.warnings])
            self.report.addItems([f"ASSUMPTION  {a}" for a in s.assumptions])
        self.view3d.refresh()

    def _summary(self) -> None:
        rows = [("Feed impedance (Ω)", lambda s: f"{s.z_feed.real:.1f} {s.z_feed.imag:+.1f}j"),
                ("Radio-end impedance (Ω)", lambda s: f"{s.z_shack.real:.1f} {s.z_shack.imag:+.1f}j"),
                ("SWR at feedpoint", lambda s: f"{s.swr_feed:.2f}"),
                ("SWR at radio end", lambda s: f"{s.swr_shack:.2f}"),
                ("Radiation efficiency", lambda s: f"{100 * s.efficiency:.1f} % ({s.efficiency_db:.1f} dB)"),
                ("Maximum realised gain (dBi)", lambda s: f"{s.max_gain_dbi:.2f}"),
                ("Take-off angle (°)", lambda s: f"{s.takeoff_deg:.0f}"),
                ("Maximum common-mode current (A)", lambda s: f"{s.max_common_mode_a:.3f}"),
                ("Current at the shack (A)", lambda s: f"{s.shack_current_a:.3f}")]
        self.summary.clear()
        self.summary.setRowCount(len(rows))
        self.summary.setColumnCount(2 * len(self.results))
        self.summary.setVerticalHeaderLabels([name for name, _ in rows])
        self.summary.setHorizontalHeaderLabels(
            [f"{r.f_mhz:g} MHz\n{kind}" for r in self.results for kind in ("full", "reference")])
        for column, r in enumerate(self.results):
            for row, (_, value) in enumerate(rows):
                self.summary.setItem(row, 2 * column, QTableWidgetItem(value(r.full)))
                self.summary.setItem(row, 2 * column + 1, QTableWidgetItem(value(r.reference)))
        self.summary.resizeColumnsToContents()

    # --- live feedback ----------------------------------------------------
    def check_model(self) -> None:
        if self.station is not None:  # there is no antenna to check
            self.mechanics, self.issues = None, []
            self.problems.clear()
            for canvas in self.views.values():
                canvas.update()
            self.view3d.refresh()
            return
        try:
            self.mechanics = mechanics.analyse(self.doc.project)
            self.issues = check_project(self.doc.project, 28.5 if not self.results else
                                        max(r.f_mhz for r in self.results))
        except ValueError as error:
            self.issues = []
            self.problems.clear()
            self.problems.addItem(f"error: {error}")
            return
        self.problems.clear()
        for issue in sorted(self.issues, key=lambda i: i.level):
            self.problems.addItem(f"{issue.level}: {issue.message}")
            if issue.level == "error":
                self.problems.item(self.problems.count() - 1).setForeground(QColor("#d50000"))
        errors = sum(i.level == "error" for i in self.issues)
        self.area.set_title("checks", f"Checks ({errors} errors)" if errors else "Checks")
        for canvas in self.views.values():
            canvas.update()
        self.view3d.refresh()

    def problem_refs(self) -> set:
        names = {part for i in self.issues if i.level == "error" for part in i.item.split("|")}
        refs = set()
        for name in names:
            refs |= {("building", name), ("obstacle", name), ("conductor", name), ("node", name)}
            if name in ("coax", "down_lead", "rod"):
                refs.add(("cable", 0))
        return refs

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

    def _fill_tree(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        groups: dict[str, QTreeWidgetItem] = {}

        def add(group: str, text: str, ref) -> None:
            if group not in groups:
                groups[group] = QTreeWidgetItem(self.tree, [group])
                groups[group].setExpanded(True)
            node = QTreeWidgetItem(groups[group], [text])
            node.setData(0, Qt.ItemDataRole.UserRole, ref)
            node.setSelected(ref in self.doc.selection)

        station, linked = self.station is not None, self.linked()
        for kind, text in SETTINGS_NODES:
            if (station and kind in ("cable", "feed")) or (linked and kind == "ground"):
                continue
            add("Settings", text, (kind, 0))
        titles = {"building": "Buildings", "zone": "Antenna areas", "boundary": "Antenna areas", "earthwork": "Terrain edits", "feature": "Balconies, fences, pools", "pv": "Buildings", "downpipe": "Buildings", "obstacle": "Obstacles",
                  "anchor": "Anchors", "box": "Forbidden volumes", "node": "Antenna nodes",
                  "conductor": "Conductors", "load": "Loads", "source": "Loads", "choke": "Cable",
                  "radial": "Cable", "shack": "Station" if station else "Cable"}
        for item in scene.items(self.doc.project):
            layer = scene.LAYER_OF[item.ref[0]]
            if (station and layer in ANTENNA_LAYERS) or (linked and layer in STATION_LAYERS and layer != "station"):
                continue
            if item.ref[0] in titles:
                add(titles[item.ref[0]], item.label or f"{item.ref[0]} {item.ref[1]}", item.ref)
        for i, line in enumerate([] if station else self.doc.project.antenna.lines):
            add("Loads", line.id, ("line", i))
        self.tree.blockSignals(False)

    def _tree_selected(self) -> None:
        refs = [n.data(0, Qt.ItemDataRole.UserRole) for n in self.tree.selectedItems()]
        self.doc.select(*[tuple(r) if isinstance(r, list) else r for r in refs if r])

    def _selection_changed(self) -> None:
        self._fill_tree()
        self._fill_properties()

    def _references(self) -> dict[str, list[str]]:
        p = self.doc.project
        return {"node": [n.id for n in p.antenna.nodes], "anchor": [a.id for a in p.constraints.anchors],
                "conductor": [c.id for c in p.antenna.conductors]}

    def set_length_unit(self, unit: str) -> None:
        """Lengths are shown in metres, feet or inches; files and the solver keep metres."""
        choose_unit(unit)
        self.settings.setValue("length_unit", unit)
        self._fill_properties()
        self._fill_tree()
        for view in self.views.values():
            view.update()
        self.show_results()
        self.update_environment_status()

    def _fill_properties(self) -> None:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        if len(self.doc.selection) != 1:
            layout.addWidget(QLabel("Select one object, or a settings entry in the project tree."))
        else:
            ref = self.doc.selection[0]
            chip = f"<span style='color:{COLOURS.get(ref[0], '#888')}'>&#9632;</span> "
            layout.addWidget(QLabel(f"{chip}<b>{ref[0].replace('_', ' ').capitalize()}</b>"))
            try:
                model = scene.model_of(self.doc.project, ref)
            except (StopIteration, IndexError, KeyError):
                model = None
            if ref[0] == "cable" and model is None:
                layout.addWidget(QLabel("No cable yet: use Draw > Cable route."))
            elif model is not None:
                if ref[0] == "ground":
                    layout.addWidget(ground_picker(self._set_ground))
                exclude = {"station": ("coax",), "antenna": ("nodes", "conductors"), "shack": ("coax", "atu",
                           "ground_system", "tx_power_w")}.get(ref[0], ())
                if ref[0] == "feed":
                    exclude = ()
                if ref[0] == "station" and self.station is not None:
                    exclude = ("coax", "ground_system")
                elif ref[0] == "station" and self.linked():
                    exclude = ("coax", "shack_xyz", "tx_power_w", "atu")
                if ref[0] == "meta" and self.linked():
                    exclude = ("origin_wgs84",)
                layout.addWidget(ModelForm(model, lambda n, v, r=ref: self._commit(r, n, v), self._references(),
                                           exclude))
        layout.addStretch(1)
        replace_form(self.properties, panel, tuple(self.doc.selection))

    def _commit(self, ref, name: str, value) -> None:
        def mutate(project):
            model = scene.model_of(project, ref)
            setattr(model, name, value() if callable(value) else value)
            if ref[0] == "building":
                ensure_roof(model)  # a pitched roof chosen in the form gets a ridge, so that it is drawn and modelled

        new_id = value if name == "id" else None
        if self.doc.edit(mutate) and new_id:
            self.doc.select((ref[0], new_id))

    def _set_ground(self, name: str, eps_r: float, sigma: float) -> None:
        def mutate(project):
            g = project.environment.ground_type
            g.name, g.eps_r, g.sigma_s_m = name, eps_r, sigma

        self.doc.edit(mutate)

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


def _distance(point: np.ndarray, path) -> float:
    best = np.inf
    for a, b in itertools.pairwise(path):
        d = b - a
        t = np.clip((point - a) @ d / max(d @ d, 1e-9), 0, 1)
        best = min(best, float(np.linalg.norm(a + t * d - point)))
    return best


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
