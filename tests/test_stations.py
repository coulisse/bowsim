"""Stations: saved once, shared by antenna projects, edited in their own workspace."""

import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QMessageBox

from bowsim.antenna import templates
from bowsim.gui import environment
from bowsim.gui.document import Document, new_project
from bowsim.gui.main import MainWindow
from bowsim.gui.mappicker import MapWidget, PositionPicker
from bowsim.gui.stations import StationList
from bowsim.gui.tiles import TileSource
from bowsim.schema.models import Building, Coax, load_project
from bowsim.schema.station import Library, Station
from bowsim.terrain_gis import geocode


class Offline(TileSource):
    def get(self, zoom, x, y):
        return None


def house(identifier="home", height=6.0):
    return Building(id=identifier, footprint_xy=[(0, 0), (10, 0), (10, 8), (0, 8)], eave_height_m=height)


@pytest.fixture
def window(qtbot, project, monkeypatch, tmp_path):
    monkeypatch.setattr(environment, "data_directory", lambda: tmp_path)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(f"unexpected warning: {a[2]}"))
    w = MainWindow(Document(project))
    w.show()
    qtbot.waitExposed(w)
    yield w
    w.doc.saved_revision = w.doc.revision
    w.station = None
    w.close()


def test_station_round_trip_and_library(tmp_path, project):
    library = Library(tmp_path)
    station = Station.from_project(project, "Home")
    library.save(station)
    assert library.all() == [station]
    other = station.apply(new_project())
    assert other.project_meta.station_id == station.id
    assert Station.from_project(other, "x").content() == station.content()
    assert library.get("../../etc/passwd") is None
    library.delete(station.id)
    assert library.all() == []


def test_applying_a_station_moves_the_cable_start_and_antenna_ends():
    project = new_project()
    project.antenna = templates.build("dipole", (0.0, 0.0, 10.0))
    project.rf_station.coax = Coax(path_xyz=[(0, 0, 1), (0, 0, 9)])
    station = Station.from_project(project, "s")
    from bowsim.schema.models import Anchor

    project.constraints.anchors = [Anchor(id="mast", xyz=(5, 0, 8), max_load_kg=10)]
    project = station.apply(project)
    project.antenna.nodes[0].anchor_id = "mast"
    station.shack_xyz = (2, 2, 3)
    moved = station.apply(project)
    assert moved.rf_station.coax.path_xyz[0] == (2, 2, 3)
    assert moved.antenna.nodes[0].anchor_id == "mast" and [a.id for a in moved.constraints.anchors] == ["mast"]


def test_anchor_points_belong_to_the_antenna():
    from bowsim.schema.models import Anchor

    project = new_project()
    station = Station.from_project(project, "s")
    linked = station.apply(project)
    linked.constraints.anchors.append(Anchor(id="mast", xyz=(5, 0, 8), max_load_kg=10))
    assert Station.from_project(linked, "s", station.id).content() == station.content()  # no station change

    old_file = station.model_copy(deep=True)
    old_file.constraints.anchors.append(Anchor(id="old", xyz=(1, 0, 3), max_load_kg=10))
    assert [a.id for a in old_file.apply(new_project()).constraints.anchors] == ["old"]


def test_edit_station_then_antenna_receives_it(window, tmp_path):
    station = Station(name="Home")
    window.library().save(station)
    window.new_antenna(station)
    assert window.linked() and not window.tool_actions["building"].isVisible()
    antenna = window.doc.project.antenna.model_copy(deep=True)
    assert not window.doc.edit(lambda p: p.environment.buildings.append(house()))  # belongs to the station

    window.open_station_workspace()
    assert window.station.id == station.id and window.tool_actions["building"].isVisible()
    assert not window.tool_actions["wire"].isVisible() and "antenna" in window.doc.hidden
    assert not window.antenna_only_actions[0].isEnabled()
    assert window.doc.edit(lambda p: p.environment.buildings.append(house()))
    window.open_antenna_workspace()  # the question is answered "yes": save

    assert window.station is None and window.doc.project.antenna == antenna
    assert [b.id for b in window.doc.project.environment.buildings] == ["home"]
    assert window.library().get(station.id).environment.buildings[0].id == "home"
    assert "buildings" in window.doc.locked and window.doc.dirty


def test_discarding_station_changes_keeps_the_antenna_untouched(window, monkeypatch):
    station = Station(name="Home")
    window.library().save(station)
    window.new_antenna(station)
    window.doc.saved_revision = window.doc.revision
    before = window.doc.project
    window.edit_station(station)
    window.doc.edit(lambda p: p.environment.buildings.append(house()))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    window.open_antenna_workspace()
    assert window.doc.project == before and not window.doc.dirty


def test_opening_an_antenna_uses_the_newer_station(window, tmp_path):
    station = Station(name="Home")
    window.library().save(station)
    window.new_antenna(station)
    path = tmp_path / "antenna.json"
    window.doc.save(str(path))
    station.environment.buildings.append(house(height=9))
    window.library().save(station)
    window.open(str(path))
    assert window.doc.project.environment.buildings[0].eave_height_m == 9 and not window.doc.dirty
    assert load_project(path).environment.buildings == []  # the file changes only when saved


def test_station_created_from_an_existing_project(window, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("My house", True))
    window.station_from_project()
    [station] = window.library().all()
    assert station.name == "My house" and window.doc.project.project_meta.station_id == station.id
    assert [b.id for b in station.environment.buildings] == ["home_main"]


def test_station_list_actions(window, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    library = window.library()
    library.save(Station(name="Home"))
    dialog = StationList(window, library)
    dialog.duplicate()
    assert [s.name for s in library.all()] == ["Home", "Home (copy)"]
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Portable", True))
    dialog.rename()
    assert "Portable" in [s.name for s in library.all()]
    dialog.delete()
    assert len(library.all()) == 1


def test_map_picker_drag_wheel_and_click(qtbot):
    widget = MapWidget(Offline())
    qtbot.addWidget(widget)
    widget.resize(800, 600)
    widget.show()
    widget.go_to(45.0, 7.0, 15)
    point = QPointF(600, 150)
    under = widget.latlon_at(point)
    widget.zoom_by(2, point)
    assert widget.zoom == 17 and widget.latlon_at(point) == pytest.approx(under, abs=1e-7)
    widget.go_to(45.0, 7.0, 15)
    qtbot.mousePress(widget, Qt.MouseButton.LeftButton, pos=QPointF(400, 300).toPoint())
    qtbot.mouseMove(widget, QPointF(300, 300).toPoint())
    qtbot.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=QPointF(300, 300).toPoint())
    assert widget.centre[1] > 7.0 and widget.marker is None  # a drag moves, it does not pick
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPointF(400, 300).toPoint())
    assert widget.marker == pytest.approx(widget.centre, abs=1e-4)


def test_position_picker_search(window, qtbot):
    dialog = PositionPicker(window, Offline(), None)
    assert not dialog.ok.isEnabled()
    dialog.search.setText("45.5, 7.25")
    dialog.find()
    assert dialog.position() == (45.5, 7.25) and dialog.ok.isEnabled()
    dialog.search.setText("JN35")
    dialog.find()
    assert np.allclose(dialog.map.centre, (45.5, 7.0), atol=0.6)
    dialog.show_results(geocode.parse(b'[{"display_name": "Somewhere", "lat": "44.1", "lon": "8.2"}]'))
    assert dialog.map.centre == (44.1, 8.2) and dialog.found.count() == 1


def test_coordinates_parsing():
    assert geocode.parse_coordinates("45.1 7.6") == (45.1, 7.6)
    assert geocode.parse_coordinates("Via Roma 1") is None and geocode.parse_coordinates("99, 1") is None


def test_antenna_file_names_its_station_instead_of_containing_it(window, tmp_path):
    from bowsim.schema.station import load_antenna

    station = Station(name="Home")
    station.environment.buildings.append(house())
    window.library().save(station)
    window.new_antenna(station)
    anchors = window.doc.project.constraints.anchors
    path, copy = tmp_path / "a.json", tmp_path / "copy.json"
    window._write(str(path), standalone=False)
    window._write(str(copy), standalone=True)

    stored = load_project(path)
    assert stored.project_meta.station_id == station.id and stored.environment.buildings == []
    assert stored.project_meta.origin_wgs84 is None and stored.constraints.anchors == anchors
    assert [b.id for b in load_project(copy).environment.buildings] == ["home"]  # the standalone copy carries it

    project, problem = load_antenna(path, window.library())
    assert problem is None and [b.id for b in project.environment.buildings] == ["home"]
    window.open(str(path))
    assert [b.id for b in window.doc.project.environment.buildings] == ["home"] and not window.doc.dirty

    other = Library(tmp_path / "elsewhere")  # the station is not there: say so, do not invent one
    project, problem = load_antenna(path, other)
    assert "Home" in problem and project.environment.buildings == []
    assert load_antenna(copy, other)[0].environment.buildings[0].id == "home"


def test_stations_and_antennas_live_in_different_folders(tmp_path):
    from bowsim import paths

    assert paths.stations_directory(tmp_path).name == "Stations" and paths.antennas_directory(tmp_path).name == "Antennas"
    assert paths.stations_directory(tmp_path) != paths.antennas_directory(tmp_path)


def test_an_anchor_point_is_drawn_with_the_antenna(window):
    station = Station(name="Home")
    window.library().save(station)
    window.new_antenna(station)

    assert window.tool_actions["anchor"].isVisible() and not window.tool_actions["building"].isVisible()
    window.set_tool("anchor")
    window.click(window.views["plan"], (4.0, 2.0, 8.0), None, None)
    assert len(window.doc.project.constraints.anchors) >= 1
