"""Build sheet of a candidate: what to cut, where to put it and what to expect."""

from __future__ import annotations

import itertools
from math import pi, sqrt

import numpy as np

from bowsim import units
from bowsim.advisor.placement import roof_height, support_error
from bowsim.advisor.search import FAMILIES, Candidate
from bowsim.antenna.mechanics import cut_length
from bowsim.schema.models import LumpedLoad, Project


def describe(load: LumpedLoad) -> str:
    if load.per_band:
        unit = "uH" if load.type == "coil" else "pF"
        values = ", ".join(f"{band} m: {value:g} {unit}" for band, value in sorted(load.per_band.items(), reverse=True))
        return f"{values}, Q {load.q_factor:g}"
    if load.type == "coil":
        return f"{load.l_uh:g} uH, Q {load.q_factor:g}"
    if load.type == "capacitor":
        return f"{load.c_pf:g} pF, Q {load.q_factor:g}"
    if load.type == "trap":
        f = 1e3 / (2 * pi * sqrt(load.l_uh * load.c_pf))  # L in uH and C in pF give MHz
        return f"{load.l_uh:g} uH in parallel with {load.c_pf:g} pF, Q {load.q_factor:g}, resonant at {f:.2f} MHz"
    return f"{load.r_ohm:g} ohm"


def _level_tail(c: Candidate) -> tuple[float, float] | None:
    """Length and height of a cable that arrives level at the feedpoint, as the search routes it for verticals."""
    path = [np.array(p, float) for p in c.coax.path_xyz]
    if len(path) < 3 or abs(path[-1][2] - path[-2][2]) > 1e-6 or path[-2][2] <= path[0][2] + 0.5:
        return None
    length = float(np.linalg.norm(path[-1] - path[-2]))
    return (length, float(path[-1][2])) if length >= 0.5 else None


def n(metres: float, decimals: int) -> str:
    """A length in the unit chosen in the settings, without the unit."""
    return f"{units.to_display(metres):.{decimals}f}"


def d(metres: float, decimals: int) -> str:
    return f"{n(metres, decimals)} {units.length_symbol()}"


def build_sheet(project: Project, c: Candidate) -> str:
    a = c.antenna
    tx = project.rf_station.tx_power_w
    nodes = {n.id: np.array(n.xyz, float) for n in a.nodes}
    lines = [f"{FAMILIES[c.family]}  (score {c.score:.1f})", "",
             f"Positions are in {units.UNITS[units.unit()]} East and North of the station point, height above ground.",
             ""]
    for name, p in nodes.items():
        roof = roof_height(project, p[0], p[1])
        how = "" if support_error(project, p) > 0 else (f", on the roof ({d(p[2] - roof, 1)} above it)" if roof
                                                        else ", on a support")
        lines.append(f"  point {name}: E {n(p[0], 1)}, N {n(p[1], 1)}, height {n(p[2], 1)}{how}")
    lines += ["", "Wires (cut length includes sag; add your own allowance for knots and trimming):"]
    for w in a.conductors:
        lines.append(f"  {w.id}: {d(cut_length(w, nodes[w.from_], nodes[w.to]), 2)} from {w.from_} to {w.to}, "
                     f"{units.mm_to_display(w.diameter_mm):.3g} {units.small_symbol()} {w.material}")
    if a.lumped_loads:
        lines += ["", "Components (the Q is an assumption set in the Advisor: use the figure of your parts):"]
        for load in a.lumped_loads:
            values = describe(load)
            lines.append(f"  {load.id} on {load.conductor_id} at {100 * load.position_norm:.0f} % of its length "
                         f"({load.type}): {values}")
            worst = [(b.band, b.stress[f"load:{load.id}"]) for b in c.bands if f"load:{load.id}" in b.stress]
            if worst:
                band, st = max(worst, key=lambda w: w[1]["voltage_v"])
                lines.append(f"      at {tx:g} W, worst on {band} m: {st['voltage_v']:.0f} V, {st['current_a']:.2f} A, "
                             f"{st['power_w']:.1f} W dissipated")
    transformer = a.feed.transformer
    cable = sum(float(np.linalg.norm(np.subtract(q, p))) for p, q in itertools.pairwise(c.coax.path_xyz))
    tail = _level_tail(c)
    if tail:
        lines += ["", f"Cable: the last {d(tail[0], 1)} run level at {d(tail[1], 1)} height, beside the antenna",
                  "instead of hanging beneath it. That stretch needs a support or messenger wire; it is not checked here."]
    lines += ["", f"Feed: {'no transformer' if transformer.type == 'none' else f'{transformer.ratio:g}:1 {transformer.type}'}",
              f"Coax: {c.coax.type}, about {d(cable, 1)} from the shack", "",
              "Band   MHz      SWR   DX 5-20 deg  NVIS 60-90 deg  radiated  coax current"]
    for b in c.bands:
        lines.append(f"{b.band:>3} m  {b.f_mhz:7.3f}  {b.swr:5.1f}  {b.gain_dx_dbi:6.1f} dBi    "
                     f"{b.gain_nvis_dbi:6.1f} dBi      {100 * b.efficiency:4.0f} %    {b.common_mode_a:5.2f} A")
    matched = sqrt(project.rf_station.tx_power_w / 50.0)
    noisy = [f"{b.band} m" for b in c.bands if b.common_mode_a > 0.3 * matched]
    if noisy:
        lines += ["", f"WARNING: strong current on the outside of the coax on {', '.join(noisy)}. The cable is part of",
                  "the antenna there: SWR and pattern depend on its route, and RF can come back into the shack.",
                  "Add a common-mode choke and simulate again before trusting these figures."]
    lines += ["", "Limits: band centres only; transformer and unun losses are not modelled; no choke;",
              "mechanical loads on supports are not checked. Verify the chosen antenna with a full simulation.",
              *[f"Warning: {w}" for w in c.warnings]]
    return "\n".join(lines)
