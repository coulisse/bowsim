"""Drawing tools: clicks, typed points, placing and editing objects."""

from __future__ import annotations

import itertools

import numpy as np
from PySide6.QtWidgets import (
    QInputDialog,
    QMenu,
    QMessageBox,
    QToolTip,
)

from bowsim import units
from bowsim.core_em.roof import ridge_through
from bowsim.gui import dialogs
from bowsim.gui import items as scene
from bowsim.gui.actions import TOOLS
from bowsim.gui.building_editor import BuildingEditor
from bowsim.gui.canvas import PIXELS, Canvas
from bowsim.gui.document import LAYERS
from bowsim.schema.footprint import contains, nearest_on_outline
from bowsim.schema.models import AntennaLine, Source, Tap

DOWNPIPE_REACH_M = 4.0  # a click farther than this from every wall is not a downpipe

def _distance(point: np.ndarray, path) -> float:
    best = np.inf
    for a, b in itertools.pairwise(path):
        d = b - a
        t = np.clip((point - a) @ d / max(d @ d, 1e-9), 0, 1)
        best = min(best, float(np.linalg.norm(a + t * d - point)))
    return best


class DrawingMixin:
    """Part of MainWindow."""

    # --- canvas interface -------------------------------------------------
    def snapping(self) -> bool:
        return self.snap_box.isChecked()

    def grid_step(self) -> float:
        return self.grid_box.value()

    def work_height(self) -> float:
        return 0.0 if self.tool in ("building", "ridge", "earthwork", "zone", "boundary", "fence", "pool", "tree", "pole", "downpipe", "box", "radial") \
            else self.height_box.value()

    def set_tool(self, tool: str) -> None:
        for canvas in self.views.values():
            canvas.cancel()
        self.tool = tool
        self.tool_actions[tool].setChecked(True)
        self.statusBar().showMessage(next(h for t, _, h in TOOLS if t == tool))

    def _ask(self, title: str, value: float) -> float | None:
        """A number in the unit shown: a length written ``(m)`` in the title is asked for in the chosen unit."""
        length = "(m)" in title
        text = units.relabel(title)
        scale = units.per_metre() if length else 1.0
        number, ok = QInputDialog.getDouble(self, text, text, value * scale, -1000 * scale, 1000 * scale, 2)
        return number / scale if ok else None

    def _edit_and_select(self, make) -> None:
        created = []
        if self.doc.edit(lambda p: created.append(make(p))) and created:
            self.doc.select(created[0])

    def click(self, canvas: Canvas, point: np.ndarray, anchor: str | None, pos=None) -> None:
        tool = self.tool
        xyz = tuple(round(float(v), 3) for v in point)
        if tool == "origin":
            if canvas.projection == "plan":
                self.set_origin_from_map(float(point[0]), float(point[1]))
            else:
                self.doc.message.emit("Click on the plan view")
        elif tool == "earthwork":
            height = self._ask("Height of the hill (m); negative for a hollow", 3.0)
            radius = None if height is None else self._ask("Radius (m)", 25.0)
            if radius:
                self._edit_and_select(lambda p: scene.add_earthwork(p, xyz, height, abs(radius)))
        elif tool in ("tree", "pole", "anchor"):
            make = scene.add_anchor if tool == "anchor" else None
            self._edit_and_select(lambda p: make(p, xyz) if make else
                                  scene.add_obstacle(p, tool, [(xyz[0], xyz[1], 0.0)]))
        elif tool == "shack":
            self.doc.edit(lambda p: setattr(p.rf_station, "shack_xyz", xyz))
        elif tool == "radial":
            self._edit_and_select(lambda p: scene.add_radial(p, xyz))
        elif tool == "downpipe":
            self._place_downpipe(xyz)
        elif tool in ("feed", "coil", "trap", "capacitor", "resistor", "source", "stub", "choke"):
            self._place_on_wire(canvas, tool, point, pos)
        elif tool == "ridge" and canvas.projection != "plan":
            self.doc.message.emit("Draw the roof ridge in the plan view")
        else:  # multi-click tools
            canvas.points.append(np.array(xyz))
            canvas.anchors_hit.append(anchor)
            if tool in ("measure", "wire", "box", "ridge") and len(canvas.points) == 2:
                self.finish(canvas)

    def _draw_ridge(self, p, q) -> None:
        middle = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
        building = next((b for b in self.doc.project.environment.buildings
                         if contains(b.footprint_xy, *middle)), None)
        if building is None:
            self.doc.message.emit("Draw the ridge over a building")
            return

        def apply(project):
            b = next(x for x in project.environment.buildings if x.id == building.id)
            roof = b.roof
            if roof.type not in ("gable", "shed"):
                roof.type = "gable"
            if (roof.ridge_height_m or 0.0) <= b.eave_height_m:
                roof.ridge_height_m = b.eave_height_m + 2.0
            for name, value in ridge_through(b, p, q).items():
                setattr(roof, name, value)

        if self.doc.edit(apply):
            roof = next(x for x in self.doc.project.environment.buildings if x.id == building.id).roof
            self.doc.message.emit(f"{roof.type.capitalize()} roof of {building.id}: ridge at "
                                  f"{units.fmt(roof.ridge_height_m, 4)} (change the height in the building editor)")

    def raise_node(self, point, z: float) -> bool:
        """Set the height of the antenna node just drawn at ``point``, unless it joins several wires."""
        antenna = self.doc.project.antenna
        index = next((i for i, n in enumerate(antenna.nodes) if np.allclose(n.xyz, point, atol=2e-3)), None)
        if index is None:
            return False
        node = antenna.nodes[index]
        if sum(node.id in (c.from_, c.to) for c in antenna.conductors) != 1:
            return False
        xyz = (node.xyz[0], node.xyz[1], round(z, 3))
        return self.doc.edit(lambda p: setattr(p.antenna.nodes[index], "xyz", xyz))

    def _place_downpipe(self, xyz) -> None:
        """A downpipe stands on a wall: click near one and it snaps to the nearest wall of the nearest building."""
        selected = next((r for r in self.doc.selection if r[0] == "building"), None)
        buildings = self.doc.project.environment.buildings
        found = [(nearest_on_outline(b.footprint_xy, xyz[:2]), b.id) for b in buildings
                 if selected is None or b.id == selected[1]]
        if not found:
            self.doc.message.emit("There is no building: draw one first")
            return
        (spot, distance), identifier = min(found, key=lambda f: f[0][1])
        if distance > DOWNPIPE_REACH_M:
            self.doc.message.emit(f"Click on a wall: the nearest one is {units.fmt(distance, 3)} away")
            return
        self.doc.edit(lambda p: scene.model_of(p, ("building", identifier)).downpipes_xy.append(spot))
        self.doc.message.emit(f"Downpipe added on {identifier}")

    def _place_on_wire(self, canvas, tool, point, pos) -> None:
        wanted = "cable" if tool == "choke" else "conductor"
        item = None
        if pos is not None:
            hidden = self.doc.hidden
            others = {l for l in LAYERS if l != scene.LAYER_OF[wanted]}
            self.doc.hidden = hidden | others
            item = canvas.pick(pos)[0]
            self.doc.hidden = hidden
        if item is None or item.ref[0] not in (wanted, "node", "feed", "load", "choke", "source"):
            # Fall back to the nearest wire to the given point.
            candidates = [i for i in scene.items(self.doc.project) if i.ref[0] == wanted]
            item = min(candidates, key=lambda i: _distance(point, i.points), default=None)
        elif item.ref[0] != wanted:
            candidates = [i for i in scene.items(self.doc.project) if i.ref[0] == wanted]
            item = min(candidates, key=lambda i: _distance(point, i.points), default=None)
        if item is None:
            self.doc.message.emit("There is nothing to attach to: draw the wire or cable first")
            return
        if tool == "choke":
            self._edit_and_select(lambda p: scene.add_choke(p, point))
            return
        a, b = item.points
        h, v = {"plan": (0, 1), "front": (0, 2), "side": (1, 2)}[canvas.projection]
        d = (b - a)[[h, v]]
        t = float(np.clip((point - a)[[h, v]] @ d / max(d @ d, 1e-9), 0, 1))
        conductor = item.ref[1]
        tap = Tap(conductor_id=conductor, position_norm=round(t, 3))

        def make(p):
            if tool == "feed":
                p.antenna.feed.conductor_id, p.antenna.feed.position_norm = conductor, round(t, 3)
                return ("feed", 0)
            if tool == "source":
                p.antenna.sources.append(Source(at=tap))
                return ("source", len(p.antenna.sources) - 1)
            if tool == "stub":
                name = scene.next_id("stub_", [l.id for l in p.antenna.lines])
                p.antenna.lines.append(AntennaLine(id=name, z0_ohm=450, length_m=5.0, start=tap))
                return ("line", len(p.antenna.lines) - 1)
            return scene.add_load(p, tool, conductor, t)

        self._edit_and_select(make)

    def _editor(self, identifier: str) -> BuildingEditor:
        return BuildingEditor(self, identifier)

    def edit_building(self, identifier: str | None = None) -> None:
        """Open the editor on the given building, else on the selected one, else on the user's house."""
        if self._station_data_locked():
            return
        buildings = self.doc.project.environment.buildings
        identifier = identifier or next((r[1] for r in self.doc.selection if r[0] == "building"), None) \
            or next((b.id for b in buildings if b.is_host), None)
        if identifier is None:
            self.doc.message.emit("Select a building first, or use New building")
            return
        self._editor(identifier).exec()

    def new_building(self) -> None:
        if not self._station_data_locked():
            editor = self._editor("")
            editor.new_building()
            editor.exec()

    def toggle_house(self, identifier: str | None = None) -> None:
        identifier = identifier or next((r[1] for r in self.doc.selection if r[0] == "building"), None)
        if identifier is None:
            self.doc.message.emit("Select a building first")
            return

        def apply(project):
            b = scene.model_of(project, ("building", identifier))
            b.is_host = not b.is_host

        self.doc.edit(apply)

    def building_menu(self, identifier: str) -> QMenu:
        menu = QMenu(self)
        house = scene.model_of(self.doc.project, ("building", identifier)).is_host
        menu.addAction("Edit building…").triggered.connect(lambda _=False: self.edit_building(identifier))
        menu.addAction("Not my house" if house else "This is my house").triggered.connect(
            lambda _=False: self.toggle_house(identifier))
        return menu

    def _selected_building(self):
        ref = next((r for r in self.doc.selection if r[0] == "building"), None)
        if ref is None:
            self.doc.message.emit("Select a building first")
        return ref

    def drop_node(self, node_id: str, xyz, anchor_id=None, to_screen=None, cursor=None, pixels: float = PIXELS) -> None:
        """A node was dragged and released, in a drawing view or in 3D."""
        node = wire = None
        if cursor is not None and self.snapping():
            node, wire = scene.drop_target(self.doc.project, node_id, to_screen, cursor, pixels)
        if self.doc.edit(lambda p: scene.drop_node(p, node_id, xyz, anchor_id, node, wire)) and (node or wire):
            self.doc.select(("node", node or node_id))
            self.doc.message.emit("Wires joined (Undo, or Edit > Detach wires at node, to separate them)")

    def detach_wires(self) -> None:
        nodes = [key for kind, key in self.doc.selection if kind == "node"]
        if len(nodes) != 1:
            self.doc.message.emit("Select one node where wires meet")
            return
        self.doc.edit(lambda p: scene.detach(p, nodes[0]))

    def finish(self, canvas: Canvas) -> None:
        tool, points, anchors = self.tool, canvas.points, canvas.anchors_hit
        canvas.points, canvas.anchors_hit = [], []
        # A double-click also delivers two presses at the same place.
        keep = [i for i, p in enumerate(points) if i == 0 or np.linalg.norm(p - points[i - 1]) > 1e-6]
        points, anchors = [points[i] for i in keep], [anchors[i] for i in keep]
        xyz = [tuple(round(float(v), 3) for v in p) for p in points]
        if tool == "measure" and len(points) == 2:
            d = points[1] - points[0]
            self.doc.message.emit(f"Distance {units.fmt(float(np.linalg.norm(d)), 5)} (horizontal {units.fmt(float(np.hypot(*d[:2])), 5)}, "
                                  f"height {'+' if d[2] >= 0 else '-'}{units.fmt(abs(float(d[2])), 5)}, azimuth {np.degrees(np.arctan2(d[0], d[1])) % 360:.1f}°)")
        elif tool == "building" and len(points) >= 3:
            eave = self._ask("Eave height (m)", 6.0)
            if eave is not None:
                self._edit_and_select(lambda p: scene.add_building(p, [q[:2] for q in xyz], eave))
        elif tool == "ridge" and len(points) == 2:
            self._draw_ridge(xyz[0], xyz[1])
        elif tool == "zone" and len(points) >= 3:
            height = self._ask("Highest antenna point in this area, above ground (m)", 10.0)
            if height is not None:
                self._edit_and_select(lambda p: scene.add_zone(p, [q[:2] for q in xyz], height))
        elif tool == "boundary" and len(points) >= 3:
            self._edit_and_select(lambda p: scene.set_boundary(p, [q[:2] for q in xyz]))
        elif (tool == "fence" and len(points) >= 2) or (tool == "pool" and len(points) >= 3):
            self._edit_and_select(lambda p: scene.add_feature(p, tool, [q[:2] for q in xyz]))
        elif tool == "pv" and len(points) >= 3 and (building := self._selected_building()):
            z = self._ask("Height of the PV panel (m)", scene.model_of(self.doc.project, building).eave_height_m + 0.3)
            if z is not None:
                self.doc.edit(lambda p: scene.model_of(p, building).roof.pv_polygons_3d.append(
                    [(q[0], q[1], z) for q in xyz]))
        elif tool == "box" and len(points) == 2:
            low = self._ask("Bottom of the volume (m)", 0.0)
            high = None if low is None else self._ask("Top of the volume (m)", 5.0)
            if high is not None:
                self._edit_and_select(lambda p: scene.add_box(p, xyz[0], xyz[1], low, high))
        elif tool == "overhead_line" and len(points) >= 2:
            self._edit_and_select(lambda p: scene.add_obstacle(p, tool, xyz))
        elif tool == "cable" and len(points) >= 2:
            self._edit_and_select(lambda p: scene.set_cable(p, xyz))
        elif tool == "wire" and len(points) >= 2:
            self._edit_and_select(lambda p: scene.add_wire(p, list(zip(xyz[:2], anchors[:2]))))
        canvas.update()

    def numeric_entry(self) -> None:
        """Add a point by coordinates, or relative to the last one as @dx,dy[,dz] or @length<azimuth[,dz]."""
        canvas = next((c for c in self.views.values() if c.points), self.views["plan"])
        text = self.entry.text().strip()
        try:
            if text.startswith("@") and "<" not in text:
                offset = [units.from_display(float(v)) for v in text[1:].split(",")]
                if len(offset) not in (2, 3):
                    raise ValueError
                point = canvas.points[-1] + (offset if len(offset) == 3 else [*offset, 0.0])
            elif text.startswith("@"):
                length, rest = text[1:].split("<")
                azimuth, *dz = rest.split(",")
                last = canvas.points[-1]
                a = np.radians(float(azimuth))
                length, dz = units.from_display(float(length)), [units.from_display(float(v)) for v in dz]
                point = last + [length * np.sin(a), length * np.cos(a), dz[0] if dz else 0.0]
            else:
                values = [units.from_display(float(v)) for v in text.split(",")]
                if len(values) not in (2, 3):
                    raise ValueError
                point = np.array(values if len(values) == 3 else [*values, self.work_height()], float)
        except (ValueError, IndexError):
            hint = "Type x,y[,z]; after a first point also @dx,dy[,dz] or @length<azimuth[,dz]"
            self.doc.message.emit(hint)
            QToolTip.showText(self.entry.mapToGlobal(self.entry.rect().topLeft()), hint, self.entry)
            return
        if self.tool == "select":
            selected = [r for r in self.doc.selection if r[0] in ("node", "anchor", "shack")]
            if selected:
                self.doc.edit(lambda p: scene.set_vertex(p, selected[0], 0, point))
        else:
            self.click(canvas, point, None)
            canvas.update()
        self.entry.clear()

    # --- edit commands ----------------------------------------------------
    def delete_selection(self) -> None:
        refs = list(self.doc.selection)
        order = sorted(refs, key=lambda r: r[1] if isinstance(r[1], int) else 0, reverse=True)
        fed = ("conductor", self.doc.project.antenna.feed.conductor_id)
        order.sort(key=lambda r: r == fed)  # last, so that a whole antenna can be deleted in one go
        if refs and self.doc.edit(lambda p: [scene.delete(p, r) for r in order]):
            self.doc.select()

    def transform(self) -> None:
        dialog = dialogs.TransformDialog(self)
        if dialog.exec():
            offset = (dialog.dx.value(), dialog.dy.value(), dialog.dz.value())
            self.doc.edit(lambda p: scene.transform(p, self.doc.selection, offset, dialog.angle.value(),
                                                    dialog.copy.isChecked()))

    def insert_template(self) -> None:
        anchors = self.doc.project.constraints.anchors
        dialog = dialogs.TemplateDialog(self, anchors, (0.0, 0.0, self.height_box.value()))
        if not dialog.exec():
            return
        try:
            antenna = dialog.build()
        except ValueError as error:
            QMessageBox.warning(self, "Template", str(error))
            return
        self.doc.edit(lambda p: setattr(p, "antenna", antenna))
