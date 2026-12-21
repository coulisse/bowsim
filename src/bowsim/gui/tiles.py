"""OpenStreetMap raster tiles for display, following the OSMF tile usage policy.

Only tiles that are on screen are requested (no bulk or offline download), with an identifying
User-Agent and an HTTP cache that honours the server's headers.
"""

from __future__ import annotations

from math import asinh, atan, cos, degrees, log2, pi, radians, sinh, tan

from PySide6.QtCore import QObject, QStandardPaths, QUrl, Signal
from PySide6.QtGui import QImage
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache, QNetworkReply, QNetworkRequest

from bowsim.terrain_gis.osm import USER_AGENT

URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"  # the default; Settings can replace it
CREDIT = "© OpenStreetMap contributors"
MAX_PENDING = 6


def tile_of(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    """Fractional Web Mercator tile coordinates."""
    n = 2**zoom
    return (lon + 180) / 360 * n, (1 - asinh(tan(radians(lat))) / pi) / 2 * n


def corner_of(x: float, y: float, zoom: int) -> tuple[float, float]:
    """(lat, lon) of a tile coordinate."""
    n = 2**zoom
    return degrees(atan(sinh(pi * (1 - 2 * y / n)))), x / n * 360 - 180


def zoom_for(metres_per_pixel: float, lat: float) -> int:
    return int(min(max(round(log2(156543.03 * cos(radians(lat)) / metres_per_pixel)), 1), 19))


class TileSource(QObject):
    arrived = Signal()
    requested = Signal()

    def __init__(self, url: str = URL) -> None:
        super().__init__()
        self.url = url
        self.manager = QNetworkAccessManager(self)
        cache = QNetworkDiskCache(self)
        cache.setCacheDirectory(QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.GenericCacheLocation) + "/bowsim/tiles")
        self.manager.setCache(cache)
        self.images: dict[tuple[int, int, int], QImage] = {}
        self.pending: set[tuple[int, int, int]] = set()
        self.failed: set[tuple[int, int, int]] = set()

    def set_url(self, url: str) -> None:
        self.url = url
        self.images.clear()
        self.failed.clear()
        self.arrived.emit()

    def status(self) -> str:
        if self.pending:
            return f"Map: downloading {len(self.pending)} tiles…"
        if self.failed:
            return f"Map: {len(self.failed)} tiles FAILED (network?), switch the map off and on to retry"
        return f"Map: ready ({len(self.images)} tiles)"

    def get(self, zoom: int, x: int, y: int) -> QImage | None:
        """The tile if available; otherwise request it and emit ``arrived`` later."""
        key = (zoom, x, y)
        if key in self.images:
            return self.images[key]
        if key not in self.pending and key not in self.failed and len(self.pending) < MAX_PENDING:
            self.pending.add(key)
            request = QNetworkRequest(QUrl(self.url.format(z=zoom, x=x, y=y)))
            request.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, USER_AGENT)
            reply = self.manager.get(request)
            reply.finished.connect(lambda: self._finished(key, reply))
            self.requested.emit()
        return None

    def _finished(self, key, reply: QNetworkReply) -> None:
        self.pending.discard(key)
        image = QImage()
        if reply.error() == QNetworkReply.NetworkError.NoError and image.loadFromData(reply.readAll()):
            if len(self.images) > 400:
                self.images.clear()
            self.images[key] = image
        else:
            self.failed.add(key)
        reply.deleteLater()
        self.arrived.emit()


def valid_url(url: str) -> bool:
    """A tile template needs the three placeholders and an http(s) scheme."""
    return url.startswith(("http://", "https://")) and all(f"{{{k}}}" in url for k in "zxy")
