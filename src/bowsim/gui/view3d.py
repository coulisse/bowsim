"""3D viewport: scene, currents and radiation lobe (PyVista)."""

from __future__ import annotations

import itertools

import numpy as np
import pyvista as pv
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)
from pyvistaqt import QtInteractor

from bowsim.core_em.roof import PitchedRoof
from bowsim.gui import items as scene
from bowsim.gui import theme, tiles
from bowsim.gui.canvas import COLOURS, MATERIAL, MY_HOUSE, _imported
from bowsim.gui.drag3d import NodeDrag
from bowsim.schema.footprint import balcony_outline, contains
from bowsim.terrain_gis import earthworks, enu
from bowsim.terrain_gis.dem import Dem


def _clip(points: np.ndarray, side: np.ndarray, keep_positive: bool) -> np.ndarray:
    """Sutherland-Hodgman clip of a polygon (x, y rows) to one side of a line given by signed distances."""
    out = []
    for i in range(len(points)):
        j = (i + 1) % len(points)
        a, b = side[i] if keep_positive else -side[i], side[j] if keep_positive else -side[j]
        if a >= 0:
            out.append(points[i])
        if (a >= 0) != (b >= 0):
            out.append(points[i] + (points[j] - points[i]) * a / (a - b))
    return np.array(out)


def pitched_building(b, wall_colour: str, roof_colour: str) -> list[tuple[pv.PolyData, str]]:
    """Walls up to the roof surface plus the roof, for a gable or shed roof on any footprint.

    This is also the shape that enters the simulation, except that a gable roof on four corners has its ridge
    parallel to a wall there.
    """
    fp = np.array(b.footprint_xy, float)
    roof = PitchedRoof(b)
    height, ridge, shed = roof.height, roof.ridge, roof.shed
    walls, roofs = [], []
    t_all = roof.t(fp)
    for i in range(len(fp)):
        j = (i + 1) % len(fp)
        p, q = fp[i], fp[j]
        ring = [(*p, 0.0), (*q, 0.0), (*q, float(height(q)[0]))]
        if not shed and t_all[i] * t_all[j] < 0:  # the ridge crosses this wall
            m = p + (q - p) * t_all[i] / (t_all[i] - t_all[j])
            ring.append((*m, ridge))
        ring.append((*p, float(height(p)[0])))
        walls.append(ring)
    pieces = [fp] if shed else [part for part in (_clip(fp, t_all, True), _clip(fp, -t_all, True)) if len(part) >= 3]
    for part in pieces:
        roofs.append(np.column_stack((part, height(part))))

    def merge(rings):
        points, faces = [], []
        for ring in rings:
            faces += [len(ring), *range(len(points), len(points) + len(ring))]
            points += [list(v) for v in ring]
        return pv.PolyData(np.array(points), faces=faces).triangulate()

    return [(merge(walls), wall_colour), (merge([list(map(tuple, r)) for r in roofs]), roof_colour)]


def building_mesh(b) -> list[tuple[pv.PolyData, str]]:
    """(mesh, colour) for walls and roof."""
    fp = np.array([[x, y, 0.0] for x, y in b.footprint_xy])
    n, h = len(fp), b.eave_height_m
    top = fp + [0, 0, h]
    wall_colour = MY_HOUSE if b.is_host else MATERIAL[b.wall_material]
    roof_colour = {"clay_tiles": "#a0462d", "tiles": "#8d4b3a", "sheet_metal": "#90a4ae", "wood": "#8d6e63",
                   "concrete": "#9e9e9e"}[b.roof.material]
    ridge = b.roof.ridge_height_m
    if ridge and ridge > h and b.roof.type in ("gable", "shed") or (ridge and ridge > h and b.roof.type == "hip" and n != 4):
        return pitched_building(b, wall_colour, roof_colour)
    points = np.vstack((fp, top))
    faces = []
    for i in range(n):
        j = (i + 1) % n
        faces += [4, i, j, n + j, n + i]
    out = [(pv.PolyData(points, faces=faces), wall_colour)]
    if n == 4 and b.roof.type == "hip" and ridge:
        edge = fp[1] - fp[0]
        k = 0 if (abs(edge[0]) >= abs(edge[1])) == (b.roof.ridge_axis == "X") else 1
        q = [top[(k + i) % 4] for i in range(4)]
        r0, r1 = (q[0] + q[3]) / 2, (q[1] + q[2]) / 2
        r0[2] = r1[2] = ridge
        r0, r1 = r0 + (r1 - r0) * 0.25, r1 + (r0 - r1) * 0.25
        pts = np.array([*q, r0, r1])
        out.append((pv.PolyData(pts, faces=[4, 0, 1, 5, 4, 4, 3, 2, 5, 4, 3, 0, 3, 4, 3, 1, 2, 5]), roof_colour))
    else:
        out.append((pv.PolyData(top, faces=[n, *range(n)]).triangulate(), roof_colour))
    return out


def feature_mesh(f, level: float = 0.0) -> list[tuple[pv.PolyData, str, float]]:
    """(mesh, colour, opacity) for a balcony, grille, fence or pool; a pool is raised to ``level``."""
    colour = {"metal": "#455a64", "reinforced_concrete": "#9e9e9e", "wood": "#a67c52", "masonry": "#b0a090"}
    out = []

    def bars(a, b, low, high, step):
        a, b = np.array(a, float), np.array(b, float)
        count = max(1, round(float(np.linalg.norm(b - a)) / step))
        lines = [(np.array([*a, z]), np.array([*b, z])) for z in (low, high)]
        lines += [(np.array([*(a + (b - a) * i / count), low]), np.array([*(a + (b - a) * i / count), high]))
                  for i in range(count + 1)]
        points = np.array([p for line in lines for p in line])
        cells = np.column_stack((np.full(len(lines), 2), np.arange(2 * len(lines)).reshape(-1, 2)))
        out.append((pv.PolyData(points, lines=cells.ravel()).tube(radius=0.025), colour[f.material], 1.0))

    top = f.base_m + max(f.height_m, 0.05)
    if f.type == "balcony":
        a, b, c, d = balcony_outline(f)
        floor = np.array([[*q, f.base_m] for q in (a, b, c, d)])
        slab = pv.PolyData(floor, faces=[4, 0, 1, 2, 3]).extrude((0, 0, -0.15), capping=True)
        out.append((slab, colour["reinforced_concrete" if f.concrete_slab else "wood"], 1.0))
        for p, q in ((b, c), (c, d), (d, a)):
            bars(p, q, f.base_m, top, 0.15 if f.material == "metal" else 0.4)
    elif f.type == "pool":
        points = np.array([[*q, level + max(f.height_m, 0.03)] for q in f.points_xy])
        n = len(points)
        out.append((pv.PolyData(points, faces=[n, *range(n)]), "#29b6f6", 0.8))
        if f.height_m > 0:
            for p, q in zip(f.points_xy, [*f.points_xy[1:], f.points_xy[0]], strict=True):
                bars(p, q, level, level + f.height_m, 0.5)
    else:
        for p, q in itertools.pairwise(f.points_xy):
            bars(p, q, f.base_m, top, 0.15 if f.type == "grille" else 0.3)
    return out


def terrain_mesh(dem: Dem | None, half: float, cells: int = 100, edits=()) -> pv.StructuredGrid:
    """Ground surface: the elevation data (if any) plus the terrain edits."""
    x, y = np.meshgrid(np.linspace(-half, half, cells + 1), np.linspace(-half, half, cells + 1))
    z = (dem.height(x, y) if dem else np.zeros_like(x)) + earthworks.height(list(edits), x, y)
    return pv.StructuredGrid(x, y, z - 0.05)


def map_texture(source, origin, mesh: pv.DataSet, bounds: tuple[float, float, float, float], mpp: float):
    """Map tiles for ``mesh`` over (x0, x1, y0, y1) at about ``mpp`` metres per pixel.

    Sets the mesh texture coordinates. Tiles still downloading are left grey; None if none has arrived.
    """
    x_min, x_max, y_min, y_max = bounds
    zoom = tiles.zoom_for(mpp, origin.lat)
    lat, lon = enu.to_latlon(origin.lat, origin.lon, np.array([x_min, x_max]), np.array([y_max, y_min]))
    x0, y0 = (int(v) for v in tiles.tile_of(lat[0], lon[0], zoom))
    x1, y1 = (int(v) for v in tiles.tile_of(lat[1], lon[1], zoom))
    images = {(x, y): source.get(zoom, x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}
    if all(i is None for i in images.values()):
        return None
    canvas = QImage(256 * (x1 - x0 + 1), 256 * (y1 - y0 + 1), QImage.Format.Format_RGB888)
    canvas.fill(QColor("#d8d8d8"))
    painter = QPainter(canvas)
    for (x, y), image in images.items():
        if image is not None:
            painter.drawImage(256 * (x - x0), 256 * (y - y0), image)
    painter.end()
    lats, lons = enu.to_latlon(origin.lat, origin.lon, mesh.points[:, 0], mesh.points[:, 1])
    uv = np.array([tiles.tile_of(a, b, zoom) for a, b in zip(lats, lons, strict=True)])
    mesh.active_texture_coordinates = np.column_stack(((uv[:, 0] - x0) / (x1 - x0 + 1),
                                                       1 - (uv[:, 1] - y0) / (y1 - y0 + 1)))
    pixels = np.frombuffer(canvas.constBits(), np.uint8).reshape(canvas.height(), canvas.bytesPerLine())
    texture = pv.Texture(pixels[:, : canvas.width() * 3].reshape(canvas.height(), canvas.width(), 3).copy())
    texture.interpolate = True
    return texture


def paled(colour: str, amount: float = 0.55) -> str:
    """The colour blended with white."""
    rgb = [int(colour[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(c + (255 - c) * amount):02x}" for c in rgb)


STATION = np.zeros(3)  # the station point is the origin of the project frame


def _heading_pitch(offset, up) -> tuple[float, float]:
    """Heading and pitch (radians) of the camera seen from its focal point; straight down, ``up`` gives the heading."""
    run = float(np.hypot(offset[0], offset[1]))
    x, y = (offset[0], offset[1]) if run > 1e-6 * float(np.linalg.norm(offset)) else (-up[0], -up[1])
    return float(np.arctan2(y, x)), float(np.arctan2(offset[2], run))


def orbit(position, focal, up, pivot, heading: float, pitch: float) -> tuple[np.ndarray, np.ndarray]:
    """Camera position and focal point turned rigidly about ``pivot``, keeping the pitch between 0 and 89.5 degrees.

    ``pivot`` stays at the same place on the screen. Angles are in radians.
    """
    position, focal = np.asarray(position, float), np.asarray(focal, float)
    start_heading, start_pitch = _heading_pitch(position - focal, up)
    pitch = float(np.clip(start_pitch + pitch, 0.0, np.radians(89.5))) - start_pitch
    c, s = np.cos(heading), np.sin(heading)
    turn = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
    end = start_heading + heading
    axis = np.array([np.sin(end), -np.cos(end), 0.0])  # horizontal, to the right of the view
    cross = np.array([[0.0, -axis[2], axis[1]], [axis[2], 0.0, -axis[0]], [-axis[1], axis[0], 0.0]])
    tilt = np.eye(3) + np.sin(pitch) * cross + (1 - np.cos(pitch)) * cross @ cross  # Rodrigues
    matrix = tilt @ turn
    return pivot + matrix @ (position - pivot), pivot + matrix @ (focal - pivot)


def lobe_mesh(pattern: np.ndarray, column: int, centre, size: float, floor_db: float = 30.0,
              difference: bool = False) -> pv.StructuredGrid:
    """Lobe surface; radius proportional to dB above (max - floor), or |difference|."""
    az, el = np.unique(pattern[:, 0]), np.unique(pattern[:, 1])
    table = np.full((len(el), len(az)), np.nan)
    table[np.searchsorted(el, pattern[:, 1]), np.searchsorted(az, pattern[:, 0])] = pattern[:, column]
    table = np.column_stack((table, table[:, 0]))
    a, e = np.meshgrid(np.radians(np.append(az, az[0])), np.radians(el))
    if difference:
        radius = np.full(table.shape, size * 0.7)
    else:
        top = table.max()
        radius = size * np.clip(table - (top - floor_db), 0, None) / floor_db
    grid = pv.StructuredGrid(centre[0] + radius * np.cos(e) * np.sin(a), centre[1] + radius * np.cos(e) * np.cos(a),
                             centre[2] + radius * np.sin(e))
    grid["dB" if difference else "dBi"] = table.ravel(order="F")
    return grid


class View3D(QWidget):
    def __init__(self, document, window) -> None:
        super().__init__()
        self.doc, self.window_ = document, window
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(["Full scenario", "Reference", "Difference"])
        self.show_lobe = QCheckBox("Lobe")
        self.show_lobe.setChecked(True)
        self.opacity, self.size = QSlider(Qt.Orientation.Horizontal), QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(5, 100)
        self.opacity.setValue(45)
        self.size.setRange(2, 60)
        self.size.setValue(12)
        for slider in (self.opacity, self.size):
            slider.setMinimumWidth(70)
        self.turn = QCheckBox("Left button turns")
        self.turn.setChecked(True)
        self.turn.setToolTip("Left drag turns the view (right drag then moves it); untick to move with the left button "
                             "and turn with the right one. Wheel: zoom.")
        self.cuts = QCheckBox("Cut planes")
        self.cuts.setChecked(True)
        self.extent = QComboBox()
        for text, half in (("Ground: near", 0.0), ("Ground: 1 km", 1000.0), ("Ground: 3 km", 3000.0),
                           ("Ground: 6 km", 6000.0), ("Ground: 15 km", 15000.0)):
            self.extent.addItem(text, half)
        self.extent.currentIndexChanged.connect(self._extent_changed)
        for widget in (self.mode, self.show_lobe, QLabel("Opacity"), self.opacity, QLabel("Scale"), self.size,
                       self.cuts):
            bar.addWidget(widget)
        camera = QHBoxLayout()
        camera.addWidget(self.extent)
        camera.addWidget(self.turn)
        camera.addStretch(1)
        for text, tip, slot in (("◀", "Turn left (Left arrow)", lambda: self.turn_by(-15, 0)),
                                ("▶", "Turn right (Right arrow)", lambda: self.turn_by(15, 0)),
                                ("▲", "Look from higher (Up arrow)", lambda: self.turn_by(0, 10)),
                                ("▼", "Look from lower (Down arrow)", lambda: self.turn_by(0, -10)),
                                ("+", "Zoom in (+)", lambda: self.zoom_by(1.25)),
                                ("−", "Zoom out (-)", lambda: self.zoom_by(0.8)),
                                ("Fit", "Show everything again", self.fit_view)):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.setMaximumWidth(36 if len(text) == 1 else 40)
            button.clicked.connect(lambda _=False, f=slot: f())
            camera.addWidget(button)
        for name, view in (("Top", "xy"), ("Front", "xz"), ("Side", "yz"), ("3D", "iso")):
            button = QPushButton(name)
            button.setMaximumWidth(50)
            button.clicked.connect(lambda _=False, v=view: self.set_view(v))
            camera.addWidget(button)
        controls = QWidget()  # scrolls sideways, so that a narrow pane is not forced wide by the buttons
        column = QVBoxLayout(controls)
        column.setContentsMargins(0, 0, 0, 0)
        column.addLayout(bar)
        column.addLayout(camera)
        strip = QScrollArea()
        strip.setWidget(controls)
        strip.setWidgetResizable(True)
        strip.setFrameShape(QFrame.Shape.NoFrame)
        strip.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        strip.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        strip.setFixedHeight(controls.sizeHint().height() + strip.horizontalScrollBar().sizeHint().height() + 4)
        layout.addWidget(strip)
        self.controls = strip
        self.plotter = QtInteractor(self)
        layout.addWidget(self.plotter, 1)
        self.node_drag = NodeDrag(self)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color:palette(window-text); padding:2px")
        layout.addWidget(self.hint)
        self.apply_theme()
        self.plotter.add_axes(xlabel="East", ylabel="North", zlabel="Up")
        self.actors: dict[str, object] = {}
        self._first = True
        self._picking = False
        self._ground_mesh: pv.DataSet | None = None
        self._ground_half = 0.0
        # Map-like mouse: drag moves, right drag rotates, wheel zooms, double click centres.
        self.turn.toggled.connect(lambda _: self._mouse_style())
        self._mouse_style()
        self.plotter.track_click_position(self._double_clicked, side="left", double=True)
        self._detail_timer = QTimer(self)
        self._detail_timer.setSingleShot(True)
        self._detail_timer.setInterval(150)
        self._detail_timer.timeout.connect(self.update_detail)
        self.plotter.iren.add_observer("EndInteractionEvent", lambda *_: self._detail_timer.start())
        self._before: tuple | None = None
        self.plotter.iren.add_observer("StartInteractionEvent", lambda *_: self._remember_camera())
        self.plotter.iren.add_observer("InteractionEvent", lambda *_: self._interacting())
        for key, slot in (("Left", lambda: self.turn_by(-15, 0)), ("Right", lambda: self.turn_by(15, 0)),
                          ("Up", lambda: self.turn_by(0, 10)), ("Down", lambda: self.turn_by(0, -10)),
                          ("+", lambda: self.zoom_by(1.25)), ("-", lambda: self.zoom_by(0.8))):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
        for signal in (self.mode.currentIndexChanged, self.opacity.valueChanged, self.size.valueChanged):
            signal.connect(lambda _: self.refresh())
        for check in (self.show_lobe, self.cuts):
            check.toggled.connect(lambda _: self.refresh())
        for signal in (document.changed, document.selection_changed, document.layers_changed):
            signal.connect(self.refresh)

    def _mouse_style(self) -> None:
        left, right = ("rotate", "pan") if self.turn.isChecked() else ("pan", "rotate")
        self.plotter.enable_custom_trackball_style(left=left, middle="pan", right=right, shift_left=right,
                                                   shift_right=left)
        turn, move = ("Left drag", "Right drag") if left == "rotate" else ("Right drag", "Left drag")
        self.hint.setText(f"{turn}: turn · {move} or Shift + {turn.lower()}: pan (move) · Wheel: zoom · "
                          "Turns about the station · Drag a node to move it (Shift: height) · "
                          "Double click: edit a building, or centre here")
        self.plotter.setToolTip(self.hint.text())

    def _remember_camera(self) -> None:
        c = self.plotter.camera
        self._before = tuple(np.array(v) for v in (c.position, c.focal_point, c.up))

    def _interacting(self) -> None:
        """The trackball turns about the focal point: turn about the station instead."""
        camera = self.plotter.camera
        if self._before is not None:
            position, focal, up = self._before
            new, old = np.subtract(camera.position, camera.focal_point), position - focal
            turned = (np.allclose(camera.focal_point, focal)
                      and np.isclose(np.linalg.norm(new), np.linalg.norm(old))
                      and not np.allclose(new, old))
            if turned:
                heading, pitch = _heading_pitch(new, camera.up)
                start_heading, start_pitch = _heading_pitch(old, up)
                delta = (heading - start_heading + np.pi) % (2 * np.pi) - np.pi
                camera.position, camera.focal_point = map(tuple, orbit(position, focal, up, STATION, delta,
                                                                       pitch - start_pitch))
        self.keep_level()
        self.plotter.reset_camera_clipping_range()
        self._remember_camera()

    def keep_level(self) -> None:
        """Keep the horizon level and the view above the ground: the trackball otherwise rolls and flips."""
        camera = self.plotter.camera
        offset = np.subtract(camera.position, camera.focal_point)
        run = float(np.hypot(offset[0], offset[1]))
        pitch = float(np.degrees(np.arctan2(offset[2], run)))
        clamped = float(np.clip(pitch, 0.0, 89.5))
        if clamped != pitch:
            length = float(np.linalg.norm(offset))
            direction = offset[:2] / run if run > 1e-9 else np.array([0.0, -1.0])
            offset = np.array([*(direction * length * np.cos(np.radians(clamped))),
                               length * np.sin(np.radians(clamped))])
            camera.position = tuple(np.add(camera.focal_point, offset))
        camera.up = (0.0, 0.0, 1.0) if clamped < 89.4 else tuple(np.cross([0, 0, 1], [offset[0], offset[1], 0]))

    def turn_by(self, azimuth_deg: float, elevation_deg: float) -> None:
        camera = self.plotter.camera
        # A positive azimuth turns the view to the right.
        camera.position, camera.focal_point = map(tuple, orbit(
            camera.position, camera.focal_point, camera.up, STATION, np.radians(-azimuth_deg),
            np.radians(elevation_deg)))
        self.keep_level()
        self.plotter.render()
        self._detail_timer.start()

    def zoom_by(self, factor: float) -> None:
        camera = self.plotter.camera
        if camera.parallel_projection:
            camera.parallel_scale /= factor
        else:
            camera.Dolly(factor)  # moves in, so the clipping planes follow
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        self._detail_timer.start()

    def fit_view(self) -> None:
        self.frame()
        self.keep_level()
        self.update_detail()

    def _extent_changed(self) -> None:
        self.refresh()
        self.frame()
        self.update_detail()

    def _double_clicked(self, point) -> None:
        if point is None:
            return
        if self.window_.tool == "origin":
            self.window_.set_origin_from_map(float(point[0]), float(point[1]))
            self.look_at(0.0, 0.0)
            return
        x, y, z = (float(v) for v in point)
        for b in self.doc.project.environment.buildings:
            top = max(b.eave_height_m, b.roof.ridge_height_m or 0.0)
            near = [(x + dx, y + dy) for dx in (-0.05, 0.05) for dy in (-0.05, 0.05)]  # walls lie on the edge
            if 0.2 < z <= top + 0.2 and any(contains(b.footprint_xy, *q) for q in near):
                self.window_.edit_building(b.id)
                return
        self.look_at(x, y)

    def look_at(self, x: float, y: float) -> None:
        """Centre the camera on a ground position, keeping direction and distance."""
        camera = self.plotter.camera
        focus = np.array(camera.focal_point)
        shift = np.array([x, y, focus[2]]) - focus
        camera.position = tuple(np.array(camera.position) + shift)
        camera.focal_point = tuple(focus + shift)
        self.update_detail()

    def update_detail(self) -> None:
        """Sharp map patch around the point looked at: one texture over kilometres is too coarse."""
        source, origin = self.window_.map_source(), self.doc.project.project_meta.origin_wgs84
        if "detail" in self.actors:
            self.plotter.remove_actor(self.actors.pop("detail"), render=False)
        if source is None or origin is None or self._ground_mesh is None:
            self.plotter.render()
            return
        camera = self.plotter.camera
        distance = float(np.linalg.norm(np.subtract(camera.position, camera.focal_point)))
        visible = camera.parallel_scale if camera.parallel_projection else distance * np.tan(
            np.radians(camera.view_angle / 2))  # half of the height of the view, in metres
        half = self._ground_half
        size = float(np.clip(visible * 2, 50, half))
        if size < 0.6 * half:
            x, y = np.clip(camera.focal_point[:2], -half + size, half - size)
            bounds = (x - size, x + size, y - size, y + size)
            patch = self._ground_mesh.clip_box([*bounds, -1e5, 1e5], invert=False).extract_surface(
                algorithm="dataset_surface")
            if patch.n_points:
                patch.points[:, 2] += max(0.02, 0.001 * visible)  # above the coarse ground, below the station
                pixels = max(self.plotter.height() * self.devicePixelRatioF(), 256)
                texture = map_texture(source, origin, patch, bounds, max(2 * visible / pixels, size / 1024))
                if texture is not None:
                    self._add("detail", patch, texture=texture)
        self.plotter.render()

    def set_compact(self, compact: bool) -> None:
        """One of the four drawing views: only the picture, isometric, framed on the station."""
        self.controls.setVisible(not compact)
        self.hint.setVisible(not compact)
        if compact:
            self.plotter.disable_parallel_projection()
            self.plotter.view_isometric()
            self.frame(own=True)
            self.update_detail()

    def set_view(self, view: str) -> None:
        if view == "iso":
            self.plotter.disable_parallel_projection()
            self.plotter.view_isometric()
        else:
            self.plotter.enable_parallel_projection()
            {"xy": self.plotter.view_xy, "xz": self.plotter.view_xz, "yz": self.plotter.view_yz}[view]()
        self.frame()
        self.update_detail()

    def _add(self, name: str, mesh, **kwargs) -> None:
        kwargs.setdefault("pickable", not name.startswith(("lobe", "cut", "ground", "detail")))
        self.actors[name] = self.plotter.add_mesh(mesh, name=name, reset_camera=False, render=False, **kwargs)

    def apply_theme(self) -> None:
        colours = theme.colours()
        self.plotter.set_background(colours.view3d_background)
        self.plotter.render()

    def frame(self, own: bool = False) -> None:
        """Fit the station and antenna, not the (much larger) ground and map, with the station in the middle.

        ``own`` also leaves out the neighbours imported from the map.
        """
        items = [i for i in scene.items(self.doc.project) if scene.LAYER_OF[i.ref[0]] not in self.doc.hidden]
        if own:
            items = [i for i in items if not _imported(i)] or items
        points = [p for i in items for p in i.points]
        if not points:
            self.plotter.reset_camera()
            return
        reach = np.abs(np.array(points) - STATION).max(axis=0) + 2
        low, high = STATION - reach, STATION + reach
        self.plotter.reset_camera(bounds=(low[0], high[0], low[1], high[1], low[2], high[2]))

    def refresh(self) -> None:
        view = None if self._first else self._camera_state()
        self._rebuild()
        if view is not None:
            self._restore_camera(view)

    def _camera_state(self) -> tuple:
        c = self.plotter.camera
        return c.position, c.focal_point, c.up, c.view_angle, c.parallel_scale

    def _restore_camera(self, state: tuple) -> None:
        c = self.plotter.camera
        c.position, c.focal_point, c.up, c.view_angle, c.parallel_scale = state
        self.plotter.reset_camera_clipping_range()

    def _rebuild(self) -> None:
        for actor in self.actors.values():
            self.plotter.remove_actor(actor, render=False)
        self.actors.clear()
        for title in list(self.plotter.scalar_bars.keys()):
            self.plotter.remove_scalar_bar(title, render=False)
        project = self.doc.project
        scene_items = [i for i in scene.items(project) if scene.LAYER_OF[i.ref[0]] not in self.doc.hidden]
        everything = np.array([p for i in scene_items for p in i.points])
        low, high = everything.min(axis=0) - 8, everything.max(axis=0) + 8
        self._ground(low, high)
        result = self.window_.current_result()
        errors = self.window_.problem_refs()
        for item in scene_items:
            kind, key = item.ref
            name = f"{kind}:{key}"
            selected = item.ref in self.doc.selection
            # A selection shows the colour of its tool button; the rest is paled so that it stands out.
            colour = "#ff1744" if item.ref in errors else COLOURS[kind] if selected or not self.doc.selection \
                else paled(COLOURS[kind])
            size = 0.12
            if kind == "building":
                b = scene.model_of(project, item.ref)
                for i, (mesh, material) in enumerate(building_mesh(b)):
                    self._add(f"{name}#{i}", mesh, color=colour if selected or item.ref in errors else material,
                              opacity=0.55, show_edges=True)
                if b.metal_gutters:
                    ring = [p + [0, 0, b.eave_height_m] for p in item.points]
                    self._add(f"{name}#g", pv.lines_from_points(np.array(ring + ring[:1])).tube(radius=0.08),
                              color="#607d8b")
            elif kind == "obstacle":
                o = scene.model_of(project, item.ref)
                if o.type == "overhead_line":
                    self._add(name, pv.lines_from_points(np.array(item.points)).tube(radius=0.05), color=colour)
                else:
                    base = item.points[0]
                    self._add(name, pv.Cylinder(center=base + [0, 0, o.height_m / 2], direction=(0, 0, 1),
                                                radius=max(o.diameter_mm / 2000, 0.08), height=o.height_m),
                              color=colour if selected else "#6d4c41" if o.type == "tree" else "#757575")
                    if o.type == "tree" and o.crown_radius_m > 0:
                        self._add(f"{name}#c", pv.Sphere(radius=o.crown_radius_m,
                                                         center=base + [0, 0, o.height_m - o.crown_radius_m]),
                                  color=colour, opacity=0.3)
            elif kind in ("zone", "boundary"):
                if kind == "zone":
                    floor = np.array(item.points) + [0, 0, 0.04]
                    self._add(f"{name}#f", pv.PolyData(floor, faces=[len(floor), *range(len(floor))]),
                              color=colour, opacity=0.25)
                for level in (0.1, item.height) if kind == "zone" else (0.15,):
                    ring = np.array([*item.points, item.points[0]]) + [0, 0, level]
                    self._add(f"{name}#{level}", pv.lines_from_points(ring).tube(radius=0.05), color=colour)
            elif kind == "feature":
                f = scene.model_of(project, item.ref)
                level = self._ground_level(f.points_xy) if f.type == "pool" else 0.0
                for i, (mesh, material, opacity) in enumerate(feature_mesh(f, level)):
                    self._add(f"{name}#{i}", mesh, color=colour if selected else material, opacity=opacity)
            elif kind == "box":
                a, b_ = item.points
                self._add(name, pv.Box(bounds=(a[0], b_[0], a[1], b_[1], a[2], b_[2])), color=colour, opacity=0.2)
            elif kind == "pv":
                self._add(name, pv.PolyData(np.array(item.points), faces=[len(item.points),
                                                                         *range(len(item.points))]), color=colour)
            elif kind in ("conductor", "cable", "radial", "downpipe"):
                pts = np.array(item.points if kind != "downpipe"
                               else [item.points[0], item.points[0] + [0, 0, item.height]])
                if result is None or kind in ("radial", "downpipe"):
                    self._add(name, pv.lines_from_points(pts).tube(radius=0.06 if kind != "conductor" else 0.08),
                              color=colour)
            elif kind == "earthwork":
                e = scene.model_of(project, item.ref)
                top = float(earthworks.height([e], *e.centre_xy))
                self._add(name, pv.Sphere(radius=0.6, center=[*e.centre_xy, top]), color=colour)
            else:
                size = {"feed": 0.28, "anchor": 0.22, "shack": 0.35, "node": 0.14, "load": 0.2, "choke": 0.2,
                        "source": 0.2}[kind]
                self._add(name, pv.Sphere(radius=size, center=item.points[0]), color=colour,
                          opacity=0.5 if kind == "anchor" else 1.0)
        if result is not None:
            self._currents(result)
            if self.show_lobe.isChecked():
                self._lobe(result, everything)
        if not self._picking:
            self.plotter.enable_mesh_picking(self._picked, use_actor=True, show=False, show_message=False,
                                             left_clicking=True)
            self._picking = True
        if self._first:
            self.plotter.view_isometric()
            self.frame()
            self._first = False
        self.update_detail()

    def _ground_level(self, points) -> float:
        """Highest drawn ground around an outline, so that something flat on it is not buried."""
        dem, edits = self.window_.dem(), self.doc.project.environment.terrain_edits
        if not dem and not edits:
            return 0.0
        low, high = np.min(points, axis=0) - self._cell, np.max(points, axis=0) + self._cell
        x, y = np.meshgrid(np.linspace(low[0], high[0], 15), np.linspace(low[1], high[1], 15))
        z = (dem.height(x, y) if dem else np.zeros_like(x)) + earthworks.height(list(edits), x, y)
        return max(float(z.max()), 0.0)

    def _ground(self, low, high) -> None:
        """Flat plane, or the elevation data (with the map on it when the map is switched on)."""
        dem, origin = self.window_.dem(), self.doc.project.project_meta.origin_wgs84
        source = self.window_.map_source()
        self._ground_mesh = None
        edits = self.doc.project.environment.terrain_edits
        half = float(self.extent.currentData()
                     or max(np.abs([*low[:2], *high[:2]]).max() * 1.5, 300 if (dem or source or edits) else 0))
        if dem is None and source is None and not edits:
            ground = pv.Plane(center=((low[0] + high[0]) / 2, (low[1] + high[1]) / 2, -0.02),
                              i_size=high[0] - low[0], j_size=high[1] - low[1], i_resolution=10, j_resolution=10)
            self._add("ground", ground, color="#c8d6b9", show_edges=True, edge_color="#b0c0a0")
            return
        self._cell = 2 * half / (200 if edits else 100)
        if dem or edits:
            mesh = terrain_mesh(dem, half, 200 if edits else 100, edits)
        else:
            x, y = np.meshgrid(np.linspace(-half, half, 21), np.linspace(-half, half, 21))
            mesh = pv.StructuredGrid(x, y, np.full_like(x, -0.05))
        texture = None
        if source and origin:
            # The detail patch is cut from this very triangulation, so the two surfaces cannot cross.
            mesh = mesh.extract_surface(algorithm="dataset_surface").triangulate()
            self._ground_mesh, self._ground_half = mesh, half
            texture = map_texture(source, origin, mesh, (-half, half, -half, half), 2 * half / 1024)
        if texture is not None:
            self._add("ground", mesh, texture=texture)
            self.actors["ground_credit"] = self.plotter.add_text(tiles.CREDIT, position="lower_right", font_size=8,
                                                                 color="black", name="ground_credit")
        else:
            self._add("ground", mesh, color="#c8d6b9", show_edges=True, edge_color="#a5b595")

    def _currents(self, result) -> None:
        """Colour-coded currents on antenna and shield (RMS amperes at TX power)."""
        s = result.full
        keep = [i for i, role in enumerate(s.segment_role) if role in ("antenna", "feed", "shield")]
        points = s.segment_ends[keep].reshape(-1, 3)
        lines = np.column_stack((np.full(len(keep), 2), np.arange(0, 2 * len(keep), 2),
                                 np.arange(1, 2 * len(keep), 2)))
        mesh = pv.PolyData(points, lines=lines.ravel())
        mesh.cell_data["A rms"] = s.segment_current_a[keep]
        self._add("current", mesh.tube(radius=0.09), scalars="A rms", cmap="plasma",
                  scalar_bar_args={"title": "A rms", "vertical": True, "position_x": 0.02, "position_y": 0.25,
                                   "height": 0.5, "width": 0.07, "color": "black"})

    def _lobe(self, result, everything) -> None:
        conductors = [p for i in scene.items(self.doc.project) if i.ref[0] == "conductor" for p in i.points]
        centre = np.mean(conductors, axis=0)
        size = float(self.size.value())
        mode = self.mode.currentText()
        alpha = self.opacity.value() / 100
        bar = {"vertical": True, "position_x": 0.88, "position_y": 0.2, "height": 0.6, "width": 0.07,
               "color": "black"}
        if mode == "Difference":
            grid = lobe_mesh(result.difference, 4, centre, size, difference=True)
            self._add("lobe", grid, scalars="dB", cmap="coolwarm", clim=(-10, 10), opacity=alpha,
                      scalar_bar_args=bar | {"title": "dB"})
        else:
            s = result.full if mode == "Full scenario" else result.reference
            grid = lobe_mesh(s.pattern, 4, centre, size)
            self._add("lobe", grid, scalars="dBi", cmap="turbo", clim=(s.max_gain_dbi - 30, s.max_gain_dbi),
                      opacity=alpha, scalar_bar_args=bar | {"title": "dBi"})
        if self.cuts.isChecked():
            elevation, azimuth = self.window_.cut_angles()
            t = np.linspace(0, 2 * np.pi, 121)
            e = np.radians(elevation)
            ring = centre + size * np.column_stack((np.cos(e) * np.sin(t), np.cos(e) * np.cos(t),
                                                    np.full_like(t, np.sin(e))))
            self._add("cut_el", pv.lines_from_points(ring), color="black", line_width=2)
            a, u = np.radians(azimuth), np.linspace(0, np.pi, 91)
            arc = centre + size * np.column_stack((np.cos(u) * np.sin(a), np.cos(u) * np.cos(a), np.sin(u)))
            self._add("cut_az", pv.lines_from_points(arc), color="#d50000", line_width=2)

    def _picked(self, actor) -> None:
        for name, candidate in self.actors.items():
            if candidate is actor:
                kind, _, key = name.split("#")[0].partition(":")
                for item in scene.items(self.doc.project):
                    if item.ref[0] == kind and str(item.ref[1]) == key:
                        self.doc.select(item.ref)
                        return

    def close_view(self) -> None:
        self.plotter.close()
