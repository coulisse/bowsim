"""Buildings from OpenStreetMap through the Overpass API (data © OpenStreetMap contributors, ODbL)."""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import requests

from bowsim.schema.models import Building, Roof
from bowsim.terrain_gis.enu import to_enu

ATTRIBUTION = "Buildings and map © OpenStreetMap contributors, ODbL (openstreetmap.org/copyright)"
OVERPASS = "https://overpass-api.de/api/interpreter"
USER_AGENT = "BowSim/0.1 (antenna simulator)"
LEVEL_HEIGHT_M = 3.0
DEFAULT_HEIGHT_M = 6.0
MATERIALS = {"brick": "brick", "concrete": "reinforced_concrete", "reinforced_concrete": "reinforced_concrete",
             "wood": "wood", "timber_framing": "wood", "metal": "metal_frame", "steel": "metal_frame"}


def query(lat: float, lon: float, radius_m: float) -> str:
    return f'[out:json][timeout:60];way["building"](around:{radius_m:.0f},{lat:.6f},{lon:.6f});out tags geom;'


def fetch(lat: float, lon: float, radius_m: float, cache: str | Path) -> dict:
    """Overpass response, read from ``cache`` when it already holds this exact query."""
    cache = Path(cache)
    text = query(lat, lon, radius_m)
    if cache.exists():
        stored = json.loads(cache.read_text(encoding="utf-8"))
        if stored.get("query") == text:
            return stored["response"]
    for attempt in (1, 2, 3):
        reply = requests.post(OVERPASS, data={"data": text}, headers={"User-Agent": USER_AGENT}, timeout=90)
        if reply.status_code not in (429, 502, 503, 504) or attempt == 3:
            break
        time.sleep(5 * attempt)  # the public server is shared and often busy
    reply.raise_for_status()
    response = reply.json()
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"query": text, "response": response}), encoding="utf-8")
    return response


def _number(text: str | None) -> float | None:
    try:
        return float(str(text).lower().replace("m", "").replace(",", ".").strip())
    except ValueError:
        return None


def parse(response: dict, lat0: float, lon0: float) -> list[Building]:
    """Buildings in local coordinates. Missing heights and materials are estimated and flagged."""
    out = []
    for element in response.get("elements", []):
        geometry = element.get("geometry")
        if element.get("type") != "way" or not geometry or len(geometry) < 4:
            continue
        x, y = to_enu(lat0, lon0, [p["lat"] for p in geometry], [p["lon"] for p in geometry])
        points = [(round(float(a), 2), round(float(b), 2)) for a, b in zip(x, y)]
        if points[0] == points[-1]:
            points = points[:-1]
        if len(points) < 3:
            continue
        tags = element.get("tags", {})
        estimated = []
        height, levels = _number(tags.get("height")), _number(tags.get("building:levels"))
        if height is None or height <= 0:
            height = levels * LEVEL_HEIGHT_M if levels and levels > 0 else DEFAULT_HEIGHT_M
            estimated.append("height")
        material = MATERIALS.get(tags.get("building:material", ""))
        if material is None:
            material = "brick"
            estimated.append("material")
        roof_type = {"gabled": "gable", "hipped": "hip", "skillion": "shed"}.get(tags.get("roof:shape"), "flat")
        ridge = height + 2.5 if roof_type != "flat" else None
        out.append(Building(id=f"osm_{element['id']}", footprint_xy=points, eave_height_m=height,
                            floors=max(1, int(levels or round(height / LEVEL_HEIGHT_M))),
                            roof=Roof(type=roof_type, ridge_height_m=ridge), wall_material=material,
                            source="openstreetmap", estimated=estimated))
    return out


def merge(existing: list[Building], new: list[Building]) -> list[Building]:
    """Keep the user's buildings and edited imports; add imports that do not overlap a kept one."""
    kept = list(existing)
    ids = {b.id for b in kept}
    for b in new:
        centre = np.mean(b.footprint_xy, axis=0)
        overlaps = any(np.all(centre >= np.min(k.footprint_xy, axis=0)) and
                       np.all(centre <= np.max(k.footprint_xy, axis=0))
                       for k in existing if k.source != "openstreetmap")
        if b.id not in ids and not overlaps:
            kept.append(b)
    return kept
