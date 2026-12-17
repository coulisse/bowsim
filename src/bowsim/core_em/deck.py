"""NEC-2 card deck writer and reader (NEC-2 User's Guide, Part III)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from bowsim.core_em.model import WireModel
from bowsim.schema.models import Antenna, Conductor, Feed, Ground, Node


@dataclass(frozen=True)
class PatternGrid:
    """Upper hemisphere when over ground (theta 0..90), full sphere in free space."""

    step_deg: float = 5.0

    def counts(self, full_sphere: bool) -> tuple[int, int]:
        return round((180 if full_sphere else 90) / self.step_deg) + 1, round(360 / self.step_deg)


def write_deck(model: WireModel, f_mhz: float, ground: Ground | str = "free",
               pattern: PatternGrid | None = PatternGrid(), comment: str = "BowSim") -> str:
    """``ground`` is a Ground (Sommerfeld-Norton), "perfect" or "free"."""
    lines = [f"CM {comment}", "CE"]
    for tag, w in enumerate(model.wires, 1):
        coords = " ".join(f"{v:.5f}" for v in (*w.start, *w.end))
        lines.append(f"GW {tag} {w.segments} {coords} {w.radius:.6g}")
    free = isinstance(ground, str) and ground == "free"
    lines.append("GE 0" if free else "GE 1")
    if isinstance(ground, Ground):
        lines.append(f"GN 2 0 0 0 {ground.eps_r:g} {ground.sigma_s_m:g}")
    elif ground == "perfect":
        lines.append("GN 1")
    for load in model.loads:
        tag = load.wire + 1
        if load.kind == 5:
            values = f"{load.values[0]:.6g}"
        else:
            values = " ".join(f"{v:.8g}" for v in load.values)
        lines.append(f"LD {load.kind} {tag} {load.first} {load.last} {values}")
    short = any(np.linalg.norm(np.subtract(w.end, w.start)) / w.segments < 8 * w.radius for w in model.wires)
    if short:
        lines.append("EK 0")  # extended thin-wire kernel
    wire, segment = model.source
    lines.append(f"EX 0 {wire + 1} {segment} 0 1.0 0.0")
    for w, s, v in model.sources:
        lines.append(f"EX 0 {w + 1} {s} 0 {v.real:.8g} {v.imag:.8g}")
    for t in model.lines:
        lines.append(f"TL {t.a[0] + 1} {t.a[1]} {t.b[0] + 1} {t.b[1]} {t.z0:g} {t.length:.6f} 0 0 {t.y_b:g} 0")
    lines.append(f"FR 0 1 0 0 {f_mhz:.6f} 0")
    if pattern:
        n_theta, n_phi = pattern.counts(free)
        lines.append(f"RP 0 {n_theta} {n_phi} 1000 0 0 {pattern.step_deg:g} {pattern.step_deg:g}")
    else:
        lines.append("XQ")
    lines.append("EN")
    return "\n".join(lines) + "\n"


def read_deck(text: str) -> tuple[Antenna, float | None, list[str]]:
    """Import wires and the source of a .nec file as an editable antenna.

    Returns (antenna, frequency in MHz or None, warnings). Loads, ground and transforms are not
    imported; every skipped card is reported.
    """
    wires: list[tuple[int, int, list[float]]] = []
    source, f_mhz, warnings = None, None, []
    for number, line in enumerate(text.splitlines(), 1):
        fields = line.replace(",", " ").split()
        if not fields:
            continue
        card = fields[0].upper()
        if card == "GW":
            values = [float(v) for v in fields[1:10]]
            if len(values) != 9 or values[8] <= 0:
                raise ValueError(f"line {number}: GW needs 9 values with a positive radius (GC tapers unsupported)")
            wires.append((int(values[0]), int(values[1]), values[2:]))
        elif card == "EX" and source is None:
            source = (int(fields[2]), int(fields[3]))
        elif card == "FR":
            f_mhz = float(fields[5])
        elif card not in ("CM", "CE", "GE", "EN", "XQ", "RP", "EK"):
            warnings.append(f"line {number}: {card} card was not imported")
    if not wires or source is None:
        raise ValueError("the file needs at least one GW card and one EX card")
    nodes: dict[tuple, str] = {}

    def node(p: list[float]) -> str:
        return nodes.setdefault(tuple(round(float(v), 5) for v in p), f"n{len(nodes) + 1}")

    conductors, feed = [], None
    for index, (tag, segments, v) in enumerate(wires, 1):
        name = f"w{index}"
        conductors.append(Conductor(id=name, **{"from": node(v[:3])}, to=node(v[3:6]), diameter_mm=v[6] * 2000))
        if tag == source[0] and feed is None:
            feed = Feed(conductor_id=name, position_norm=float(np.clip((source[1] - 0.5) / segments, 0, 1)))
    if feed is None:
        raise ValueError(f"EX refers to unknown tag {source[0]}")
    antenna = Antenna(nodes=[Node(id=i, xyz=p) for p, i in nodes.items()], conductors=conductors, feed=feed)
    return antenna, f_mhz, warnings
