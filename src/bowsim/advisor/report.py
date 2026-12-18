"""Build sheet of a candidate: what to cut, where to put it and what to expect."""

from __future__ import annotations

import itertools
from math import sqrt

import numpy as np

from bowsim.advisor.placement import roof_height, support_error
from bowsim.advisor.search import FAMILIES, Candidate
from bowsim.antenna.mechanics import cut_length
from bowsim.schema.models import Project


def build_sheet(project: Project, c: Candidate) -> str:
    a = c.antenna
    nodes = {n.id: np.array(n.xyz, float) for n in a.nodes}
    lines = [f"{FAMILIES[c.family]}  (score {c.score:.1f})", "",
             "Positions are in metres East and North of the station point, height above ground.", ""]
    for name, p in nodes.items():
        roof = roof_height(project, p[0], p[1])
        how = "" if support_error(project, p) > 0 else (f", on the roof ({p[2] - roof:.1f} m above it)" if roof
                                                        else ", on a support")
        lines.append(f"  point {name}: E {p[0]:.1f}, N {p[1]:.1f}, height {p[2]:.1f}{how}")
    lines += ["", "Wires (cut length includes sag; add your own allowance for knots and trimming):"]
    for w in a.conductors:
        lines.append(f"  {w.id}: {cut_length(w, nodes[w.from_], nodes[w.to]):.2f} m from {w.from_} to {w.to}, "
                     f"{w.diameter_mm:g} mm {w.material}")
    transformer = a.feed.transformer
    cable = sum(float(np.linalg.norm(np.subtract(q, p))) for p, q in itertools.pairwise(c.coax.path_xyz))
    lines += ["", f"Feed: {'no transformer' if transformer.type == 'none' else f'{transformer.ratio:g}:1 {transformer.type}'}",
              f"Coax: {c.coax.type}, about {cable:.1f} m from the shack", "",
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
    lines += ["", "Limits: band centres only; transformer and unun losses are not modelled; no choke, coils or traps;",
              "mechanical loads on supports are not checked. Verify the chosen antenna with a full simulation.",
              *[f"Warning: {w}" for w in c.warnings]]
    return "\n".join(lines)
