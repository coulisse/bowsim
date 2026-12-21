"""Modal dialogs: simulation setup, templates, move/rotate/copy, background image."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from bowsim import units
from bowsim.antenna import templates
from bowsim.gui.unitspin import LengthSpin
from bowsim.schema.catalogues import BANDS, INTERNAL_PRESETS, PRESETS, band_frequencies


def length_spin(value: float, low: float = -1e5, high: float = 1e5, step: float = 1.0) -> LengthSpin:
    """A length: kept in metres, shown in the unit chosen in the settings."""
    box = LengthSpin()
    box.setRange(low, high)
    box.setDecimals(3)
    box.setSingleStep(step)
    box.setValue(value)
    return box


def spin(value: float, low: float = -1e5, high: float = 1e5, step: float = 1.0) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setRange(low, high)
    box.setDecimals(3)
    box.setSingleStep(step)
    box.setValue(value)
    return box


class Form(QDialog):
    def __init__(self, parent, title: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.outer = QVBoxLayout(self)
        self.form = QFormLayout()
        self.outer.addLayout(self.form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.outer.addWidget(buttons)


class SimulateDialog(Form):
    def __init__(self, parent, preset: str, limits: dict[int, tuple[float, float]],
                 gain_tolerance: float = 0.2) -> None:
        super().__init__(parent, "Simulate")
        self.limits = limits
        self.preset = QComboBox()
        self.preset.addItems([p for p in PRESETS if p not in INTERNAL_PRESETS])
        self.preset.setCurrentText(preset)
        self.form.addRow("Accuracy preset", self.preset)
        grid_widget = QWidget()
        grid = QGridLayout(grid_widget)
        self.bands: dict[int, tuple[QCheckBox, QDoubleSpinBox, QDoubleSpinBox]] = {}
        for row, (band, (low, high)) in enumerate(limits.items()):
            check = QCheckBox(f"{band} m")
            a, b = spin(low, 1.0, 30.0, 0.01), spin(high, 1.0, 30.0, 0.01)
            for column, widget in enumerate((check, a, b)):
                grid.addWidget(widget, row, column)
            self.bands[band] = (check, a, b)
        self.form.addRow("Bands and limits (MHz)", grid_widget)
        self.frequencies = QLineEdit("14.1")
        self.form.addRow("Single frequencies (MHz)", self.frequencies)
        self.convergence = QCheckBox("Convergence and average gain tests")
        self.convergence.setChecked(True)
        self.form.addRow("", self.convergence)
        self.tolerance = spin(gain_tolerance, 0.01, 100.0, 0.05)
        self.tolerance.setToolTip("The model is refused when the average gain test departs from 1 by more than this. "
                                  "NEC-2 guidance is 0.2; with many buildings and objects it may need to be larger, "
                                  "and the gains are then less certain. 100 never refuses.")
        self.form.addRow("Average gain tolerance (±)", self.tolerance)

    def band_limits(self) -> dict[int, tuple[float, float]]:
        return {band: (a.value(), b.value()) for band, (_, a, b) in self.bands.items()}

    def selected(self) -> list[float]:
        out = [float(v) for v in self.frequencies.text().replace(";", ",").split(",") if v.strip()]
        for band, (check, _, _) in self.bands.items():
            if check.isChecked():
                out += band_frequencies(band, self.preset.currentText(), self.band_limits())
        if not out or not all(1.0 <= f <= 30.0 for f in out):
            raise ValueError("choose at least one band, or frequencies between 1 and 30 MHz")
        return sorted(set(out))


class TemplateDialog(Form):
    def __init__(self, parent, anchors, position) -> None:
        super().__init__(parent, "Insert antenna template")
        self.name = QComboBox()
        self.name.addItems(list(templates.TEMPLATES))
        self.form.addRow("Antenna type", self.name)
        self.anchor = QComboBox()
        self.anchor.addItem("(free position)", None)
        self.anchors = {a.id: a for a in anchors}
        for a in anchors:
            self.anchor.addItem(a.id, a.id)
        self.form.addRow("Feedpoint anchor", self.anchor)
        self.position = [length_spin(v) for v in position]
        for axis, box in zip("XYZ", self.position):
            self.form.addRow(f"Feedpoint {axis}", box)
        self.params_form = QFormLayout()
        self.outer.insertLayout(1, self.params_form)
        self.params: dict[str, QDoubleSpinBox] = {}
        self.name.currentTextChanged.connect(self._rebuild)
        self.anchor.currentIndexChanged.connect(self._anchor)
        self._rebuild(self.name.currentText())

    def _anchor(self) -> None:
        anchor = self.anchors.get(self.anchor.currentData())
        if anchor:
            for box, value in zip(self.position, anchor.xyz):
                box.setValue(value)

    def _rebuild(self, name: str) -> None:
        while self.params_form.rowCount():
            self.params_form.removeRow(0)
        self.params = {}
        for key, p in templates.TEMPLATES[name].params.items():
            if p.unit == "m":
                self.params[key] = length_spin(p.default, p.low, p.high)
                low, high, unit = units.to_display(p.low), units.to_display(p.high), units.length_symbol()
            else:
                self.params[key] = spin(p.default, p.low, p.high)
                low, high, unit = p.low, p.high, p.unit
            self.params_form.addRow(f"{key} [{low:.4g} to {high:.4g} {unit}]", self.params[key])

    def build(self):
        antenna = templates.build(self.name.currentText(), tuple(b.value() for b in self.position),
                                  **{k: b.value() for k, b in self.params.items()})
        anchor = self.anchor.currentData()
        if anchor:
            feed = next(c for c in antenna.conductors if c.id == antenna.feed.conductor_id)
            next(n for n in antenna.nodes if n.id == feed.from_).anchor_id = anchor
        return antenna


class TransformDialog(Form):
    def __init__(self, parent) -> None:
        super().__init__(parent, "Move, rotate or copy the selection")
        self.dx, self.dy, self.dz, self.angle = length_spin(0), length_spin(0), length_spin(0), spin(0, -360, 360)
        self.copy = QCheckBox("Make a copy")
        for text, widget in (("Move East", self.dx), ("Move North", self.dy), ("Move up", self.dz),
                             ("Rotate counter-clockwise (°)", self.angle), ("", self.copy)):
            self.form.addRow(text, widget)


class BackgroundDialog(Form):
    def __init__(self, parent, width_px: int) -> None:
        super().__init__(parent, "Scale the background image")
        self.width_m = length_spin(50.0, 0.1, 1e5)
        self.x, self.y = length_spin(-25.0), length_spin(-25.0)
        for text, widget in ((f"Real width of the image ({width_px} px)", self.width_m),
                             ("X of the lower-left corner", self.x), ("Y of the lower-left corner", self.y)):
            self.form.addRow(text, widget)


BAND_LIMITS = dict(BANDS)
