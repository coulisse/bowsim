"""Shape of gable and shed roofs on any footprint, shared by the 3D view and the mesher."""

from __future__ import annotations

from itertools import pairwise

import numpy as np

from bowsim.schema.models import Building


def ridge_base_deg(b: Building) -> float:
    return 0.0 if b.roof.ridge_axis == "X" else 90.0


def turn(angle: float) -> float:
    """An angle in [-180, 180)."""
    return (angle + 180.0) % 360.0 - 180.0


def ridge_along_walls(b: Building) -> float:
    """``ridge_angle_deg`` that lays the ridge along the longest wall; across it if it already lies along."""
    fp = np.array(b.footprint_xy, float)
    sides = np.roll(fp, -1, axis=0) - fp
    x, y = sides[int(np.linalg.norm(sides, axis=1).argmax())]
    angle = (np.degrees(np.arctan2(y, x)) - ridge_base_deg(b) + 90.0) % 180.0 - 90.0  # a ridge is a line
    if abs(angle - b.roof.ridge_angle_deg) < 0.1:
        angle = turn(angle + 90.0)
    return round(float(angle), 1)


def ridge_through(b: Building, p, q) -> dict:
    """The roof settings that put the ridge on the line from p to q; on a shed roof that is the high side."""
    p, q = np.asarray(p, float)[:2], np.asarray(q, float)[:2]
    dx, dy = q - p
    angle = turn(float(np.degrees(np.arctan2(dy, dx))) - ridge_base_deg(b))
    angle = (angle + 90.0) % 180.0 - 90.0  # a ridge is a line
    plain = b.model_copy(deep=True)
    plain.roof.ridge_angle_deg, plain.roof.ridge_offset_m, plain.roof.type = angle, 0.0, "gable"
    offset = float(PitchedRoof(plain).t((p + q) / 2)[0])
    if b.roof.type == "shed":
        return {"ridge_angle_deg": round(turn(angle + 180.0) if offset < 0 else angle, 1), "ridge_offset_m": 0.0}
    return {"ridge_angle_deg": round(angle, 1), "ridge_offset_m": round(offset, 2)}


class PitchedRoof:
    """The ridge runs along X or Y (``ridge_axis``), turned by ``ridge_angle_deg``, through the middle of the footprint,
    or ``ridge_offset_m`` beside it for a gable: each slope then reaches the eave on its own side.

    ``t`` is the horizontal distance from the middle of the footprint across the ridge.
    """

    def __init__(self, b: Building) -> None:
        fp = np.array(b.footprint_xy, float)
        self.eave, self.ridge = b.eave_height_m, b.roof.ridge_height_m
        angle = np.radians(ridge_base_deg(b) + b.roof.ridge_angle_deg)
        self.along = np.array([np.cos(angle), np.sin(angle)])
        self.across = np.array([-self.along[1], self.along[0]])
        frame = np.array([self.along, self.across])
        turned = fp @ frame.T
        self.centre = (turned.min(axis=0) + turned.max(axis=0)) / 2 @ frame
        self.shed = b.roof.type == "shed"
        if not self.shed:
            reach = np.abs(self.t(fp)).max()
            limit = max(reach - 0.1, 0.0)  # a ridge on the outline leaves no second slope
            self.centre = self.centre + self.across * np.clip(b.roof.ridge_offset_m, -limit, limit)
        t = self.t(fp)
        self.low, self.high = t.min(), t.max()

    def t(self, xy) -> np.ndarray:
        return (np.atleast_2d(xy) - self.centre) @ self.across

    def height(self, xy) -> np.ndarray:
        t = self.t(xy)
        if self.shed:
            rise = (t - self.low) / ((self.high - self.low) or 1.0)
        else:
            rise = 1 - np.where(t > 0, t / (self.high or 1.0), t / (self.low or -1.0))
        return self.eave + (self.ridge - self.eave) * rise


def _inside(p: np.ndarray, polygon: np.ndarray) -> bool:
    a, b = polygon, np.roll(polygon, -1, axis=0)
    crosses = (a[:, 1] > p[1]) != (b[:, 1] > p[1])
    x = a[crosses, 0] + (p[1] - a[crosses, 1]) / (b[crosses, 1] - a[crosses, 1]) * (b[crosses, 0] - a[crosses, 0])
    return bool((x > p[0]).sum() % 2)


def _lines(low: float, high: float, spacing: float) -> np.ndarray:
    return np.linspace(low, high, max(1, int(np.ceil((high - low) / spacing))) + 1)


def roof_grid(b: Building, footprint: list[np.ndarray], counts: list[int], spacing: float,
              clearance: float) -> list[tuple[np.ndarray, np.ndarray]]:
    """Wire edges covering a pitched roof: its outline, cut as ``counts`` says, and a grid inside it.

    ``footprint`` holds the corners (x, y). Grid nodes nearer than ``clearance`` to the outline are left out or
    moved onto an outline node, so that no two wires end up inside each other.
    """
    roof = PitchedRoof(b)
    fp = np.array(footprint, float)[:, :2]
    outline = []
    for i, (p, q) in enumerate(zip(fp, np.roll(fp, -1, axis=0), strict=True)):
        fractions = list(np.arange(counts[i]) / counts[i])
        tp, tq = roof.t(p)[0], roof.t(q)[0]
        if not roof.shed and tp * tq < 0:  # a node where the ridge meets the outline
            ridge = tp / (tp - tq)
            near = clearance / np.linalg.norm(q - p)
            fractions = [f for f in fractions if f == 0 or abs(f - ridge) > near]
            if near < ridge < 1 - near:
                fractions.append(ridge)
        outline += [p + (q - p) * f for f in sorted(fractions)]
    outline = np.array(outline)

    def to_outline(p: np.ndarray) -> tuple[float, np.ndarray]:
        """Distance to the outline and the unit direction of the nearest side."""
        a, side = fp, np.roll(fp, -1, axis=0) - fp
        f = np.clip(((p - a) * side).sum(axis=1) / (side**2).sum(axis=1), 0, 1)
        d = np.linalg.norm(a + f[:, None] * side - p, axis=1)
        i = int(d.argmin())
        return float(d[i]), side[i] / np.linalg.norm(side[i])

    edges = list(zip(outline, np.roll(outline, -1, axis=0), strict=True))
    s = (fp - roof.centre) @ roof.along
    s_lines = _lines(s.min(), s.max(), spacing)
    if roof.shed:
        t_lines = _lines(roof.low, roof.high, spacing)
    else:
        t_lines = np.concatenate((_lines(roof.low, 0, spacing)[:-1], _lines(0, roof.high, spacing)))
    # lines of constant s, then of constant t, clipped to the footprint
    for fixed, direction, normal, stops, at_fixed_s in ((s_lines, roof.across, roof.along, t_lines, True),
                                                        (t_lines, roof.along, roof.across, s_lines, False)):
        for value in fixed:
            origin = roof.centre + normal * value
            a, c = (fp - origin) @ normal, (np.roll(fp, -1, axis=0) - origin) @ normal
            cross = (a > 0) != (c > 0)
            u = (fp - origin) @ direction
            next_u = np.roll(u, -1)
            hits = np.sort(u[cross] + (next_u[cross] - u[cross]) * a[cross] / (a[cross] - c[cross]))
            for enter, leave in zip(hits[::2], hits[1::2], strict=True):
                ends = []
                for hit in (enter, leave):
                    point = origin + direction * hit
                    ends.append(outline[np.linalg.norm(outline - point, axis=1).argmin()])
                # One formula for a crossing, whichever line it is met on: two computations can round 1 mm apart.
                inner = [roof.centre + roof.along * (value if at_fixed_s else v)
                         + roof.across * (v if at_fixed_s else value) for v in stops if enter < v < leave]
                chain = [ends[0], *(p for p in inner if to_outline(p)[0] > clearance), ends[1]]
                for p, q in pairwise(chain):
                    length = np.linalg.norm(q - p)
                    if length < 1e-3:
                        continue
                    middle = (p + q) / 2
                    distance, side = to_outline(middle)
                    beside = distance < clearance and abs((q - p) @ side) / length > 0.9
                    if not beside and _inside(middle, fp):
                        edges.append((p, q))

    on_walls = {tuple(q) for q in outline}

    def lift(p: np.ndarray) -> np.ndarray:
        z = roof.height(p)[0]
        # An outline node just above the eave would lie inside the wire of the wall below it: it joins it instead.
        if tuple(p) in on_walls and z - roof.eave < clearance / 2:
            z = roof.eave
        return np.array([*p, z])

    return [(lift(p), lift(q)) for p, q in edges]
