"""Light and dark appearance for the whole application, charts and 3D view included."""

from __future__ import annotations

from dataclasses import dataclass

import matplotlib
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

MODES = {"system": "Follow the system", "light": "Light", "dark": "Dark"}


@dataclass(frozen=True)
class Colours:
    plan_background: str
    grid: str
    axis: str
    text: str
    view3d_background: str
    chart_background: str
    chart_axes: str
    chart_grid: str


LIGHT = Colours("#fafafa", "#e0e0e0", "#9e9e9e", "#212121", "white", "white", "white", "#d0d0d0")
DARK = Colours("#1e1f22", "#34363a", "#6b6e73", "#e6e6e6", "#1e1f22", "#2b2d30", "#1e1f22", "#45474b")
_mode = "system"
_system: tuple[str, QPalette] | None = None  # style and palette found at start, for "follow the system"


def mode() -> str:
    return _mode


def dark() -> bool:
    """True when the application palette is dark, whatever way that came about."""
    return QGuiApplication.palette().window().color().lightness() < 128


def colours() -> Colours:
    return DARK if dark() else LIGHT


def apply_matplotlib() -> None:
    """Make the charts follow the application: dark figures when the interface is dark."""
    c = colours()
    for key in ("axes.facecolor", "axes.edgecolor", "axes.labelcolor", "figure.facecolor", "figure.edgecolor",
                "text.color", "xtick.color", "ytick.color", "grid.color", "legend.facecolor", "legend.edgecolor",
                "savefig.facecolor", "savefig.edgecolor"):
        matplotlib.rcParams[key] = matplotlib.rcParamsDefault[key]
    if dark():
        matplotlib.rcParams.update({
            "figure.facecolor": c.chart_background, "figure.edgecolor": c.chart_background,
            "savefig.facecolor": c.chart_background, "savefig.edgecolor": c.chart_background,
            "axes.facecolor": c.chart_axes, "axes.edgecolor": c.text, "axes.labelcolor": c.text,
            "text.color": c.text, "xtick.color": c.text, "ytick.color": c.text, "grid.color": c.chart_grid,
            "legend.facecolor": c.chart_background, "legend.edgecolor": c.chart_grid})


ROLES = ("Window", "WindowText", "Base", "AlternateBase", "Text", "Button", "ButtonText", "ToolTipBase",
         "ToolTipText", "BrightText", "Highlight", "HighlightedText", "Link", "PlaceholderText")
DARK_PALETTE = ("#2b2d30", "#e6e6e6", "#1e1f22", "#2b2d30", "#e6e6e6", "#3c3f41", "#e6e6e6", "#3c3f41", "#e6e6e6",
                "#ff5252", "#2f65ca", "#ffffff", "#6ea8fe", "#8a8d91", "#777b80")
LIGHT_PALETTE = ("#efefef", "#212121", "#ffffff", "#f7f7f7", "#212121", "#efefef", "#212121", "#ffffdc", "#212121",
                 "#c62828", "#2f65ca", "#ffffff", "#1a5fb4", "#767676", "#9e9e9e")


def _palette(colours: tuple[str, ...]) -> QPalette:
    """Every role is set: what Qt calls its standard palette follows the system, also when that is dark."""
    palette = QPalette()
    for role, colour in zip(ROLES, colours, strict=False):
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(colour))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(colours[len(ROLES)]))
    return palette


def dark_palette() -> QPalette:
    return _palette(DARK_PALETTE)


def light_palette() -> QPalette:
    return _palette(LIGHT_PALETTE)


def apply(new_mode: str) -> None:
    """Switch the application to ``system``, ``light`` or ``dark`` and bring matplotlib along."""
    global _mode, _system
    app = QApplication.instance()
    _mode = new_mode if new_mode in MODES else "system"
    if app is not None:
        if _system is None:
            _system = (app.style().objectName(), QGuiApplication.palette())
        if _mode == "system":
            app.setStyle(QStyleFactory.create(_system[0]))
            app.setPalette(_system[1])
        else:
            app.setStyle(QStyleFactory.create("Fusion"))
            app.setPalette(dark_palette() if _mode == "dark" else light_palette())
    apply_matplotlib()
