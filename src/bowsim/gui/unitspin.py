"""Spin boxes that keep metres (or millimetres) inside and show the length unit chosen in the settings."""

from __future__ import annotations

import re

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QDoubleSpinBox

from bowsim import units


class _Notifier(QObject):
    changed = Signal()


UNIT_CHANGED = _Notifier()


def choose_unit(unit: str) -> None:
    units.set_unit(unit)
    UNIT_CHANGED.changed.emit()


_NUMBER = re.compile(r"^\s*([-+]?\d*[.,]?\d*(?:[eE][-+]?\d+)?)")


class LengthSpin(QDoubleSpinBox):
    """``value()`` is in metres (``kind="m"``) or millimetres (``kind="mm"``), whatever is shown."""

    def __init__(self, kind: str = "m") -> None:
        super().__init__()
        self.kind = kind
        UNIT_CHANGED.changed.connect(self._unit_changed)
        self._unit_changed()

    def _factor(self) -> float:
        return units.per_metre() if self.kind == "m" else units.small_per_mm()

    def _symbol(self) -> str:
        return units.length_symbol() if self.kind == "m" else units.small_symbol()

    def _unit_changed(self) -> None:
        self.blockSignals(True)
        self.setSuffix(f" {self._symbol()}")
        value = self.value()
        self.setValue(value + 1.0)  # forces the text to be written again, in the new unit
        self.setValue(value)
        self.blockSignals(False)

    def textFromValue(self, value: float) -> str:
        return f"{value * self._factor():.{max(self.decimals(), 3)}f}".rstrip("0").rstrip(".")

    def valueFromText(self, text: str) -> float:
        match = _NUMBER.match(text.replace(",", "."))
        try:
            return float(match.group(1)) / self._factor()
        except (AttributeError, ValueError):
            return self.value()

    def validate(self, text: str, pos: int):
        match = _NUMBER.match(text.replace(",", "."))
        try:
            float(match.group(1))
        except (AttributeError, ValueError):
            return QValidator.State.Intermediate, text, pos
        return QValidator.State.Acceptable, text, pos
