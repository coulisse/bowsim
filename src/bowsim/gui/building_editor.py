"""Editor of one building at a time, with handles to drag in a large 3D view."""

from __future__ import annotations

import numpy as np
import pyvista as pv
from PySide6.QtCore import QEvent, QPointF, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
)
from pyvistaqt import QtInteractor

from bowsim.core_em.roof import ridge_along_walls, turn
from bowsim.gui import items as scene
from bowsim.gui import theme
from bowsim.gui.forms import ModelForm, replace_form
from bowsim.gui.unitspin import LengthSpin
from bowsim.gui.view3d import building_mesh, feature_mesh, map_texture
from bowsim.schema import footprint as fp
from bowsim.schema.models import Building

GRAB_PIXELS = 14
STEP_M = 0.1  # dragged positions and heights are rounded to this
MIN_HEIGHT_M = 1.0
HINT = ("Drag: yellow = corner · white = whole wall · green = wall height · red = ridge · blue = move the building.  "
        "Elsewhere: drag moves the view, right drag rotates, wheel zooms, double click edits another building.")
HANDLE_COLOURS = {"corner": "#ffd600", "side": "#ffffff", "eave": "#00c853", "ridge": "#ff1744", "move": "#2979ff"}


def _round(value: float) -> float:
    return round(round(value / STEP_M) * STEP_M, 3)


def pitched(b: Building) -> bool:
    return b.roof.type != "flat" and len(b.footprint_xy) == 4 and b.roof.ridge_height_m is not None


def handles(b: Building) -> list[tuple[str, int, np.ndarray]]:
    """(kind, corner or side number, position) of everything that can be dragged."""
    h = b.eave_height_m
    p = np.array(b.footprint_xy, float)
    middle = (p + np.roll(p, -1, axis=0)) / 2
    centre = p.mean(axis=0)
    out = [("corner", i, np.array([*q, h])) for i, q in enumerate(p)]
    out += [("side", i, np.array([*q, h / 2])) for i, q in enumerate(middle)]
    out += [("eave", i, np.array([*q, h])) for i, q in enumerate(middle)]
    if pitched(b):
        out.append(("ridge", 0, np.array([*centre, b.roof.ridge_height_m])))
    out.append(("move", 0, np.array([*centre, 0.0])))
    return out


def dragged(b: Building, kind: str, index: int, delta: np.ndarray) -> Building:
    """The building after dragging a handle by ``delta`` (east, north, up)."""
    out = b.model_copy(deep=True)
    dx, dy, dz = (float(v) for v in delta)
    if kind == "corner":
        x, y = b.footprint_xy[index]
        out.footprint_xy[index] = (_round(x + dx), _round(y + dy))
    elif kind == "side":
        out.footprint_xy = fp.push_side(b.footprint_xy, index, _round(float(fp.outward_normal(
            b.footprint_xy, index) @ (dx, dy))))
    elif kind == "move":
        def move(v):
            return (round(v[0] + _round(dx), 3), round(v[1] + _round(dy), 3), *v[2:])

        out.footprint_xy = [move(v) for v in b.footprint_xy]
        out.downpipes_xy = [move(v) for v in b.downpipes_xy]
        out.roof.pv_polygons_3d = [[move(v) for v in poly] for poly in b.roof.pv_polygons_3d]
    elif kind == "eave":
        out.eave_height_m = max(MIN_HEIGHT_M, _round(b.eave_height_m + dz))
        if b.roof.ridge_height_m is not None:  # the roof goes up and down with the walls
            out.roof.ridge_height_m = round(b.roof.ridge_height_m + out.eave_height_m - b.eave_height_m, 3)
    elif kind == "ridge":
        out.roof.ridge_height_m = max(b.eave_height_m + STEP_M, _round(b.roof.ridge_height_m + dz))
    return out


class BuildingEditor(QDialog):
    def __init__(self, window, building_id: str) -> None:
        super().__init__(window)
        self.window_, self.doc = window, window.doc
        self.building_id = building_id
        self.feature_id: str | None = None
        self.corner: int | None = None
        self.side: int | None = None
        self._drag = None  # (kind, index, building before, grab point, preview)
        self._framed: str | None = None
        self._actors: list = []
        self.resize(1200, 800)

        layout = QHBoxLayout(self)
        left = QVBoxLayout()
        layout.addLayout(left, 1)
        bars = (QHBoxLayout(), QHBoxLayout(), QHBoxLayout())
        self.buttons: dict[str, QPushButton] = {}
        self.ridge_angle = QDoubleSpinBox()
        self.ridge_angle.setRange(-180.0, 180.0)
        self.ridge_angle.setDecimals(1)
        self.ridge_angle.setPrefix("Ridge ")
        self.ridge_angle.setSuffix("°")
        self.ridge_angle.setKeyboardTracking(False)  # a typed angle is applied when complete
        self.ridge_angle.setToolTip("Direction of the ridge, turned from its axis (counter-clockwise)")
        self.ridge_angle.valueChanged.connect(self.set_ridge_angle)
        self.depth = LengthSpin()
        self.depth.setDecimals(3)
        self.depth.setRange(0.5, 100.0)
        self.depth.setValue(4.0)
        self.depth.setToolTip("Depth of a new body")
        for bar, names in zip(bars, (
                (("Add corner", self.add_corner), ("Remove corner", self.remove_corner),
                 ("Make rectangular", self.make_rectangular), ("Rotate left", lambda: self.rotate(5)),
                 ("Rotate right", lambda: self.rotate(-5)), ("Add body", self.add_body)),
                (("New building", self.new_building), ("Delete building", self.delete_building),
                 ("Add balcony", lambda: self.add_accessory("balcony")),
                 ("Add grille", lambda: self.add_accessory("grille")),
                 ("Undo", self.doc.undo), ("Redo", self.doc.redo), ("Top view", lambda: self.view("top")),
                 ("3D view", lambda: self.view("iso"))),
                (("Turn roof left", lambda: self.turn_roof(5)), ("Turn roof right", lambda: self.turn_roof(-5)),
                 ("Roof along walls", self.align_roof))), strict=True):
            for text, slot in names:
                button = self.buttons[text] = QPushButton(text)
                button.setAutoDefault(False)
                button.clicked.connect(lambda _=False, s=slot: s())
                bar.addWidget(button)
                if text == "Add body":
                    bar.addWidget(self.depth)
                if text == "Turn roof right":
                    bar.addWidget(self.ridge_angle)
            bar.addStretch(1)
            left.addLayout(bar)
        self.plotter = QtInteractor(self)
        left.addWidget(self.plotter, 1)
        hint = QLabel(HINT)
        hint.setWordWrap(True)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color: #b00020")
        left.addWidget(hint)
        left.addWidget(self.status)

        right = QVBoxLayout()
        layout.addLayout(right)
        self.part = QComboBox()
        self.part.setToolTip("The building, or one of its balconies and window grilles")
        self.part.textActivated.connect(lambda _: self.show_part(self.part.currentData()))
        right.addWidget(self.part)
        self.delete_part = QPushButton("Delete accessory")
        self.delete_part.setAutoDefault(False)
        self.delete_part.clicked.connect(lambda _=False: self.delete_accessory())
        right.addWidget(self.delete_part)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFixedWidth(300)
        right.addWidget(self.scroll)
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        right.addWidget(close)

        self.plotter.set_background(theme.colours().view3d_background)
        self.plotter.add_axes(xlabel="East", ylabel="North", zlabel="Up")
        self.plotter.enable_custom_trackball_style(left="pan", middle="pan", right="rotate", shift_left="rotate",
                                                   shift_right="pan")
        self.plotter.installEventFilter(self)
        for keys, slot in ((QKeySequence.StandardKey.Undo, self.doc.undo),
                           (QKeySequence.StandardKey.Redo, self.doc.redo),
                           (QKeySequence.StandardKey.Delete, self.remove_corner)):
            QShortcut(QKeySequence(keys), self).activated.connect(slot)
        self._tiles_timer = QTimer(self)
        self._tiles_timer.setSingleShot(True)
        self._tiles_timer.setInterval(300)
        self._tiles_timer.timeout.connect(self.draw)
        self.doc.changed.connect(self.refresh)
        self.doc.message.connect(self.status.setText)
        if window.tiles is not None:
            window.tiles.arrived.connect(self._tiles_arrived)
        self.finished.connect(lambda _: self._close())
        self.refresh()

    def _close(self) -> None:
        self.doc.changed.disconnect(self.refresh)
        self.doc.message.disconnect(self.status.setText)
        if self.window_.tiles is not None:
            self.window_.tiles.arrived.disconnect(self._tiles_arrived)
        self.plotter.close()

    def _tiles_arrived(self, *_) -> None:
        self._tiles_timer.start()

    # --- model ------------------------------------------------------------
    def building(self) -> Building | None:
        return next((b for b in self.doc.project.environment.buildings if b.id == self.building_id), None)

    def accessories(self) -> list:
        return [f for f in self.doc.project.environment.features if f.building_id == self.building_id]

    def show_part(self, feature_id: str | None) -> None:
        self.feature_id = feature_id
        self.refresh()

    def add_accessory(self, kind: str) -> None:
        b = self.building()
        if b is None or self.side is None:
            self.status.setText("First click the white handle of the wall it goes on")
            return
        features = self.doc.project.environment.features
        identifier = scene.next_id(f"{kind}_", [f.id for f in features])
        feature = fp.attached_feature(kind, identifier, b, self.side)
        self.feature_id = identifier
        self.status.clear()
        self.doc.edit(lambda p: p.environment.features.append(feature))

    def delete_accessory(self) -> None:
        identifier, self.feature_id = self.feature_id, None
        if identifier:
            self.doc.edit(lambda p: scene.delete(p, ("feature", identifier)))

    def commit_feature(self, name: str, value) -> None:
        identifier = self.feature_id

        def apply(project):
            target = scene.model_of(project, ("feature", identifier))
            setattr(target, name, value() if callable(value) else value)

        self.doc.edit(apply)

    def show_building(self, identifier: str) -> None:
        self.building_id, self.corner, self.side, self.feature_id = identifier, None, None, None
        self.refresh()

    def commit(self, building: Building) -> bool:
        if not fp.is_simple(building.footprint_xy):
            self.status.setText("Change rejected: the walls would cross or touch each other")
            self.draw()
            return False

        def apply(project):
            buildings = project.environment.buildings
            index = next(i for i, b in enumerate(buildings) if b.id == building.id)
            old, new = np.array(buildings[index].footprint_xy), np.array(building.footprint_xy)
            buildings[index] = building
            # Balconies and grilles go with a building that is moved as a whole.
            if old.shape == new.shape and np.allclose(new - old, new[0] - old[0], atol=2e-3):
                dx, dy = new[0] - old[0]
                for f in project.environment.features:
                    if f.building_id == building.id:
                        f.points_xy = [(round(float(x + dx), 3), round(float(y + dy), 3)) for x, y in f.points_xy]

        self.status.clear()
        return self.doc.edit(apply)

    def commit_field(self, name: str, value) -> None:
        """A change made in the property form."""
        b = self.building()
        data = b.model_dump(by_alias=True)
        data[name] = value() if callable(value) else value
        try:
            out = Building.model_validate(data)
        except ValueError as error:
            self.status.setText(f"Change rejected: {error}")
            return
        fp.ensure_roof(out)
        self.commit(out)

    def _change_outline(self, make) -> None:
        b = self.building()
        if b is None:
            return
        try:
            outline = make(b.footprint_xy)
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.commit(b.model_copy(update={"footprint_xy": outline}, deep=True))

    def add_corner(self) -> None:
        if self.side is None:
            self.status.setText("First click the white handle of the wall that gets the new corner")
            return
        side, self.side = self.side, None
        self.corner = side + 1
        self._change_outline(lambda p: fp.insert_corner(p, side))

    def remove_corner(self) -> None:
        if self.corner is None:
            self.status.setText("First click the yellow handle of the corner to remove")
            return
        corner, self.corner = self.corner, None
        self._change_outline(lambda p: fp.remove_corner(p, corner))

    def make_rectangular(self) -> None:
        self.corner = self.side = None
        self._change_outline(fp.bounding_rectangle)

    def rotate(self, angle: float) -> None:
        b = self.building()
        if b is None:
            return
        try:
            outline = fp.rotate(b.footprint_xy, angle)
        except ValueError as error:
            self.status.setText(str(error))
            return
        roof = b.roof.model_copy(update={"ridge_angle_deg": turn(b.roof.ridge_angle_deg + angle)})
        self.commit(b.model_copy(update={"footprint_xy": outline, "roof": roof}, deep=True))

    def turn_roof(self, angle: float) -> None:
        self._set_ridge_angle(lambda b: turn(b.roof.ridge_angle_deg + angle))

    def align_roof(self) -> None:
        self._set_ridge_angle(ridge_along_walls, ridge_offset_m=0.0)

    def set_ridge_angle(self, angle: float) -> None:
        b = self.building()
        if b is not None and round(angle, 1) != round(b.roof.ridge_angle_deg, 1):
            self._set_ridge_angle(lambda _: angle)

    def _set_ridge_angle(self, angle_of, **also) -> None:
        b = self.building()
        if b is None:
            return
        roof = b.roof.model_copy(update={"ridge_angle_deg": angle_of(b), **also})
        self.commit(b.model_copy(update={"roof": roof}, deep=True))

    def _append(self, make_outline, like: Building | None) -> None:
        identifier = scene.next_id("building_", [b.id for b in self.doc.project.environment.buildings])
        if like:
            new = like.model_copy(deep=True, update={"id": identifier, "footprint_xy": make_outline, "source": "",
                                                     "estimated": [], "downpipes_xy": []})
            new.roof.pv_polygons_3d = []
        else:
            new = Building(id=identifier, footprint_xy=make_outline, eave_height_m=6.0)
        previous = self.building_id
        self.building_id, self.corner, self.side = identifier, None, None

        def apply(project):
            project.environment.buildings.append(new)
            if like is None and not any(b.is_host for b in project.environment.buildings):
                fp.mark_house(project.environment.buildings)

        if not self.doc.edit(apply):
            self.show_building(previous)

    def add_body(self) -> None:
        """A rectangle against the selected wall, with its own height and roof."""
        b = self.building()
        if b is None or self.side is None:
            self.status.setText("First click the white handle of the wall the new body leans against")
            return
        self._append(fp.adjacent_body(b.footprint_xy, self.side, self.depth.value()), b)

    def new_building(self) -> None:
        x, y = (float(v) for v in self.window_.views["plan"].centre)
        self._append(fp.rectangle(_round(x), _round(y), 10.0, 8.0), None)

    def delete_building(self) -> None:
        identifier = self.building_id
        if self.building() is not None and self.doc.edit(lambda p: scene.delete(p, ("building", identifier))):
            self.status.setText("Building deleted (Undo brings it back)")

    # --- drawing ----------------------------------------------------------
    def refresh(self) -> None:
        b = self.building()
        self.setWindowTitle(f"Edit building {b.id}{' - my house' if b.is_host else ''}" if b else "Edit building")
        feature = next((f for f in self.accessories() if f.id == self.feature_id), None)
        self.feature_id = feature.id if feature else None
        self.part.clear()
        self.part.addItem("Building", None)
        for f in self.accessories():
            self.part.addItem(f.id, f.id)
        self.part.setCurrentIndex(max(0, self.part.findData(self.feature_id)))
        self.delete_part.setEnabled(feature is not None)
        if b:
            form = (ModelForm(feature, self.commit_feature, {}, exclude=("id", "type", "building_id")) if feature
                    else ModelForm(b, self.commit_field, {}, exclude=("id",)))
            replace_form(self.scroll, form, (b.id, self.feature_id))
            for button in self.scroll.widget().findChildren(QPushButton):
                button.setAutoDefault(False)  # Enter in a field must not press "Add row"
            if self.corner is not None and self.corner >= len(b.footprint_xy):
                self.corner = None
            if b.roof.type == "hip" and len(b.footprint_xy) != 4:
                self.status.setText("A hip roof needs 4 corners: use Make rectangular, or build the house from "
                                    "rectangles with Add body")
        elif old := self.scroll.takeWidget():
            old.deleteLater()
        self.ridge_angle.setEnabled(b is not None and b.roof.type != "flat")
        self.ridge_angle.blockSignals(True)
        self.ridge_angle.setValue(b.roof.ridge_angle_deg if b else 0.0)
        self.ridge_angle.blockSignals(False)
        for name in ("Turn roof left", "Turn roof right", "Roof along walls"):
            self.buttons[name].setEnabled(b is not None and b.roof.type != "flat")
        for name in ("Add corner", "Remove corner", "Make rectangular", "Rotate left", "Rotate right", "Add body",
                     "Delete building", "Add balcony", "Add grille"):
            self.buttons[name].setEnabled(b is not None)
        self.draw()
        if b and self._framed != b.id:
            self._framed = b.id
            self.view("iso")

    def _add(self, mesh, **kwargs) -> None:
        self._actors.append(self.plotter.add_mesh(mesh, render=False, reset_camera=False, pickable=False, **kwargs))

    def draw(self) -> None:
        for actor in self._actors:
            self.plotter.remove_actor(actor, render=False)
        self._actors.clear()
        b = self._drag[4] if self._drag else self.building()
        if b is not None:
            self._ground(np.mean(b.footprint_xy, axis=0))
        for other in self.doc.project.environment.buildings:
            if b is None or other.id != b.id:
                for mesh, _ in building_mesh(other):
                    self._add(mesh, color="#b0bec5", opacity=0.25, show_edges=True)
        for f in self.doc.project.environment.features:
            for mesh, colour, opacity in feature_mesh(f):
                self._add(mesh, color="#ffd600" if f.id == self.feature_id else colour, opacity=opacity)
        if b is not None:
            for mesh, colour in building_mesh(b):
                self._add(mesh, color=colour, opacity=0.6, show_edges=True, line_width=2)
            for kind, index, position in handles(b):
                chosen = (kind == "corner" and index == self.corner) or (kind == "side" and index == self.side)
                self._add(pv.PolyData(position[None, :]), color="#d500f9" if chosen else HANDLE_COLOURS[kind],
                          point_size=18 if chosen else 14, render_points_as_spheres=True)
        self.plotter.render()

    def _ground(self, centre) -> None:
        half = 40.0
        plane = pv.Plane(center=(centre[0], centre[1], -0.05), i_size=2 * half, j_size=2 * half, i_resolution=8,
                         j_resolution=8)
        source, origin = self.window_.map_source(), self.doc.project.project_meta.origin_wgs84
        texture = None
        if source is not None and origin is not None:
            bounds = (centre[0] - half, centre[0] + half, centre[1] - half, centre[1] + half)
            texture = map_texture(source, origin, plane, bounds, 0.15)
        if texture is None:
            self._add(plane, color="#e8e8e8", show_edges=True, edge_color="#cccccc")
        else:
            self._add(plane, texture=texture)

    def view(self, which: str) -> None:
        b = self.building()
        if b is None:
            return
        p = np.array(b.footprint_xy)
        focus = np.array([*p.mean(axis=0), b.eave_height_m / 2])
        size = max(float(np.ptp(p, axis=0).max()), b.eave_height_m * 2, 8.0)
        camera = self.plotter.camera
        camera.focal_point = tuple(focus)
        direction = np.array([0.0, 0.0, 1.0] if which == "top" else [-0.55, -0.7, 0.5])
        camera.position = tuple(focus + direction / np.linalg.norm(direction) * size * 3.2)
        camera.up = (0.0, 1.0, 0.0) if which == "top" else (0.0, 0.0, 1.0)
        self.plotter.renderer.ResetCameraClippingRange()
        self.plotter.render()

    # --- mouse ------------------------------------------------------------
    def _scale(self) -> tuple[float, float]:
        """Render-window pixels per widget unit (differs from 1 on high-density screens), and height."""
        width, height = self.plotter.render_window.GetSize()
        return width / max(self.plotter.width(), 1), float(height)

    def screen_position(self, xyz) -> QPointF:
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(float(xyz[0]), float(xyz[1]), float(xyz[2]), 1.0)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        scale, height = self._scale()
        return QPointF(x / scale, (height - y) / scale)

    def _ray(self, pos: QPointF) -> tuple[np.ndarray, np.ndarray]:
        renderer = self.plotter.renderer
        scale, height = self._scale()
        ends = []
        for depth in (0.0, 1.0):
            renderer.SetDisplayPoint(pos.x() * scale, height - pos.y() * scale, depth)
            renderer.DisplayToWorld()
            x, y, z, w = renderer.GetWorldPoint()
            ends.append(np.array([x, y, z]) / w)
        direction = ends[1] - ends[0]
        return ends[0], direction / np.linalg.norm(direction)

    def _on_drag_surface(self, pos: QPointF, kind: str, handle: np.ndarray) -> np.ndarray | None:
        """The point the mouse means: on the level plane of the handle, or on its vertical line."""
        origin, d = self._ray(pos)
        if kind in ("eave", "ridge"):
            if 1 - d[2] ** 2 < 0.02:  # looking straight down: a height cannot be judged
                self.status.setText("Heights cannot be dragged from above: use the 3D view")
                return None
            w = handle - origin
            z = handle[2] + (d[2] * (d @ w) - w[2]) / (1 - d[2] ** 2)
            return np.array([handle[0], handle[1], z])
        if abs(d[2]) < 0.03:
            self.status.setText("This view is too flat to drag positions: rotate it or use the top view")
            return None
        return origin + d * (handle[2] - origin[2]) / d[2]

    def press(self, pos: QPointF) -> bool:
        """Grab the handle under the mouse, if any."""
        b = self.building()
        if b is None:
            return False
        near = []
        for kind, index, position in handles(b):
            distance = (self.screen_position(position) - pos).manhattanLength()
            if distance <= GRAB_PIXELS:
                near.append((distance, kind, index, position))
        if not near:
            return False
        _, kind, index, position = min(near, key=lambda h: h[0])
        if kind == "corner":
            self.corner, self.side = index, None
        elif kind == "side":
            self.corner, self.side = None, index
        grab = self._on_drag_surface(pos, kind, position)
        if grab is not None:
            self._drag = (kind, index, b, grab, b, position)
        self.draw()
        return True

    def drag_to(self, pos: QPointF) -> None:
        kind, index, before, grab, _, position = self._drag
        point = self._on_drag_surface(pos, kind, position)
        if point is not None:
            self._drag = (kind, index, before, grab, dragged(before, kind, index, point - grab), position)
            self.draw()

    def release(self) -> None:
        if self._drag is None:
            return
        _, _, before, _, after, _ = self._drag
        self._drag = None
        if after != before:
            self.commit(after)

    def pick_building(self, pos: QPointF) -> str | None:
        """Another building under the mouse: the ray is tested at roof, mid and ground height."""
        origin, d = self._ray(pos)
        if abs(d[2]) < 1e-6:
            return None
        found = []
        for b in self.doc.project.environment.buildings:
            for z in (b.eave_height_m, b.eave_height_m / 2, 0.0):
                t = (z - origin[2]) / d[2]
                if t > 0 and fp.contains(b.footprint_xy, *(origin + d * t)[:2]):
                    found.append((t, b.id))
        return min(found)[1] if found else None

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        left = getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton
        if kind == QEvent.Type.MouseButtonPress and left:
            return self.press(event.position())
        if kind == QEvent.Type.MouseMove and self._drag:
            self.drag_to(event.position())
            return True
        if kind == QEvent.Type.MouseButtonRelease and left and self._drag:
            self.release()
            return True
        if kind == QEvent.Type.MouseButtonDblClick and left:
            other = self.pick_building(event.position())
            if other and other != self.building_id:
                self.show_building(other)
            return True
        return super().eventFilter(watched, event)
