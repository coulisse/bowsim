"""Open, save, import and export."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QMessageBox,
)

from bowsim import paths
from bowsim.core_em.deck import read_deck, write_deck
from bowsim.core_em.export import export_all
from bowsim.core_em.mesher import mesh
from bowsim.gui import environment
from bowsim.schema.station import for_saving, load_antenna

ANTENNA_FILES = "BowSim antennas (*.bwa *.json);;All files (*)"

def with_suffix(path: str, suffix: str) -> str:
    """A file name typed without an extension gets ours; some file dialogs do not add it."""
    return path + suffix if path and not Path(path).suffix else path


class FilesMixin:
    """Part of MainWindow."""

    # --- files ------------------------------------------------------------
    def _confirm_discard(self) -> bool:
        if not self.doc.dirty:
            return True
        answer = QMessageBox.question(self, "Unsaved changes", "Discard the unsaved changes?")
        return answer == QMessageBox.StandardButton.Yes

    def new(self) -> None:
        if not self.leave_station():
            return
        if self.library().all():
            self.show_stations(for_new_antenna=True)
        else:
            self._clear_results()
            self.new_antenna(None)

    def open(self, path: str | None = None) -> None:
        if not self.leave_station():
            return
        if path is None:
            if not self._confirm_discard():
                return
            path, _ = QFileDialog.getOpenFileName(
                self, "Open antenna", str(paths.antennas_directory(environment.documents_directory())), ANTENNA_FILES)
        if path:
            try:
                project, problem = load_antenna(path, self.library())
            except (ValueError, OSError) as error:
                QMessageBox.warning(self, "Open antenna", str(error))
                return
            self._clear_results()
            self.doc.reset(project, path)
            self._remember(path)
            if problem:
                self.doc.message.emit(problem)
                QMessageBox.warning(self, "Station not found", problem)
            self.fit()

    def recent_files(self) -> list[str]:
        value = self.settings.value("recent_files", [])
        return [str(p) for p in ([value] if isinstance(value, str) else value or [])]

    def _remember(self, path: str) -> None:
        paths_ = [path, *(p for p in self.recent_files() if p != path)][:self.RECENT_MAX]
        self.settings.setValue("recent_files", paths_)

    def _fill_recent(self) -> None:
        self.recent_menu.clear()
        existing = [p for p in self.recent_files() if Path(p).exists()]
        for path in existing:
            action = self.recent_menu.addAction(Path(path).name)
            action.setToolTip(path)
            action.setStatusTip(path)
            action.triggered.connect(lambda _=False, p=path: self.open_recent(p))
        if not existing:
            self.recent_menu.addAction("(none)").setEnabled(False)
        else:
            self.recent_menu.addSeparator()
            self.recent_menu.addAction("Clear list").triggered.connect(
                lambda: self.settings.setValue("recent_files", []))

    def open_recent(self, path: str) -> None:
        if self.leave_station() and self._confirm_discard():
            self.open(path)

    def save(self, save_as: bool = False) -> None:
        if self.station is not None:
            self.save_station()
            return
        path = self.doc.path
        if save_as or not path:
            folder = paths.antennas_directory(environment.documents_directory())
            folder.mkdir(parents=True, exist_ok=True)
            name = self.doc.project.project_meta.name.strip().replace("/", "_") or "antenna"
            path, _ = QFileDialog.getSaveFileName(self, "Save antenna", str(folder / f"{name}{paths.ANTENNA_SUFFIX}"),
                                                  ANTENNA_FILES)
            path = with_suffix(path, paths.ANTENNA_SUFFIX)
        if path:
            self._write(path, standalone=False)

    def save_standalone(self) -> None:
        """A copy that carries its station inside, to open on another computer."""
        folder = paths.antennas_directory(environment.documents_directory())
        folder.mkdir(parents=True, exist_ok=True)
        name = self.doc.project.project_meta.name.strip().replace("/", "_") or "antenna"
        path, _ = QFileDialog.getSaveFileName(self, "Save a standalone copy",
                                              str(folder / f"{name}_standalone{paths.ANTENNA_SUFFIX}"), ANTENNA_FILES)
        path = with_suffix(path, paths.ANTENNA_SUFFIX)
        if path:
            self._write(path, standalone=True)

    def _write(self, path: str, standalone: bool) -> None:
        station_id = self.doc.project.project_meta.station_id
        linked = bool(station_id) and self.library().get(station_id) is not None
        try:
            if standalone:
                self.doc.project.save(path)
                self.doc.message.emit(f"Standalone copy written to {path}")
            else:
                self.doc.save(path, for_saving(self.doc.project) if linked else None)
        except OSError as error:
            QMessageBox.warning(self, "Save project", str(error))

    def import_nec(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import .nec", "", "NEC decks (*.nec)")
        if not path:
            return
        try:
            antenna, _, warnings = read_deck(Path(path).read_text(encoding="utf-8", errors="replace"))
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Import .nec", str(error))
            return
        self.doc.edit(lambda p: setattr(p, "antenna", antenna))
        self.fit()
        if warnings:
            QMessageBox.information(self, "Import .nec", "\n".join(warnings[:30]))

    def export_nec(self) -> None:
        f, ok = QInputDialog.getDouble(self, "Export .nec", "Frequency (MHz)", 14.1, 1, 30, 4)
        if not ok:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export .nec", "model.nec", "NEC decks (*.nec)")
        if path:
            try:
                model = mesh(self.doc.project, f)
                Path(path).write_text(write_deck(model, f, self.doc.project.environment.ground_type),
                                      encoding="ascii")
            except (ValueError, OSError) as error:
                QMessageBox.warning(self, "Export .nec", str(error))

    def export_results(self) -> None:
        if not self.results:
            QMessageBox.information(self, "Export", "Run a simulation first.")
            return
        if self.result_revision != self.doc.revision and QMessageBox.question(
                self, "Export", "The results are stale. Export them anyway?") != QMessageBox.StandardButton.Yes:
            return
        directory = QFileDialog.getExistingDirectory(self, "Export results to folder")
        if directory:
            export_all(directory, self.results, self.patterns.elevation.value(), self.patterns.azimuth.value())
