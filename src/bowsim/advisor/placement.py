"""Where an antenna may be built: property boundary, installation zones, anchors and obstructions.

Every measure returns metres of violation (0 when the rule is met), so that a search can walk
towards feasible designs.
"""

from __future__ import annotations

import itertools
from math import pi

import numpy as np

from bowsim.antenna.mechanics import wire_points
from bowsim.core_em.mesher import MAX_GRID_SPACING
from bowsim.schema.footprint import contains
from bowsim.schema.models import Antenna, Project

ANCHOR_REACH_M = 1.0  # a node this close to an anchor point hangs from it
# NEC needs three radii between wire axes, and the widest building grid has radius spacing / (2 pi).
WALL_CLEARANCE_M = ROOF_CLEARANCE_M = round(3 * MAX_GRID_SPACING / (2 * pi) + 0.05, 2)
MAST_FOOT_M = 0.1
UNSUPPORTED = 100.0


def distances_to_outline(poly, xy: np.ndarray) -> np.ndarray:
    """Plan distance from each point (N, 2) to the sides of a polygon."""
    p = np.array(poly, float)
    d = np.roll(p, -1, axis=0) - p
    rel = xy[:, None, :] - p[None, :, :]
    t = np.clip((rel * d).sum(axis=2) / np.maximum((d * d).sum(axis=1), 1e-12), 0, 1)
    return np.linalg.norm(t[:, :, None] * d - rel, axis=2).min(axis=1)


def inside(poly, xy: np.ndarray) -> np.ndarray:
    """``contains`` for many points at once."""
    p = np.array(poly, float)
    q = np.roll(p, -1, axis=0)
    x, y = xy[:, 0:1], xy[:, 1:2]
    crosses = (p[:, 1] > y) != (q[:, 1] > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        at = p[:, 0] + (y - p[:, 1]) / (q[:, 1] - p[:, 1]) * (q[:, 0] - p[:, 0])
    return (np.sum(crosses & (x < at), axis=1) % 2).astype(bool)


def distance_to_outline(poly, x: float, y: float) -> float:
    return float(distances_to_outline(poly, np.array([[x, y]], float))[0])


def roof_height(project: Project, x: float, y: float) -> float:
    """Top of the building under a point, 0 in the open."""
    return max((max(b.eave_height_m, b.roof.ridge_height_m or 0.0) for b in project.environment.buildings
                if contains(b.footprint_xy, x, y)), default=0.0)


def support_error(project: Project, p: np.ndarray) -> float:
    """How far a point is from something that can hold it: an anchor, or a mast in a zone."""
    x, y, z = (float(v) for v in p)
    best = np.inf
    for a in project.constraints.anchors:
        plan = float(np.hypot(x - a.xyz[0], y - a.xyz[1]))
        high = max(0.0, z - a.xyz[2] - a.max_mast_add_m)
        best = min(best, max(0.0, plan - ANCHOR_REACH_M) + high)
    foot = roof_height(project, x, y)
    for zone in project.constraints.zones:
        outside = 0.0 if contains(zone.points_xy, x, y) else distance_to_outline(zone.points_xy, x, y)
        high = max(0.0, z - zone.max_height_m) + max(0.0, (foot + ROOF_CLEARANCE_M if foot else MAST_FOOT_M) - z)
        best = min(best, outside + high)
    return best


def boundary_error(project: Project, points: np.ndarray) -> float:
    """How far the worst of the points (N, 3) is outside the property."""
    boundary = project.constraints.boundary_xy
    if not boundary:
        return 0.0
    out = points[~inside(boundary, points[:, :2]), :2]
    return float(distances_to_outline(boundary, out).max()) if len(out) else 0.0


def obstruction_error(project: Project, points: np.ndarray) -> float:
    """Deepest penetration of the points into a building (with clearance) or a forbidden volume."""
    error = 0.0
    low, high = points.min(axis=0), points.max(axis=0)
    for b in project.environment.buildings:
        top = max(b.eave_height_m, b.roof.ridge_height_m or 0.0) + ROOF_CLEARANCE_M
        corners = np.array(b.footprint_xy)
        if (low[2] >= top or np.any(corners.max(axis=0) + WALL_CLEARANCE_M < low[:2])
                or np.any(corners.min(axis=0) - WALL_CLEARANCE_M > high[:2])):
            continue
        under = points[points[:, 2] < top]
        if not len(under):
            continue
        near = distances_to_outline(b.footprint_xy, under[:, :2])
        within = inside(b.footprint_xy, under[:, :2])
        depth = np.where(within, np.minimum(top - under[:, 2], near + WALL_CLEARANCE_M),
                         np.where(near < WALL_CLEARANCE_M,
                                  np.minimum(top - under[:, 2], WALL_CLEARANCE_M - near), 0.0))
        error = max(error, float(depth.max()))
    for box in project.constraints.forbidden_boxes_3d:
        depth = np.minimum(points - box.min_xyz, np.array(box.max_xyz) - points).min(axis=1)
        error = max(error, float(depth.max()))
    return error


VERTICALS = ("vertical_radials", "ground_plane", "hat_vertical", "trap_vertical", "loaded_vertical",
             "multitrap_vertical", "bobtail", "inverted_l", "t_vertical", "ef_vertical", "fan_vertical", "stub_vertical", "linear_vertical",
             "terminated_vertical")
MAST_NODE = {"directional": "driven_c", "moxon": "driven_c", "hexbeam": "driven_c", "cobweb": "feed",
             "vertical_dipole": "feed", "multiband_yagi": "driven_c", "x_beam": "driven_c"}


def supported_nodes(antenna: Antenna, nodes: set[str]) -> set[str]:
    """The points that must be held up by something: radial ends are tied off with cord, a beam sits on one mast
    and a sloper hangs from its upper end only."""
    if antenna.family in MAST_NODE:
        return {MAST_NODE[antenna.family]}
    if "reflector_feed" in nodes:  # loops of an array share one mast
        return {"feed"}
    if antenna.family == "sloper":
        return {"a"}
    if antenna.family == "hat_dipole":  # the hat wires hang from the ends of the arms
        return {n for n in nodes if not n.startswith("hat")}
    if antenna.family in VERTICALS:
        return {n for n in nodes if not (n.startswith(("r", "hat", "tip")) or n == "top")}
    return {n for n in nodes if not n.startswith("hat")}  # the ends of hats hang from the arms


def violation(project: Project, antenna: Antenna, min_height_m: float) -> float:
    """Total metres by which an antenna breaks the installation rules.

    Wires are only examined once every support is in an allowed place: a design with unsupported
    points returns that distance plus ``UNSUPPORTED``, which keeps the search cheap and ordered.
    """
    nodes = {n.id: np.array(n.xyz, float) for n in antenna.nodes}
    vertical = antenna.family in VERTICALS
    supported = supported_nodes(antenna, set(nodes))
    total = sum(support_error(project, nodes[n]) for n in supported)
    if total > 0:
        return float(total + UNSUPPORTED)
    if "top" in nodes and (vertical or antenna.family == "vertical_dipole"):
        # the radiator stands on the feed mast: its top must be inside the property and not above the allowed height
        total += boundary_error(project, nodes["top"][None, :]) + support_error(project, nodes["top"])
    lowest = 0.5 if vertical else min_height_m
    for c in antenna.conductors:
        length = float(np.linalg.norm(nodes[c.to] - nodes[c.from_]))
        pieces = max(4, int(length))
        points = np.asarray(wire_points(c, nodes[c.from_], nodes[c.to], pieces))
        samples = np.vstack([np.linspace(a, b, 3) for a, b in itertools.pairwise(points)])
        total += max(0.0, lowest - float(samples[:, 2].min()))
        total += boundary_error(project, samples)
        total += obstruction_error(project, samples)
    return float(total)
