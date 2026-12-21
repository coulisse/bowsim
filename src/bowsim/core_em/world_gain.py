"""Antenna gain towards every place on Earth, from a simulated radiation pattern.

This is geometry only: for each place it takes the great-circle bearing from the station and reads the
simulated gain in that direction at ONE chosen take-off angle. It says where the antenna points, not where
signals arrive: that also depends on the ionosphere (time, season, solar activity), the path length and the
ground at the far end, none of which are modelled.

Bearing: the standard initial great-circle bearing on a sphere,
theta = atan2(sin(dlon) cos(lat2), cos(lat1) sin(lat2) - sin(lat1) cos(lat2) cos(dlon)).
The Earth is taken as a sphere, so the bearing differs slightly from the ellipsoidal one.
"""

from __future__ import annotations

import numpy as np
from scipy.interpolate import RegularGridInterpolator


def bearing_deg(lat0: float, lon0: float, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """Initial bearing from (lat0, lon0) to each (lat, lon), degrees clockwise from North, 0..360."""
    p1, p2 = np.radians(lat0), np.radians(lat)
    d = np.radians(lon) - np.radians(lon0)
    y = np.sin(d) * np.cos(p2)
    x = np.cos(p1) * np.sin(p2) - np.sin(p1) * np.cos(p2) * np.cos(d)
    return np.degrees(np.arctan2(y, x)) % 360.0


def gain_map(pattern: np.ndarray, lat0: float, lon0: float, elevation_deg: float, step_deg: float = 2.0,
             column: int = 4) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Gain (dBi) towards each cell of a latitude/longitude grid.

    ``pattern`` rows are azimuth, elevation, then gains, as in the simulation results; ``column`` 4 is the
    total gain. Returns the longitude and latitude vectors and the gain table, shape (n_lat, n_lon).
    """
    azimuths, elevations = np.unique(pattern[:, 0]), np.unique(pattern[:, 1])
    table = np.full((len(azimuths), len(elevations)), np.nan)
    table[np.searchsorted(azimuths, pattern[:, 0]), np.searchsorted(elevations, pattern[:, 1])] = pattern[:, column]
    # Wrap the azimuth so that 359..360 interpolates towards 0.
    azimuths = np.append(azimuths, azimuths[0] + 360.0)
    table = np.vstack((table, table[:1]))
    interpolate = RegularGridInterpolator((azimuths, elevations), table, bounds_error=False, fill_value=np.nan)
    elevation = float(np.clip(elevation_deg, elevations[0], elevations[-1]))
    lons = np.arange(-180.0, 180.0 + step_deg / 2, step_deg)
    lats = np.arange(-90.0, 90.0 + step_deg / 2, step_deg)
    lon_grid, lat_grid = np.meshgrid(lons, lats)
    bearing = bearing_deg(lat0, lon0, lat_grid, lon_grid)
    points = np.column_stack((bearing.ravel(), np.full(bearing.size, elevation)))
    return lons, lats, interpolate(points).reshape(lat_grid.shape)
