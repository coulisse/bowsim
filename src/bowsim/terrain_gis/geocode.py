"""Address search with OpenStreetMap Nominatim, following its usage policy.

One request per explicit search (no autocomplete), identifying User-Agent, at most one per second.
"""

from __future__ import annotations

import json
import re

URL = "https://nominatim.openstreetmap.org/search"
MIN_INTERVAL_S = 1.0


def parse_coordinates(text: str) -> tuple[float, float] | None:
    """'45.1, 7.6' -> (lat, lon)."""
    match = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*[,; ]\s*(-?\d+(?:\.\d+)?)\s*", text)
    if not match:
        return None
    lat, lon = float(match[1]), float(match[2])
    return (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 else None


def parse(payload: bytes) -> list[tuple[str, float, float]]:
    return [(r["display_name"], float(r["lat"]), float(r["lon"])) for r in json.loads(payload)]
