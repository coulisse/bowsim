"""WGS84 <-> local East-North-Up metres around the station (pyproj topocentric conversion)."""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from pyproj import Transformer


@lru_cache(maxsize=8)
def _transformer(lat0: float, lon0: float) -> Transformer:
    return Transformer.from_pipeline(
        "+proj=pipeline +step +proj=unitconvert +xy_in=deg +xy_out=rad +step +proj=cart +ellps=WGS84 "
        f"+step +proj=topocentric +ellps=WGS84 +lat_0={lat0} +lon_0={lon0} +h_0=0")


def to_enu(lat0: float, lon0: float, lat, lon) -> tuple[np.ndarray, np.ndarray]:
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    x, y, _ = _transformer(lat0, lon0).transform(lon, lat, np.zeros_like(lat))
    return np.asarray(x), np.asarray(y)


def to_latlon(lat0: float, lon0: float, x, y) -> tuple[np.ndarray, np.ndarray]:
    """Inverse for points on the ellipsoid surface (iterated because ENU z is not zero there)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    transformer = _transformer(lat0, lon0)
    z = np.zeros_like(x)
    for _ in range(3):
        lon, lat, height = transformer.transform(x, y, z, direction="INVERSE")
        z = z - np.asarray(height)
    return np.asarray(lat), np.asarray(lon)
