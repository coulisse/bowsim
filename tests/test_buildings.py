import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QMessageBox

from bowsim.core_em.deck import PatternGrid, write_deck
from bowsim.core_em.engine import make_engine
from bowsim.core_em.mesher import mesh
from bowsim.core_em.validator import check_model
from bowsim.gui import environment
from bowsim.gui.building_editor import BuildingEditor, dragged, handles
from bowsim.gui.document import Document
from bowsim.gui.main import MainWindow
from bowsim.schema import footprint as fp
from bowsim.schema.models import Building, Coax, Roof
from bowsim.schema.station import Station

SQUARE = [(0.0, 0.0), (10.0, 0.0), (10.0, 8.0), (0.0, 8.0)]


def house(identifier="home", outline=SQUARE, **kwargs):
    return Building(id=identifier, footprint_xy=outline, eave_height_m=6, **kwargs)


def test_outline_operations():
    assert fp.contains(SQUARE, 5, 4) and not fp.contains(SQUARE, 11, 4)
    assert fp.is_simple(SQUARE) and not fp.is_simple([(0, 0), (10, 8), (10, 0), (0, 8)])
    for outline in (SQUARE, SQUARE[::-1]):  # either orientation
        side = next(i for i, (x, _) in enumerate(outline) if x == 10 and outline[(i + 1) % 4][0] == 10)
        assert max(x for x, _ in fp.push_side(outline, side, 2)) == 12
        body = fp.adjacent_body(outline, side, 3)
        assert {x for x, _ in body} == {10, 13} and {y for _, y in body} == {0, 8}
    five = fp.insert_corner(SQUARE, 0)
    assert five[1] == (5, 0) and fp.remove_corner(five, 1) == SQUARE
    with pytest.raises(ValueError):
        fp.remove_corner(SQUARE[:3], 0)
    turned = fp.rotate(fp.insert_corner(SQUARE, 0), 30)
    assert abs(fp.signed_area(fp.bounding_rectangle(turned))) == pytest.approx(80, abs=0.1)


def test_house_is_the_building_under_the_station():
    near, far = house("near", [(-2, -2), (2, -2), (2, 2), (-2, 2)]), house("far", [(20, 0), (24, 0), (24, 4)])
    far.is_host = True
    assert fp.mark_house([near, far]) and near.is_host and not far.is_host
    wing = house("wing", [(2, -2), (6, -2), (6, 2), (2, 2)], is_host=True)
    assert fp.mark_house([near, wing]) and near.is_host and wing.is_host  # a house of two bodies
    far.is_host = True
    assert not fp.mark_house([far]) and far.is_host  # nothing under the station: keep the choice


def test_handles_change_outline_and_heights():
    b = house(roof=Roof(type="gable", ridge_height_m=8))
    assert {k for k, _, _ in handles(b)} == {"corner", "side", "eave", "ridge", "move"}
    assert "ridge" not in {k for k, _, _ in handles(house())}
    assert dragged(b, "corner", 2, np.array([1.04, 0.0, 0])).footprint_xy[2] == (11.0, 8.0)
    assert min(y for _, y in dragged(b, "side", 0, np.array([5.0, -2.0, 0])).footprint_xy) == -2  # normal part only
    taller = dragged(b, "eave", 0, np.array([0, 0, 1.0]))
    assert taller.eave_height_m == 7 and taller.roof.ridge_height_m == 9
    assert dragged(b, "ridge", 0, np.array([0, 0, -10.0])).roof.ridge_height_m == pytest.approx(6.1)
    assert dragged(b, "move", 0, np.array([3.0, 1.0, 0])).footprint_xy[0] == (3.0, 1.0)


def test_adjoining_bodies_do_not_produce_overlapping_wires(project):
    project.environment.buildings = [
        house("a", [(5, 5), (13, 5), (13, 11), (5, 11)], wall_material="reinforced_concrete"),
        house("b", [(13, 5), (17, 5), (17, 11), (13, 11)], wall_material="reinforced_concrete")]
    model = mesh(project, 14.1, "balanced")
    wires = [w for w in model.wires if w.role in ("a", "b")]
    ends = [tuple(sorted((tuple(np.round(w.start, 2)), tuple(np.round(w.end, 2))))) for w in wires]
    assert {w.role for w in wires} == {"a", "b"} and len(ends) == len(set(ends))
    assert any("modelled once" in text for text in [*model.warnings, *model.assumptions])


@pytest.fixture
def window(qtbot, project, monkeypatch, tmp_path):
    monkeypatch.setattr(environment, "data_directory", lambda: tmp_path)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    w = MainWindow(Document(project))
    w.resize(1400, 900)
    w.show()
    qtbot.waitExposed(w)
    w.edit_station(Station(name="Home"))
    yield w
    w.doc.saved_revision = w.doc.revision
    w.station = None
    w.close()


@pytest.fixture
def editor(window, qtbot):
    window.doc.edit(lambda p: p.environment.buildings.append(house()))
    dialog = BuildingEditor(window, "home")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.view("iso")
    yield dialog
    dialog.close()


def drag(qtbot, editor, kind, index, to_world):
    position = next(p for k, i, p in handles(editor.building()) if (k, i) == (kind, index))
    start, end = editor.screen_position(position).toPoint(), editor.screen_position(to_world(position)).toPoint()
    qtbot.mousePress(editor.plotter, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(editor.plotter, end)
    qtbot.mouseRelease(editor.plotter, Qt.MouseButton.LeftButton, pos=end)


def test_dragging_handles_with_the_mouse(qtbot, editor):
    drag(qtbot, editor, "corner", 0, lambda p: p + [-2, -1, 0])
    assert editor.building().footprint_xy[0] == pytest.approx((-2, -1), abs=0.3)
    drag(qtbot, editor, "eave", 0, lambda p: p + [0, 0, 2])
    assert editor.building().eave_height_m == pytest.approx(8, abs=0.3)
    editor.doc.undo()
    assert editor.building().eave_height_m == 6


def test_corner_buttons_roof_and_bodies(qtbot, editor):
    editor.add_corner()
    assert "wall" in editor.status.text()
    wall = next(p for k, i, p in handles(editor.building()) if (k, i) == ("side", 1))
    qtbot.mouseClick(editor.plotter, Qt.MouseButton.LeftButton, pos=editor.screen_position(wall).toPoint())
    assert editor.side == 1
    editor.add_corner()
    assert len(editor.building().footprint_xy) == 5 and editor.corner == 2
    editor.remove_corner()
    assert editor.building().footprint_xy == SQUARE

    editor.commit_field("roof", lambda: Roof(type="gable"))
    assert editor.building().roof.ridge_height_m == 8
    editor.commit_field("wall_material", "wood")
    editor.side = 1
    editor.add_body()
    body = editor.building()
    assert body.id != "home" and body.wall_material == "wood" and body.roof.type == "gable"
    assert min(x for x, _ in body.footprint_xy) == 10
    editor.delete_building()
    assert editor.building() is None and not editor.buttons["Add body"].isEnabled()


def test_crossing_walls_are_rejected(editor):
    b = editor.building()
    assert not editor.commit(b.model_copy(update={"footprint_xy": [(0, 0), (10, 8), (10, 0), (0, 8)]}))
    assert editor.building().footprint_xy == SQUARE and "cross" in editor.status.text()


def test_double_click_picks_another_building(editor):
    editor.doc.edit(lambda p: p.environment.buildings.append(house("shed", [(14, 0), (18, 0), (18, 4), (14, 4)])))
    assert editor.pick_building(editor.screen_position(np.array([16, 2, 6]))) == "shed"
    assert editor.pick_building(QPointF(1, 1)) is None


def test_new_building_on_the_station_becomes_the_house(window, qtbot):
    window.views["plan"].centre = np.array([0.0, 0.0])
    dialog = BuildingEditor(window, "")
    qtbot.addWidget(dialog)
    dialog.new_building()
    assert dialog.building().is_host and "my house" in dialog.windowTitle()
    window.toggle_house(dialog.building_id)
    assert not window.doc.project.environment.buildings[-1].is_host
    dialog.close()


def test_menu_and_locked_station(window):
    window.doc.edit(lambda p: p.environment.buildings.append(house()))
    assert [a.text() for a in window.building_menu("home").actions()] == ["Edit building…", "This is my house"]
    window.doc.project.project_meta.station_id = "0" * 32
    window.station = None
    assert window._station_data_locked()


def test_antenna_workspace_uses_the_edited_station_without_asking(window, monkeypatch):
    window.doc.edit(lambda p: p.environment.buildings.append(house("mine")))
    window.save_station()

    def refuse(*_args, **_kwargs):
        raise AssertionError("no question expected")

    monkeypatch.setattr(QMessageBox, "question", refuse)
    window.open_antenna_workspace()
    assert "mine" in [b.id for b in window.doc.project.environment.buildings]
    assert window.doc.project.project_meta.station_id


def test_cable_leaving_the_house_is_not_a_collision(project):
    project.environment.buildings = [house("h", [(-4, -4), (4, -4), (4, 4), (-4, 4)],
                                           wall_material="reinforced_concrete",
                                           roof=Roof(material="concrete"))]
    start = project.rf_station.shack_xyz
    project.rf_station.coax = Coax(path_xyz=[start, (start[0] + 9.0, start[1], start[2]), (9.0, 0.0, 10.0)])
    model = mesh(project, 14.1, "balanced")
    collisions = [i for i in check_model(model, 14.1) if i.code == "collision" and "coax" in i.item]
    assert not collisions and any(w.role == "h" for w in model.wires)
    assert any("grid is opened" in text for text in model.assumptions)


@pytest.mark.nec
def test_very_short_walls_give_a_geometry_nec_accepts(project):
    outline = [(5, 5), (13, 5), (13, 11), (9, 11), (8.8, 11.05), (5, 11)]
    project.environment.buildings = [house("h", outline, wall_material="reinforced_concrete")]
    model = mesh(project, 3.65, "balanced")
    make_engine().run(write_deck(model, 3.65, project.environment.ground_type, PatternGrid(10), "test"))
    assert any("merged" in text for text in model.assumptions)


def test_the_roof_is_turned_on_its_own_and_with_the_house(editor):
    editor.commit(editor.building().model_copy(update={"roof": Roof(type="gable", ridge_height_m=9.0)}))

    editor.buttons["Turn roof left"].click()
    assert editor.building().roof.ridge_angle_deg == 5.0
    editor.buttons["Rotate left"].click()
    assert editor.building().roof.ridge_angle_deg == 10.0
    editor.buttons["Roof along walls"].click()
    assert editor.building().roof.ridge_angle_deg in (5.0, -85.0, 95.0)
