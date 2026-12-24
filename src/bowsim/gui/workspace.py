"""Station and antenna workspaces of the main window.

The station workspace edits a scratch project holding only the station; the antenna project waits
aside with its undo history and receives the station when the workspace is left.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from bowsim import paths
from bowsim.gui import environment
from bowsim.gui.document import new_project
from bowsim.gui.stations import StationList
from bowsim.schema.models import Project
from bowsim.schema.station import Library, Station, read_station

STATION_FILES = "BowSim stations (*.bws *.json);;All files (*)"
STATION_TOOLS = {"earthwork", "origin", "zone", "boundary", "building", "ridge", "fence", "pool", "pv", "downpipe", "tree", "pole", "overhead_line", "box", "shack"}
ANTENNA_TOOLS = {"cable", "wire", "feed", "coil", "trap", "capacitor", "resistor", "source", "stub", "choke", "radial", "anchor"}
STATION_LAYERS = ("buildings", "obstacles", "zones", "forbidden", "station")
ANTENNA_LAYERS = ("antenna", "cable", "anchors")


def blank_station_project(station: Station) -> Project:
    project = station.apply(new_project())
    project.project_meta.name = station.name
    project.project_meta.station_id = None  # here the station itself is edited: no link, no guard
    return project


class Workspaces:
    """Mixed into MainWindow."""

    station: Station | None = None  # set while the station workspace is open
    _antenna_state: tuple | None = None

    def library(self) -> Library:
        return Library(paths.stations_directory(environment.documents_directory()))

    def linked(self) -> bool:
        return self.station is None and self.doc.project.project_meta.station_id is not None

    def refresh_workspace(self) -> None:
        """Show the tools of the current workspace and lock what belongs to the other one."""
        station, linked = self.station is not None, self.linked()
        for tool, action in self.tool_actions.items():
            action.setVisible(tool not in ANTENNA_TOOLS if station else not (linked and tool in STATION_TOOLS))
        for action in self.station_only_actions:
            action.setEnabled(not linked)
        for action in self.antenna_only_actions:
            action.setEnabled(not station)
        self.station_action.setChecked(station)
        self.antenna_action.setChecked(not station)
        self.save_station_action.setEnabled(station)
        self.change_station_action.setEnabled(not station)
        self.save_action.setText("Save station" if station else "Save antenna")
        self.area.set_group_visible("results", not station)  # nothing to simulate: the room goes to the map
        self.palette.refresh()
        hidden = set(ANTENNA_LAYERS) if station else set()
        locked = set(STATION_LAYERS) if linked else set()
        key = (station, linked)
        if key != getattr(self, "_layout_key", None):
            self._layout_key = key
            self.doc.hidden, self.doc.locked = hidden, locked
            for layer, (show, lock) in self.layer_boxes.items():
                for box, value in ((show, layer not in hidden), (lock, layer in locked)):
                    box.blockSignals(True)
                    box.setChecked(value)
                    box.blockSignals(False)
                    box.setEnabled(not (station and layer in ANTENNA_LAYERS))
            self.doc.layers_changed.emit()
        if self.tool != "select" and not self.tool_actions[self.tool].isVisible():
            self.set_tool("select")
        meta = self.doc.project.project_meta
        where = (f"STATION: {self.station.name}" if station else
                 f"ANTENNA on station: {meta.station_name}" if linked else "ANTENNA (no saved station)")
        self.workspace_label.setText(where)

    # --- switching ----------------------------------------------------------
    def edit_station(self, station: Station) -> None:
        if self.download and self.download.isRunning():
            self.doc.message.emit("Wait for the download to finish")
            return
        if self.station is not None and not self.leave_station():
            return
        self.cancel_simulation()
        current = bool(self.results) and self.result_revision == self.doc.revision
        self._antenna_state = (self.doc.stash(), self.results, current)
        self.station = station
        self.results = []
        self.doc.reset(blank_station_project(station))
        self.show_results()
        self.fit()

    def station_changed(self) -> bool:
        if self.station is None:
            return False
        return Station.from_project(self.doc.project, self.station.name).content() != self.station.content()

    def save_station(self) -> None:
        if self.station is None:
            return
        self.station = Station.from_project(self.doc.project, self.station.name, self.station.id)
        self.library().save(self.station)
        self.doc.mark_saved()
        self.doc.message.emit(f"Station '{self.station.name}' saved")

    def import_station(self, path: str | None = None) -> None:
        """Add a station received from somewhere else to the list."""
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Import station", "", STATION_FILES)
        if not path:
            return
        station = read_station(path)
        if station is None:
            QMessageBox.warning(self, "Import station", f"{path} is not a BowSim station file")
            return
        old = self.library().get(station.id)
        if old and QMessageBox.question(self, "Import station", f"'{old.name}' is this same station: replace it?") \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            self.library().save(station)
        except OSError as error:
            QMessageBox.warning(self, "Import station", str(error))
            return
        self.doc.message.emit(f"Station '{station.name}' added to your stations")

    def export_station(self, path: str | None = None) -> None:
        """A copy of the station being edited, or of the one the antenna uses."""
        if self.station is not None:
            station = Station.from_project(self.doc.project, self.station.name, self.station.id)
        else:
            identifier = self.doc.project.project_meta.station_id
            station = self.library().get(identifier) if identifier else None
        if station is None:
            self.doc.message.emit("No station to export: open one, or give this antenna a station")
            return
        if path is None:
            name = station.name.replace("/", "_")
            path, _ = QFileDialog.getSaveFileName(self, "Export station", f"{name}{paths.STATION_SUFFIX}",
                                                  STATION_FILES)
            if path and not Path(path).suffix:
                path += paths.STATION_SUFFIX
        if not path:
            return
        try:
            Path(path).write_text(station.model_dump_json(indent=2) + "\n", encoding="utf-8")
        except OSError as error:
            QMessageBox.warning(self, "Export station", str(error))
            return
        self.doc.message.emit(f"Station written to {path}")

    def leave_station(self) -> bool:
        """Back to the antenna; False if the user cancels."""
        if self.station is None:
            return True
        if self.download and self.download.isRunning():
            self.doc.message.emit("Wait for the download to finish")
            return False
        if self.station_changed():
            buttons = QMessageBox.StandardButton
            answer = QMessageBox.question(self, "Station", f"Save the changes to station '{self.station.name}'?",
                                          buttons.Yes | buttons.No | buttons.Cancel)
            if answer == buttons.Cancel:
                return False
            if answer == buttons.Yes:
                self.save_station()
        self.station = None
        state, self.results, current = self._antenna_state
        self.doc.restore(state)
        self.result_revision = self.doc.revision if current else -1
        self.sync_station()
        self.show_results()
        self.fit()
        return True

    def sync_station(self) -> None:
        """Give the antenna project the current content of its station."""
        station_id = self.doc.project.project_meta.station_id
        if not station_id:
            return
        station = self.library().get(station_id)
        if station is None:
            self.doc.message.emit("This station is not in your list: the copy in the antenna file is used")
            return
        updated = station.apply(self.doc.project)
        if updated != self.doc.project:
            self.doc.adopt_station(updated)
            self.doc.message.emit(f"Station '{station.name}' has changed: simulate again")

    # --- commands -----------------------------------------------------------
    def show_stations(self, for_new_antenna: bool = False) -> None:
        dialog = StationList(self, self.library(), for_new_antenna)
        if not dialog.exec():
            return
        if dialog.action == "edit":
            self.edit_station(dialog.station)
        elif dialog.action == "antenna":
            self.new_antenna(dialog.station)
        else:
            self.new_antenna(None)

    def change_station(self) -> None:
        """Move the open antenna to another saved station."""
        if self.station is not None:
            return
        if not self.library().all():
            self.doc.message.emit("No saved station yet: create one with Station > Open station")
            return
        dialog = StationList(self, self.library(), change=True)
        if dialog.exec():
            self.use_station(dialog.station)

    def use_station(self, station: Station) -> None:
        self.cancel_simulation()
        self.doc.adopt_station(station.apply(self.doc.project))
        self.doc.message.emit(f"Using station '{station.name}' for this antenna")
        self.refresh_workspace()
        self.show_results()
        self.fit()

    def new_antenna(self, station: Station | None) -> None:
        if not self.leave_station() or not self._confirm_discard():
            return
        project = new_project()
        self.doc.reset(station.apply(project) if station else project)
        self.results = []
        self.show_results()
        self.fit()

    def open_station_workspace(self) -> None:
        """The station of the open antenna, or else the list."""
        if self.station is None:
            found = self.library().get(self.doc.project.project_meta.station_id or "")
            if found:
                self.edit_station(found)
            else:
                self.show_stations()
        self.refresh_workspace()

    def open_antenna_workspace(self) -> None:
        edited = self.station
        if self.leave_station() and edited is not None:
            self._offer_station(edited.id)
        self.refresh_workspace()

    def _offer_station(self, station_id: str) -> None:
        """The antenna must show the station just worked on, not the surroundings stored in its own file."""
        station = self.library().get(station_id)
        if station is None or self.doc.project.project_meta.station_id == station_id:
            return
        self.doc.adopt_station(station.apply(self.doc.project))
        self.doc.message.emit(f"Using station '{station.name}' for this antenna")
        self.fit()

    def station_from_project(self) -> None:
        if self.station is not None:
            return
        meta = self.doc.project.project_meta
        name, ok = QInputDialog.getText(self, "New station", "Name of the station", text=meta.station_name or "Home")
        if ok and name.strip():
            station = Station.from_project(self.doc.project, name.strip())
            self.library().save(station)
            self.doc.edit(lambda p: (setattr(p.project_meta, "station_id", station.id),
                                     setattr(p.project_meta, "station_name", station.name)))
