"""Antenna Advisor dialog: what to ask for, progress, ranking and build sheets."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bowsim import paths
from bowsim.advisor.report import build_sheet
from bowsim.advisor.search import (
    EFFORT,
    FAMILIES,
    LOADED,
    Outcome,
    StationError,
    rank,
    search,
    selected,
    usable_bands,
    with_antenna,
)
from bowsim.core_em.engine import Cancelled
from bowsim.gui import environment
from bowsim.gui import items as scene
from bowsim.gui.unitspin import LengthSpin
from bowsim.schema.catalogues import BANDS
from bowsim.schema.models import Project
from bowsim.schema.station import for_saving

EFFORT_TEXT = {"quick": "quick (rough)", "normal": "normal", "thorough": "thorough (several times longer)"}


class Search(QThread):
    progress = Signal(int, int, str)
    succeeded = Signal(object)
    failed = Signal(str)
    station_fault = Signal(str, list)
    found = Signal(object)

    def __init__(self, project: Project, workers: int | None = None, solver: str | None = None) -> None:
        super().__init__()
        self.project, self.workers, self.solver = project, workers, solver
        self.cancel = threading.Event()

    def run(self) -> None:
        try:
            outcome = search(self.project, self.workers, self.solver, progress=self.progress.emit, cancel=self.cancel,
                             found=self.found.emit)
        except Cancelled:
            self.failed.emit("Search cancelled")
        except StationError as error:
            self.station_fault.emit(str(error), error.objects)
        except Exception as error:  # every failure must reach the user, not die with the thread
            self.failed.emit(f"{type(error).__name__}: {error}")
        else:
            self.succeeded.emit(outcome)


class AdvisorDialog(QDialog):
    def __init__(self, window) -> None:
        super().__init__(window)
        self.window_, self.doc = window, window.doc
        self.thread: Search | None = None
        self.outcome: Outcome | None = None
        self.project: Project | None = None  # the one the results belong to
        self.setWindowTitle("Find antennas")
        screen = self.screen().availableGeometry()
        self.resize(min(1100, screen.width() - 40), min(750, screen.height() - 80))
        cfg = self.doc.project.advisor_config
        layout = QHBoxLayout(self)
        left = QVBoxLayout()
        self.panel = panel = QWidget()  # the settings scroll when the screen is too small for them
        panel.setLayout(left)
        scroll = QScrollArea()
        scroll.setWidget(panel)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(scroll)

        bands = QGroupBox("Bands (priority counts double)")
        grid = QGridLayout(bands)
        self.bands: dict[int, tuple[QCheckBox, QCheckBox]] = {}
        for i, band in enumerate(BANDS):
            use, first = QCheckBox(f"{band} m"), QCheckBox("priority")
            use.setChecked(band in cfg.target_bands_m)
            first.setChecked(band in cfg.priority_bands)
            grid.addWidget(use, i, 0)
            grid.addWidget(first, i, 1)
            self.bands[band] = (use, first)
        grid.addLayout(self._all_none(lambda on: [use.setChecked(on) for use, _ in self.bands.values()]),
                       len(BANDS), 0, 1, 2)
        left.addWidget(bands)

        form = QFormLayout()
        self.dx = QSlider(Qt.Orientation.Horizontal)
        self.dx.setRange(0, 100)
        total = sum(cfg.mode_weights.values())
        self.dx.setValue(round(100 * cfg.mode_weights.get("dx", 0) / total) if total else 50)
        self.dx_label = QLabel()
        self.dx.valueChanged.connect(self._dx_text)
        self._dx_text(self.dx.value())
        form.addRow(self.dx_label, self.dx)
        self.azimuths = QLineEdit(", ".join(f"{a:g}" for a in cfg.dx_azimuths_deg))
        self.azimuths.setPlaceholderText("all directions, or e.g. 45, 290")
        form.addRow("DX azimuths (°)", self.azimuths)
        self.max_swr = QDoubleSpinBox()
        self.max_swr.setRange(1.1, 50)
        self.max_swr.setValue(cfg.max_swr)
        form.addRow("Acceptable SWR", self.max_swr)
        self.min_height = LengthSpin()
        self.min_height.setDecimals(3)
        self.min_height.setRange(0.5, 20)
        self.min_height.setValue(cfg.min_wire_height_m)
        form.addRow("Lowest wire", self.min_height)
        self.effort = QComboBox()
        for key in EFFORT:
            self.effort.addItem(EFFORT_TEXT[key], key)
        self.effort.setCurrentIndex(self.effort.findData(cfg.effort))
        form.addRow("Search", self.effort)
        self.components = QCheckBox("Also try every design with traps, coils, capacitors and hats")
        self.components.setChecked(cfg.components)
        self.components.setToolTip("Adds designs with components to the search. Longer search; lengths, inductances "
                                   "and capacitances are optimised and may be any value.")
        form.addRow(self.components)
        self.tolerance = QDoubleSpinBox()
        self.tolerance.setRange(0.01, 100)
        self.tolerance.setDecimals(2)
        self.tolerance.setSingleStep(0.05)
        self.tolerance.setValue(self.doc.project.project_meta.gain_tolerance)
        self.tolerance.setToolTip("A design is refused when the average gain test of the antenna and cable alone "
                                  "departs from 1 by more than this (NEC-2 guidance: 0.2). 100 never refuses.")
        form.addRow("Average gain tolerance (±)", self.tolerance)
        self.q: dict[str, QDoubleSpinBox] = {}
        for key, text in (("coil_q", "Coil Q"), ("trap_q", "Trap Q"), ("capacitor_q", "Capacitor Q")):
            box = self.q[key] = QDoubleSpinBox()
            box.setRange(10, 2000)
            box.setDecimals(0)
            box.setValue(getattr(cfg, key))
            box.setToolTip("Typical unloaded Q of the part; change it to the figure of the parts you will use")
            form.addRow(text, box)
        left.addLayout(form)

        kinds = QGroupBox("Antenna types")
        column = QVBoxLayout(kinds)
        chosen = selected(self.doc.project)
        self.families: dict[str, QCheckBox] = {}
        for key, name in FAMILIES.items():
            if key in LOADED or key == "multiband_yagi":  # these follow the option above or the bands chosen
                continue
            box = self.families[key] = QCheckBox(name)
            box.setChecked(key in chosen)
            column.addWidget(box)
        column.addLayout(self._all_none(lambda on: [box.setChecked(on) for box in self.families.values()]))
        left.addWidget(kinds)
        left.addStretch(1)
        scroll.setMinimumWidth(panel.sizeHint().width() + 24)

        right = QVBoxLayout()
        layout.addLayout(right, 1)
        top = QHBoxLayout()
        self.start_button = QPushButton("Start search")
        self.start_button.clicked.connect(lambda _=False: self.start())
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(lambda _=False: self.cancel())
        self.bar = QProgressBar()
        top.addWidget(self.start_button)
        top.addWidget(self.cancel_button)
        top.addWidget(self.bar, 1)
        right.addLayout(top)
        self.status = QLabel("Supports are placed in the antenna areas and on the anchor points of the station.")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignmentFlag.AlignTop)
        note = QScrollArea()  # a long list of rejected designs scrolls instead of stretching the window
        note.setWidget(self.status)
        note.setWidgetResizable(True)
        note.setFrameShape(QFrame.Shape.NoFrame)
        note.setMaximumHeight(90)
        right.addWidget(note)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Antenna", "Usable bands", "Score", "SWR per band"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 220)
        self.table.itemSelectionChanged.connect(self._show_sheet)
        right.addWidget(self.table, 1)
        self.sheet = QPlainTextEdit()
        self.sheet.setReadOnly(True)
        self.sheet.setStyleSheet("font-family: monospace")
        right.addWidget(self.sheet, 1)
        bottom = QHBoxLayout()
        self.load_button = QPushButton("Load and verify…")
        self.load_button.clicked.connect(lambda _=False: self.load())
        self.save_button = QPushButton("Save build sheet…")
        self.save_button.clicked.connect(lambda _=False: self.save_sheet())
        self.save_all_button = QPushButton("Save all antennas…")
        self.save_all_button.setToolTip("One project file and one build sheet for each antenna in the table")
        self.save_all_button.clicked.connect(lambda _=False: self.save_all())
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        for button in (self.load_button, self.save_button, self.save_all_button):
            button.setEnabled(False)
            bottom.addWidget(button)
        bottom.addStretch(1)
        bottom.addWidget(close)
        right.addLayout(bottom)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

    def _dx_text(self, value: int) -> None:
        self.dx_label.setText(f"DX {value} % / NVIS {100 - value} %")

    @staticmethod
    def _all_none(apply) -> QHBoxLayout:
        row = QHBoxLayout()
        for text, on in (("Select all", True), ("Clear all", False)):
            button = QPushButton(text)
            button.clicked.connect(lambda _=False, on=on: apply(on))
            row.addWidget(button)
        return row

    def request(self) -> bool:
        """Store the choices in the project. False if they are not valid."""
        try:
            azimuths = [float(a) % 360 for a in self.azimuths.text().replace(";", ",").split(",") if a.strip()]
        except ValueError:
            self.status.setText("DX azimuths must be numbers in degrees, separated by commas")
            return False
        chosen = [k for k, box in self.families.items() if box.isChecked()]
        bands = [b for b, (use, _) in self.bands.items() if use.isChecked()]
        if not (chosen or self.components.isChecked()) or not bands:
            self.status.setText("Choose at least one band and one antenna type")
            return False
        values = {"target_bands_m": bands, "priority_bands": [b for b in bands if self.bands[b][1].isChecked()],
                  "family_priorities": chosen, "mode_weights": {"dx": self.dx.value(), "nvis": 100 - self.dx.value()},
                  "dx_azimuths_deg": azimuths, "max_swr": self.max_swr.value(),
                  "min_wire_height_m": self.min_height.value(), "effort": self.effort.currentData(),
                  "components": self.components.isChecked(), **{k: box.value() for k, box in self.q.items()}}
        tolerance = self.tolerance.value()

        def apply(p) -> None:
            p.advisor_config = p.advisor_config.model_copy(update=values)
            p.project_meta.gain_tolerance = tolerance

        return self.doc.edit(apply)

    def start(self, workers: int | None = None) -> None:
        if self.thread and self.thread.isRunning() or not self.request():
            return
        self.table.setRowCount(0)
        self.sheet.clear()
        self.load_button.setEnabled(False)
        self.save_button.setEnabled(False)
        self.project = self.doc.project.model_copy(deep=True)
        self.thread = Search(self.project, workers, self.window_.solver())
        self.outcome = Outcome([], {})
        self.thread.progress.connect(self._progress)
        self.thread.found.connect(self._found)
        self.thread.succeeded.connect(self.show_outcome)
        self.thread.failed.connect(self._failed)
        self.thread.station_fault.connect(self._station_fault)
        self.thread.finished.connect(self._finished)
        self.start_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.panel.setEnabled(False)  # the request being searched cannot change under the search
        self.status.setText("Starting…")
        self.thread.start()

    def _failed(self, message: str) -> None:
        found = len(self.outcome.candidates) if self.outcome else 0
        self.status.setText(f"{message}. {found} antennas found so far are in the table." if found else message)

    def _station_fault(self, message: str, objects: list) -> None:
        self.status.setText(message)
        refs = [i.ref for i in scene.items(self.doc.project) if i.ref[1] in objects]
        self.doc.select(*refs[:len(objects)])

    def cancel(self) -> None:
        if self.thread:
            self.thread.cancel.set()
            self.status.setText("Cancelling…")

    def _progress(self, done: int, total: int, text: str) -> None:
        self.bar.setMaximum(total)
        self.bar.setValue(done)
        self.status.setText(text)

    def _finished(self) -> None:
        self.start_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.panel.setEnabled(True)

    def _found(self, candidate) -> None:
        """A design passed the detailed check: put it in the table now, without waiting for the other families."""
        chosen = self.selected()
        self.outcome.candidates.append(candidate)
        self._sort()
        self._fill()
        if chosen:
            self.table.selectRow(self.outcome.candidates.index(chosen))
        elif len(self.outcome.candidates) == 1:
            self.table.selectRow(0)

    def _sort(self) -> None:
        """Alphabetical by name; the better design first when two have the same name."""
        self.outcome.candidates.sort(key=lambda c: rank(self.project, c), reverse=True)
        self.outcome.candidates.sort(key=lambda c: FAMILIES[c.family].lower())  # stable: ties stay best first

    def _fill(self) -> None:
        candidates = self.outcome.candidates
        self.table.blockSignals(True)
        self.table.setRowCount(len(candidates))
        for row, c in enumerate(candidates):
            swr = "   ".join(f"{b.band} m: {b.swr:.1f}" for b in c.bands)
            usable = f"{len(usable_bands(self.project, c.bands))} of {len(c.bands)}"
            for column, text in enumerate((FAMILIES[c.family], usable, f"{c.score:.1f}", swr)):
                self.table.setItem(row, column, QTableWidgetItem(text))
        self.table.blockSignals(False)
        self._show_sheet()

    def show_outcome(self, outcome: Outcome) -> None:
        chosen = self.selected()
        self.outcome = outcome
        self._sort()
        self.bar.setValue(self.bar.maximum())
        self._fill()
        missing = "".join(f"\n{FAMILIES[f]}: {why}" for f, why in outcome.rejected.items())
        self.status.setText(f"{len(outcome.candidates)} antennas, in alphabetical order. Rank them by more usable bands (SWR within the "
                            f"limit, or any with a tuner), then higher score (mean gain in dBi minus penalties for "
                            f"SWR and cable current).{missing}")
        if outcome.candidates:
            self.table.selectRow(outcome.candidates.index(chosen) if chosen in outcome.candidates else 0)

    def selected(self):
        row = self.table.currentRow()
        return self.outcome.candidates[row] if self.outcome and 0 <= row < len(self.outcome.candidates) else None

    def _show_sheet(self) -> None:
        c = self.selected()
        self.sheet.setPlainText(build_sheet(self.project, c) if c else "")
        self.load_button.setEnabled(c is not None)
        self.save_button.setEnabled(c is not None)
        self.save_all_button.setEnabled(bool(self.outcome and self.outcome.candidates))

    def load(self, verify: bool = True) -> None:
        """Put the chosen antenna in the scene and open the simulation settings."""
        c = self.selected()
        if c is None:
            return

        def apply(project):
            project.antenna = c.antenna.model_copy(deep=True)
            project.rf_station.coax = c.coax.model_copy(deep=True)

        if self.doc.edit(apply):
            self.accept()
            self.window_.fit()
            if verify:
                self.window_.simulate_dialog()

    def save_sheet(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Build sheet", "antenna.txt", "Text (*.txt)")
        if path:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(self.sheet.toPlainText() + "\n")

    def save_all(self, folder: str | None = None) -> int:
        """Write every antenna of the table as a project file with its build sheet; returns how many."""
        if not (self.outcome and self.outcome.candidates):
            return 0
        if folder is None:
            start = paths.antennas_directory(environment.documents_directory())
            start.mkdir(parents=True, exist_ok=True)
            folder = QFileDialog.getExistingDirectory(self, "Save all antennas in", str(start))
        if not folder:
            return 0
        station_id = self.project.project_meta.station_id
        linked = bool(station_id) and self.window_.library().get(station_id) is not None
        try:
            for number, c in enumerate(self.outcome.candidates, 1):
                project = with_antenna(self.project, c.antenna, c.coax)
                project.project_meta.name = f"{FAMILIES[c.family]} {number}"
                stem = Path(folder) / f"{number:02d}_{c.family}"
                (for_saving(project) if linked else project).save(f"{stem}{paths.ANTENNA_SUFFIX}")
                stem.with_suffix(".txt").write_text(build_sheet(self.project, c) + "\n", encoding="utf-8")
        except OSError as error:
            QMessageBox.warning(self, "Save all antennas", str(error))
            return 0
        self.status.setText(f"{len(self.outcome.candidates)} antennas saved in {folder}")
        return len(self.outcome.candidates)

    def done(self, result: int) -> None:
        if self.thread and self.thread.isRunning():
            self.thread.cancel.set()
            self.thread.wait()
        super().done(result)
