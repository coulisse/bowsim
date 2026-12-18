"""Terrain edits: smooth hills and hollows added to the elevation data (or to flat ground)."""

from __future__ import annotations

import numpy as np

from bowsim.schema.models import Earthwork


def _smooth(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def height(edits: list[Earthwork], x, y) -> np.ndarray:
    """Sum of the edits (m) at local positions; the edits add up where they overlap."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    total = np.zeros(np.broadcast(x, y).shape)
    for e in edits:
        r = np.hypot(x - e.centre_xy[0], y - e.centre_xy[1])
        up = _smooth((r - e.inner_m) / e.edge_m) if e.inner_m > 0 else 1.0
        total = total + e.height_m * up * _smooth((e.radius_m - r) / e.edge_m)
    return total
