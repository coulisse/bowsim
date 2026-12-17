"""Elevation data: Copernicus GLO-30 (AWS open data, no account) or any local GeoTIFF.

GLO-30 is a SURFACE model: it includes roofs and tree canopy. To limit double counting with the
wire-grid objects, the ground is taken as flat within NEAR_FLAT_M of the station and the station
ground level is a low percentile of the samples there.
"""

from __future__ import annotations

from math import cos, floor, radians
from pathlib import Path

import numpy as np
import rasterio
from rasterio.merge import merge
from rasterio.windows import from_bounds

from bowsim.terrain_gis.enu import to_latlon

ATTRIBUTION = ("Copernicus DEM GLO-30: © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018, "
               "provided under COPERNICUS by the European Union and ESA; all rights reserved")
BUCKET = "https://copernicus-dem-30m.s3.amazonaws.com"
NEAR_FLAT_M = 60.0


def tile_url(lat: float, lon: float) -> str:
    """URL of the 1 x 1 degree GLO-30 tile containing the point."""
    ns, ew = floor(lat), floor(lon)
    name = (f"Copernicus_DSM_COG_10_{'N' if ns >= 0 else 'S'}{abs(ns):02d}_00_"
            f"{'E' if ew >= 0 else 'W'}{abs(ew):03d}_00_DEM")
    return f"{BUCKET}/{name}/{name}.tif"


def download(lat: float, lon: float, radius_m: float, destination: str | Path) -> Path:
    """Save the square of side 2*radius around the position as a local GeoTIFF (for offline use)."""
    dlat = radius_m / 111_000.0
    dlon = dlat / max(cos(radians(lat)), 0.05)
    bounds = (lon - dlon, lat - dlat, lon + dlon, lat + dlat)
    urls = sorted({tile_url(a, b) for a in (bounds[1], bounds[3]) for b in (bounds[0], bounds[2])})
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    sources = []
    try:
        for url in urls:
            sources.append(rasterio.open(url))  # cloud optimised: only the window is transferred
        data, transform = merge(sources, bounds=bounds)
        profile = sources[0].profile | {"driver": "GTiff", "height": data.shape[1], "width": data.shape[2],
                                        "transform": transform, "compress": "deflate", "tiled": False}
        profile.pop("blockxsize", None), profile.pop("blockysize", None)
        with rasterio.open(destination, "w", **profile) as out:
            out.write(data)
    finally:
        for source in sources:
            source.close()
    return destination


class Dem:
    """Bilinear sampling of a GeoTIFF in geographic coordinates (EPSG:4326 or equivalent)."""

    def __init__(self, path: str | Path, lat0: float, lon0: float) -> None:
        with rasterio.open(path) as source:
            if source.crs is None or not source.crs.is_geographic:
                raise ValueError(f"{path}: the GeoTIFF must use geographic coordinates (WGS84)")
            margin = 0.2
            window = from_bounds(lon0 - margin * 1.6, lat0 - margin, lon0 + margin * 1.6, lat0 + margin,
                                 source.transform).round_offsets().round_lengths()
            window = window.intersection(rasterio.windows.Window(0, 0, source.width, source.height))
            self.data = source.read(1, window=window).astype(float)
            self.transform = source.window_transform(window)
            if source.nodata is not None:
                self.data[self.data == source.nodata] = np.nan
        self.lat0, self.lon0 = lat0, lon0
        r = np.linspace(0, NEAR_FLAT_M, 5)
        a = np.linspace(0, 2 * np.pi, 16, endpoint=False)
        near = self.altitude(np.outer(r, np.sin(a)).ravel(), np.outer(r, np.cos(a)).ravel())
        if not np.isfinite(near).any():
            raise ValueError(f"{path}: the elevation data does not cover the station")
        self.ground_alt = float(np.nanpercentile(near, 25))

    def altitude(self, x, y) -> np.ndarray:
        """Metres above the geoid at local ENU positions; NaN outside the file."""
        lat, lon = to_latlon(self.lat0, self.lon0, x, y)
        col, row = ~self.transform @ (lon, lat)
        col, row = np.asarray(col) - 0.5, np.asarray(row) - 0.5
        h, w = self.data.shape
        inside = (col > -0.5) & (col < w - 0.5) & (row > -0.5) & (row < h - 0.5)
        c, r = np.clip(col, 0, w - 1), np.clip(row, 0, h - 1)
        c0, r0 = np.floor(c).astype(int), np.floor(r).astype(int)
        c1, r1 = np.minimum(c0 + 1, w - 1), np.minimum(r0 + 1, h - 1)
        fc, fr = c - c0, r - r0
        value = ((self.data[r0, c0] * (1 - fc) + self.data[r0, c1] * fc) * (1 - fr)
                 + (self.data[r1, c0] * (1 - fc) + self.data[r1, c1] * fc) * fr)
        return np.where(inside, value, np.nan)

    def height(self, x, y) -> np.ndarray:
        """Height in the project frame (above station ground), flat near the station, NaN -> 0."""
        x, y = np.asarray(x, float), np.asarray(y, float)
        h = np.nan_to_num(self.altitude(x, y) - self.ground_alt)
        blend = np.clip((np.hypot(x, y) - NEAR_FLAT_M) / NEAR_FLAT_M, 0.0, 1.0)
        return h * blend

    def profile(self, azimuth_deg: float, radius_m: float, step_m: float = 30.0):
        """(distance, height) along the line through the station; negative distance is behind."""
        d = np.arange(-radius_m, radius_m + step_m / 2, step_m)
        a = np.radians(azimuth_deg)
        x, y = d * np.sin(a), d * np.cos(a)
        covered = np.isfinite(self.altitude(x, y))  # outside the file the profile ends
        return d[covered], self.height(x[covered], y[covered])
