"""Dragging antenna nodes in the 3D view."""

from __future__ import annotations

import numpy as np
import pyvista as pv
from PySide6.QtCore import QEvent, QObject, Qt

from bowsim.gui import items as scene
from bowsim.gui.canvas import PIXELS

LEVEL = 0.2  # a ray this close to horizontal cannot say where on a horizontal plane the mouse is


class NodeDrag(QObject):
    """Takes the left button when it is pressed on a node; everything else is left to the camera."""

    def __init__(self, view) -> None:
        super().__init__(view)
        self.view, self.doc, self.window_ = view, view.doc, view.window_
        self.node: str | None = None
        self.start = self.point = None
        self.moved = False
        view.plotter.installEventFilter(self)

    # --- screen and world ------------------------------------------------
    def _ratio(self) -> float:
        return self.view.plotter.render_window.GetSize()[0] / max(self.view.plotter.width(), 1)

    def to_screen(self, point) -> np.ndarray:
        renderer = self.view.plotter.renderer
        renderer.SetWorldPoint(*(float(v) for v in point), 1.0)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        ratio = self._ratio()
        return np.array([x / ratio, (self.view.plotter.render_window.GetSize()[1] - y) / ratio])

    def _ray(self, pos) -> tuple[np.ndarray, np.ndarray]:
        renderer, ratio = self.view.plotter.renderer, self._ratio()
        height = self.view.plotter.render_window.GetSize()[1]
        ends = []
        for depth in (0.0, 1.0):
            renderer.SetDisplayPoint(pos[0] * ratio, height - pos[1] * ratio, depth)
            renderer.DisplayToWorld()
            x, y, z, w = renderer.GetWorldPoint()
            ends.append(np.array([x, y, z]) / w)
        direction = ends[1] - ends[0]
        return ends[0], direction / np.linalg.norm(direction)

    def world(self, pos, base: np.ndarray, vertical: bool) -> np.ndarray:
        """Where the mouse points: on the horizontal plane of the node, or (``vertical``) straight above and below it."""
        origin, direction = self._ray(pos)
        if not vertical and abs(direction[2]) > LEVEL:
            return origin + direction * (base[2] - origin[2]) / direction[2]
        normal = np.array([direction[0], direction[1], 0.0])
        if np.linalg.norm(normal) < 1e-6:  # seen from straight above, there is no height to drag
            return base.copy()
        normal /= np.linalg.norm(normal)
        hit = origin + direction * ((base - origin) @ normal) / (direction @ normal)
        if vertical:
            hit[:2] = base[:2]
        hit[2] = max(hit[2], 0.0)
        return hit

    # --- events ----------------------------------------------------------
    def node_at(self, pos) -> str | None:
        layer = scene.LAYER_OF["node"]
        if self.window_.tool != "select" or layer in self.doc.hidden or layer in self.doc.locked \
                or self.window_.station is not None:
            return None
        near = [(float(np.linalg.norm(self.to_screen(n.xyz) - pos)), n.id) for n in self.doc.project.antenna.nodes]
        distance, node = min(near, default=(PIXELS, None))
        return node if distance < PIXELS else None

    def press(self, pos) -> bool:
        node = self.node_at(pos)
        if node is None:
            return False
        self.node, self.moved = node, False
        self.origin = np.array(pos, float)
        self.start = self.point = np.array(scene.model_of(self.doc.project, ("node", node)).xyz, float)
        return True

    def move(self, pos, vertical: bool) -> None:
        self.moved = self.moved or float(np.abs(np.subtract(pos, self.origin)).sum()) > 3
        if not self.moved:
            return
        point = self.world(pos, self.start, vertical)
        if self.window_.snapping():
            step = self.window_.grid_step()
            changed = ~np.isclose(point, self.start, atol=1e-6)
            point = np.where(changed, np.round(point / step) * step, self.start)
        self.point = point
        self._preview()

    def release(self, pos) -> None:
        node, self.node = self.node, None
        self.view.plotter.remove_actor("drag_preview", render=True)
        if not self.moved:
            self.doc.select(("node", node))
            return
        point, anchor = self.point, None
        if self.window_.snapping():
            for a in self.doc.project.constraints.anchors:
                if np.linalg.norm(self.to_screen(a.xyz) - pos) < PIXELS:
                    point, anchor = np.array(a.xyz, float), a.id
        self.window_.drop_node(node, point, anchor, self.to_screen, pos)

    def _preview(self) -> None:
        antenna = self.doc.project.antenna
        nodes = {n.id: np.array(n.xyz, float) for n in antenna.nodes}
        lines = [pv.Line(self.point, nodes[c.to if c.from_ == self.node else c.from_])
                 for c in antenna.conductors if self.node in (c.from_, c.to)]
        shape = pv.merge([pv.Sphere(radius=0.16, center=self.point), *(line.tube(radius=0.05) for line in lines)])
        self.view.plotter.add_mesh(shape, name="drag_preview", color="#ffab00", reset_camera=False, pickable=False)

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove, QEvent.Type.MouseButtonRelease):
            return False
        pos = np.array([event.position().x(), event.position().y()])
        if kind == QEvent.Type.MouseButtonPress:
            return event.button() == Qt.MouseButton.LeftButton and self.press(pos)
        if self.node is None:
            return False
        if kind == QEvent.Type.MouseMove:
            self.move(pos, bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
        elif event.button() == Qt.MouseButton.LeftButton:
            self.release(pos)
        return True
