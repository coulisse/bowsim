"""The list of saved stations and the choice of the station for a new antenna."""

from __future__ import annotations

import uuid

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from bowsim.schema.station import Library, Station


class StationList(QDialog):
    """``action`` after accept is 'edit', 'antenna', 'use' or 'none'; ``station`` is the chosen one."""

    def __init__(self, parent, library: Library, for_new_antenna: bool = False,
                 change: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle("Station for the new antenna" if for_new_antenna else
                            "Change station of this antenna" if change else "My stations")
        self.resize(460, 360)
        self.library = library
        self.action, self.station = "", None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Choose a station:" if for_new_antenna or change else
                                "A station is your house and surroundings, drawn once for all antennas."))
        self.list = QListWidget()
        layout.addWidget(self.list)
        manage = QHBoxLayout()
        use = QHBoxLayout()
        self.buttons: dict[str, QPushButton] = {}
        for row, key, text, slot in (
                (manage, "new", "New…", self.new), (manage, "duplicate", "Duplicate", self.duplicate),
                (manage, "rename", "Rename…", self.rename), (manage, "delete", "Delete…", self.delete),
                (use, "edit", "Edit station", lambda: self._done("edit")),
                (use, "antenna", "New antenna here", lambda: self._done("antenna")),
                (use, "use", "Use for this antenna", lambda: self._done("use")),
                (use, "none", "Without a station", lambda: self._done("none")),
                (use, "close", "Cancel", self.reject)):
            button = QPushButton(text)
            button.clicked.connect(lambda _=False, s=slot: s())
            row.addWidget(button)
            self.buttons[key] = button
        layout.addLayout(manage)
        layout.addLayout(use)
        self.buttons["none"].setVisible(for_new_antenna)
        self.buttons["use"].setVisible(change)
        if change:  # choosing only: stations are managed from Station > Open station
            for key in ("new", "duplicate", "rename", "delete", "edit", "antenna"):
                self.buttons[key].setVisible(False)
        default = "use" if change else "antenna" if for_new_antenna else "edit"
        self.buttons[default].setDefault(True)
        self.list.itemDoubleClicked.connect(lambda _: self._done(default))
        self.refresh()

    def refresh(self, select: str | None = None) -> None:
        self.stations = self.library.all()
        self.list.clear()
        self.list.addItems([s.name for s in self.stations])
        ids = [s.id for s in self.stations]
        if ids:
            self.list.setCurrentRow(ids.index(select) if select in ids else 0)
        for key in ("duplicate", "rename", "delete", "edit", "antenna", "use"):
            self.buttons[key].setEnabled(bool(ids))

    def current(self) -> Station | None:
        row = self.list.currentRow()
        return self.stations[row] if 0 <= row < len(self.stations) else None

    def _done(self, action: str) -> None:
        station = self.current()
        if station or action == "none":
            self.action, self.station = action, station
            self.accept()

    def _ask_name(self, text: str) -> str:
        name, ok = QInputDialog.getText(self, "Station", "Name", text=text)
        return name.strip() if ok else ""

    def new(self) -> None:
        name = self._ask_name("Home")
        if name:
            station = Station(name=name)
            self.library.save(station)
            self.refresh(station.id)
            self._done("edit")

    def duplicate(self) -> None:
        source = self.current()
        if source:
            copy = source.model_copy(deep=True, update={"id": uuid.uuid4().hex, "name": f"{source.name} (copy)"})
            self.library.save(copy)
            self.refresh(copy.id)

    def rename(self) -> None:
        station = self.current()
        name = station and self._ask_name(station.name)
        if name:
            self.library.save(station.model_copy(update={"name": name}))
            self.refresh(station.id)

    def delete(self) -> None:
        station = self.current()
        if station and QMessageBox.question(
                self, "Delete station", f"Delete '{station.name}'? Antenna files keep their own copy of it."
        ) == QMessageBox.StandardButton.Yes:
            self.library.delete(station.id)
            self.refresh()
