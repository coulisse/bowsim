"""Plan-view geometry of building footprints: tests and editing operations on XY polygons."""

from __future__ import annotations

import itertools

import numpy as np

from bowsim.schema.models import Building, Feature

Polygon = list[tuple[float, float]]


def _points(poly) -> np.ndarray:
    return np.array(poly, float)


def _tuples(points: np.ndarray) -> Polygon:
    return [(round(float(x), 3), round(float(y), 3)) for x, y in points]


def _cross(a, b) -> float:
    return float(a[0] * b[1] - a[1] * b[0])


def signed_area(poly) -> float:
    p = _points(poly)
    return 0.5 * sum(_cross(a, b) for a, b in zip(p, np.roll(p, -1, axis=0), strict=True))


def contains(poly, x: float, y: float) -> bool:
    inside = False
    for (x0, y0), (x1, y1) in zip(poly, [*poly[1:], poly[0]], strict=True):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) / (y1 - y0) * (x1 - x0):
            inside = not inside
    return inside


def is_simple(poly) -> bool:
    """True for a polygon with area and without sides that cross or touch."""
    p = _points(poly)
    n = len(p)
    if n < 3 or abs(signed_area(poly)) < 0.1 or min(np.linalg.norm(p - np.roll(p, -1, axis=0), axis=1)) < 0.05:
        return False
    for i, j in itertools.combinations(range(n), 2):
        if j in (i + 1, i + n - 1):
            continue
        a, b, c, d = p[i], p[(i + 1) % n], p[j], p[(j + 1) % n]
        if (_cross(b - a, c - a) * _cross(b - a, d - a) <= 0 and _cross(d - c, a - c) * _cross(d - c, b - c) <= 0
                and np.all(np.minimum(a, b) <= np.maximum(c, d)) and np.all(np.minimum(c, d) <= np.maximum(a, b))):
            return False
    return True


def outward_normal(poly, side: int) -> np.ndarray:
    p = _points(poly)
    d = p[(side + 1) % len(p)] - p[side]
    normal = np.array([d[1], -d[0]]) / np.linalg.norm(d)
    return normal if signed_area(poly) > 0 else -normal


def push_side(poly, side: int, distance: float) -> Polygon:
    """Move one side along its outward normal."""
    p = _points(poly)
    shift = outward_normal(poly, side) * distance
    p[side] += shift
    p[(side + 1) % len(p)] += shift
    return _tuples(p)


def insert_corner(poly, side: int) -> Polygon:
    """A new corner in the middle of a side."""
    p = _points(poly)
    middle = (p[side] + p[(side + 1) % len(p)]) / 2
    return _tuples(np.insert(p, side + 1, middle, axis=0))


def remove_corner(poly, corner: int) -> Polygon:
    if len(poly) <= 3:
        raise ValueError("a building needs at least 3 corners")
    return [p for i, p in enumerate(poly) if i != corner]


def rectangle(x: float, y: float, width: float, depth: float, angle_deg: float = 0.0) -> Polygon:
    a = np.radians(angle_deg)
    u, v = np.array([np.cos(a), np.sin(a)]) * width / 2, np.array([-np.sin(a), np.cos(a)]) * depth / 2
    return _tuples(np.array([x, y]) + np.array([-u - v, u - v, u + v, -u + v]))


def bounding_rectangle(poly) -> Polygon:
    """Smallest rectangle containing the footprint (one of its sides is parallel to a side of the polygon)."""
    p = _points(poly)
    best = None
    for a, b in zip(p, np.roll(p, -1, axis=0), strict=True):
        u = (b - a) / np.linalg.norm(b - a)
        axes = np.array([u, [-u[1], u[0]]])
        local = p @ axes.T
        low, high = local.min(axis=0), local.max(axis=0)
        area = np.prod(high - low)
        if best is None or area < best[0]:
            corners = np.array([low, (high[0], low[1]), high, (low[0], high[1])])
            best = (area, corners @ axes)
    return _tuples(best[1])


def adjacent_body(poly, side: int, depth: float) -> Polygon:
    """A rectangle leaning against one side, outside the building."""
    p = _points(poly)
    a, b = p[side], p[(side + 1) % len(p)]
    out = outward_normal(poly, side) * depth
    return _tuples(np.array([a, b, b + out, a + out]))


def rotate(poly, angle_deg: float) -> Polygon:
    """Rotate counterclockwise about the mean of the corners."""
    p = _points(poly)
    a = np.radians(angle_deg)
    matrix = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    centre = p.mean(axis=0)
    return _tuples((p - centre) @ matrix.T + centre)


def attached_feature(kind: str, identifier: str, building: Building, side: int) -> Feature:
    """A balcony or window grille in the middle of one wall."""
    p = _points(building.footprint_xy)
    a, b = p[side], p[(side + 1) % len(p)]
    direction = (b - a) / np.linalg.norm(b - a)
    if np.dot([direction[1], -direction[0]], outward_normal(building.footprint_xy, side)) < 0:
        direction = -direction
    half = min(float(np.linalg.norm(b - a)), 3.0 if kind == "balcony" else 1.2) / 2
    middle = (a + b) / 2
    ends = _tuples(np.array([middle - direction * half, middle + direction * half]))
    upper = max(0.0, min(3.0, building.eave_height_m - 2.0))  # first floor if the wall is high enough
    if kind == "balcony":
        return Feature(id=identifier, type=kind, points_xy=ends, base_m=upper, height_m=1.0, depth_m=1.2,
                       concrete_slab=True, building_id=building.id)
    return Feature(id=identifier, type=kind, points_xy=ends, base_m=1.0, height_m=1.3, building_id=building.id)


def balcony_outline(feature: Feature) -> np.ndarray:
    """The four floor corners: wall end, wall end, outer, outer."""
    a, b = _points(feature.points_xy)
    d = (b - a) / np.linalg.norm(b - a)
    out = np.array([d[1], -d[0]]) * feature.depth_m
    return np.array([a, b, b + out, a + out])


def mark_house(buildings: list[Building]) -> bool:
    """Flag the building under the station (the origin) as the user's house. False if there is none.

    A house made of several bodies keeps all its flags when the station sits on one of them.
    """
    hits = [b for b in buildings if contains(b.footprint_xy, 0.0, 0.0)]
    if hits and not any(b.is_host for b in hits):
        for b in buildings:
            b.is_host = b is hits[0]
    return bool(hits)


PITCH_M = 2.0  # ridge above the eaves when a roof is first made pitched


def ensure_roof(building) -> None:
    """A pitched roof needs a ridge above the eaves: give it one when the type was just changed."""
    if building.roof.type != "flat" and (building.roof.ridge_height_m or 0) <= building.eave_height_m:
        building.roof.ridge_height_m = building.eave_height_m + PITCH_M


def nearest_on_outline(footprint: list[tuple[float, float]], point: tuple[float, float]) -> tuple[tuple[float, float], float]:
    """Closest point of a footprint's outline to ``point``, and the distance to it."""
    best, best_d = footprint[0], float("inf")
    px, py = point
    for (ax, ay), (bx, by) in zip(footprint, [*footprint[1:], footprint[0]], strict=True):
        dx, dy = bx - ax, by - ay
        t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
        cx, cy = ax + t * dx, ay + t * dy
        d = ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5
        if d < best_d:
            best, best_d = (cx, cy), d
    return (round(best[0], 3), round(best[1], 3)), best_d
