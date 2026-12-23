"""NEC-2 through PyNEC (the nec2++ library, GPL), run in a worker process.

The deck written for the external nec2++ program is the single input: each card is translated into the
matching PyNEC call, so both engines solve the same model. The worker process keeps the GUI responsive and
makes cancellation and time-outs work as for the external program.

PyNEC does not expose nec2++'s "STRUCTURE LOSS" figure, so it is rebuilt from the segment currents and the
LD cards with the formulas of nec2++ (nec_context.cpp: ``compute_structure_power_loss``, ``load`` and ``zint``,
the latter from Burke and Poggio, NEC-2 documentation). The tests compare it with the external program.
"""

from __future__ import annotations

import math
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import numpy as np

from bowsim import paths
from bowsim.core_em.engine import EngineError, NecEngine, wait_for
from bowsim.core_em.parser import NecResult

C_NEC = 299.8  # nec2++ uses this value for the wavelength: lambda = 299.8 / f(MHz)


def zint(sigl: float, rolam: float) -> complex:
    """Internal impedance of a round wire (nec2++ ``zint``): conductivity*wavelength and radius/wavelength."""
    tpcmu, cmotp = 2.368705e3, 60.0
    cc = [6.0e-7 + 1.9e-6j, -3.4e-6 + 5.1e-6j, -2.52e-5 + 0j, -9.06e-5 - 9.01e-5j, -9.765e-4j,
          0.0110486 - 0.0110485j, -0.3926991j, 1.6e-6 - 3.2e-6j, 1.17e-5 - 2.4e-6j, 3.46e-5 + 3.38e-5j,
          5.0e-7 + 2.452e-4j, -1.3813e-3 + 1.3811e-3j, -6.25001e-2 - 1.0e-7j, 0.7071068 + 0.7071068j]
    cn = cc[13]

    def horner(coefficients, d):
        value = 0j
        for c in coefficients:
            value = value * d + c
        return value

    def th(d):
        return horner([cc[0], cc[1], cc[2], cc[3], cc[4], cc[5]], d) * d + cc[6]

    def ph(d):
        return horner([cc[7], cc[8], cc[9], cc[10], cc[11], cc[12]], d) * d + cc[13]

    x = math.sqrt(tpcmu * sigl) * rolam
    if x > 110.0:
        return 1j * math.sqrt(cmotp / sigl) * complex(0.70710678, -0.70710678) / rolam
    if x > 8.0:
        f = math.sqrt(math.pi / 2 / x) * np.exp(-cn * x + th(-8.0 / x))
        g = np.exp(cn * x + th(8.0 / x)) / math.sqrt(2 * math.pi * x)
        br2 = 1j * f / math.pi
        br1 = g + br2
        br2 = g * ph(8.0 / x) - br2 * ph(-8.0 / x)
        return complex(1j * math.sqrt(cmotp / sigl) * br1 / br2 / rolam)
    y = (x / 8.0) ** 2
    s = y * y
    ber = ((((((-9.01e-6 * s + 1.22552e-3) * s - 0.08349609) * s + 2.6419140) * s - 32.363456) * s
            + 113.77778) * s - 64.0) * s + 1.0
    bei = ((((((1.1346e-4 * s - 0.01103667) * s + 0.52185615) * s - 10.567658) * s + 72.817777) * s
            - 113.77778) * s + 16.0) * y
    br1 = complex(ber, bei)
    ber = (((((((-3.94e-6 * s + 4.5957e-4) * s - 0.02609253) * s + 0.66047849) * s - 6.0681481) * s
             + 14.222222) * s - 4.0) * y) * x
    bei = ((((((4.609e-5 * s - 3.79386e-3) * s + 0.14677204) * s - 2.3116751) * s + 11.377778) * s
            - 10.666667) * s + 0.5) * x
    return 1j * math.sqrt(cmotp / sigl) * br1 / complex(ber, bei) / rolam


def segment_resistance(kind: int, f1: float, f2: float, f3: float, length: float, radius: float, f_mhz: float) -> float:
    """Resistance (ohm) that an LD card of type ``kind`` puts on one segment; only this part dissipates power.

    Series R, L, C and the fixed impedance contribute their resistance; a parallel network is supported when it
    is a pure resistance. Anything else is refused rather than guessed.
    """
    if kind in (0, 2, 4):  # series per segment, series per metre, fixed impedance
        return f1 * (length if kind == 2 else 1.0)
    if kind in (1, 3) and abs(f2) < 1e-20 and abs(f3) < 1e-20:  # parallel, pure resistance
        return f1 / length if kind == 3 else f1
    if kind == 5:  # wire conductivity: skin-effect resistance of the segment
        wavelength = C_NEC / f_mhz
        return (zint(f1 * wavelength, radius / wavelength) * length / wavelength).real
    raise ValueError(f"LD type {kind} with these values is not supported by the PyNEC engine")


GEOMETRY_REFUSED = ("the NEC-2 solver refused the geometry: look for wires or cable stretches that overlap, cross "
                    "without a common end, or go into the ground")
REFUSED_EXIT = 3


def build_and_run(deck: str) -> NecResult:
    """Translate the deck into PyNEC calls, solve, and collect the results."""
    from PyNEC import nec_context

    context = nec_context()
    geometry = context.get_geometry()
    wires: list[tuple[int, int, np.ndarray, np.ndarray, float]] = []
    loads: list[tuple[int, int, int, int, float, float, float]] = []
    f_mhz = None
    after_geometry = False
    pattern_args = None
    for raw in deck.splitlines():
        parts = raw.split()
        if not parts:
            continue
        card, values = parts[0].upper(), parts[1:]
        if card in ("CM", "CE"):
            continue
        numbers = [float(v) for v in values]
        ints = [int(v) for v in numbers]
        if card == "GW":
            geometry.wire(ints[0], ints[1], *numbers[2:8], numbers[8], 1.0, 1.0)
            wires.append((ints[0], ints[1], np.array(numbers[2:5]), np.array(numbers[5:8]), numbers[8]))
        elif card == "GE":
            try:
                context.geometry_complete(ints[0] if ints else 0)
            except RuntimeError as error:  # nec2++ does not say which wire it dislikes
                raise EngineError(GEOMETRY_REFUSED) from error
            after_geometry = True
        elif card == "GN":
            padded = numbers + [0.0] * (8 - len(numbers))
            context.gn_card(ints[0], ints[1] if len(ints) > 1 else 0, padded[4], padded[5], padded[6], padded[7],
                            0.0, 0.0)
        elif card == "LD":
            first = ints[2] if len(ints) > 2 else 0
            last = ints[3] if len(ints) > 3 else 0
            f = (numbers[4:7] + [0.0, 0.0, 0.0])[:3]
            loads.append((ints[0], ints[1], first, last, *f))
            context.ld_card(ints[0], ints[1], first, last, *f)
        elif card == "EK":
            context.set_extended_thin_wire_kernel(True)
        elif card == "EX":
            context.ex_card(ints[0], ints[1], ints[2], ints[3], numbers[4], numbers[5], 0.0, 0.0, 0.0, 0.0)
        elif card == "TL":
            context.tl_card(ints[0], ints[1], ints[2], ints[3], *numbers[4:10])
        elif card == "FR":
            f_mhz = numbers[4]
            context.fr_card(ints[0], max(ints[1], 1), numbers[4], numbers[5] if len(numbers) > 5 else 0.0)
        elif card == "RP":
            xnda = f"{ints[3]:04d}"
            pattern_args = (ints[0], ints[1], ints[2], int(xnda[0]), int(xnda[1]), int(xnda[2]), int(xnda[3]),
                            *(numbers[4:8] + [0.0] * (4 - len(numbers[4:8]))), 0.0, 0.0)
            context.rp_card(*pattern_args)
        elif card == "XQ":
            context.xq_card(0)
        elif card == "EN":
            break
        else:
            raise ValueError(f"deck card {card} is not supported by the PyNEC engine")
    if f_mhz is None or not after_geometry:
        raise ValueError("the deck has no FR or GE card")

    inputs = context.get_input_parameters(0)
    impedances, powers = np.atleast_1d(inputs.get_impedance()), np.atleast_1d(inputs.get_power())
    currents_object = context.get_structure_currents(0)
    currents = np.asarray(currents_object.get_current(), dtype=complex)
    tags = np.asarray(currents_object.get_current_segment_tag(), dtype=int)
    lengths = np.asarray(currents_object.get_current_segment_length(), dtype=float) * (C_NEC / f_mhz)  # given in wavelengths
    pattern = np.empty((0, 5))
    if pattern_args is not None:
        radiation = context.get_radiation_pattern(0)
        theta = np.asarray(radiation.get_theta_angles(), dtype=float)
        phi = np.asarray(radiation.get_phi_angles(), dtype=float)
        vertical = np.asarray(radiation.get_gain_vert(), dtype=float)
        horizontal = np.asarray(radiation.get_gain_horiz(), dtype=float)
        total = np.asarray(radiation.get_gain_tot(), dtype=float)
        shape = (len(theta), len(phi))
        grids = [np.reshape(g, shape[::-1]).T for g in (vertical, horizontal, total)]  # stored azimuth by azimuth
        # nec2++ lists the angles of one azimuth, then the next.
        rows = [(theta[i], phi[j], *(g[i, j] for g in grids)) for j in range(len(phi)) for i in range(len(theta))]
        pattern = np.array(rows)

    radius_of = {tag: radius for tag, _, _, _, radius in wires}
    loss = structure_loss(loads, tags, lengths, currents, radius_of, f_mhz)
    return NecResult(complex(impedances[0]), float(np.sum(powers)), loss, currents, pattern)


def structure_loss(loads, tags, lengths, currents, radius_of, f_mhz) -> float:
    """Power dissipated in all loaded segments (W at the NEC excitation); currents are peak values."""
    if not loads:
        return 0.0
    resistance = np.zeros(len(currents))
    index_in_tag = np.zeros(len(currents), dtype=int)
    counters: dict[int, int] = {}
    for i, tag in enumerate(tags):
        counters[tag] = counters.get(tag, 0) + 1
        index_in_tag[i] = counters[tag]
    for kind, tag, first, last, f1, f2, f3 in loads:
        for i in range(len(currents)):
            if tag == 0:
                chosen = (first == 0 and last == 0) or first <= i + 1 <= (last or first)
            else:
                chosen = tags[i] == tag and (first == 0 or first <= index_in_tag[i] <= (last or first))
            if chosen:
                resistance[i] += segment_resistance(kind, f1, f2, f3, float(lengths[i]), radius_of[int(tags[i])], f_mhz)
    return float(np.sum(0.5 * np.abs(currents) ** 2 * resistance))


def main(argv: list[str]) -> int:
    """Worker entry point: ``python -m bowsim.core_em.pynec_engine deck.nec result.npz``."""
    try:
        result = build_and_run(Path(argv[0]).read_text(encoding="ascii"))
    except EngineError as error:
        print(error, file=sys.stderr)
        return REFUSED_EXIT
    np.savez(argv[1], impedance=result.impedance, power=result.input_power_w, loss=result.structure_loss_w,
             currents=result.currents, pattern=result.pattern)
    return 0


WORKER_FLAG = "--pynec-worker"


def worker_command() -> list[str]:
    """How to start this module in a process of its own; a packaged program calls itself (see packaging/entry.py)."""
    if paths.FROZEN:
        return [sys.executable, WORKER_FLAG]
    return [sys.executable, "-I", "-m", "bowsim.core_em.pynec_engine"]


class PyNecEngine(NecEngine):
    """Same interface as the external-program engine, solving with PyNEC in a worker process."""

    executable = "pynec"  # the solver name passed between processes

    def __init__(self, timeout_s: float = 600.0) -> None:
        self.timeout_s = timeout_s
        self.cancel = threading.Event()

    def run(self, deck: str) -> NecResult:
        with tempfile.TemporaryDirectory(prefix="bowsim-") as directory:
            source, output, log = Path(directory, "model.nec"), Path(directory, "result.npz"), Path(directory, "log.txt")
            source.write_text(deck, encoding="ascii")
            with log.open("w") as stderr:
                proc = subprocess.Popen([*worker_command(), str(source), str(output)], stdout=stderr, stderr=stderr,
                                        cwd=directory)
                wait_for(proc, self.cancel, self.timeout_s)
            if proc.returncode == REFUSED_EXIT:
                raise EngineError(GEOMETRY_REFUSED)
            if proc.returncode != 0 or not output.exists():
                raise EngineError(f"PyNEC failed (exit {proc.returncode}): {log.read_text(errors='replace').strip()[-800:]}")
            with np.load(output) as data:
                return NecResult(complex(data["impedance"]), float(data["power"]), float(data["loss"]),
                                 data["currents"], data["pattern"])


class InlineEngine(PyNecEngine):
    """PyNEC in the calling process: three times faster than a worker per run, for the tuning loops that run inside a
    worker process of their own already. A crash of the solver takes that process down with it."""

    executable = "pynec-inline"

    def run(self, deck: str) -> NecResult:
        return build_and_run(deck)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
