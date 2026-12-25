"""Project tree and properties panel."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QLabel,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bowsim.gui import items as scene
from bowsim.gui.canvas import COLOURS
from bowsim.gui.forms import ModelForm, ground_picker, replace_form
from bowsim.gui.unitspin import choose_unit
from bowsim.gui.workspace import ANTENNA_LAYERS, STATION_LAYERS
from bowsim.schema.footprint import ensure_roof

SETTINGS_NODES = [("meta", "Project"), ("ground", "Ground"), ("station", "Station, ATU and ground system"),
                  ("cable", "Coaxial cable"), ("feed", "Feed, balun/unun and matching line")]


class PanelsMixin:
    """Part of MainWindow."""

    def _fill_tree(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        groups: dict[str, QTreeWidgetItem] = {}

        def add(group: str, text: str, ref) -> None:
            if group not in groups:
                groups[group] = QTreeWidgetItem(self.tree, [group])
                groups[group].setExpanded(True)
            node = QTreeWidgetItem(groups[group], [text])
            node.setData(0, Qt.ItemDataRole.UserRole, ref)
            node.setSelected(ref in self.doc.selection)

        station, linked = self.station is not None, self.linked()
        for kind, text in SETTINGS_NODES:
            if (station and kind in ("cable", "feed")) or (linked and kind == "ground"):
                continue
            add("Settings", text, (kind, 0))
        titles = {"building": "Buildings", "zone": "Antenna areas", "boundary": "Antenna areas", "earthwork": "Terrain edits", "feature": "Balconies, fences, pools", "pv": "Buildings", "downpipe": "Buildings", "obstacle": "Obstacles",
                  "anchor": "Anchors", "box": "Forbidden volumes", "node": "Antenna nodes",
                  "conductor": "Conductors", "load": "Loads", "source": "Loads", "choke": "Cable",
                  "radial": "Cable", "shack": "Station" if station else "Cable"}
        for item in scene.items(self.doc.project):
            layer = scene.LAYER_OF[item.ref[0]]
            if (station and layer in ANTENNA_LAYERS) or (linked and layer in STATION_LAYERS and layer != "station"):
                continue
            if item.ref[0] in titles:
                add(titles[item.ref[0]], item.label or f"{item.ref[0]} {item.ref[1]}", item.ref)
        for i, line in enumerate([] if station else self.doc.project.antenna.lines):
            add("Loads", line.id, ("line", i))
        self.tree.blockSignals(False)

    def _tree_selected(self) -> None:
        refs = [n.data(0, Qt.ItemDataRole.UserRole) for n in self.tree.selectedItems()]
        self.doc.select(*[tuple(r) if isinstance(r, list) else r for r in refs if r])

    def _selection_changed(self) -> None:
        self._fill_tree()
        self._fill_properties()

    def _references(self) -> dict[str, list[str]]:
        p = self.doc.project
        return {"node": [n.id for n in p.antenna.nodes], "anchor": [a.id for a in p.constraints.anchors],
                "conductor": [c.id for c in p.antenna.conductors]}

    def set_length_unit(self, unit: str) -> None:
        """Lengths are shown in metres, feet or inches; files and the solver keep metres."""
        choose_unit(unit)
        self.settings.setValue("length_unit", unit)
        self._fill_properties()
        self._fill_tree()
        for view in self.views.values():
            view.update()
        self.show_results()
        self.update_environment_status()

    def _fill_properties(self) -> None:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        if len(self.doc.selection) != 1:
            layout.addWidget(QLabel("Select one object, or a settings entry in the project tree."))
        else:
            ref = self.doc.selection[0]
            chip = f"<span style='color:{COLOURS.get(ref[0], '#888')}'>&#9632;</span> "
            layout.addWidget(QLabel(f"{chip}<b>{ref[0].replace('_', ' ').capitalize()}</b>"))
            try:
                model = scene.model_of(self.doc.project, ref)
            except (StopIteration, IndexError, KeyError):
                model = None
            if ref[0] == "cable" and model is None:
                layout.addWidget(QLabel("No cable yet: use Draw > Cable route."))
            elif model is not None:
                if ref[0] == "ground":
                    layout.addWidget(ground_picker(self._set_ground))
                exclude = {"station": ("coax",), "antenna": ("nodes", "conductors"), "shack": ("coax", "atu",
                           "ground_system", "tx_power_w")}.get(ref[0], ())
                if ref[0] == "feed":
                    exclude = ()
                if ref[0] == "station" and self.station is not None:
                    exclude = ("coax", "ground_system")
                elif ref[0] == "station" and self.linked():
                    exclude = ("coax", "shack_xyz", "tx_power_w", "atu")
                if ref[0] == "meta" and self.linked():
                    exclude = ("origin_wgs84",)
                layout.addWidget(ModelForm(model, lambda n, v, r=ref: self._commit(r, n, v), self._references(),
                                           exclude))
        layout.addStretch(1)
        replace_form(self.properties, panel, tuple(self.doc.selection))

    def _commit(self, ref, name: str, value) -> None:
        def mutate(project):
            model = scene.model_of(project, ref)
            setattr(model, name, value() if callable(value) else value)
            if ref[0] == "building":
                ensure_roof(model)  # a pitched roof chosen in the form gets a ridge, so that it is drawn and modelled

        new_id = value if name == "id" else None
        if self.doc.edit(mutate) and new_id:
            self.doc.select((ref[0], new_id))

    def _set_ground(self, name: str, eps_r: float, sigma: float) -> None:
        def mutate(project):
            g = project.environment.ground_type
            g.name, g.eps_r, g.sigma_s_m = name, eps_r, sigma

        self.doc.edit(mutate)
