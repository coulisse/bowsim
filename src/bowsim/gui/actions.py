"""Menus, toolbar and keyboard shortcuts of the main window."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox,
    QDockWidget,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QToolBar,
)

from bowsim import units
from bowsim.gui import environment, icons, theme
from bowsim.gui.canvas import COLOURS
from bowsim.gui.licenses import LicenseDialog
from bowsim.gui.palette import ToolPalette
from bowsim.gui.unitspin import LengthSpin
from bowsim.terrain_gis.dem import ATTRIBUTION as DEM_CREDIT
from bowsim.terrain_gis.osm import ATTRIBUTION as OSM_CREDIT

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


class ActionsMixin:
    """Part of MainWindow."""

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
