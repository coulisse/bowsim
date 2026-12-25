"""2D result charts (matplotlib in Qt)."""

from __future__ import annotations

import csv
import json
from importlib import resources

import matplotlib
import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QScrollBar,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from bowsim import units
from bowsim.core_em import world_gain
from bowsim.core_em.export import PLAIN_NUMBERS
from bowsim.schema.catalogues import BANDS
from bowsim.terrain_gis import earthworks

matplotlib.rcParams.update(PLAIN_NUMBERS)

# One hue per 3 dB step, all light enough for the black coastlines; the first one is "below the scale".
WORLD_COLOURS = ("#f2f2f2", "#dcd6ee", "#c3c4f0", "#a6c8f5", "#8edcf0", "#8fe6c4", "#b4ea8a", "#e9f06e", "#ffd452",
                 "#ffa647", "#ff7468")
WORLD_STEP_DB = 3.0
TERRAIN_HEIGHTS = (520, 300, 300)  # pixels: relief map, section, skyline


def plain_log_axis(axis) -> None:
    """Ticks of a logarithmic axis written as 1, 2, 3, 5, 10 instead of 10^0, 2 x 10^0."""
    from matplotlib.ticker import FuncFormatter

    def text(value, _position) -> str:
        return f"{value:g}"

    axis.set_major_formatter(FuncFormatter(text))
    axis.set_minor_formatter(FuncFormatter(text))


SWR_TICKS = (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 7, 10, 15, 20, 30, 50, 70, 100, 150, 200, 300, 500, 700, 1000, 2000, 5000)


def band_groups(frequencies) -> list[tuple[int | None, list[float]]]:
    """Frequencies gathered by the amateur band they fall in (None: outside all of them), lowest first."""
    groups: dict[int | None, list[float]] = {}
    for f in sorted(set(frequencies)):
        band = next((b for b, (low, high) in BANDS.items() if low - 1e-6 <= f <= high + 1e-6), None)
        groups.setdefault(band, []).append(f)
    return sorted(groups.items(), key=lambda g: g[1][0])


def band_figure(figure: Figure, series: list[tuple[str, str, list[float], list[float]]], labelled: int, text) -> list:
    """One panel per band sharing the value axis; ``series`` is (label, line style, MHz, values), the first
    ``labelled`` of them with their values, written by ``text``, on the points. Returns the panels."""
    from matplotlib.ticker import FuncFormatter, MaxNLocator

    groups = band_groups(f for _, _, frequencies, _ in series for f in frequencies)
    axes = figure.subplots(1, len(groups), sharey=True, squeeze=False)[0]
    for axis, (band, frequencies) in zip(axes, groups):
        first, last = BANDS[band] if band else (frequencies[0], frequencies[-1])
        first, last = min(first, frequencies[0]), max(last, frequencies[-1])
        margin = max((last - first) * 0.18, 0.01)
        axis.set_xlim(first - margin, last + margin)
        if band:
            axis.axvspan(*BANDS[band], alpha=0.08, color="tab:green")
        axis.set_title(f"{band} m" if band else "out of band", fontsize=9)
        for number, (label, style, fs, values) in enumerate(series):
            points = sorted((f, v) for f, v in zip(fs, values) if f in frequencies)
            if not points:
                axis.plot([], [], style, color=f"C{number}", label=label)
                continue
            axis.plot(*zip(*points), style, color=f"C{number}", label=label)
            if number >= labelled:
                continue
            # crowded sweeps keep only the ends and the lowest value
            shown = points if len(points) <= 5 else {points[0], points[-1], min(points, key=lambda p: p[1])}
            for f, v in shown:
                axis.annotate(text(v), (f, v), textcoords="offset points", xytext=(0, 7 if number == 0 else -13),
                              ha="center", fontsize=8, color=f"C{number}")
        ticks = frequencies if len(frequencies) <= 5 else MaxNLocator(4).tick_values(first, last)
        axis.set_xticks([t for t in ticks if first - margin <= t <= last + margin])
        axis.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.4g}" if v < 10 else f"{v:.5g}"))
        axis.tick_params(axis="x", labelsize=8, labelrotation=45)
        axis.grid(alpha=0.35)
    figure.supxlabel("MHz", fontsize=9)
    figure.legend(*axes[0].get_legend_handles_labels(), loc="outside upper center", fontsize=8)
    return list(axes)


def swr_figure(figure: Figure, series: list[tuple[str, str, list[float], list[float]]], labelled: int) -> None:
    from matplotlib.ticker import FixedLocator, MaxNLocator, NullFormatter

    values = [v for *_, swr in series for v in swr]
    low, high = max(min(values) / 1.08, 1.0), max(max(values) * 1.12, 2.0)
    scale = band_figure(figure, series, labelled, lambda v: f"{v:.2f}" if v < 10 else f"{v:.1f}")[0]
    scale.set_yscale("log")
    scale.set_ylim(low, high)
    # a narrow range reads best with evenly stepped values
    scale.yaxis.set_major_locator(MaxNLocator(nbins=14, steps=[1, 2, 2.5, 5, 10]) if high / low < 5
                                  else FixedLocator(SWR_TICKS))
    plain_log_axis(scale.yaxis)
    scale.yaxis.set_minor_formatter(NullFormatter())
    scale.set_ylabel("SWR")


def coastline() -> list[np.ndarray]:
    """Natural Earth 1:110m coastlines (public domain), as longitude/latitude polylines."""
    global _COAST
    if _COAST is None:
        text = (resources.files("bowsim.gui") / "data" / "coastline_110m.json").read_text(encoding="utf-8")
        _COAST = [np.array(line) for line in json.loads(text)]
    return _COAST


_COAST: list[np.ndarray] | None = None


def azimuth_cut(pattern: np.ndarray, elevation: float) -> tuple[np.ndarray, np.ndarray]:
    els = np.unique(pattern[:, 1])
    cut = pattern[pattern[:, 1] == els[np.abs(els - elevation).argmin()]]
    cut = cut[np.argsort(cut[:, 0])]
    return cut[:, 0], cut[:, 4]


def elevation_cut(pattern: np.ndarray, azimuth: float) -> tuple[np.ndarray, np.ndarray]:
    """Angle 0..180: the chosen azimuth on one side, the opposite one beyond the zenith."""
    azs = np.unique(pattern[:, 0])

    def at(a):
        a = azs[np.abs((azs - a + 180) % 360 - 180).argmin()]
        return pattern[pattern[:, 0] == a]

    front, back = at(azimuth), at((azimuth + 180) % 360)
    angle = np.concatenate((front[:, 1], 180 - back[:, 1]))
    gain = np.concatenate((front[:, 4], back[:, 4]))
    order = np.argsort(angle, kind="stable")
    return angle[order], gain[order]


def beamwidth(angle: np.ndarray, gain: np.ndarray, periodic: bool) -> float | None:
    """Width of the -3 dB region around the maximum, in degrees; None if it never drops by 3 dB."""
    n, peak = len(gain), int(np.argmax(gain))
    limit = gain[peak] - 3
    total, crossed = 0.0, 0
    for step in (1, -1):
        i = peak
        for _ in range(n - 1):
            j = (i + step) % n if periodic else i + step
            if not 0 <= j < n:
                break  # end of a non-periodic cut (the ground)
            delta = abs((angle[j] - angle[i] + 180) % 360 - 180)
            if gain[j] < limit:
                total += delta * (gain[i] - limit) / (gain[i] - gain[j])
                crossed += 1
                break
            total += delta
            i = j
    if crossed == 0 or (periodic and crossed < 2):
        return None
    return float(total)


def antenna_height(scenario) -> float:
    """Mean height of the radiating wires above the local ground (project frame, z = 0)."""
    index = [i for i, role in enumerate(scenario.segment_role) if role == "antenna"]
    return float(scenario.segment_ends[index, :, 2].mean()) if index else 0.0


def horizon_angle(distance: np.ndarray, height: np.ndarray, antenna_m: float) -> tuple[float, float]:
    """Elevation of the terrain skyline seen from the antenna, with the distance where it occurs.

    Plain geometry on the profile used by the simulation (no Earth curvature); negative when everything
    lies below the antenna.
    """
    ahead = distance > 1.0
    if not ahead.any():
        return 0.0, 0.0
    angle = np.degrees(np.arctan2(height[ahead] - antenna_m, distance[ahead]))
    best = int(np.argmax(angle))
    return float(angle[best]), float(distance[ahead][best])


def nearest_profile(profiles: dict, azimuth: float) -> tuple[float, tuple[np.ndarray, np.ndarray]]:
    key = min(profiles, key=lambda a: abs((a - azimuth + 180) % 360 - 180))
    return key, profiles[key]


def terrain_status(window, scenario) -> str:
    """Say plainly whether the pattern includes the surrounding relief, and if not, why."""
    if scenario.terrain_profiles:
        step = np.diff(sorted(scenario.terrain_profiles))
        radius = max(p[0][-1] for p in scenario.terrain_profiles.values()) / 1000
        return (f"Terrain: INCLUDED. Elevation profiles every {step[0]:g}° out to {radius:g} km "
                "(2.5-D, no Earth curvature). The dashed curves are the same antenna over flat ground.")
    if not window.doc.project.environment.dem_geotiff_path:
        return "Terrain: NOT included. No elevation data is loaded (Station > Download terrain and buildings)."
    return "Terrain: NOT included. The draft preset uses flat ground; use balanced or high_accuracy."


class ChartFrame(QWidget):
    """Holds the chart canvas: the wheel resizes it around the pointer, a left drag moves it."""

    ZOOM_RANGE = (0.5, 4.0)
    MINIMUM_HEIGHT = 320

    moved = Signal()  # the drawing was resized or moved

    def __init__(self, canvas: QWidget) -> None:
        super().__init__()
        self.canvas = canvas
        canvas.setParent(self)
        canvas.installEventFilter(self)
        self.setMinimumHeight(self.MINIMUM_HEIGHT)
        self.zoom = 1.0
        self.content_height = 0
        self._drag: QPoint | None = None

    def base_height(self) -> int:
        """Height of the drawing before zooming: the frame, or more for charts stacked one below the other."""
        return max(self.height(), self.content_height)

    def set_content_height(self, height: int) -> None:
        if height != self.content_height:
            self.content_height = height
            self.fit()

    def scroll_to(self, y: int) -> None:
        if y != -self.canvas.y():
            self.canvas.move(self.canvas.x(), -y)
            self.moved.emit()

    def sizeHint(self) -> QSize:
        return QSize(640, 480)

    def fit(self) -> None:
        self.zoom = 1.0
        self.canvas.setGeometry(0, 0, self.width(), self.base_height())
        self.moved.emit()

    def zoom_by(self, factor: float, anchor: QPoint | None = None) -> None:
        """Scale the drawing keeping ``anchor`` (frame coordinates, default the centre) where it is."""
        low, high = self.ZOOM_RANGE
        zoom = min(max(self.zoom * factor, low), high)
        anchor = self.rect().center() if anchor is None else anchor
        old = self.canvas.geometry()
        width, height = round(self.width() * zoom), round(self.base_height() * zoom)
        x = anchor.x() - (anchor.x() - old.x()) * width / max(old.width(), 1)
        y = anchor.y() - (anchor.y() - old.y()) * height / max(old.height(), 1)
        self.zoom = zoom
        self.canvas.resize(width, height)
        self._move(round(x), round(y))

    def _move(self, x: int, y: int) -> None:
        keep = 60  # pixels of the drawing that stay in sight, so that it cannot be lost
        self.canvas.move(min(max(x, keep - self.canvas.width()), self.width() - keep),
                         min(max(y, keep - self.canvas.height()), self.height() - keep))
        self.moved.emit()

    def resizeEvent(self, event) -> None:
        if self.zoom == 1.0 and self.canvas.x() == 0:
            self.canvas.resize(self.width(), self.base_height())
            self.canvas.move(0, max(self.canvas.y(), self.height() - self.canvas.height()))
        self.moved.emit()
        super().resizeEvent(event)

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.Wheel:
            steps = event.angleDelta().y() / 120
            if steps:
                self.zoom_by(1.15 ** steps, self.canvas.mapToParent(event.position().toPoint()))
            return True
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick) \
                and event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint()
            self.canvas.setCursor(Qt.CursorShape.ClosedHandCursor)
            return True
        if kind == QEvent.Type.MouseMove and self._drag is not None:
            position = event.globalPosition().toPoint()
            delta, self._drag = position - self._drag, position
            self._move(self.canvas.x() + delta.x(), self.canvas.y() + delta.y())
            return True
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            self._drag = None
            self.canvas.unsetCursor()
            return True
        return super().eventFilter(watched, event)


class Chart(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.layout_ = QVBoxLayout(self)
        self.bar = QHBoxLayout()
        self.layout_.addLayout(self.bar)
        self.figure = Figure(layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.frame = ChartFrame(self.canvas)
        self.scrollbar = QScrollBar(Qt.Orientation.Vertical)
        self.scrollbar.setSingleStep(40)
        self.scrollbar.hide()
        self.scrollbar.valueChanged.connect(self.frame.scroll_to)
        self.frame.moved.connect(self._sync_scrollbar)
        row = QHBoxLayout()
        row.addWidget(self.frame, 1)
        row.addWidget(self.scrollbar)
        self.layout_.addLayout(row, 1)
        self.rows: list[list] = []  # data of the last drawing, for CSV export
        for text, tip, slot in (("Export PNG/SVG…", "Save the chart as an image", self.export_image),
                                ("Export CSV…", "Save the plotted data", self.export_csv)):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(slot)
            self.bar.addWidget(button)
        self.bar.addStretch(1)
        for text, tip, slot in (("−", "Smaller (wheel)", lambda: self.zoom_by(1 / 1.25)),
                                ("+", "Larger (wheel)", lambda: self.zoom_by(1.25)),
                                ("Fit", "Fit the chart to the window", lambda: self.zoom_by(None))):
            button = QPushButton(text)
            button.setToolTip(tip + " · Left drag: move")
            button.setMaximumWidth(40)
            button.clicked.connect(lambda _=False, f=slot: f())
            self.bar.addWidget(button)

    def _sync_scrollbar(self) -> None:
        hidden = max(self.frame.canvas.height() - self.frame.height(), 0)
        self.scrollbar.blockSignals(True)
        self.scrollbar.setRange(0, hidden)
        self.scrollbar.setPageStep(self.frame.height())
        self.scrollbar.setValue(-self.frame.canvas.y())
        self.scrollbar.blockSignals(False)
        self.scrollbar.setVisible(hidden > 0)

    @property
    def zoom(self) -> float:
        return self.frame.zoom

    def zoom_by(self, factor: float | None) -> None:
        """Resize the drawing; ``None`` fits it to the window again."""
        if factor is None:
            self.frame.fit()
        else:
            self.frame.zoom_by(factor)

    def export_image(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export chart", "chart.png", "Images (*.png *.svg)")
        if path:
            self.figure.savefig(path, dpi=150)

    def export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export data", "chart.csv", "CSV (*.csv)")
        if path:
            self.write_csv(path)

    def write_csv(self, path: str) -> None:
        with open(path, "w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows(self.rows)


class PatternChart(Chart):
    """Azimuth and elevation polar plots with selectable angles and overlays."""

    angles_changed = Signal()

    def __init__(self, window) -> None:
        super().__init__()
        self.window_ = window
        self.elevation, self.azimuth = QSlider(Qt.Orientation.Horizontal), QSlider(Qt.Orientation.Horizontal)
        self.elevation.setRange(0, 90)
        self.elevation.setValue(20)
        self.azimuth.setRange(0, 359)
        self.elevation_label, self.azimuth_label = QLabel(), QLabel()
        self.reference = QCheckBox("Show reference")
        self.reference.setChecked(True)
        self.difference = QCheckBox("Plot difference")
        self.series = QListWidget()
        controls = QHBoxLayout()
        for widget in (self.elevation_label, self.elevation, self.azimuth_label, self.azimuth, self.reference,
                       self.difference):
            controls.addWidget(widget)
        pin = QPushButton("Keep for comparison")
        pin.clicked.connect(window.pin_results)
        controls.addWidget(pin)
        self.layout_.insertLayout(1, controls)
        # Plot above, series list and numeric read-outs below: the plot keeps the whole width.
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setAlignment(Qt.AlignmentFlag.AlignTop)
        notes = QScrollArea()
        notes.setWidgetResizable(True)
        notes.setWidget(self.info)
        self.series.setMaximumWidth(220)
        row = QHBoxLayout()
        row.addWidget(self.series)
        row.addWidget(notes, 1)
        panel = QWidget()
        panel.setLayout(row)
        panel.setFixedHeight(120)
        row.setContentsMargins(0, 0, 0, 0)
        self.layout_.addWidget(panel)
        for slider in (self.elevation, self.azimuth):
            slider.valueChanged.connect(lambda _: (self.draw(), self.angles_changed.emit()))
        for check in (self.reference, self.difference):
            check.toggled.connect(lambda _: self.draw())
        self.series.itemChanged.connect(lambda _: self.draw())

    def available(self) -> list[tuple[str, object]]:
        out = [(f"{r.f_mhz:g} MHz", r) for r in self.window_.results]
        return out + [(f"kept: {name} {r.f_mhz:g} MHz", r) for name, r in self.window_.pinned]

    def refresh(self) -> None:
        current = self.window_.current_result()
        self.series.blockSignals(True)
        self.series.clear()
        for index, (name, result) in enumerate(self.available()):
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            # A kept run of the same frequency is compared without asking, unless it is the current run itself.
            same = current is not None and result.f_mhz == current.f_mhz and all(result is not r for r in self.window_.results)
            item.setCheckState(Qt.CheckState.Checked if same or (result is current and index < len(self.window_.results)) else Qt.CheckState.Unchecked)
            self.series.addItem(item)
        self.series.blockSignals(False)
        self.draw()

    def draw(self) -> None:
        elevation, azimuth = self.elevation.value(), self.azimuth.value()
        self.elevation_label.setText(f"Elevation {elevation}°")
        self.azimuth_label.setText(f"Azimuth {azimuth}°")
        self.figure.clear()
        chosen = [s for i, s in enumerate(self.available())
                  if i < self.series.count() and self.series.item(i).checkState() == Qt.CheckState.Checked]
        current = self.window_.current_result()
        profiles = current.full.terrain_profiles if current is not None else None
        left = self.figure.add_subplot(1, 2, 1, projection="polar")
        right = self.figure.add_subplot(1, 2, 2, projection="polar")
        difference = self.difference.isChecked()
        unit = "difference in dB" if difference else "gain in dBi"
        self.rows = [["series", "cut", "angle_deg", "gain_db"]]
        notes, curves = [], []
        for name, r in chosen:
            if difference:
                curves.append((f"{name} full - reference", r.difference))
            else:
                curves.append((name, r.full.pattern))
                if r.full.flat_pattern is not None:  # FR-07.2: elevation cut, flat ground vs real terrain
                    curves.append((f"{name} flat ground", r.full.flat_pattern))
                if self.reference.isChecked():
                    curves.append((f"{name} reference", r.reference.pattern))
        top = max((c[:, 4].max() for _, c in curves), default=0.0)
        floor = min((c[:, 4].min() for _, c in curves), default=-10.0) - 1 if difference else top - 30
        for name, pattern in curves:
            for axis, cut, (angle, gain) in ((left, "azimuth", azimuth_cut(pattern, elevation)),
                                             (right, "elevation", elevation_cut(pattern, azimuth))):
                self.rows += [[name, cut, float(a), float(g)] for a, g in zip(angle, gain)]
                closed = cut == "azimuth"
                a = np.append(angle, angle[:1]) if closed else angle
                g = np.append(gain, gain[:1]) if closed else gain
                line, = axis.plot(np.radians(a), np.maximum(g, floor), label=name,
                                  linestyle="--" if name.endswith("reference") else "-")
                best = int(np.argmax(gain))
                if not difference:
                    axis.plot(np.radians(angle[best]), gain[best], "o", color=line.get_color())
                    axis.annotate(f"{gain[best]:.1f} dBi", (np.radians(angle[best]), max(gain[best], floor)),
                                  xytext=(6, 6), textcoords="offset points", fontsize=8, color=line.get_color())
                    width = beamwidth(angle, gain, closed)
                    notes.append(f"{name}, {cut}: max {gain[best]:.1f} dBi at {angle[best]:.0f}°, "
                                 f"-3 dB width {'n/a' if width is None else f'{width:.0f}°'}")
        left.set_theta_zero_location("N")
        left.set_theta_direction(-1)
        left.set_title(f"Azimuth cut at {elevation}° elevation, {unit}", fontsize=10)
        right.set_thetamin(0)
        right.set_thetamax(180)
        right.set_title(f"Elevation cut, azimuth {azimuth}° / {(azimuth + 180) % 360}°, {unit}", fontsize=10)
        ceiling = (top + 2) if not difference else max(top, 1) + 1
        step = 5 if ceiling - floor > 12 else 2
        rings = np.arange(np.ceil(floor / step) * step, ceiling + 1e-6, step)
        for axis in (left, right):
            axis.set_rlim(floor, ceiling)
            axis.set_rticks(rings)  # the rings carry their level in dBi (dB for a difference)
            axis.set_yticklabels([f"{v:g}" for v in rings], fontsize=7)
            axis.set_rlabel_position(135 if axis is left else 90)
        if profiles:
            shade_blocked(right, profiles, azimuth, antenna_height(current.full), (floor, ceiling))
        if curves:
            self.figure.legend(*left.get_legend_handles_labels(), loc="outside lower center", ncols=2, fontsize=8)
        for name, r in chosen:
            notes.append(f"{name}: maximum gain {r.full.max_gain_dbi:.2f} dBi, take-off angle {r.full.takeoff_deg:.0f}°")
        if current is not None:
            notes.insert(0, terrain_status(self.window_, current.full))
        self.info.setText("\n\n".join(notes))
        self.canvas.draw_idle()


def shade_blocked(polar, profiles: dict, azimuth: float, height: float, limits: tuple[float, float]) -> None:
    """Grey out, on the elevation cut, the angles hidden by the terrain on both sides of ``azimuth``."""
    _, profile = nearest_profile(profiles, azimuth)
    blocked = [horizon_angle(*side, height)[0] for side in sides_of(profile)]
    # 0..h1 on the chosen side, 180-h2..180 on the other.
    for start, stop in ((0.0, blocked[0]), (180.0 - blocked[1], 180.0)):
        if stop - start > 0.2:
            theta = np.radians(np.linspace(start, stop, 30))
            polar.fill_between(theta, limits[0], limits[1], color="0.55", alpha=0.45, linewidth=0)


def draw_skyline(axis, profiles: dict, marked: float, height: float) -> tuple[np.ndarray, np.ndarray]:
    """Elevation of the terrain horizon all round; returns the azimuths and angles."""
    azimuths = np.array(sorted(profiles))
    angles = np.array([horizon_angle(*sides_of(profiles[a])[0], height)[0] for a in azimuths])
    axis.fill_between(azimuths, 0, np.maximum(angles, 0), color="#a1887f")
    axis.plot(azimuths, angles, color="#5d4037", linewidth=1)
    axis.axvline(marked, color="#d50000", linewidth=1)
    axis.set_xlim(0, 360)
    axis.set_xlabel("Azimuth (°)", fontsize=8)
    axis.set_ylabel("Skyline elevation (°)", fontsize=8)
    axis.set_title("Terrain horizon seen from the antenna", fontsize=10)
    axis.tick_params(labelsize=8)
    return azimuths, angles


def draw_section(axis, profiles: dict, azimuth: float, base: float, height: float) -> tuple[float, list[float]]:
    """Relief along the profile nearest to ``azimuth``; returns that azimuth and the skyline angle on both sides."""
    key, (d, h) = nearest_profile(profiles, azimuth)
    axis.fill_between(d / 1000, base + min(h.min(), 0) - 20, base + h, color="#a1887f", alpha=0.8)
    axis.plot(d / 1000, base + h, color="#5d4037", linewidth=1)
    axis.plot([0], [base + height], "o", color="#d50000", label=f"antenna, {units.fmt(height, 3)} above ground")
    blocked = []
    for row, ((distance, ground), label, sign) in enumerate(zip(sides_of((d, h)), (f"azimuth {key:g}°",
                                                                                   f"azimuth {(key + 180) % 360:g}°"), (1, -1))):
        angle, at = horizon_angle(distance, ground, height)
        blocked.append(angle)
        if angle > 0:
            axis.plot([0, sign * at / 1000], [base + height, base + height + at * np.tan(np.radians(angle))],
                      "--", color="#d50000", linewidth=0.9)
        axis.text(0.02, 0.97 - 0.09 * row, f"skyline {angle:+.1f}° towards {label}", fontsize=7, va="top",
                  transform=axis.transAxes)
    axis.set_xlabel(f"Distance along azimuth {key:g}° (+) / {(key + 180) % 360:g}° (−), km", fontsize=8)
    axis.set_ylabel("Altitude above sea level (m)", fontsize=8)
    axis.set_title(f"Relief (station altitude {units.fmt(base, 5)})", fontsize=10)
    axis.legend(fontsize=7, loc="lower right")
    axis.tick_params(labelsize=8)
    return key, blocked


def sides_of(profile: tuple[np.ndarray, np.ndarray]) -> list[tuple[np.ndarray, np.ndarray]]:
    """The two halves of a profile through the station, each with increasing distance from it."""
    d, h = profile
    return [(d[d > 0], h[d > 0]), (-d[d < 0][::-1], h[d < 0][::-1])]


class LineChart(Chart):
    """SWR, R/X, loss budget or current distribution."""

    def __init__(self, window, kind: str) -> None:
        super().__init__()
        self.window_, self.kind = window, kind

    def refresh(self) -> None:
        self.figure.clear()
        results = self.window_.results
        self.rows = []
        if not results or self.kind != "terrain":
            self.frame.set_content_height(0)
        if results and self.kind == "terrain":
            self._terrain(results)
        elif results and self.kind == "world":
            self._world()
        elif results and self.kind in ("swr", "rx"):  # these make their own panels
            getattr(self, f"_{self.kind}")(results)
        elif results:
            getattr(self, f"_{self.kind}")(self.figure.add_subplot(), results)
        self.canvas.draw_idle()

    def _world(self) -> None:
        origin = self.window_.doc.project.project_meta.origin_wgs84
        axis = self.figure.add_subplot()
        if origin is None:
            axis.axis("off")
            axis.text(0.5, 0.5, "Set the station position first (Station > Position on the map).", ha="center",
                      va="center", transform=axis.transAxes)
            return
        elevation = self.window_.cut_angles()[0]
        current = self.window_.current_result()
        lons, lats, gain = world_gain.gain_map(current.full.pattern, origin.lat, origin.lon, elevation)
        top = float(np.nanmax(gain))
        levels = top - WORLD_STEP_DB * np.arange(len(WORLD_COLOURS) - 1, -1, -1)
        image = axis.contourf(lons, lats, gain, levels=levels, colors=WORLD_COLOURS, extend="min")
        for line in coastline():
            axis.plot(line[:, 0], line[:, 1], color="black", linewidth=0.8)
        axis.plot([origin.lon], [origin.lat], "*", color="white", markeredgecolor="black", markersize=12,
                  label="station")
        axis.set_xlim(-180, 180)
        axis.set_ylim(-90, 90)
        axis.set_aspect("equal")
        axis.set_xticks(range(-180, 181, 60))
        axis.set_yticks(range(-90, 91, 30))
        axis.grid(alpha=0.25)
        axis.set_xlabel("Longitude (°)", fontsize=8)
        axis.set_ylabel("Latitude (°)", fontsize=8)
        axis.tick_params(labelsize=8)
        axis.legend(loc="lower left", fontsize=8)
        self.figure.colorbar(image, ax=axis, label="Gain (dBi)", shrink=0.7, ticks=levels, format="%.0f")
        axis.set_title(f"Antenna gain towards each place at {elevation:g}° take-off (Pattern view, Elevation slider)\n"
                       "Where the antenna POINTS, not where signals ARRIVE: no ionosphere, path or time modelled",
                       fontsize=8)
        self.rows = [["longitude", "latitude", "gain_dbi"],
                     *[(float(lo), float(la), float(g)) for la, row in zip(lats, gain) for lo, g in zip(lons, row)]]

    def _terrain(self, results) -> None:
        current = self.window_.current_result()
        profiles = current.full.terrain_profiles
        if not profiles:
            self.frame.set_content_height(0)
            axis = self.figure.add_subplot()
            axis.axis("off")
            axis.text(0.5, 0.5, terrain_status(self.window_, current.full), ha="center", va="center", wrap=True,
                      transform=axis.transAxes)
            return
        origin = self.window_.doc.project.project_meta.origin_wgs84
        base = origin.alt_m if origin else 0.0
        azimuth = self.window_.cut_angles()[1]
        dem = self.window_.dem()
        edits = self.window_.doc.project.environment.terrain_edits
        mapped = dem is not None or bool(edits)
        # One below the other, at a readable height: relief map (when there is one), section, skyline.
        self.frame.set_content_height(sum(TERRAIN_HEIGHTS if mapped else TERRAIN_HEIGHTS[1:]))
        ratios = TERRAIN_HEIGHTS if mapped else TERRAIN_HEIGHTS[1:]
        grid = self.figure.add_gridspec(len(ratios), 1, height_ratios=ratios)
        section, skyline = self.figure.add_subplot(grid[-2, 0]), self.figure.add_subplot(grid[-1, 0])
        height = antenna_height(current.full)
        key, _ = draw_section(section, profiles, azimuth, base, height)
        azimuths, angles = draw_skyline(skyline, profiles, key, height)
        _, (d, h) = nearest_profile(profiles, azimuth)
        self.rows = [["distance_m", "altitude_m"], *[(float(a), float(base + b)) for a, b in zip(d, h)],
                     ["azimuth_deg", "skyline_elevation_deg"],
                     *[(float(a), float(e)) for a, e in zip(azimuths, angles)]]
        if not mapped:
            return
        radius = max(p[0][-1] for p in profiles.values())
        axis = self.figure.add_subplot(grid[0, 0])
        x = np.linspace(-radius, radius, 181)
        xx, yy = np.meshgrid(x, x)
        covered = np.isfinite(dem.altitude(xx.ravel(), yy.ravel())).reshape(xx.shape) if dem else True
        ground = dem.height(xx.ravel(), yy.ravel()).reshape(xx.shape) if dem else 0.0
        relief = np.where(covered, base + ground + earthworks.height(edits, xx, yy), np.nan)
        image = axis.pcolormesh(xx / 1000, yy / 1000, relief, cmap="terrain", shading="auto")
        axis.contour(xx / 1000, yy / 1000, relief, levels=12, colors=matplotlib.rcParams["text.color"], linewidths=0.3,
                     alpha=0.5)
        self.figure.colorbar(image, ax=axis, label="Altitude (m)", shrink=0.85)
        a = np.radians(key)
        axis.plot([-radius * np.sin(a) / 1000, radius * np.sin(a) / 1000],
                  [-radius * np.cos(a) / 1000, radius * np.cos(a) / 1000], color="#d50000", linewidth=1)
        axis.plot([0], [0], "o", color="#d50000")
        axis.set_aspect("equal")
        axis.set_xlabel("East (km)", fontsize=8)
        axis.set_ylabel("North (km)", fontsize=8)
        axis.set_title("Relief around the station as the simulation sees it\n(flat within 60 m of the station)",
                       fontsize=9)
        axis.tick_params(labelsize=8)

    def _swr(self, results) -> None:
        f = [r.f_mhz for r in results]
        feed, radio = [r.full.swr_feed for r in results], [r.full.swr_shack for r in results]
        series = [("at the feedpoint (after transformer)", "o-", f, feed),
                  ("at the radio end of the line", "s-", f, radio)]
        kept: dict[str, list] = {}
        for name, r in self.window_.pinned:
            if all(r is not current for current in results):
                kept.setdefault(name, []).append(r)
        series += [(f"kept: {name}, at the feedpoint", "x--", [r.f_mhz for r in run], [r.full.swr_feed for r in run])
                   for name, run in kept.items()]
        swr_figure(self.figure, series, labelled=2)
        self.rows = [["f_mhz", "swr_feed", "swr_radio"], *zip(f, feed, radio)]

    def _rx(self, results) -> None:
        from matplotlib.ticker import MaxNLocator

        f = [r.f_mhz for r in results]
        rx = [r.full.z_feed for r in results]
        series = [("R", "o-", f, [z.real for z in rx]), ("X", "s-", f, [z.imag for z in rx])]
        panels = band_figure(self.figure, series, 2, lambda v: f"{v:.0f}" if abs(v) >= 100 else f"{v:.1f}")
        low, high = panels[0].get_ylim()
        panels[0].set_ylim(low - (high - low) * 0.06, high + (high - low) * 0.06)  # room for the values
        panels[0].yaxis.set_major_locator(MaxNLocator(nbins=14, steps=[1, 2, 2.5, 5, 10]))
        for panel in panels:
            panel.axhline(0, color="grey", linewidth=1)  # resonance is where X crosses it
        panels[0].set_ylabel("Feedpoint impedance after transformer (Ω)")
        self.rows = [["f_mhz", "r_ohm", "x_ohm"], *[(a, z.real, z.imag) for a, z in zip(f, rx)]]

    def _losses(self, axis, results) -> None:
        r = self.window_.current_result()
        budget = r.full.budget_w
        names = list(budget)
        axis.barh(names, [budget[n] for n in names])
        axis.invert_yaxis()
        axis.grid(axis="x", alpha=0.35)
        axis.set_axisbelow(True)
        axis.set_xlabel(f"Watts at {r.f_mhz:g} MHz (total = TX power)")
        for i, n in enumerate(names):
            axis.text(budget[n], i, f" {budget[n]:.1f}", va="center", fontsize=8)
        self.rows = [["item", "watts"], *budget.items()]

    def _currents(self, axis, results) -> None:
        s = self.window_.current_result().full
        self.rows = [["wire", "distance_m", "current_a_rms"]]
        for source in dict.fromkeys(s.segment_source):
            index = [i for i, n in enumerate(s.segment_source) if n == source]
            if s.segment_role[index[0]] not in ("antenna", "feed", "shield"):
                continue
            lengths = np.linalg.norm(s.segment_ends[index, 1] - s.segment_ends[index, 0], axis=1)
            distance = np.cumsum(lengths) - lengths / 2
            amps = s.segment_current_a[index]
            label = "coax shield (from the feedpoint)" if source == "coax" else source
            axis.plot(distance * units.per_metre(), amps, marker=".", label=label)
            self.rows += [[source, float(d), float(a)] for d, a in zip(distance, amps)]  # the CSV stays in metres
        axis.set_xlabel(f"Distance along the conductor ({units.length_symbol()})")
        axis.set_ylabel("Current (A rms at TX power)")
        axis.grid(alpha=0.35)
        axis.legend()
