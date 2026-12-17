"""Static wire mechanics (FR-08.4).

Sag uses the parabolic approximation of the catenary, s = w*L**2 / (8*T), and arc length
L + 8*s**2 / (3*L) (W. T. Marshall / any statics text). Valid for sag much smaller than span
(below about 10 %). Wind, ice and wire elasticity are not modelled.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import pi

import numpy as np

from bowsim.schema.catalogues import DENSITY, INSULATION_DENSITY
from bowsim.schema.models import Conductor, Project

G = 9.80665
COIL_MASS_KG = 0.4  # assumed mass of a coil or trap
BALUN_MASS_KG = 0.5  # assumed mass of a balun or unun


def mass_per_metre(c: Conductor) -> float:
    a = c.diameter_mm / 2000.0
    mass = DENSITY[c.material] * pi * a * a  # solid section; tubes are overestimated
    if c.insulation:
        b = a + c.insulation.thickness_mm / 1000.0
        mass += INSULATION_DENSITY * pi * (b * b - a * a)
    return mass


def sag(c: Conductor, p0: np.ndarray, p1: np.ndarray) -> float:
    """Mid-span sag in metres; zero for rigid elements (no tension)."""
    if c.tension_n is None:
        return 0.0
    horizontal = float(np.hypot(*(p1 - p0)[:2]))
    return mass_per_metre(c) * G * horizontal**2 / (8.0 * c.tension_n)


def wire_points(c: Conductor, p0: np.ndarray, p1: np.ndarray, pieces: int) -> np.ndarray:
    """Points along the sagging wire, shape (pieces + 1, 3)."""
    t = np.linspace(0.0, 1.0, pieces + 1)
    pts = p0 + t[:, None] * (p1 - p0)
    pts[:, 2] -= 4.0 * sag(c, p0, p1) * t * (1.0 - t)
    return pts


def cut_length(c: Conductor, p0: np.ndarray, p1: np.ndarray) -> float:
    """Length to cut: arc length of the sagging wire (not the point-to-point distance)."""
    span = float(np.linalg.norm(p1 - p0))
    return span + (8.0 * sag(c, p0, p1) ** 2 / (3.0 * span) if span else 0.0)


@dataclass
class Mechanics:
    wires: dict[str, dict[str, float]] = field(default_factory=dict)
    anchor_loads_kg: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def analyse(project: Project) -> Mechanics:
    antenna = project.antenna
    nodes = {n.id: n for n in antenna.nodes}
    pos = {k: np.array(n.xyz, float) for k, n in nodes.items()}
    out = Mechanics()
    force: dict[str, np.ndarray] = {n.id: np.zeros(3) for n in antenna.nodes}
    for c in antenna.conductors:
        p0, p1 = pos[c.from_], pos[c.to]
        s = sag(c, p0, p1)
        length = cut_length(c, p0, p1)
        weight = mass_per_metre(c) * length * G
        out.wires[c.id] = {"span_m": float(np.linalg.norm(p1 - p0)), "sag_m": s,
                           "cut_length_m": length, "mass_kg": weight / G}
        horizontal = float(np.hypot(*(p1 - p0)[:2]))
        if s > 0.1 * horizontal > 0:
            out.warnings.append(f"wire '{c.id}': sag exceeds 10 % of the span, parabolic approximation is poor")
        unit = (p1 - p0) / np.linalg.norm(p1 - p0)
        tension = c.tension_n or 0.0
        for node, direction in ((c.from_, unit), (c.to, -unit)):
            force[node] += tension * direction + np.array([0.0, 0.0, -weight / 2.0])
    for load in antenna.lumped_loads:
        c = next(w for w in antenna.conductors if w.id == load.conductor_id)
        for node, share in ((c.from_, 1.0 - load.position_norm), (c.to, load.position_norm)):
            force[node][2] -= COIL_MASS_KG * G * share
    if antenna.feed.transformer.type != "none":
        c = next(w for w in antenna.conductors if w.id == antenna.feed.conductor_id)
        force[c.from_ if antenna.feed.position_norm < 0.5 else c.to][2] -= BALUN_MASS_KG * G
    anchors = {a.id: a for a in project.constraints.anchors}
    total: dict[str, np.ndarray] = {}
    for node in antenna.nodes:
        if node.anchor_id:
            total[node.anchor_id] = total.get(node.anchor_id, np.zeros(3)) + force[node.id]
    for anchor_id, f in total.items():
        load_kg = float(np.linalg.norm(f)) / G
        out.anchor_loads_kg[anchor_id] = load_kg
        if anchor_id in anchors and load_kg > anchors[anchor_id].max_load_kg:
            out.warnings.append(f"anchor '{anchor_id}': load {load_kg:.1f} kg exceeds the limit "
                                f"{anchors[anchor_id].max_load_kg:g} kg")
    if antenna.lumped_loads or antenna.feed.transformer.type != "none":
        out.warnings.append(f"masses assumed: coil/trap {COIL_MASS_KG} kg, balun/unun {BALUN_MASS_KG} kg")
    return out
