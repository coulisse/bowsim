"""Numba kernels on contiguous segment arrays."""

from __future__ import annotations

import numpy as np
from numba import njit

from bowsim.paths import FROZEN


@njit(cache=not FROZEN)  # the cache needs the source files
def segment_distance(p1: np.ndarray, q1: np.ndarray, p2: np.ndarray, q2: np.ndarray) -> float:
    """Minimum distance between segments p1-q1 and p2-q2 (C. Ericson, Real-Time Collision Detection, 5.1.9)."""
    d1, d2, r = q1 - p1, q2 - p2, p1 - p2
    a, e, f = d1 @ d1, d2 @ d2, d2 @ r
    c = d1 @ r
    b = d1 @ d2
    denom = a * e - b * b
    s = 0.0
    if denom > 1e-12 * a * e:
        s = min(max((b * f - c * e) / denom, 0.0), 1.0)
    t = (b * s + f) / e
    if t < 0.0:
        t = 0.0
        s = min(max(-c / a, 0.0), 1.0)
    elif t > 1.0:
        t = 1.0
        s = min(max((b - c) / a, 0.0), 1.0)
    diff = r + d1 * s - d2 * t
    return np.sqrt(diff @ diff)


@njit(cache=not FROZEN)  # the cache needs the source files
def close_pairs(starts: np.ndarray, ends: np.ndarray, radii: np.ndarray, nodes: np.ndarray, factor: float) -> np.ndarray:
    """Index pairs of segments that share no node but whose axes are closer than factor*max radius."""
    n = starts.shape[0]
    found = []
    for i in range(n):
        for j in range(i + 1, n):
            if (nodes[i, 0] == nodes[j, 0] or nodes[i, 0] == nodes[j, 1]
                    or nodes[i, 1] == nodes[j, 0] or nodes[i, 1] == nodes[j, 1]):
                continue
            if segment_distance(starts[i], ends[i], starts[j], ends[j]) < factor * max(radii[i], radii[j]):
                found.append((i, j))
    out = np.empty((len(found), 2), np.int64)
    for k in range(len(found)):
        out[k, 0], out[k, 1] = found[k]
    return out


@njit(cache=not FROZEN)  # the cache needs the source files
def edge_collides(a: np.ndarray, b: np.ndarray, radius: float, starts: np.ndarray, ends: np.ndarray,
                  radii: np.ndarray, count: int, factor: float) -> bool:
    """True if edge a-b overlaps, or passes within ``factor`` radii of, one of the first ``count`` edges.

    An edge that meets another at a node (within 2 mm) collides only if it runs along it, within 15 degrees.
    """
    cos_limit = np.cos(np.radians(15.0))
    for i in range(count):
        c, d = starts[i], ends[i]
        limit = factor * max(radius, radii[i])
        apart = False
        for k in range(3):
            if (min(a[k], b[k]) > max(c[k], d[k]) + limit) or (min(c[k], d[k]) > max(a[k], b[k]) + limit):
                apart = True
                break
        if apart:
            continue
        shared = False
        for first in range(2):
            p, q = (a, b) if first == 0 else (b, a)
            for second in range(2):
                s, t = (c, d) if second == 0 else (d, c)
                if abs(p[0] - s[0]) <= 2e-3 + 1e-5 * abs(s[0]) and abs(p[1] - s[1]) <= 2e-3 + 1e-5 * abs(s[1]) \
                        and abs(p[2] - s[2]) <= 2e-3 + 1e-5 * abs(s[2]):
                    shared = True
                    u, v = q - p, t - s
                    if u @ v > cos_limit * np.sqrt(u @ u) * np.sqrt(v @ v):
                        return True
                    break
            if shared:
                break
        if not shared and segment_distance(a, b, c, d) < limit:
            return True
    return False
