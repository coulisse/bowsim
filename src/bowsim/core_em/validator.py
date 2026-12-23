"""Pre-simulation checks (FR-05.1, FR-08.6).

Limits follow the NEC-2 User's Guide (Burke and Poggio), Part III, section "Structure modelling
guidelines": segment length between 0.001 and 0.1 wavelength, segment length / radius above 8
(above 2 only with the extended kernel), 2*pi*a/lambda much smaller than 1.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import pi

import numpy as np

from bowsim.antenna.mechanics import analyse
from bowsim.core_em.geometry import close_pairs, segment_distance
from bowsim.core_em.mesher import mesh, wavelength
from bowsim.core_em.model import WireModel
from bowsim.schema.models import Project

MAX_SEGMENTS = 11000


@dataclass
class Issue:
    level: str  # error or warning
    code: str
    message: str
    item: str = ""


def tightest_junction(model: WireModel) -> tuple[float, str] | None:
    """The smallest angle (degrees) between two different wires that share an end, and which wires they are."""
    starts, ends, _, nodes, owner = model.segment_arrays()
    lengths = np.linalg.norm(ends - starts, axis=1)
    incident: dict[int, list[tuple[int, np.ndarray]]] = {}
    for k, (n0, n1) in enumerate(nodes):
        d = (ends[k] - starts[k]) / lengths[k]
        incident.setdefault(n0, []).append((k, d))
        incident.setdefault(n1, []).append((k, -d))
    best = None
    for members in incident.values():
        for x, (i, di) in enumerate(members):
            for j, dj in members[x + 1:]:
                if owner[i] == owner[j]:
                    continue
                angle = float(np.degrees(np.arccos(np.clip(di @ dj, -1.0, 1.0))))
                if best is None or angle < best[0]:
                    best = (angle, f"{model.wires[owner[i]].source} and {model.wires[owner[j]].source}")
    return best


def check_model(model: WireModel, f_mhz: float, ground: bool = True) -> list[Issue]:
    lam = wavelength(f_mhz)
    issues: dict[tuple[str, str], Issue] = {}

    def add(level: str, code: str, item: str, message: str) -> None:
        issues.setdefault((code, item), Issue(level, code, message, item))

    for w in model.wires:
        name = w.source or w.role
        length = float(np.linalg.norm(np.subtract(w.end, w.start))) / w.segments
        if length > 0.1 * lam * 1.0001:
            add("error", "segment_long", name, f"{name}: segment {length:.2f} m exceeds lambda/10")
        if length < 0.001 * lam:
            add("error", "segment_short", name, f"{name}: segment {length * 1000:.1f} mm is below 0.001 lambda")
        if length / w.radius < 2:
            add("error", "segment_radius", name, f"{name}: segment length / radius {length / w.radius:.1f} is below 2")
        elif length / w.radius < 8:
            add("warning", "segment_radius", name, f"{name}: segment length / radius {length / w.radius:.1f} is below 8")
        if 2 * pi * w.radius / lam > 0.1:
            add("warning", "thick_wire", name, f"{name}: radius is too large for the thin-wire kernel")
        if ground and min(w.start[2], w.end[2]) <= w.radius:
            add("error", "ground", name, f"{name}: wire touches or goes below ground")
        elif ground and min(w.start[2], w.end[2]) < 0.001 * lam * 0.999:
            add("warning", "ground_low", name, f"{name}: wire is closer to ground than 0.001 lambda")

    total = model.segment_count
    if total > MAX_SEGMENTS:
        add("error", "too_large", "model", f"{total} segments exceed the limit of {MAX_SEGMENTS}")
        return list(issues.values())

    starts, ends, radii, nodes, owner = model.segment_arrays()
    lengths = np.linalg.norm(ends - starts, axis=1)
    # Segments of wires that meet at a junction are exempt, not only the two touching segments.
    offsets = np.cumsum([0] + [w.segments for w in model.wires])
    ends_of_wires = np.column_stack((nodes[offsets[:-1], 0], nodes[offsets[1:] - 1, 1]))
    for i, j in close_pairs(starts, ends, radii, ends_of_wires[owner], 3.0):
        a, b = model.wires[owner[i]], model.wires[owner[j]]
        involved = {a.role, b.role} & {"antenna", "feed", "shield"}
        item = f"{a.source}|{b.source}"
        # NEC refuses wires whose axes lie inside each other's radius, whatever they belong to.
        overlap = segment_distance(starts[i], ends[i], starts[j], ends[j]) < max(radii[i], radii[j])
        if overlap:
            add("error", "overlap", item, f"{a.source} and {b.source} overlap (their axes are inside each "
                "other's wire radius): move or remove one of them")
            continue
        add("error" if involved else "warning", "collision", item,
            f"{a.source} and {b.source}: axes closer than 3 radii away from a junction")

    # Acute junctions and length mismatch next to the source.
    incident: dict[int, list[tuple[int, np.ndarray]]] = {}
    for k, (n0, n1) in enumerate(nodes):
        d = (ends[k] - starts[k]) / lengths[k]
        incident.setdefault(n0, []).append((k, d))
        incident.setdefault(n1, []).append((k, -d))
    for members in incident.values():
        for x, (i, di) in enumerate(members):
            for j, dj in members[x + 1:]:
                if float(di @ dj) > np.cos(np.radians(15)):
                    a, b = model.wires[owner[i]].source, model.wires[owner[j]].source
                    item = f"{a}|{b}"
                    # The overlap check above skips wires with a common end: here one folds back along the other.
                    aside = float(np.linalg.norm(np.cross(di, dj))) * min(lengths[i], lengths[j])
                    if owner[i] != owner[j] and aside < max(radii[i], radii[j]):
                        add("error", "overlap", item, f"{a} and {b} run along each other from a common point: "
                            "remove the part that goes back over the same line")
                        continue
                    add("warning", "acute_angle", item, f"{item}: junction angle below 15 degrees")
    source = int(np.flatnonzero(owner == model.source[0])[model.source[1] - 1])
    feed_wire = np.flatnonzero(owner == model.source[0])
    if len(incident[nodes[feed_wire[0], 0]]) < 2:
        add("error", "no_return", "feed", "the return terminal of the source has nothing connected: add a coax "
            "cable, a counterpoise or a second arm")
    for n in nodes[source]:
        for k, _ in incident[n]:
            if k != source and not 0.5 <= lengths[k] / lengths[source] <= 2.0:
                add("warning", "source_neighbour", model.wires[owner[k]].source,
                    "segments next to the source differ in length by more than a factor of 2")
    return list(issues.values())


def check_project(project: Project, f_mhz: float, preset: str | None = None) -> list[Issue]:
    """Full report: geometry, constraints, mechanics and NEC modelling rules."""
    issues = check_model(mesh(project, f_mhz, preset), f_mhz)
    anchors = {a.id: a for a in project.constraints.anchors}
    antenna = project.antenna
    for node in antenna.nodes:
        if node.anchor_id is None:
            continue
        anchor = anchors.get(node.anchor_id)
        if anchor is None:
            issues.append(Issue("error", "anchor", f"node '{node.id}': unknown anchor '{node.anchor_id}'", node.id))
        elif node.mast_add_m > anchor.max_mast_add_m + 1e-9:
            issues.append(Issue("error", "mast", f"node '{node.id}': mast of {node.mast_add_m:g} m exceeds "
                                f"{anchor.max_mast_add_m:g} m", node.id))
    feed = next(c for c in antenna.conductors if c.id == antenna.feed.conductor_id)
    end = feed.from_ if antenna.feed.position_norm < 0.5 else feed.to
    node = next(n for n in antenna.nodes if n.id == end)
    if antenna.feed.position_norm in (0.0, 1.0) and node.anchor_id in anchors \
            and not anchors[node.anchor_id].allow_feedpoint:
        issues.append(Issue("error", "feed_anchor", f"anchor '{node.anchor_id}' does not allow a feedpoint", node.id))

    pos = {n.id: np.array(n.xyz, float) for n in antenna.nodes}
    for box in project.constraints.forbidden_boxes_3d:
        low, high = np.array(box.min_xyz), np.array(box.max_xyz)
        for c in antenna.conductors:
            pts = np.linspace(pos[c.from_], pos[c.to], 400)
            if np.any(np.all((pts >= low) & (pts <= high), axis=1)):
                issues.append(Issue("error", "forbidden", f"wire '{c.id}' enters forbidden volume '{box.id}'", c.id))
    issues += [Issue("warning", "mechanics", w) for w in analyse(project).warnings]
    return issues
