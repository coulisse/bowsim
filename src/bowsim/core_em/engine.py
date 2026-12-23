"""Replaceable NEC engine interface: PyNEC (default, in a worker process) or the external nec2++ program."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path

from bowsim import paths
from bowsim.core_em.parser import NecResult, parse_output


class EngineError(RuntimeError):
    pass


class Cancelled(EngineError):
    pass


def wait_for(proc: subprocess.Popen, cancel: threading.Event, timeout_s: float) -> None:
    """Wait for a solver process; kill it on cancel or timeout."""
    deadline = time.monotonic() + timeout_s
    while proc.poll() is None:
        if cancel.is_set() or time.monotonic() > deadline:
            proc.kill()
            proc.wait()
            if cancel.is_set():
                raise Cancelled("simulation cancelled")
            raise EngineError(f"NEC run exceeded {timeout_s:g} s")
        time.sleep(0.01)


class NecEngine(ABC):
    executable: str  # what make_engine needs to build the same engine in another process

    @abstractmethod
    def run(self, deck: str) -> NecResult: ...


class Nec2ppEngine(NecEngine):
    """nec2++ found through the BOWSIM_NEC2 environment variable or the PATH."""

    def __init__(self, executable: str | None = None, timeout_s: float = 600.0) -> None:
        candidate = executable or os.environ.get("BOWSIM_NEC2") or "nec2++"
        self.executable = shutil.which(candidate)
        if self.executable is None:
            raise EngineError(f"NEC-2 executable '{candidate}' not found. Install nec2++ and add it to the PATH, "
                              "or set BOWSIM_NEC2 to its full path.")
        self.timeout_s = timeout_s
        self.cancel = threading.Event()
        self.env = dict(os.environ)
        if paths.FROZEN and sys.platform.startswith("linux"):  # the external program must not load our libraries
            original = self.env.pop("LD_LIBRARY_PATH_ORIG", None)
            self.env.pop("LD_LIBRARY_PATH", None)
            if original:
                self.env["LD_LIBRARY_PATH"] = original
        # A private install (prefix/bin, prefix/lib) needs its library directory on the loader path.
        library = Path(self.executable).resolve().parent.parent / "lib"
        if any(library.glob("libnecpp*")):
            self.env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, (str(library), self.env.get("LD_LIBRARY_PATH"))))

    def run(self, deck: str) -> NecResult:
        with tempfile.TemporaryDirectory(prefix="bowsim-") as directory:
            source, output = Path(directory, "model.nec"), Path(directory, "model.out")
            source.write_text(deck, encoding="ascii")
            log = Path(directory, "stderr.txt")
            with log.open("w") as stderr:
                proc = subprocess.Popen([self.executable, "-i", str(source), "-o", str(output)], env=self.env,
                                        stdout=stderr, stderr=stderr, cwd=directory)
                wait_for(proc, self.cancel, self.timeout_s)
            if proc.returncode != 0 or not output.exists():
                raise EngineError(f"NEC failed (exit {proc.returncode}): {log.read_text(errors='replace').strip()}")
            return parse_output(output.read_text(errors="replace"))


PYNEC = "pynec"


def make_engine(solver: str | None = None) -> NecEngine:
    """The engine for a solver setting: a path to nec2++, ``"pynec"``, or None for the BOWSIM_NEC2 variable, then PyNEC."""
    solver = solver or os.environ.get("BOWSIM_NEC2") or PYNEC
    if solver == "pynec-inline":
        from bowsim.core_em.pynec_engine import InlineEngine

        return InlineEngine()
    if solver == PYNEC:
        from bowsim.core_em.pynec_engine import PyNecEngine

        return PyNecEngine()
    return Nec2ppEngine(solver)
