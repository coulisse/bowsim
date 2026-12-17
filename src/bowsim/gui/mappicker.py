"""Full-size map to choose the station position: drag, wheel, click, or search an address."""

from __future__ import annotations

import time
from math import floor

from PySide6.QtCore import QPointF, QRectF, Qt, QUrl, QUrlQuery, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from bowsim.gui import tiles
from bowsim.schema.locator import from_latlon, to_latlon
from bowsim.terrain_gis import geocode
from bowsim.terrain_gis.osm import USER_AGENT

TILE = 256
MAX_ZOOM = 19


class MapWidget(QWidget):
    """Tiles are drawn at their native size on whole zoom levels, so the map is always sharp."""

    picked = Signal(float, float)

    def __init__(self, source: tiles.TileSource) -> None:
        super().__init__()
        self.source = source
        self.centre = (45.0, 10.0)
        self.zoom = 5
        self.marker: tuple[float, float] | None = None
        self._press: QPointF | None = None
        self._last: QPointF | None = None
        self.setMinimumSize(600, 400)
        self.setCursor(Qt.CursorShape.CrossCursor)
        source.arrived.connect(self.update)

    def _world(self, lat: float, lon: float) -> QPointF:
        x, y = tiles.tile_of(lat, lon, self.zoom)
        return QPointF(x * TILE, y * TILE)

    def latlon_at(self, pos: QPointF) -> tuple[float, float]:
        world = self._world(*self.centre) + pos - QPointF(self.width() / 2, self.height() / 2)
        return tiles.corner_of(world.x() / TILE, world.y() / TILE, self.zoom)

    def screen_of(self, lat: float, lon: float) -> QPointF:
        return self._world(lat, lon) - self._world(*self.centre) + QPointF(self.width() / 2, self.height() / 2)

    def go_to(self, lat: float, lon: float, zoom: int) -> None:
        self.centre, self.zoom = (lat, lon), zoom
        self.update()

    def zoom_by(self, steps: int, pos: QPointF) -> None:
        """Change zoom level keeping the place under ``pos`` where it is."""
        zoom = min(max(self.zoom + steps, 2), MAX_ZOOM)
        if zoom == self.zoom:
            return
        anchor = self.latlon_at(pos)
        self.zoom = zoom
        shift = pos - QPointF(self.width() / 2, self.height() / 2)
        world = self._world(*anchor) - shift
        self.centre = tiles.corner_of(world.x() / TILE, world.y() / TILE, zoom)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#d8d8d8"))
        origin = self._world(*self.centre) - QPointF(self.width() / 2, self.height() / 2)
        count = 2**self.zoom
        for x in range(floor(origin.x() / TILE), floor((origin.x() + self.width()) / TILE) + 1):
            for y in range(floor(origin.y() / TILE), floor((origin.y() + self.height()) / TILE) + 1):
                if 0 <= y < count:
                    image = self.source.get(self.zoom, x % count, y)
                    if image is not None:
                        painter.drawImage(QRectF(round(x * TILE - origin.x()), round(y * TILE - origin.y()),
                                                 TILE, TILE), image)
        if self.marker:
            at = self.screen_of(*self.marker)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor("#d50000"), 3))
            painter.drawEllipse(at, 9, 9)
            painter.drawLine(at - QPointF(16, 0), at + QPointF(16, 0))
            painter.drawLine(at - QPointF(0, 16), at + QPointF(0, 16))
        painter.setPen(QColor("#212121"))
        painter.drawText(self.rect().adjusted(0, 0, -6, -4), Qt.AlignmentFlag.AlignRight
                         | Qt.AlignmentFlag.AlignBottom, tiles.CREDIT)

    def mousePressEvent(self, event) -> None:
        self._press = self._last = event.position()

    def mouseMoveEvent(self, event) -> None:
        if self._last is None:
            return
        world = self._world(*self.centre) - (event.position() - self._last)
        self._last = event.position()
        self.centre = tiles.corner_of(world.x() / TILE, world.y() / TILE, self.zoom)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if self._press is not None and (event.position() - self._press).manhattanLength() < 5 \
                and event.button() == Qt.MouseButton.LeftButton:
            self.marker = self.latlon_at(event.position())
            self.picked.emit(*self.marker)
            self.update()
        self._press = self._last = None

    def wheelEvent(self, event) -> None:
        if event.angleDelta().y():
            self.zoom_by(1 if event.angleDelta().y() > 0 else -1, event.position())


class PositionPicker(QDialog):
    def __init__(self, parent, source: tiles.TileSource, position: tuple[float, float] | None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Choose the station position")
        self.resize(1000, 720)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Address or town, locator (e.g. JJ00aa), or latitude, longitude")
        button = QPushButton("Search")
        button.setAutoDefault(False)
        button.clicked.connect(self.find)
        self.search.returnPressed.connect(self.find)
        top.addWidget(self.search)
        top.addWidget(button)
        layout.addLayout(top)
        self.found = QListWidget()
        self.found.setMaximumHeight(110)
        self.found.hide()
        self.found.currentRowChanged.connect(self._show_result)
        layout.addWidget(self.found)
        self.map = MapWidget(source)
        layout.addWidget(self.map, 1)
        self.info = QLabel()
        layout.addWidget(self.info)
        layout.addWidget(QLabel("Drag to move, wheel to zoom, click on your house to place the marker."))
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText("Use this position")
        for b in self.buttons.buttons():
            b.setAutoDefault(False)  # Enter in the search box must not close the window
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.results: list[tuple[str, float, float]] = []
        self._last_request = 0.0
        self.map.picked.connect(self._picked)
        self.ok.setEnabled(position is not None)
        if position:
            self.map.marker = position
            self.map.go_to(*position, 17)
            self._picked(*position)

    def _picked(self, lat: float, lon: float) -> None:
        self.ok.setEnabled(True)
        self.info.setText(f"Marker: {lat:.6f}, {lon:.6f}  ({from_latlon(lat, lon)})")

    def position(self) -> tuple[float, float]:
        return self.map.marker

    def find(self) -> None:
        text = self.search.text().strip()
        if not text:
            return
        point = geocode.parse_coordinates(text)
        if point:
            self.map.marker = point
            self.map.go_to(*point, 18)
            self._picked(*point)
            return
        try:
            self.map.go_to(*to_latlon(text), 14)  # a locator is only approximate: no marker
            return
        except ValueError:
            pass
        if time.monotonic() - self._last_request < geocode.MIN_INTERVAL_S:
            return
        self._last_request = time.monotonic()
        url = QUrl(geocode.URL)
        query = QUrlQuery()
        for key, value in (("q", text), ("format", "jsonv2"), ("limit", "8")):
            query.addQueryItem(key, value)
        url.setQuery(query)
        request = QNetworkRequest(url)
        request.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, USER_AGENT)
        self.info.setText("Searching…")
        reply = self.map.source.manager.get(request)
        reply.finished.connect(lambda: self._searched(reply))

    def _searched(self, reply: QNetworkReply) -> None:
        error, payload = reply.error(), bytes(reply.readAll().data())
        reply.deleteLater()
        if error != QNetworkReply.NetworkError.NoError:
            self.info.setText("The search failed: check the network and try again")
            return
        self.show_results(geocode.parse(payload))

    def show_results(self, results: list[tuple[str, float, float]]) -> None:
        self.results = results
        self.found.clear()
        self.found.addItems([name for name, _, _ in results])
        self.found.setVisible(bool(results))
        self.info.setText("Pick a result, then click on your house" if results else "Nothing found")
        if results:
            self.found.setCurrentRow(0)

    def _show_result(self, row: int) -> None:
        if 0 <= row < len(self.results):
            _, lat, lon = self.results[row]
            self.map.go_to(lat, lon, 17)
