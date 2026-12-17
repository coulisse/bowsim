"""Background simulation with progress and cancel."""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from bowsim.core_em.engine import Cancelled, Nec2ppEngine
from bowsim.core_em.simulate import simulate_frequency
from bowsim.schema.models import Project


class Simulation(QThread):
    progress = Signal(int, int)
    succeeded = Signal(list)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, project: Project, frequencies: list[float], preset: str, engine: Nec2ppEngine,
                 convergence: bool) -> None:
        super().__init__()
        self.project, self.frequencies, self.preset = project, frequencies, preset
        self.engine, self.convergence = engine, convergence

    def cancel(self) -> None:
        self.engine.cancel.set()

    def run(self) -> None:
        # The solver runs as a child process, so this thread mostly waits and the GUI stays responsive.
        results = []
        try:
            for number, f in enumerate(self.frequencies, 1):
                if self.engine.cancel.is_set():
                    raise Cancelled("simulation cancelled")
                results.append(simulate_frequency(self.project, f, self.preset, self.engine, f, self.convergence))
                self.progress.emit(number, len(self.frequencies))
        except Cancelled:
            self.cancelled.emit()
        except Exception as error:  # every failure must reach the user, not die with the thread
            self.failed.emit(f"{type(error).__name__}: {error}")
        else:
            self.succeeded.emit(results)
