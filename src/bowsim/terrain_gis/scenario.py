"""Terrain-corrected pattern of one simulated scenario."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from bowsim.schema.catalogues import PRESETS
from bowsim.schema.models import Building, Earthwork, Project
from bowsim.terrain_gis import dem as dem_module
from bowsim.terrain_gis import earthworks, farfield

C0 = 299_792_458.0
EDIT_STEP_M = 10.0  # profile spacing when terrain edits are present: they can be a few metres wide


@dataclass
class Terrain:
    dem: dem_module.Dem | None
    obstacles: list[Building]  # far buildings treated by diffraction
    radius_m: float
    azimuth_step_deg: float
    tolerance_m: float
    edits: list[Earthwork] | None = None

    def profile(self, azimuth: float) -> tuple[np.ndarray, np.ndarray]:
        if self.dem and not self.edits:
            d, h = self.dem.profile(azimuth, self.radius_m)
        else:
            d, h = self.dem.profile(azimuth, self.radius_m, EDIT_STEP_M) if self.dem else (
                np.arange(-self.radius_m, self.radius_m + EDIT_STEP_M / 2, EDIT_STEP_M), None)
            h = np.zeros(len(d)) if h is None else h
            a = np.radians(azimuth)
            h = h + earthworks.height(self.edits or [], d * np.sin(a), d * np.cos(a))
        d, h = farfield.simplify(d, h, self.tolerance_m)
        return add_buildings(d, h, azimuth, self.obstacles)


def add_buildings(d: np.ndarray, h: np.ndarray, azimuth: float, buildings: list[Building]):
    """Raise the profile where the azimuth line crosses a building footprint (flat-topped block)."""
    a = np.radians(azimuth)
    along, across = np.array([np.sin(a), np.cos(a)]), np.array([np.cos(a), -np.sin(a)])
    for b in buildings:
        points = np.array(b.footprint_xy)
        u, v = points @ along, points @ across
        crossings = [u[i] + (u[j] - u[i]) * v[i] / (v[i] - v[j])
                     for i, j in zip(range(len(points)), [*range(1, len(points)), 0]) if (v[i] > 0) != (v[j] > 0)]
        if len(crossings) < 2 or max(crossings) < d[0] or min(crossings) > d[-1]:
            continue
        low, high = min(crossings), max(crossings)
        top = max(b.eave_height_m, b.roof.ridge_height_m or 0.0)
        base = np.interp([low, high], d, h)
        keep = (d < low - 0.1) | (d > high + 0.1)
        d = np.concatenate((d[keep], [low - 0.1, low, high, high + 0.1]))
        h = np.concatenate((h[keep], [base[0], base[0] + top, base[1] + top, base[1]]))
        order = np.argsort(d)
        d, h = d[order], h[order]
    return d, h


def prepare(project: Project, preset: str, f_mhz: float, far_ids: set[str], dem=None) -> Terrain | None:
    """None when the preset or the project asks for flat ground without obstacles."""
    spec = PRESETS[preset]
    path = project.environment.dem_geotiff_path
    edits = project.environment.terrain_edits
    if spec.terrain_azimuth_step_deg is None or not (path or far_ids or edits):
        return None
    if path and dem is None:
        origin = project.project_meta.origin_wgs84
        if origin is None:
            raise ValueError("an elevation file needs the station position (Project settings)")
        dem = dem_module.Dem(path, origin.lat, origin.lon)
    # A surface model already contains the buildings: adding them again would count them twice.
    obstacles = [] if surface_model(path) else [b for b in project.environment.buildings if b.id in far_ids]
    return Terrain(dem, obstacles, spec.terrain_radius_m, spec.terrain_azimuth_step_deg,
                   max(C0 / (f_mhz * 1e6) / 8, 2.0), edits)


def surface_model(path: str | None) -> bool:
    """True for files downloaded by BowSim from GLO-30, which include roofs and canopy."""
    return bool(path) and "glo30" in str(path).lower()
