"""Simulation, results, checks and report."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFileDialog,
    QMessageBox,
    QTableWidgetItem,
)

from bowsim.antenna import mechanics
from bowsim.core_em.engine import PYNEC, EngineError, NecEngine, make_engine
from bowsim.core_em.validator import check_project
from bowsim.gui import dialogs
from bowsim.gui.compare import run_label
from bowsim.gui.report import write_report
from bowsim.gui.worker import Simulation


class ResultsMixin:
    """Part of MainWindow."""

    # --- simulation -------------------------------------------------------
    def choose_solver(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("NEC-2 solver")
        box.setText("BowSim solves with PyNEC, built in. You may use the external nec2++ program instead.")
        built_in = box.addButton("Use PyNEC", QMessageBox.ButtonRole.AcceptRole)
        external = box.addButton("Choose nec2++…", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is built_in:
            self.settings.setValue("nec2", PYNEC)
        elif box.clickedButton() is external:
            path, _ = QFileDialog.getOpenFileName(self, "Locate the nec2++ executable")
            if path:
                self.settings.setValue("nec2", path)

    def solver(self) -> str | None:
        """The stored solver setting: a path to nec2++, ``pynec``, or None (environment variable, then PyNEC)."""
        stored = self.settings.value("nec2")
        return stored if stored == PYNEC or (stored and Path(stored).exists()) else None

    def engine(self) -> NecEngine:
        return make_engine(self.solver())

    def simulate_dialog(self) -> None:
        dialog = dialogs.SimulateDialog(self, self.doc.project.project_meta.quality_preset, self.band_limits,
                                        self.doc.project.project_meta.gain_tolerance)
        if not dialog.exec():
            return
        try:
            frequencies = dialog.selected()
        except ValueError as error:
            QMessageBox.warning(self, "Simulate", str(error))
            return
        self.band_limits = dialog.band_limits()
        tolerance = dialog.tolerance.value()
        if tolerance != self.doc.project.project_meta.gain_tolerance:
            self.doc.edit(lambda p: setattr(p.project_meta, "gain_tolerance", tolerance))
        self.start_simulation(frequencies, dialog.preset.currentText(), dialog.convergence.isChecked())

    def start_simulation(self, frequencies: list[float], preset: str, convergence: bool = True) -> bool:
        if self.worker and self.worker.isRunning():
            self.doc.message.emit("A simulation is already running")
            return False
        try:
            engine = self.engine()
        except EngineError as error:
            QMessageBox.warning(self, "Solver", f"{error}\nUse Settings > NEC-2 solver.")
            return False
        revision = self.doc.revision
        self.worker = Simulation(self.doc.project.model_copy(deep=True), frequencies, preset, engine, convergence)
        self.worker.progress.connect(lambda done, total: (self.progress.setMaximum(total),
                                                          self.progress.setValue(done)))
        self.worker.succeeded.connect(lambda results: self._finished(results, revision))
        self.worker.failed.connect(self._failed)
        self.worker.cancelled.connect(lambda: self.doc.message.emit("Simulation cancelled"))
        self.worker.finished.connect(lambda: (self.progress.hide(), self.cancel_button.hide()))
        self.progress.setRange(0, len(frequencies))
        self.progress.setValue(0)
        self.progress.show()
        self.cancel_button.show()
        self.worker.start()
        return True

    def cancel_simulation(self) -> None:
        if self.worker:
            self.worker.cancel()

    def _failed(self, message: str) -> None:
        self.doc.message.emit("Simulation failed")
        QMessageBox.warning(self, "Simulation failed", message)

    def _finished(self, results: list, revision: int) -> None:
        first = results and not self.results
        self.results, self.result_revision = results, revision
        self.frequency.blockSignals(True)
        self.frequency.clear()
        self.frequency.addItems([f"Results at {r.f_mhz:g} MHz" for r in results])
        self.frequency.blockSignals(False)
        self.show_results()
        if first and not any(n in self.area.names("results") for n in self.area.shown()):
            self.area.set_secondary("pattern")  # the new results appear next to the antenna
            self.area.set_two_views(True)

    def _clear_results(self) -> None:
        self.cancel_simulation()
        self._finished([], -1)

    def current_result(self):
        index = self.frequency.currentIndex()
        return self.results[index] if 0 <= index < len(self.results) else None

    def pin_results(self) -> None:
        """Keep the whole run, to compare it with later ones and with other antennas."""
        if not self.results:
            self.doc.message.emit("Run a simulation first")
            return
        name = Path(self.doc.path).stem if self.doc.path else self.doc.project.project_meta.name
        label = run_label([n for n, _ in self.pinned], name)
        self.pinned += [(label, r) for r in self.results]
        self.doc.message.emit(f"Kept for comparison: {label}")
        self.show_results()

    def clear_pinned(self) -> None:
        self.pinned = []
        self.show_results()

    def export_report(self) -> None:
        path, chosen = QFileDialog.getSaveFileName(self, "Export report", "report.pdf",
                                                   "PDF (*.pdf);;Web page (*.html)")
        if not path:
            return
        if not Path(path).suffix:
            path += ".html" if "html" in chosen else ".pdf"
        try:
            write_report(self, path)
        except OSError as error:
            QMessageBox.warning(self, "Export report", str(error))
            return
        self.doc.message.emit(f"Report written to {path}")

    def cut_angles(self) -> tuple[float, float]:
        patterns = getattr(self, "patterns", None)
        return (patterns.elevation.value(), patterns.azimuth.value()) if patterns else (20.0, 0.0)

    def show_results(self) -> None:
        for name in self.area.names("results"):
            self.area.set_enabled(name, bool(self.results) or name == "checks" or (name == "compare" and bool(self.pinned)))
        self._views_changed()
        self.stale.setVisible(bool(self.results) and self.result_revision != self.doc.revision)
        self._summary()
        self.patterns.refresh()
        self.comparison.refresh()
        for chart in self.charts.values():
            chart.refresh()
        self.report.clear()
        r = self.current_result()
        if r:
            s = r.full
            self.report.addItems([f"INCLUDED  {i['id']}: {i['method']} ({i['parts']})" for i in s.included])
            self.report.addItems([f"EXCLUDED  {i['id']}: {i['reason']}" for i in s.excluded])
            self.report.addItems([f"WARNING  {w}" for w in s.warnings])
            self.report.addItems([f"ASSUMPTION  {a}" for a in s.assumptions])
        self.view3d.refresh()

    def _summary(self) -> None:
        rows = [("Feed impedance (Ω)", lambda s: f"{s.z_feed.real:.1f} {s.z_feed.imag:+.1f}j"),
                ("Radio-end impedance (Ω)", lambda s: f"{s.z_shack.real:.1f} {s.z_shack.imag:+.1f}j"),
                ("SWR at feedpoint", lambda s: f"{s.swr_feed:.2f}"),
                ("SWR at radio end", lambda s: f"{s.swr_shack:.2f}"),
                ("Radiation efficiency", lambda s: f"{100 * s.efficiency:.1f} % ({s.efficiency_db:.1f} dB)"),
                ("Maximum realised gain (dBi)", lambda s: f"{s.max_gain_dbi:.2f}"),
                ("Take-off angle (°)", lambda s: f"{s.takeoff_deg:.0f}"),
                ("Maximum common-mode current (A)", lambda s: f"{s.max_common_mode_a:.3f}"),
                ("Current at the shack (A)", lambda s: f"{s.shack_current_a:.3f}")]
        self.summary.clear()
        self.summary.setRowCount(len(rows))
        self.summary.setColumnCount(2 * len(self.results))
        self.summary.setVerticalHeaderLabels([name for name, _ in rows])
        self.summary.setHorizontalHeaderLabels(
            [f"{r.f_mhz:g} MHz\n{kind}" for r in self.results for kind in ("full", "reference")])
        for column, r in enumerate(self.results):
            for row, (_, value) in enumerate(rows):
                self.summary.setItem(row, 2 * column, QTableWidgetItem(value(r.full)))
                self.summary.setItem(row, 2 * column + 1, QTableWidgetItem(value(r.reference)))
        self.summary.resizeColumnsToContents()

    # --- live feedback ----------------------------------------------------
    def check_model(self) -> None:
        if self.station is not None:  # there is no antenna to check
            self.mechanics, self.issues = None, []
            self.problems.clear()
            for canvas in self.views.values():
                canvas.update()
            self.view3d.refresh()
            return
        try:
            self.mechanics = mechanics.analyse(self.doc.project)
            self.issues = check_project(self.doc.project, 28.5 if not self.results else
                                        max(r.f_mhz for r in self.results))
        except ValueError as error:
            self.issues = []
            self.problems.clear()
            self.problems.addItem(f"error: {error}")
            return
        self.problems.clear()
        for issue in sorted(self.issues, key=lambda i: i.level):
            self.problems.addItem(f"{issue.level}: {issue.message}")
            if issue.level == "error":
                self.problems.item(self.problems.count() - 1).setForeground(QColor("#d50000"))
        errors = sum(i.level == "error" for i in self.issues)
        self.area.set_title("checks", f"Checks ({errors} errors)" if errors else "Checks")
        for canvas in self.views.values():
            canvas.update()
        self.view3d.refresh()

    def problem_refs(self) -> set:
        names = {part for i in self.issues if i.level == "error" for part in i.item.split("|")}
        refs = set()
        for name in names:
            refs |= {("building", name), ("obstacle", name), ("conductor", name), ("node", name)}
            if name in ("coax", "down_lead", "rod"):
                refs.add(("cable", 0))
        return refs
