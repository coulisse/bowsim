"""Property forms generated from the Pydantic models, so every field is editable in the GUI."""

from __future__ import annotations

import json
import types
from typing import Literal, Union, get_args, get_origin

from pydantic import BaseModel
from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bowsim import units
from bowsim.gui.unitspin import LengthSpin
from bowsim.schema.catalogues import CABLES, GROUNDS
from bowsim.schema.locator import from_latlon

LABELS = {"from_": "From node", "to": "To node", "xyz": "Position X, Y, Z (m)", "l_uh": "Inductance (µH)",
          "c_pf": "Capacitance (pF)", "r_ohm": "Resistance (Ω)", "z_cm_ohm": "Common-mode Z: R, X (Ω)",
          "eps_r": "Relative permittivity", "sigma_s_m": "Conductivity (S/m)", "q_factor": "Q factor",
          "loss_db_by_mhz": "Insertion loss (MHz, dB)", "footprint_xy": "Footprint X, Y (m)",
          "path_xyz": "Path X, Y, Z (m)", "z0_ohm": "Z0 (Ω)", "tx_power_w": "TX power (W)",
          "k1": "k1 (dB/100 m/√MHz)", "k2": "k2 (dB/100 m/MHz)", "tension_n": "Tension (N)",
          "origin_wgs84": "Station position (WGS84)", "is_host": "My house", "points_xy": "Ends or outline X, Y (m)", "max_height_m": "Highest antenna point (m)",
          "base_m": "Height above ground (m)", "lat": "Latitude (°)", "lon": "Longitude (°)"}
# Set by other controls: PV panels are drawn with the mouse, the station link by the Station menu.
SKIP = {"building_id", "schema_version", "dem_geotiff_path", "pv_polygons_3d", "source", "estimated", "station_id", "station_name", "per_band"}
CHOICES = {("Coax", "type"): [*CABLES, "custom"]}
# Fields that hold references, edited through a list of existing ids.
REFERENCES = {"from_": "node", "to": "node", "anchor_id": "anchor", "conductor_id": "conductor"}


def length_kind(name: str) -> str | None:
    """``"m"`` or ``"mm"`` when the field holds a length (shown in the unit chosen in the settings), else None."""
    if name.endswith("_mm"):
        return "mm"
    if name.endswith(("_xy", "_xyz")):
        return "m"
    if name.endswith("_m") and not name.endswith("_s_m") and name != "target_bands_m":
        return "m"
    return None


def shown(value: float, kind: str | None) -> float:
    return value if kind is None else units.to_display(value) if kind == "m" else units.mm_to_display(value)


def stored(value: float, kind: str | None) -> float:
    return value if kind is None else units.from_display(value) if kind == "m" else units.mm_from_display(value)


def label(name: str) -> str:
    return units.relabel(_label(name))


def _label(name: str) -> str:
    if name in LABELS:
        return LABELS[name]
    text = name.rstrip("_")
    for suffix, unit in (("_mm", " (mm)"), ("_kg", " (kg)"), ("_deg", " (°)"), ("_ohm", " (Ω)"), ("_m", " (m)"),
                         ("_n", " (N)"), ("_w", " (W)")):
        if text.endswith(suffix):
            text = text[: -len(suffix)] + unit
            break
    return text.replace("_", " ").capitalize()


def _unwrap(annotation):
    """(type, optional)."""
    if get_origin(annotation) in (Union, types.UnionType):
        args = [a for a in get_args(annotation) if a is not type(None)]
        return args[0], True
    return annotation, False


class PointTable(QWidget):
    edited = Signal()

    def __init__(self, rows, columns: int, headers: list[str], kinds: list | None = None) -> None:
        super().__init__()
        self.kinds = kinds or [None] * columns  # per column: "m", "mm" or None (not a length)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, columns)
        self.table.setMinimumWidth(180)
        self.table.setHorizontalHeaderLabels(headers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for row in rows:
            self._append(row)
        self.table.setMinimumHeight(min(60 + 30 * len(rows), 220))
        self.table.itemChanged.connect(lambda _: self.edited.emit())
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        for text, slot in (("Add row", self._add), ("Remove row", self._remove)):
            button = QPushButton(text)
            button.clicked.connect(slot)
            buttons.addWidget(button)
        layout.addLayout(buttons)

    def _append(self, row) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        for c, value in enumerate(row):
            self.table.setItem(r, c, QTableWidgetItem(f"{shown(value, self.kinds[c]):g}"))

    def _add(self) -> None:
        n = self.table.columnCount()
        self.table.blockSignals(True)
        last = self.value()[-1] if self.table.rowCount() else [1.0] * n
        self._append(last)
        self.table.blockSignals(False)
        self.edited.emit()

    def _remove(self) -> None:
        self.table.removeRow(max(self.table.currentRow(), 0))
        self.edited.emit()

    def value(self) -> list[list[float]]:
        return [[stored(float(self.table.item(r, c).text()), self.kinds[c]) for c in range(self.table.columnCount())]
                for r in range(self.table.rowCount())]


def replace_form(scroll, widget: QWidget, shown) -> None:
    """Put ``widget`` in the scroll area; while the same thing is ``shown``, stay where the user was.

    A form is rebuilt after every change: jumping back to the top would move the field away from the pointer.
    """
    bar = scroll.verticalScrollBar()
    position = bar.value() if scroll.property("shown") == str(shown) else 0
    old = scroll.takeWidget()
    if old:
        old.deleteLater()  # the editor that sent the change may still be running
    scroll.setWidget(widget)
    scroll.setProperty("shown", str(shown))
    widget.adjustSize()
    bar.setValue(position)
    QTimer.singleShot(0, widget, lambda: bar.setValue(position))  # once the layout knows its height


class ModelForm(QWidget):
    """Edits one model; ``commit(name, value)`` is called for each changed field."""

    def __init__(self, model: BaseModel, commit, references: dict[str, list[str]], exclude=()) -> None:
        super().__init__()
        self.model, self.commit, self.references = model, commit, references
        self.editors: dict[str, QWidget] = {}
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        if type(model).__name__ == "Origin":
            current = from_latlon(model.lat, model.lon)
            locator = QLineEdit(current)
            locator.setPlaceholderText("e.g. JJ00aa")

            def done() -> None:
                text = locator.text().strip()
                if text and text.lower() != current.lower():
                    self.commit("locator", text)  # sets latitude and longitude together

            locator.editingFinished.connect(done)
            self.editors["locator"] = locator
            form.addRow("Locator (square centre)", locator)
        for name, info in type(model).model_fields.items():
            if name in SKIP or name in exclude:
                continue
            editor = self._editor(name, info.annotation, getattr(model, name))
            if editor is None:
                continue
            self.editors[name] = editor
            form.addRow(label(name), editor)

    def _set(self, name: str, value) -> None:
        if value != getattr(self.model, name):
            self.commit(name, value)

    def _nested(self, name: str, sub: str, value) -> None:
        def mutate_value():
            child = getattr(self.model, name)
            data = child.model_dump(by_alias=True)
            data[sub] = value
            return type(child).model_validate(data)

        self.commit(name, mutate_value)

    def _editor(self, name: str, annotation, value):
        kind, optional = _unwrap(annotation)
        origin = get_origin(kind)
        choices = CHOICES.get((type(self.model).__name__, name))
        if name in REFERENCES:
            choices = self.references.get(REFERENCES[name], [])
        if origin is Literal:
            choices = list(get_args(kind))
        if choices is not None:
            box = QComboBox()
            box.addItems(([""] if optional else []) + [str(c) for c in choices])
            box.setCurrentText("" if value is None else str(value))
            box.textActivated.connect(lambda t: self._set(name, t or None))
            return box
        if kind is bool:
            check = QCheckBox()
            check.setChecked(value)
            check.toggled.connect(lambda v: self._set(name, v))
            return check
        if isinstance(kind, type) and issubclass(kind, BaseModel):
            group = QGroupBox()
            layout = QVBoxLayout(group)
            if optional:
                toggle = QCheckBox("Enabled")
                toggle.setChecked(value is not None)
                toggle.toggled.connect(lambda on: self._set(name, self._default(kind, self.references) if on else None))
                layout.addWidget(toggle)
            if value is not None:
                layout.addWidget(ModelForm(value, lambda s, v: self._nested(name, s, v), self.references))
            return group
        if (kind in (float, int) and not optional) or (kind is int):
            length = length_kind(name) if kind is float else None
            spin = QSpinBox() if kind is int else LengthSpin(length) if length else QDoubleSpinBox()
            if kind is float:
                spin.setDecimals(4)
            spin.setRange(-1_000_000, 1_000_000)
            spin.setValue(value)
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(lambda v: self._set(name, v))
            return spin
        if kind is str or (kind is float and optional):
            length = length_kind(name) if kind is float else None
            line = QLineEdit("" if value is None else str(shown(value, length)) if length else str(value))
            line.setPlaceholderText("not set" if optional else "")

            def done() -> None:
                text = line.text().strip()
                if optional and not text:
                    self._set(name, None)
                else:
                    try:
                        self._set(name, stored(float(text), length) if kind is float else text)
                    except ValueError:
                        line.setText("" if value is None else str(shown(value, length)) if length else str(value))

            line.editingFinished.connect(done)
            return line
        args = get_args(kind)
        if origin is tuple and all(a is float for a in args):
            length = length_kind(name)
            current = "" if value is None else ", ".join(f"{shown(v, length):g}" for v in value)
            line = QLineEdit(current)

            def done() -> None:
                text = line.text().strip()
                try:
                    parsed = tuple(stored(float(v), length) for v in text.split(",")) if text else None
                except ValueError:
                    line.setText(current)
                    return
                if parsed is not None or optional:
                    self._set(name, parsed)

            line.editingFinished.connect(done)
            return line
        if origin is list and get_origin(args[0]) is tuple:
            columns = len(get_args(args[0]))
            length = length_kind(name)
            headers = ["MHz", "dB"] if name == "loss_db_by_mhz" else \
                [units.relabel(f"{axis} (m)") if length else axis for axis in ("X", "Y", "Z")[:columns]]
            table = PointTable(value, columns, headers, [length] * columns if length else None)

            def done() -> None:
                try:
                    self._set(name, [tuple(row) for row in table.value()])
                except (ValueError, AttributeError):
                    pass  # cell still being typed

            table.edited.connect(done)
            return table
        if origin is list and isinstance(args[0], type) and issubclass(args[0], BaseModel) \
                and all(f.annotation is float for f in args[0].model_fields.values()):
            fields = list(args[0].model_fields)  # telescopic sections, ground radials
            table = PointTable([[getattr(v, f) for f in fields] for v in value], len(fields),
                               [label(f) for f in fields], [length_kind(f) for f in fields])

            def done() -> None:
                try:
                    self._set(name, [args[0](**dict(zip(fields, row))) for row in table.value()])
                except (ValueError, AttributeError):
                    pass  # incomplete or out-of-range row

            table.edited.connect(done)
            return table
        # Anything else: JSON text, validated on commit.
        dumped = [v.model_dump() if isinstance(v, BaseModel) else v for v in value]
        line = QLineEdit(json.dumps(dumped))

        def done() -> None:
            try:
                self._set(name, json.loads(line.text()))
            except json.JSONDecodeError:
                line.setText(json.dumps(dumped))

        line.editingFinished.connect(done)
        return line

    @staticmethod
    def _default(kind: type[BaseModel], references: dict[str, list[str]]):
        defaults = {"Insulation": {"thickness_mm": 0.5, "eps_r": 3.0},
                    "MatchingLine": {"z0_ohm": 75.0, "length_m": 3.0, "velocity_factor": 0.66},
                    "Origin": {"lat": 0.0, "lon": 0.0},
                    "Tap": {"conductor_id": references["conductor"][-1], "position_norm": 0.5}}
        return kind(**defaults.get(kind.__name__, {}))


def ground_picker(on_pick) -> QComboBox:
    box = QComboBox()
    box.addItem("Choose from the catalogue…")
    box.addItems(list(GROUNDS))
    box.textActivated.connect(lambda name: name in GROUNDS and on_pick(name, *GROUNDS[name]))
    return box
