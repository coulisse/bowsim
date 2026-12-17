"""Numba kernels on contiguous segment arrays."""

from __future__ import annotations

import numpy as np
from numba import njit


@njit(cache=True)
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


@njit(cache=True)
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
