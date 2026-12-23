"""Toolbar and tool palette icons (Material Design Icons through QtAwesome)."""

from __future__ import annotations

import qtawesome
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPalette

from bowsim.gui import theme

NAMES = {
    # toolbar
    "station": "mdi6.home-map-marker", "antenna": "mdi6.antenna", "open": "mdi6.folder-open",
    "save": "mdi6.content-save", "undo": "mdi6.undo", "redo": "mdi6.redo", "find": "mdi6.magnify",
    "simulate": "mdi6.play-circle", "fit": "mdi6.fit-to-screen",
    # drawing tools
    "select": "mdi6.cursor-default", "measure": "mdi6.ruler", "origin": "mdi6.crosshairs-gps",
    "shack": "mdi6.radio-handheld", "building": "mdi6.home", "ridge": "mdi6.home-roof", "pv": "mdi6.solar-panel", "downpipe": "mdi6.pipe",
    "fence": "mdi6.fence", "pool": "mdi6.pool", "earthwork": "mdi6.terrain", "tree": "mdi6.tree",
    "pole": "mdi6.flag-variant", "overhead_line": "mdi6.transmission-tower", "box": "mdi6.cube-off-outline",
    "anchor": "mdi6.anchor", "zone": "mdi6.vector-square", "boundary": "mdi6.vector-polygon",
    "cable": "mdi6.cable-data", "choke": "mdi6.electric-switch-closed", "radial": "mdi6.ray-start-arrow",
    "wire": "mdi6.vector-line", "feed": "mdi6.lightning-bolt", "coil": "mdi6.sine-wave",
    "trap": "mdi6.filter-variant", "capacitor": "mdi6.equal", "resistor": "mdi6.resistor",
    "source": "mdi6.power-plug", "stub": "mdi6.source-branch",
}


def icon(key: str, colour: str | None = None, colour_on: str | None = None) -> QIcon:
    """The icon of ``key``; in ``colour`` (default: the text colour), lightened on a dark interface."""
    tint = QColor(colour) if colour else QGuiApplication.palette().color(QPalette.ColorRole.ButtonText)
    if colour and theme.dark():
        tint = QColor.fromHslF(max(tint.hslHueF(), 0.0), tint.hslSaturationF(), max(tint.lightnessF(), 0.65))
    options = {"color": tint}
    if colour_on:
        options["color_on"] = QColor(colour_on)
    return qtawesome.icon(NAMES[key], **options)
