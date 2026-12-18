import numpy as np
import pytest
from PySide6.QtWidgets import QMessageBox

from bowsim.core_em.mesher import mesh
from bowsim.core_em.validator import check_model
from bowsim.gui import environment
from bowsim.gui import items as scene
from bowsim.gui.building_editor import BuildingEditor, dragged
from bowsim.gui.document import Document
from bowsim.gui.main import MainWindow
from bowsim.gui.view3d import feature_mesh
from bowsim.schema import footprint as fp
from bowsim.schema.models import Building, Feature, load_project
from bowsim.schema.station import Station

SQUARE = [(5.0, 5.0), (13.0, 5.0), (13.0, 11.0), (5.0, 11.0)]


def house():
    return Building(id="home", footprint_xy=SQUARE, eave_height_m=6)


@pytest.mark.parametrize("outline", [SQUARE, SQUARE[::-1]])
def test_balcony_sticks_out_of_the_wall(outline):
    b = Building(id="home", footprint_xy=outline, eave_height_m=6)
    for side in range(4):
        floor = fp.balcony_outline(fp.attached_feature("balcony", "b", b, side))
        assert not fp.contains(outline, *floor[2:].mean(axis=0))


def test_metal_and_concrete_are_modelled_water_and_wood_are_not(project):
    env = project.environment
    env.buildings = [house()]
    env.features = [
        fp.attached_feature("balcony", "balcony_1", house(), 0),
        fp.attached_feature("grille", "grille_1", house(), 3),
        Feature(id="fence_1", type="fence", points_xy=[(-8, -8), (8, -8)], height_m=1.8),
        Feature(id="fence_2", type="fence", points_xy=[(-8, 8), (0, 8)], height_m=1.8, material="wood"),
        Feature(id="pool_1", type="pool", points_xy=[(-9, 0), (-5, 0), (-5, 4)], height_m=0, material="masonry")]
    model = mesh(project, 14.1, "balanced")
    included, excluded = {i["id"] for i in model.included}, {i["id"]: i["reason"] for i in model.excluded}
    assert {"balcony_1", "grille_1", "fence_1"} <= included
    assert "water" in excluded["pool_1"] and "fence_2" in excluded
    assert not [i for i in check_model(model, 14.1) if i.level == "error" and i.code != "collision"]
    assert {i["id"] for i in mesh(project, 14.1, objects=False).excluded} >= {"fence_1", "pool_1"}
    for f in env.features:
        assert feature_mesh(f)


def test_features_follow_edits_and_survive_save(tmp_path, project):
    project.environment.buildings = [house()]
    project.environment.features = [fp.attached_feature("balcony", "balcony_1", house(), 0)]
    before = np.array(project.environment.features[0].points_xy)
    scene.transform(project, [("building", "home")], (2.0, 0.0, 0.0))
    assert np.allclose(np.array(project.environment.features[0].points_xy) - before, (2, 0))
    project.save(tmp_path / "p.json")
    assert load_project(tmp_path / "p.json").environment.features == project.environment.features
    scene.delete(project, ("building", "home"))
    assert not project.environment.features


@pytest.fixture
def window(qtbot, project, monkeypatch, tmp_path):
    monkeypatch.setattr(environment, "data_directory", lambda: tmp_path)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    w = MainWindow(Document(project))
    w.show()
    qtbot.waitExposed(w)
    w.edit_station(Station(name="Home"))
    yield w
    w.doc.saved_revision = w.doc.revision
    w.station = None
    w.close()


def test_editor_adds_accessories_and_they_move_with_the_house(window, qtbot):
    window.doc.edit(lambda p: p.environment.buildings.append(house()))
    editor = BuildingEditor(window, "home")
    qtbot.addWidget(editor)
    editor.add_accessory("balcony")
    assert "wall" in editor.status.text()
    editor.side = 0
    editor.add_accessory("balcony")
    assert editor.feature_id == "balcony_1" and editor.part.count() == 2
    editor.commit_feature("depth_m", 2.0)
    assert window.doc.project.environment.features[0].depth_m == 2.0
    before = np.array(editor.accessories()[0].points_xy)
    editor.commit(dragged(editor.building(), "move", 0, np.array([3.0, 0.0, 0.0])))
    assert np.allclose(np.array(editor.accessories()[0].points_xy) - before, (3, 0))
    editor.delete_accessory()
    assert not window.doc.project.environment.features
    editor.close()


def test_drawing_a_fence_and_a_pool(window):
    for tool, clicks in (("fence", [(0, 0), (5, 0)]), ("pool", [(8, 0), (12, 0), (12, 4)])):
        window.set_tool(tool)
        for x, y in clicks:
            window.click(window.views["plan"], np.array([x, y, 0.0]), None)
        window.finish(window.views["plan"])
    assert [f.id for f in window.doc.project.environment.features] == ["fence_1", "pool_1"]
