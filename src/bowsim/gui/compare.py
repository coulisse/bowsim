"""Comparison of the simulation runs that were kept, of this antenna or of others."""

from __future__ import annotations

import csv

from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bowsim.gui.plots import azimuth_cut

COLUMNS = ("MHz", "Antenna", "SWR feed", "SWR radio", "Max gain dBi", "Take-off °", "Gain 10° dBi",
           "Gain 30° dBi", "Radiated %", "Common mode A")


def run_label(taken: list[str], name: str) -> str:
    """``name``, numbered when a kept run already has it."""
    label, number = name, 2
    while label in taken:
        label, number = f"{name} ({number})", number + 1
    return label


def compare_rows(runs: list[tuple[str, object]], azimuth: float) -> list[list[str]]:
    """One row per antenna and frequency, the antennas of a frequency next to each other."""
    rows = []
    for name, r in sorted(runs, key=lambda run: run[1].f_mhz):
        s = r.full
        gains = []
        for elevation in (10.0, 30.0):
            angle, gain = azimuth_cut(s.pattern, elevation)
            nearest = min(range(len(angle)), key=lambda i: abs((angle[i] - azimuth + 180) % 360 - 180))
            gains.append(f"{gain[nearest]:.1f}")
        rows.append([f"{r.f_mhz:g}", name, f"{s.swr_feed:.2f}", f"{s.swr_shack:.2f}", f"{s.max_gain_dbi:.1f}",
                     f"{s.takeoff_deg:.0f}", *gains, f"{100 * s.efficiency:.0f}", f"{s.max_common_mode_a:.3f}"])
    return rows


class CompareView(QWidget):
    def __init__(self, window) -> None:
        super().__init__()
        self.window_ = window
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        for text, slot in (("Keep current results", window.pin_results), ("Clear comparison", window.clear_pinned),
                           ("Export CSV…", self.export_csv)):
            button = QPushButton(text)
            button.clicked.connect(lambda _=False, f=slot: f())
            bar.addWidget(button)
        bar.addStretch(1)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setColumnCount(len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table, 1)

    def refresh(self) -> None:
        azimuth = self.window_.cut_angles()[1]
        rows = compare_rows(self.window_.pinned, azimuth)
        self.note.setText(
            f"Gain at 10° and 30° elevation is towards azimuth {azimuth:g}° (Pattern view, Azimuth slider)."
            if rows else "Nothing kept yet. Simulate an antenna and keep its results, then change it or open "
                         "another one, simulate and keep again.")
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                self.table.setItem(r, c, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()

    def export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export comparison", "comparison.csv", "CSV (*.csv)")
        if path:
            self.write_csv(path)

    def write_csv(self, path: str) -> None:
        with open(path, "w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows([COLUMNS, *compare_rows(self.window_.pinned, self.window_.cut_angles()[1])])
