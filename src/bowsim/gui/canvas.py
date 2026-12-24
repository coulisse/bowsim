"""2D plan and elevation views with mouse drawing, dragging and snapping."""

from __future__ import annotations

import itertools

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QMenu, QWidget

from bowsim import units
from bowsim.gui import items as scene
from bowsim.gui import theme, tiles
from bowsim.gui.document import Document
from bowsim.terrain_gis import earthworks, enu

GROUND = "#8d6e63"
ROOF, RIDGE = "#c2703d", "#ffb300"
AXES = {"plan": (0, 1), "front": (0, 2), "side": (1, 2)}
COLOURS = {"building": "#ad1457", "pv": "#1a237e", "downpipe": "#546e7a", "obstacle": "#2e7d32",
           "anchor": "#6a1b9a", "box": "#c62828", "node": "#e65100", "conductor": "#e65100", "load": "#00838f",
           "feed": "#d50000", "source": "#d50000", "cable": "#78909c", "choke": "#0277bd", "radial": "#795548",
           "shack": "#37474f", "feature": "#00695c", "zone": "#2e9d3a", "boundary": "#d500f9",
           "earthwork": "#8d6e63"}
MATERIAL = {"reinforced_concrete": "#9e9e9e", "brick": "#c1694f", "wood": "#a67c52", "metal_frame": "#78909c"}
MY_HOUSE = "#1e6fd9"
PIXELS = 9  # pick and snap radius
ANTENNA_KINDS = {"node", "conductor", "load", "feed", "source", "cable", "choke", "radial", "anchor"}


def _imported(item) -> bool:
    return item.ref[0] == "building" and str(item.ref[1]).startswith("osm_")


def roof_edges(b) -> list[np.ndarray]:
    """Creases of a building with a pitched roof, as drawn in 3D; none for a flat one."""
    if b.roof.type == "flat" or (b.roof.ridge_height_m or 0.0) <= b.eave_height_m:
        return []
    from bowsim.gui.view3d import building_mesh  # view3d imports this module

    edges = []
    for mesh, _ in building_mesh(b):
        # the diagonals that split a plane face into triangles are not creases
        lines = mesh.clean().extract_feature_edges(feature_angle=10, manifold_edges=False)
        edges += [lines.points[pair] for pair in lines.lines.reshape(-1, 3)[:, 1:]]
    return edges


def ridge_edges(b, edges: list[np.ndarray]) -> list[np.ndarray]:
    """The creases that lie wholly at ridge height."""
    return [e for e in edges if np.allclose(e[:, 2], b.roof.ridge_height_m, atol=1e-3)]


class Camera:
    """What a canvas looks at and what is being drawn on it; linked canvases share one."""

    def __init__(self, canvas: Canvas, focus=(0.0, 0.0, 8.0), scale: float = 14.0) -> None:
        self.canvases = [canvas]
        self.focus, self.scale = np.array(focus, float), scale
        self.points: list[np.ndarray] = []  # points of the drawing in progress
        self.anchors_hit: list[str | None] = []
        self.cursor: tuple[str, np.ndarray] | None = None  # (projection, point) under the pointer
        self.pending: np.ndarray | None = None  # a point just placed in plan, waiting for its height


def link(canvases: list[Canvas]) -> None:
    """Make the views of one drawing move together and share the drawing in progress."""
    camera = Camera(canvases[0])
    camera.canvases = canvases
    for canvas in canvases:
        canvas.camera = camera


def unlink(canvases: list[Canvas]) -> None:
    for canvas in canvases:
        canvas.camera = Camera(canvas, canvas.camera.focus, canvas.camera.scale)


class Canvas(QWidget):
    cursor_moved = Signal(str)

    def __init__(self, document: Document, window, projection: str) -> None:
        super().__init__()
        self.doc, self.window_, self.projection = document, window, projection
        self.camera = Camera(self)
        self.hover: np.ndarray | None = None
        self.drag = None  # (ref, vertex index, preview position, anchor id)
        self.pan_from = None
        self.colours: theme.Colours | None = None  # None follows the theme
        self.show_map = True
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(250, 180)
        for signal in (document.changed, document.selection_changed, document.layers_changed):
            signal.connect(self.update)

    # --- shared state ----------------------------------------------------
    @property
    def scale(self) -> float:
        return self.camera.scale

    @scale.setter
    def scale(self, value: float) -> None:
        self.camera.scale = value

    @property
    def centre(self) -> np.ndarray:
        return self.camera.focus[list(AXES[self.projection])]  # a copy: assign to move

    @centre.setter
    def centre(self, value) -> None:
        self.camera.focus[list(AXES[self.projection])] = value

    @property
    def points(self) -> list[np.ndarray]:
        return self.camera.points

    @points.setter
    def points(self, value: list[np.ndarray]) -> None:
        self.camera.points = value

    @property
    def anchors_hit(self) -> list[str | None]:
        return self.camera.anchors_hit

    @anchors_hit.setter
    def anchors_hit(self, value: list[str | None]) -> None:
        self.camera.anchors_hit = value

    def linked(self) -> bool:
        return len(self.camera.canvases) > 1

    def _repaint(self) -> None:
        for canvas in self.camera.canvases:
            canvas.update()

    # --- coordinates -----------------------------------------------------
    def to_screen(self, xyz) -> QPointF:
        h, v = AXES[self.projection]
        return QPointF(self.width() / 2 + (xyz[h] - self.centre[0]) * self.scale,
                       self.height() / 2 - (xyz[v] - self.centre[1]) * self.scale)

    def to_world(self, pos: QPointF, base=None) -> np.ndarray:
        """3D point under the cursor; the axis normal to the view is taken from ``base``."""
        h, v = AXES[self.projection]
        out = np.array(base, float) if base is not None else np.array(
            [0.0, 0.0, self.window_.work_height() if self.projection == "plan" else 0.0])
        out[h] = self.centre[0] + (pos.x() - self.width() / 2) / self.scale
        out[v] = self.centre[1] - (pos.y() - self.height() / 2) / self.scale
        return out

    def visible_items(self) -> list[scene.Item]:
        return [i for i in scene.items(self.doc.project) if scene.LAYER_OF[i.ref[0]] not in self.doc.hidden]

    def outline(self, item: scene.Item) -> list[np.ndarray]:
        """Polyline to draw in this projection (elevation views show extrusions)."""
        points = list(item.points)
        if item.ref[0] == "box":
            a, b = item.points
            h, v = AXES[self.projection]
            corners = []
            for ch, cv in ((a, a), (b, a), (b, b), (a, b), (a, a)):
                p = a.copy()
                p[h], p[v] = ch[h], cv[v]
                corners.append(p)
            return corners
        if item.radius and self.projection == "plan":
            angles = np.linspace(0, 2 * np.pi, 65)
            return [item.points[0] + [item.radius * np.sin(a), item.radius * np.cos(a), 0.0] for a in angles]
        if self.projection != "plan" and item.height and item.ref[0] in ("building", "obstacle", "downpipe"):
            top = [p + [0, 0, item.height] for p in item.points]
            if item.closed:
                h = AXES[self.projection][0]
                low, high = (min(points, key=lambda p: p[h]), max(points, key=lambda p: p[h]))
                return [low, high, high + [0, 0, item.height], low + [0, 0, item.height], low]
            return [points[0], top[0]]
        return points + points[:1] if item.closed else points

    def _colours(self) -> theme.Colours:
        return self.colours or theme.colours()

    # --- painting --------------------------------------------------------
    def line_width(self, item, selected: bool = False) -> int:
        """The station is drawn thinner than the antenna, which has to stand out against it."""
        if item.ref[0] in ANTENNA_KINDS:
            return 4 if selected else 2
        return 3 if selected else 1

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colours = self._colours()
        painter.fillRect(self.rect(), QColor(colours.plan_background))
        self._map(painter)
        self._grid(painter)
        self._terrain(painter)
        errors = self.window_.problem_refs()
        mechanics = self.window_.mechanics
        for item in self.visible_items():
            kind = item.ref[0]
            selected = item.ref in self.doc.selection
            colour = QColor("#ff1744" if item.ref in errors else COLOURS[kind])
            house = kind == "building" and scene.model_of(self.doc.project, item.ref).is_host
            if kind == "building" and item.ref not in errors:
                colour = QColor(MY_HOUSE if house else
                                MATERIAL[scene.model_of(self.doc.project, item.ref).wall_material])
            width = self.line_width(item, selected)
            painter.setPen(QPen(colour, width,
                                Qt.PenStyle.DashLine if kind == "box" else Qt.PenStyle.SolidLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            path = [self.to_screen(p) for p in self.outline(item)]
            if kind in ("zone", "boundary") and self.projection == "plan":
                painter.setPen(QPen(colour, width, Qt.PenStyle.DashLine))
                if kind == "zone":
                    painter.setBrush(QColor(46, 157, 58, 45))
                    painter.drawPolygon(QPolygonF(path))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
            if selected and self.projection == "plan" and len(path) > 2 and kind in ("building", "zone", "feature", "box", "pv"):
                fill = QColor(colour)
                fill.setAlpha(70)  # the selection takes the colour of its tool button
                painter.setBrush(fill)
                painter.drawPolygon(QPolygonF(path))
                painter.setBrush(Qt.BrushStyle.NoBrush)
            if kind == "earthwork" and self.projection == "plan":
                painter.setPen(QPen(colour, width, Qt.PenStyle.DashLine))
                e = scene.model_of(self.doc.project, item.ref)
                if e.inner_m:
                    centre = self.to_screen(item.points[0])
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawEllipse(centre, e.inner_m * self.scale, e.inner_m * self.scale)
            if house and self.projection == "plan":
                painter.setBrush(QColor(30, 111, 217, 70))
                painter.drawPolygon(QPolygonF(path))
                painter.setBrush(Qt.BrushStyle.NoBrush)
            if len(path) > 1:
                painter.drawPolyline(QPolygonF(path))
            if kind == "building":
                self._roof(painter, scene.model_of(self.doc.project, item.ref), path)
            if kind == "obstacle" and len(item.points) == 1:
                o = scene.model_of(self.doc.project, item.ref)
                if o.type == "tree":
                    centre = self.to_screen(item.points[0] + [0, 0, 0 if self.projection == "plan"
                                                              else o.height_m - o.crown_radius_m])
                    r = o.crown_radius_m * self.scale
                    painter.drawEllipse(centre, r, r)
            if item.draggable and (kind in ("node", "anchor", "load", "feed", "choke", "shack", "source",
                                            "obstacle", "downpipe") or selected):
                size = {"node": 4, "feed": 7, "anchor": 6, "shack": 6}.get(kind, 4) + (2 if selected else 0)
                painter.setBrush(colour if kind not in ("anchor", "feed") else Qt.BrushStyle.NoBrush)
                for p in item.points:
                    c = self.to_screen(p)
                    if kind in ("shack", "load", "choke"):
                        painter.drawRect(QRectF(c.x() - size, c.y() - size, 2 * size, 2 * size))
                    else:
                        painter.drawEllipse(c, size, size)
            if selected or house or not _imported(item):  # hundreds of imported names would hide the map
                self._label(painter, item, mechanics, selected)
        self._preview(painter)
        self._crosshair(painter)
        self._axes(painter)
        painter.setPen(QColor(self._colours().text))
        _h, _v = AXES[self.projection]
        painter.drawText(8, 16, {"plan": "Plan (X East, Y North)", "front": "Front elevation (X East, Z up)",
                                 "side": "Side elevation (Y North, Z up)"}[self.projection])

    def ground_profile(self) -> np.ndarray | None:
        """The ground of an elevation view, cut through the station: None in plan view or on flat ground."""
        dem, edits = self.window_.dem(), self.doc.project.environment.terrain_edits
        if self.projection == "plan" or (dem is None and not edits):
            return None
        h, _ = AXES[self.projection]
        points = np.zeros((self.width() // 3 + 2, 3))
        points[:, h] = self.centre[0] + np.linspace(-0.5, 0.5, len(points)) * self.width() / self.scale
        x, y = points[:, 0], points[:, 1]
        points[:, 2] = (dem.height(x, y) if dem else 0.0) + earthworks.height(edits, x, y)
        return points

    def _terrain(self, painter) -> None:
        profile = self.ground_profile()
        if profile is not None:
            painter.setPen(QPen(QColor(GROUND), 1))
            painter.drawPolyline(QPolygonF([self.to_screen(p) for p in profile]))

    def _roof(self, painter, building, outline) -> None:
        """A pitched roof: its creases in an elevation; tinted, with slopes and ridge picked out, in plan."""
        edges = roof_edges(building)
        if not edges:
            return
        pen, brush = painter.pen(), painter.brush()
        if self.projection == "plan":
            tint = QColor(ROOF)
            tint.setAlpha(150)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tint)
            painter.drawPolygon(QPolygonF(outline))
            painter.setBrush(brush)
            painter.setPen(QPen(QColor(ROOF), 1))
        for a, b in edges:
            painter.drawLine(self.to_screen(a), self.to_screen(b))
        if self.projection == "plan":
            painter.setPen(pen)  # the walls keep their colour, which tells your house from the others
            painter.drawPolyline(QPolygonF(outline))
            painter.setPen(QPen(QColor(RIDGE), 2))
            for a, b in ridge_edges(building, edges):
                painter.drawLine(self.to_screen(a), self.to_screen(b))
        painter.setPen(pen)

    def _map(self, painter) -> None:
        source = self.window_.map_source() if self.show_map else None
        origin = self.doc.project.project_meta.origin_wgs84
        if source is None or origin is None or self.projection != "plan":
            return
        half = np.array([self.width(), self.height()]) / 2 / self.scale
        lat, lon = enu.to_latlon(origin.lat, origin.lon, self.centre[0] + half[0] * np.array([-1, 1]),
                                 self.centre[1] + half[1] * np.array([1, -1]))
        zoom = tiles.zoom_for(1 / (self.scale * self.devicePixelRatioF()), origin.lat)
        x0, y0 = tiles.tile_of(lat[0], lon[0], zoom)
        x1, y1 = tiles.tile_of(lat[1], lon[1], zoom)
        xs, ys = range(int(x0), int(x1) + 1), range(int(y0), int(y1) + 1)
        if len(xs) * len(ys) > 80:
            return
        for tx in xs:
            for ty in ys:
                image = source.get(zoom, tx, ty)
                if image is None:
                    continue
                corners = [tiles.corner_of(tx, ty, zoom), tiles.corner_of(tx + 1, ty + 1, zoom)]
                x, y = enu.to_enu(origin.lat, origin.lon, [c[0] for c in corners], [c[1] for c in corners])
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.setOpacity(0.85)
                painter.drawImage(QRectF(self.to_screen((x[0], y[0], 0)), self.to_screen((x[1], y[1], 0))), image)
                painter.setOpacity(1.0)
        painter.setPen(QColor(self._colours().text))
        painter.drawText(self.rect().adjusted(0, 0, -6, -4), Qt.AlignmentFlag.AlignRight
                         | Qt.AlignmentFlag.AlignBottom, tiles.CREDIT)

    def _label(self, painter, item, mechanics, selected) -> None:
        kind, key = item.ref
        text = ""
        if kind == "conductor" and mechanics and key in mechanics.wires:
            text = f"{key} {units.fmt(mechanics.wires[key]['cut_length_m'], 4)}"
        elif kind == "anchor":
            load = mechanics.anchor_loads_kg.get(key) if mechanics else None
            text = key + (f" {load:.1f} kg" if load is not None else "")
        elif kind in ("building", "obstacle", "box", "feed", "load") or selected:
            text = item.label
        if text:
            where = self.to_screen(np.mean(item.points, axis=0))
            painter.setPen(QColor(self._colours().text))
            painter.drawText(where + QPointF(8, -6), text)

    def _grid(self, painter) -> None:
        step, colours = self.window_.grid_step(), self._colours()
        while step * self.scale < 14:
            step *= 5
        for axis, size in ((0, self.width()), (1, self.height())):
            half = size / 2 / self.scale
            for value in np.arange(np.floor((self.centre[axis] - half) / step) * step,
                                   self.centre[axis] + half + step, step):
                painter.setPen(QPen(QColor(colours.axis if abs(value) < 1e-9 else colours.grid), 1))
                if axis == 0:
                    x = self.width() / 2 + (value - self.centre[0]) * self.scale
                    painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
                else:
                    y = self.height() / 2 - (value - self.centre[1]) * self.scale
                    painter.drawLine(QPointF(0, y), QPointF(self.width(), y))

    def _axes(self, painter) -> None:
        """The two axes of the view in its corner, as drawing programs show them."""
        if not self.linked():
            return
        h, v = AXES[self.projection]
        x, y, length = 14, self.height() - 14, 34
        painter.setPen(QPen(QColor(self._colours().text), 1.5))
        painter.drawRect(QRectF(x - 3, y - 3, 6, 6))
        painter.drawLine(x, y, x + length, y)
        painter.drawLine(x, y, x, y - length)
        painter.drawText(x + length + 4, y + 4, "XYZ"[h])
        painter.drawText(x - 4, y - length - 5, "XYZ"[v])

    def _crosshair(self, painter) -> None:
        """A cross through the whole view at the pointer; a linked view shows the line it can tell."""
        if self.camera.cursor is None:
            return
        source, point = self.camera.cursor
        h, v = AXES[self.projection]
        at = self.to_screen(point)
        painter.setPen(QPen(QColor("#2962ff"), 1, Qt.PenStyle.DotLine))
        if h in AXES[source]:
            painter.drawLine(QPointF(at.x(), 0), QPointF(at.x(), self.height()))
        if v in AXES[source]:
            painter.drawLine(QPointF(0, at.y()), QPointF(self.width(), at.y()))

    def _preview(self, painter) -> None:
        painter.setPen(QPen(QColor("#2962ff"), 2, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        chain = self.points + ([self.hover] if self.hover is not None and self.points else [])
        if len(chain) > 1:
            painter.drawPolyline(QPolygonF([self.to_screen(p) for p in chain]))
            d = chain[-1] - chain[-2]
            painter.drawText(self.to_screen(chain[-1]) + QPointF(10, 14),
                             f"{units.fmt(float(np.linalg.norm(d)), 4)}, az {np.degrees(np.arctan2(d[0], d[1])) % 360:.0f}°")
        if self.drag:
            painter.drawEllipse(self.to_screen(self.drag[2]), 7, 7)
        if self.hover is not None and self.window_.tool != "select":
            painter.drawEllipse(self.to_screen(self.hover), 3, 3)

    # --- picking and snapping --------------------------------------------
    def pick(self, pos: QPointF):
        """(item, vertex index or None) nearest to the cursor; vertices win over edges."""
        cursor = np.array([pos.x(), pos.y()])
        best_vertex, best_edge = (PIXELS, None, None), (PIXELS, None)
        for item in reversed(self.visible_items()):
            if scene.LAYER_OF[item.ref[0]] in self.doc.locked:
                continue
            if item.draggable:
                for i, p in enumerate(item.points):
                    q = self.to_screen(p)
                    d = float(np.hypot(*(cursor - (q.x(), q.y()))))
                    if d < best_vertex[0]:
                        best_vertex = (d, item, i)
            path = [self.to_screen(p) for p in self.outline(item)]
            for a, b in itertools.pairwise(path):
                a, b = np.array([a.x(), a.y()]), np.array([b.x(), b.y()])
                ab = b - a
                t = np.clip((cursor - a) @ ab / max(ab @ ab, 1e-9), 0, 1)
                d = float(np.linalg.norm(a + t * ab - cursor))
                if d < best_edge[0]:
                    best_edge = (d, item)
        if best_vertex[1]:
            return best_vertex[1], best_vertex[2]
        return best_edge[1], None

    def snap(self, pos: QPointF, base=None, ignore=None) -> tuple[np.ndarray, str | None]:
        """Snap priority: anchor, vertex, edge, grid. Returns (point, anchor id)."""
        free = self.to_world(pos, base)
        if not self.window_.snapping():
            return free, None
        h, v = AXES[self.projection]
        vertices, edges = [], []
        for item in self.visible_items():
            if item.ref == ignore or item.ref[0] in ("feed", "load", "choke", "source"):
                continue
            for p in item.points:
                q = self.to_screen(p)
                d = float(np.hypot(q.x() - pos.x(), q.y() - pos.y()))
                if d < PIXELS:
                    vertices.append((item.ref[0] != "anchor", d, len(vertices), p, item.ref))
            path = self.outline(item)
            for a, b in itertools.pairwise(path):
                ab = b[[h, v]] - a[[h, v]]
                if not ab @ ab:
                    continue
                t = float(np.clip((free[[h, v]] - a[[h, v]]) @ ab / (ab @ ab), 0, 1))
                p = a + t * (b - a)
                q = self.to_screen(p)
                d = float(np.hypot(q.x() - pos.x(), q.y() - pos.y()))
                if d < PIXELS / 2:
                    edges.append((d, len(edges), p, item.ref[0]))
        if vertices:
            _, _, _, p, ref = min(vertices, key=lambda x: x[:3])
            if ref[0] == "anchor":
                return p.copy(), ref[1]
            if self.window_.tool == "wire" and ref[0] in ("node", "conductor"):
                return p.copy(), None  # a new wire attaches in space, not only in this projection
            out = free.copy()
            out[[h, v]] = p[[h, v]]
            return out, None
        if edges:
            p, kind = min(edges, key=lambda x: x[:2])[2:]
            if self.window_.tool == "wire" and kind == "conductor":
                return p.copy(), None
            out = free.copy()
            out[[h, v]] = p[[h, v]]
            return out, None
        step = self.window_.grid_step()
        out = free.copy()
        out[h], out[v] = np.round(out[h] / step) * step, np.round(out[v] / step) * step
        return out, None

    # --- events ----------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        pos = event.position()
        if event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            if event.button() == Qt.MouseButton.RightButton and self.points:
                self.finish()
            else:
                self.pan_from = pos
            return
        if self.window_.tool == "select":
            item, index = self.pick(pos)
            if item is None:
                self.doc.select()
                self.pan_from = pos
                return
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.doc.select(*[r for r in self.doc.selection if r != item.ref], item.ref)
            else:
                self.doc.select(item.ref)
            if index is not None and item.draggable:
                self.drag = (item.ref, index, item.points[index].copy(), None, pos, False)
        elif not self._set_height(pos):
            point, anchor = self.snap(pos, self._drawing_base())
            # in plan a point takes the working height, unless it snapped onto something that has its own
            fresh = (self.projection == "plan" and self.window_.tool in ("wire", "cable") and anchor is None
                     and abs(point[2] - self.window_.work_height()) < 1e-6)
            self.window_.click(self, point, anchor, pos)
            self.camera.pending = np.round(point, 3) if fresh else None
        self._repaint()

    def _drawing_base(self) -> np.ndarray | None:
        """An elevation keeps the coordinate it cannot show from the previous point."""
        return self.points[-1] if self.points and self.projection != "plan" else None

    def _set_height(self, pos: QPointF) -> bool:
        """A click in an elevation above or below the point just placed in plan sets its height."""
        point = self.camera.pending
        if (point is None or not self.linked() or self.projection == "plan"
                or self.window_.tool not in ("wire", "cable") or abs(self.to_screen(point).x() - pos.x()) > PIXELS):
            return False
        self.camera.pending = None
        raised = point.copy()
        raised[2] = self.snap(pos, point)[0][2]
        if self.points and np.allclose(self.points[-1], point):
            self.points[-1], self.anchors_hit[-1] = raised, None
            return True
        return self.window_.raise_node(point, float(raised[2]))

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if self.pan_from is not None:
            d = pos - self.pan_from
            self.centre -= np.array([d.x(), -d.y()]) / self.scale
            self.pan_from = pos
        elif self.drag:
            ref, index, _start, _, origin, moved = self.drag
            if moved or (pos - origin).manhattanLength() > 3:
                base = next(i for i in self.visible_items() if i.ref == ref).points[index]
                point, anchor = self.snap(pos, base, ignore=ref)
                self.drag = (ref, index, point, anchor, origin, True)
        self.hover = self.snap(pos, self._drawing_base())[0]
        self.camera.cursor = (self.projection, self.hover)
        h, v = AXES[self.projection]
        self.cursor_moved.emit(f"{'XYZ'[h]} = {units.fmt(self.hover[h], 4)}   {'XYZ'[v]} = {units.fmt(self.hover[v], 4)}")
        self._repaint()

    def leaveEvent(self, _event) -> None:
        self.hover = self.camera.cursor = None
        self._repaint()

    def mouseReleaseEvent(self, event) -> None:
        self.pan_from = None
        if self.drag:
            ref, index, point, anchor, _, moved = self.drag
            self.drag = None
            if moved and ref[0] == "node":
                self.window_.drop_node(ref[1], point, anchor, lambda p: self._pixel(p), self._cursor(event))
            elif moved:
                self.doc.edit(lambda p: scene.set_vertex(p, ref, index, point, anchor))
        self.update()

    def _pixel(self, point) -> np.ndarray:
        q = self.to_screen(point)
        return np.array([q.x(), q.y()])

    @staticmethod
    def _cursor(event) -> np.ndarray:
        return np.array([event.position().x(), event.position().y()])

    def mouseDoubleClickEvent(self, event) -> None:
        if self.window_.tool == "select":
            item = self.pick(event.position())[0]
            if item is not None and item.ref[0] == "building":
                self.drag = None
                self.window_.edit_building(item.ref[1])
                return
        self.finish()

    def contextMenuEvent(self, event) -> None:
        if self.window_.tool != "select":
            return
        item = self.pick(QPointF(event.pos()))[0]
        if item is not None and item.ref[0] == "node":
            self.doc.select(item.ref)
            menu = QMenu(self)
            menu.addAction(self.window_.detach_action)
            menu.exec(event.globalPos())
        elif item is not None and item.ref[0] == "building":
            self.doc.select(item.ref)
            self.window_.building_menu(item.ref[1]).exec(event.globalPos())

    def finish(self) -> None:
        if self.points:
            self.window_.finish(self)

    def cancel(self) -> None:
        self.points, self.anchors_hit, self.drag, self.camera.pending = [], [], None, None
        self._repaint()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.finish()
        elif event.key() == Qt.Key.Key_Escape:
            self.cancel()
            self.window_.set_tool("select")
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:
        before = self.to_world(event.position())
        self.scale = float(np.clip(self.scale * 1.0015 ** event.angleDelta().y(), 0.02, 500))
        after = self.to_world(event.position())
        h, v = AXES[self.projection]
        self.centre += before[[h, v]] - after[[h, v]]
        self._repaint()

    def fit(self, skip: tuple[str, ...] = ()) -> None:
        """Frame the drawing; ``skip`` names kinds of object that do not count, however large they are."""
        items = [i for i in self.visible_items() if i.ref[0] not in skip]
        own = [i for i in items if not _imported(i)] or items  # frame the station, not the whole import
        points = [p for c in self.camera.canvases for i in own for p in c.outline(i)]
        if points:
            low, high = np.min(points, axis=0), np.max(points, axis=0)
            span = np.maximum(high - low, 40) * 1.25  # never frame just a point
            self.camera.focus = (low + high) / 2
            # linked views share one scale: the one that lets the drawing fit in every one of them
            self.scale = float(min(min(max(c.width(), 250) / span[AXES[c.projection][0]],
                                       max(c.height(), 180) / span[AXES[c.projection][1]])
                                   for c in self.camera.canvases))
        self._repaint()
