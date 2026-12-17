"""Solver-independent wire model: what the mesher produces and the engine consumes."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class Wire:
    start: tuple[float, float, float]
    end: tuple[float, float, float]
    radius: float
    segments: int
    role: str  # antenna, feed, shield, ground, or object id
    source: str = ""  # conductor or object id


@dataclass
class Load:
    """NEC LD card. kind 2: distributed (R/m, L/m, C/m); 4: lumped R + jX; 5: conductivity."""

    kind: int
    wire: int  # 0-based index in WireModel.wires
    first: int  # 1-based segment within the wire
    last: int
    values: tuple[float, float, float]
    label: str


@dataclass
class Line:
    """NEC TL card between two segments, given as (wire index, segment)."""

    a: tuple[int, int]
    b: tuple[int, int]
    z0: float  # negative: crossed line
    length: float  # electrical length in metres
    y_b: float = 0.0  # shunt conductance at end b (large = short circuit)


@dataclass
class WireModel:
    wires: list[Wire] = field(default_factory=list)
    loads: list[Load] = field(default_factory=list)
    source: tuple[int, int] = (0, 1)  # wire index, segment
    lines: list[Line] = field(default_factory=list)
    sources: list[tuple[int, int, complex]] = field(default_factory=list)  # extra excitations
    included: list[dict[str, str]] = field(default_factory=list)
    excluded: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)

    def add(self, start, end, radius: float, segments: int, role: str, source: str = "") -> int:
        self.wires.append(Wire(tuple(map(float, start)), tuple(map(float, end)), float(radius),
                               int(segments), role, source))
        return len(self.wires) - 1

    def note(self, message: str, assumption: bool = False) -> None:
        target = self.assumptions if assumption else self.warnings
        if message not in target:
            target.append(message)

    @property
    def segment_count(self) -> int:
        return sum(w.segments for w in self.wires)

    def segment_arrays(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """(starts, ends, radii, node ids (N, 2), wire index) for all segments, contiguous."""
        starts, ends, radii, owner = [], [], [], []
        for i, w in enumerate(self.wires):
            pts = np.linspace(w.start, w.end, w.segments + 1)
            starts.append(pts[:-1])
            ends.append(pts[1:])
            radii += [w.radius] * w.segments
            owner += [i] * w.segments
        s, e = np.ascontiguousarray(np.vstack(starts)), np.ascontiguousarray(np.vstack(ends))
        _, ids = np.unique(np.round(np.vstack((s, e)), 4), axis=0, return_inverse=True)
        nodes = ids.reshape(2, -1).T.copy()
        return s, e, np.array(radii), nodes, np.array(owner)
