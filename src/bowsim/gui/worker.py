"""Background simulation with progress and cancel.

The work runs in a separate process: meshing and the terrain calculation are Python code that would otherwise
hold the interpreter lock of the application and make the window unresponsive. The thread only waits for messages.
"""

from __future__ import annotations

import multiprocessing
import threading
import time

from PySide6.QtCore import QThread, Signal

from bowsim.core_em.engine import Cancelled, NecEngine, make_engine
from bowsim.core_em.simulate import simulate_frequency
from bowsim.schema.models import Project

KILL_AFTER_S = 10.0  # how long a cancelled simulation may take to stop before its process is ended


def _child(project, frequencies, preset, executable, convergence, conn, commands) -> None:
    engine = make_engine(executable)

    def watch() -> None:  # a message on the command channel cancels; a closed channel means the parent is gone
        try:
            commands.recv()
        except EOFError:
            pass
        engine.cancel.set()

    threading.Thread(target=watch, daemon=True).start()
    try:
        results = []
        for number, f in enumerate(frequencies, 1):
            if engine.cancel.is_set():
                raise Cancelled("simulation cancelled")
            results.append(simulate_frequency(project, f, preset, engine, f, convergence))
            conn.send(("progress", number, len(frequencies)))
        conn.send(("done", results))
    except Cancelled:
        conn.send(("cancelled",))
    except Exception as error:  # every failure must reach the user
        conn.send(("failed", f"{type(error).__name__}: {error}"))
    finally:
        conn.close()


class Simulation(QThread):
    progress = Signal(int, int)
    succeeded = Signal(list)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, project: Project, frequencies: list[float], preset: str, engine: NecEngine,
                 convergence: bool) -> None:
        super().__init__()
        self.project, self.frequencies, self.preset = project, frequencies, preset
        self.engine, self.convergence = engine, convergence
        self.process = None
        self._stopped = threading.Event()
        self._commands_in, self._commands_out = multiprocessing.get_context("spawn").Pipe(duplex=False)

    def cancel(self) -> None:
        self.engine.cancel.set()
        self._stopped.set()
        try:
            self._commands_out.send("cancel")
        except (OSError, ValueError):  # the child is already gone
            pass

    def run(self) -> None:
        context = multiprocessing.get_context("spawn")
        receiver, sender = context.Pipe(duplex=False)
        self.process = context.Process(
            target=_child, daemon=True,
            args=(self.project, self.frequencies, self.preset, self.engine.executable, self.convergence, sender,
                  self._commands_in))
        self.process.start()
        sender.close()
        self._commands_in.close()
        stopped_at = None
        try:
            while True:
                if self._stopped.is_set() and stopped_at is None:
                    stopped_at = time.monotonic()
                if stopped_at is not None and time.monotonic() - stopped_at > KILL_AFTER_S:
                    self.process.terminate()
                    self.cancelled.emit()
                    return
                if receiver.poll(0.1):
                    try:
                        message = receiver.recv()
                    except EOFError:
                        message = ("failed", "the simulation process ended unexpectedly")
                elif not self.process.is_alive():
                    message = ("failed", "the simulation process ended unexpectedly")
                else:
                    continue
                if message[0] == "progress":
                    self.progress.emit(message[1], message[2])
                    continue
                if message[0] == "done":
                    self.succeeded.emit(message[1])
                elif message[0] == "cancelled":
                    self.cancelled.emit()
                else:
                    self.failed.emit(message[1])
                return
        finally:
            receiver.close()
            self._commands_out.close()
            self.process.join(5)
            if self.process.is_alive():
                self.process.terminate()
