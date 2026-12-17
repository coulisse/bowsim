"""Maidenhead locator (IARU Region 1 VHF Handbook) <-> WGS84 latitude and longitude."""

from __future__ import annotations

import re

_PATTERN = re.compile(r"[A-R]{2}\d{2}([A-X]{2}(\d{2})?)?", re.IGNORECASE)
# (longitude step in degrees, symbols per level); latitude steps are half of these.
_LEVELS = ((20.0, 18, "A"), (2.0, 10, "0"), (2.0 / 24, 24, "A"), (2.0 / 240, 10, "0"))


def to_latlon(locator: str) -> tuple[float, float]:
    """Centre of the square named by a 4, 6 or 8 character locator."""
    text = locator.strip().upper()
    if not _PATTERN.fullmatch(text):
        raise ValueError(f"'{locator}' is not a Maidenhead locator: use 4, 6 or 8 characters")
    lon, lat = -180.0, -90.0
    for pair, (step, _, first) in zip(range(len(text) // 2), _LEVELS):
        lon += (ord(text[2 * pair]) - ord(first)) * step
        lat += (ord(text[2 * pair + 1]) - ord(first)) * step / 2
    return round(lat + step / 4, 6), round(lon + step / 2, 6)


def from_latlon(lat: float, lon: float) -> str:
    """6-character locator containing the position (subsquare in lower case)."""
    x, y = min(lon + 180.0, 359.999999), min((lat + 90.0) * 2, 359.999999)
    out = ""
    for step, count, first in _LEVELS[:3]:
        for value in (x, y):
            out += chr(ord(first) + min(int(value / step + 1e-9), count - 1))
        x, y = x % step, y % step
    return out[:4] + out[4:].lower()
