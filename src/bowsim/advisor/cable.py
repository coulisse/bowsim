"""Where a cable can run outdoors: out of the wall nearest the shack, then around the buildings.

Plain plane geometry on the building footprints; the cable is held level at the height of the shack.
"""

from __future__ import annotations

import heapq

import numpy as np

from bowsim.schema.models import Project

CLEARANCE_M = 0.3  # how far the cable stays from a wall
REACH_M = 15.0  # buildings further than this from the straight run are not considered in a detour


def inside(point: np.ndarray, polygon: np.ndarray) -> bool:
    x, y = point
    hit = False
    for a, b in zip(polygon, np.roll(polygon, -1, axis=0), strict=True):
        if (a[1] > y) != (b[1] > y) and x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
            hit = not hit
    return hit


def nearest_on_wall(point: np.ndarray, polygon: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The closest point of the wall, and the unit normal of that wall pointing outdoors."""
    best, best_d, normal = polygon[0], np.inf, np.array([1.0, 0.0])
    ccw = _area(polygon) > 0
    for a, b in zip(polygon, np.roll(polygon, -1, axis=0), strict=True):
        edge = b - a
        length2 = float(edge @ edge)
        if length2 < 1e-12:
            continue
        p = a + edge * min(max(float((point - a) @ edge) / length2, 0.0), 1.0)
        d = float(np.linalg.norm(point - p))
        if d < best_d:
            best, best_d = p, d
            n = np.array([edge[1], -edge[0]]) if ccw else np.array([-edge[1], edge[0]])
            normal = n / np.linalg.norm(n)
    return best, normal


def _area(polygon: np.ndarray) -> float:
    x, y = polygon[:, 0], polygon[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _corners(polygon: np.ndarray, margin: float) -> list[np.ndarray]:
    """The corners pushed outdoors by ``margin`` along the wall, so that a cable can turn round them."""
    sign = 1.0 if _area(polygon) > 0 else -1.0
    out = []
    for before, here, after in zip(np.roll(polygon, 1, axis=0), polygon, np.roll(polygon, -1, axis=0), strict=True):
        normals = []
        for a, b in ((before, here), (here, after)):
            edge = b - a
            if np.linalg.norm(edge) > 1e-9:
                normals.append(sign * np.array([edge[1], -edge[0]]) / np.linalg.norm(edge))
        if len(normals) == 2:  # a mitre: the offset that keeps ``margin`` from both walls
            out.append(here + margin * (normals[0] + normals[1]) / max(1 + float(normals[0] @ normals[1]), 0.2))
        else:
            out.append(here + margin * normals[0])
    return out


def _crosses(a: np.ndarray, b: np.ndarray, polygon: np.ndarray) -> bool:
    """Does the segment go through the building (touching a wall does not count)?"""
    return bool(_Walls([polygon]).blocked(a, np.array([b]))[0])


class _Walls:
    """The walls of some buildings as arrays, to test many segments at once."""

    def __init__(self, polygons: list[np.ndarray]) -> None:
        self.start = np.concatenate([p for p in polygons]) if polygons else np.empty((0, 2))
        self.end = np.concatenate([np.roll(p, -1, axis=0) for p in polygons]) if polygons else np.empty((0, 2))
        self.owner = np.concatenate([np.full(len(p), i) for i, p in enumerate(polygons)]) if polygons else np.empty(0, int)
        self.count = len(polygons)

    def blocked(self, a: np.ndarray, points: np.ndarray) -> np.ndarray:
        """For each point: does the segment from ``a`` to it pass through a building?"""
        if not self.count:
            return np.zeros(len(points), bool)
        c, d = self.start[None, :, :], self.end[None, :, :]
        a, b = a[None, None, :], points[:, None, :]

        def side(p, q, r):
            return (q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1]) - (q[..., 1] - p[..., 1]) * (r[..., 0] - p[..., 0])

        cross = (side(a, b, c) * side(a, b, d) < -1e-9) & (side(c, d, a) * side(c, d, b) < -1e-9)
        hit = cross.any(axis=1)
        mid = (a + b)[:, 0, :] / 2  # a segment inside a building touching no wall, e.g. along it
        x, y = mid[:, 0:1], mid[:, 1:2]
        straddle = (self.start[None, :, 1] > y) != (self.end[None, :, 1] > y)
        dy = np.where(self.end[:, 1] == self.start[:, 1], 1.0, self.end[:, 1] - self.start[:, 1])
        at = self.start[None, :, 0] + (y - self.start[None, :, 1]) * (self.end[:, 0] - self.start[:, 0])[None, :] / dy[None, :]
        right = straddle & (x < at)
        for i in np.flatnonzero(~hit):
            odd = np.bincount(self.owner[right[i]], minlength=self.count) % 2
            hit[i] = bool(odd.any())
        return hit


def _shortest(nodes: list[np.ndarray], walls: _Walls) -> list[int]:
    """A* from the first node to the last through the segments that are free; visibility is tested as needed."""
    points = np.array(nodes)
    goal = len(nodes) - 1
    dist, back, queue = {0: 0.0}, {}, [(float(np.linalg.norm(points[0] - points[goal])), 0.0, 0)]
    while queue:
        _, d, i = heapq.heappop(queue)
        if i == goal:
            break
        if d > dist.get(i, np.inf):
            continue
        blocked = walls.blocked(points[i], points)
        for j in np.flatnonzero(~blocked):
            step = d + float(np.linalg.norm(points[i] - points[j]))
            if j != i and step < dist.get(int(j), np.inf):
                dist[int(j)], back[int(j)] = step, i
                heapq.heappush(queue, (step + float(np.linalg.norm(points[j] - points[goal])), step, int(j)))
    if goal not in dist:
        return [0, goal]  # walled in: the straight line, which the collision check of the design will report
    path = [goal]
    while path[-1] != 0:
        path.append(back[path[-1]])
    return path[::-1]


def outside_route(project: Project, target_xy) -> tuple[list[np.ndarray], np.ndarray]:
    """Plan view of the cable from the shack: the waypoints outdoors, and the point where it climbs.

    Out of the wall nearest the shack, round the buildings, to ``target_xy``. When the target lies on a roof the
    cable climbs the wall next to it instead. Without buildings the cable goes straight, as before.
    """
    target = np.asarray(target_xy, float)[:2]
    polygons = [np.array(b.footprint_xy, float) for b in project.environment.buildings]
    if not polygons:
        return [], target
    shack = np.array(project.rf_station.shack_xyz[:2], float)
    waypoints: list[np.ndarray] = []
    for polygon in polygons:
        if inside(shack, polygon):
            wall, normal = nearest_on_wall(shack, polygon)
            shack = wall + CLEARANCE_M * normal
            waypoints.append(shack)
            break
    end = target
    for polygon in polygons:
        if inside(target, polygon):
            wall, normal = nearest_on_wall(target, polygon)
            end = wall + CLEARANCE_M * normal
            break
    low, high = np.minimum(shack, end) - REACH_M, np.maximum(shack, end) + REACH_M
    near = [p for p in polygons if (p.max(axis=0) >= low).all() and (p.min(axis=0) <= high).all()]  # the rest is far away
    walls = _Walls(near)
    if not walls.blocked(shack, end[None, :])[0]:
        return waypoints, end
    nodes = [shack] + [c for p in near for c in _corners(p, CLEARANCE_M)] + [end]
    path = _shortest(nodes, walls)
    return waypoints + [nodes[i] for i in path[1:-1]], end
