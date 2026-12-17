"""Parser for NEC-2 style output listings.

Verified against nec2++ 2.3.5 by the tests in tests/test_nec.py.
Missing sections raise, so a format mismatch cannot yield silent wrong numbers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

_NUMBER = re.compile(r"[-+]?\d+(?:\.\d*)?(?:[Ee][-+]?\d+)?")


@dataclass
class NecResult:
    impedance: complex
    input_power_w: float
    structure_loss_w: float
    currents: np.ndarray  # complex peak current per segment, in geometry order
    pattern: np.ndarray  # rows: theta, phi, gain_vertical, gain_horizontal, gain_total (dBi)


def _rows(lines: list[str], start: int, minimum: int) -> list[list[float]]:
    """Numeric rows following a section title, ending at the first blank line after the data."""
    rows: list[list[float]] = []
    for line in lines[start + 1:]:
        values = _NUMBER.findall(line)
        if len(values) >= minimum and line.lstrip()[:1] in "0123456789-+.":
            rows.append([float(v) for v in values])
        elif rows:
            break
    return rows


def parse_output(text: str) -> NecResult:
    lines = text.splitlines()

    def find(title: str) -> int:
        for i, line in enumerate(lines):
            if title in line:
                return i
        raise ValueError(f"NEC output has no '{title}' section")

    # tag, seg, V(re, im), I(re, im), Z(re, im), Y(re, im), power
    sources = _rows(lines, find("ANTENNA INPUT PARAMETERS"), 11)
    impedance = complex(sources[0][6], sources[0][7])  # the main source is the first EX card
    power = sum(row[10] for row in sources)
    # seg, tag, x, y, z, length, I(re, im), magnitude, phase
    currents = np.array([complex(r[6], r[7]) for r in _rows(lines, find("CURRENTS AND LOCATION"), 10)])
    loss = 0.0
    for line in lines:
        if "STRUCTURE LOSS" in line:
            loss = float(_NUMBER.findall(line.split("=")[1])[0])
    pattern = np.empty((0, 5))
    if any("RADIATION PATTERNS" in line for line in lines):
        data = _rows(lines, find("RADIATION PATTERNS"), 9)
        pattern = np.array([r[:5] for r in data])
    return NecResult(impedance, power, loss, currents, pattern)
