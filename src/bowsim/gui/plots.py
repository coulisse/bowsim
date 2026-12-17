"""2D result charts (matplotlib in Qt)."""

from __future__ import annotations

import csv

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)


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


class Chart(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.layout_ = QVBoxLayout(self)
        self.bar = QHBoxLayout()
        self.layout_.addLayout(self.bar)
        self.figure = Figure(layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setMinimumHeight(200)
        self.layout_.addWidget(self.canvas, 1)
        self.rows: list[list] = []  # data of the last drawing, for CSV export
        for text, slot in (("Export PNG/SVG…", self.export_image), ("Export CSV…", self.export_csv)):
            button = QPushButton(text)
            button.clicked.connect(slot)
            self.bar.addWidget(button)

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
        pin = QPushButton("Pin for comparison")
        pin.clicked.connect(window.pin_results)
        controls.addWidget(pin)
        self.layout_.insertLayout(1, controls)
        # Plot on the left, series list and numeric read-outs on the right.
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setAlignment(Qt.AlignmentFlag.AlignTop)
        notes = QScrollArea()
        notes.setWidgetResizable(True)
        notes.setWidget(self.info)
        side = QVBoxLayout()
        side.addWidget(self.series, 1)
        side.addWidget(notes, 3)
        panel = QWidget()
        panel.setLayout(side)
        panel.setFixedWidth(330)
        row = QHBoxLayout()
        self.layout_.removeWidget(self.canvas)
        row.addWidget(self.canvas, 1)
        row.addWidget(panel)
        self.layout_.addLayout(row, 1)
        for slider in (self.elevation, self.azimuth):
            slider.valueChanged.connect(lambda _: (self.draw(), self.angles_changed.emit()))
        for check in (self.reference, self.difference):
            check.toggled.connect(lambda _: self.draw())
        self.series.itemChanged.connect(lambda _: self.draw())

    def available(self) -> list[tuple[str, object]]:
        out = [(f"{r.f_mhz:g} MHz", r) for r in self.window_.results]
        return out + [(f"pinned: {name} {r.f_mhz:g} MHz", r) for name, r in self.window_.pinned]

    def refresh(self) -> None:
        current = self.window_.current_result()
        self.series.blockSignals(True)
        self.series.clear()
        for name, result in self.available():
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if result is current else Qt.CheckState.Unchecked)
            self.series.addItem(item)
        self.series.blockSignals(False)
        self.draw()

    def draw(self) -> None:
        elevation, azimuth = self.elevation.value(), self.azimuth.value()
        self.elevation_label.setText(f"Elevation {elevation}°")
        self.azimuth_label.setText(f"Azimuth {azimuth}°")
        self.figure.clear()
        left = self.figure.add_subplot(1, 2, 1, projection="polar")
        right = self.figure.add_subplot(1, 2, 2, projection="polar")
        chosen = [s for i, s in enumerate(self.available())
                  if i < self.series.count() and self.series.item(i).checkState() == Qt.CheckState.Checked]
        difference = self.difference.isChecked()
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
                    width = beamwidth(angle, gain, closed)
                    notes.append(f"{name}, {cut}: max {gain[best]:.1f} dBi at {angle[best]:.0f}°, "
                                 f"-3 dB width {'n/a' if width is None else f'{width:.0f}°'}")
        left.set_theta_zero_location("N")
        left.set_theta_direction(-1)
        left.set_title(f"Azimuth cut at {elevation}° elevation", fontsize=10)
        right.set_thetamin(0)
        right.set_thetamax(180)
        right.set_title(f"Elevation cut, azimuth {azimuth}° / {(azimuth + 180) % 360}°", fontsize=10)
        for axis in (left, right):
            axis.set_rlim(floor, (top + 2) if not difference else max(top, 1) + 1)
        if curves:
            self.figure.legend(*left.get_legend_handles_labels(), loc="outside lower center", ncols=2, fontsize=8)
        for name, r in chosen:
            notes.append(f"{name}: maximum gain {r.full.max_gain_dbi:.2f} dBi, take-off angle {r.full.takeoff_deg:.0f}°")
        self.info.setText("\n".join(notes))
        self.canvas.draw_idle()


class LineChart(Chart):
    """SWR, R/X, loss budget or current distribution."""

    def __init__(self, window, kind: str) -> None:
        super().__init__()
        self.window_, self.kind = window, kind

    def refresh(self) -> None:
        self.figure.clear()
        results = self.window_.results
        self.rows = []
        if results:
            getattr(self, f"_{self.kind}")(self.figure.add_subplot(), results)
        self.canvas.draw_idle()

    def _terrain(self, axis, results) -> None:
        profiles = self.window_.current_result().full.terrain_profiles
        if not profiles:
            axis.text(0.5, 0.5, "The current result uses flat ground", ha="center", transform=axis.transAxes)
            return
        wanted = self.window_.cut_angles()[1]
        azimuth = min(profiles, key=lambda a: abs((a - wanted + 180) % 360 - 180))
        d, h = profiles[azimuth]
        axis.plot(d[d >= 0], h[d >= 0])
        axis.set_xlabel(f"Distance towards azimuth {azimuth:g}° (m)")
        axis.set_ylabel("Height (m)")
        self.rows = [["distance_m", "height_m"], *[(float(a), float(b)) for a, b in zip(d, h) if a >= 0]]

    def _swr(self, axis, results) -> None:
        f = [r.f_mhz for r in results]
        feed, radio = [r.full.swr_feed for r in results], [r.full.swr_shack for r in results]
        axis.plot(f, feed, "o-", label="at the feedpoint (after transformer)")
        axis.plot(f, radio, "s-", label="at the radio end of the line")
        axis.set_xlabel("MHz")
        axis.set_ylabel("SWR")
        axis.set_yscale("log")
        axis.legend()
        self.rows = [["f_mhz", "swr_feed", "swr_radio"], *zip(f, feed, radio)]

    def _rx(self, axis, results) -> None:
        f = [r.f_mhz for r in results]
        rx = [r.full.z_feed for r in results]
        axis.plot(f, [z.real for z in rx], "o-", label="R")
        axis.plot(f, [z.imag for z in rx], "s-", label="X")
        axis.set_xlabel("MHz")
        axis.set_ylabel("Feedpoint impedance after transformer (Ω)")
        axis.legend()
        self.rows = [["f_mhz", "r_ohm", "x_ohm"], *[(a, z.real, z.imag) for a, z in zip(f, rx)]]

    def _losses(self, axis, results) -> None:
        r = self.window_.current_result()
        budget = r.full.budget_w
        names = list(budget)
        axis.barh(names, [budget[n] for n in names])
        axis.invert_yaxis()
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
            axis.plot(distance, amps, marker=".", label=label)
            self.rows += [[source, float(d), float(a)] for d, a in zip(distance, amps)]
        axis.set_xlabel("Distance along the conductor (m)")
        axis.set_ylabel("Current (A rms at TX power)")
        axis.legend()
