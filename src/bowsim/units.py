"""Length units for display: the project files and the solver always use metres and millimetres."""

from __future__ import annotations

import re

M_PER_FOOT, M_PER_INCH = 0.3048, 0.0254
UNITS = {"m": "metres", "ft": "feet", "in": "inches"}
_state = {"unit": "m"}


def set_unit(unit: str) -> None:
    if unit not in UNITS:
        raise ValueError(f"unknown length unit {unit!r}")
    _state["unit"] = unit


def unit() -> str:
    return _state["unit"]


def metric() -> bool:
    return _state["unit"] == "m"


def length_symbol() -> str:
    return _state["unit"]


def per_metre() -> float:
    """Display units in one metre."""
    return {"m": 1.0, "ft": 1 / M_PER_FOOT, "in": 1 / M_PER_INCH}[_state["unit"]]


def to_display(metres: float) -> float:
    return metres * per_metre()


def from_display(value: float) -> float:
    return value / per_metre()


def small_symbol() -> str:
    """Wire diameters and the like: millimetres, or inches when the length unit is imperial."""
    return "mm" if metric() else "in"


def small_per_mm() -> float:
    return 1.0 if metric() else 1 / 25.4


def mm_to_display(mm: float) -> float:
    return mm * small_per_mm()


def mm_from_display(value: float) -> float:
    return value / small_per_mm()


def fmt(metres: float, digits: int = 3) -> str:
    """``12.5 ft`` for 3.81 m."""
    return f"{to_display(metres):.{digits}g} {length_symbol()}"


def relabel(text: str) -> str:
    """A label written for metres, in the unit in use: ``Height (m)`` becomes ``Height (ft)``."""
    if metric():
        return text
    return re.sub(r"\(mm\)", f"({small_symbol()})", re.sub(r"\(m\)", f"({length_symbol()})", text))
