"""Terrain edits, downpipes placed on walls, and roofs chosen in the property form."""

import os

import numpy as np
import pytest

from bowsim.schema.models import Earthwork, Project, load_project
from bowsim.schema.station import shift
from bowsim.terrain_gis import earthworks


def test_hill_has_full_height_inside_and_none_outside():
    hill = Earthwork(id="h", centre_xy=(10, 0), height_m=4, radius_m=30, edge_m=10)
    h = earthworks.height([hill], np.array([10.0, 10.0, 10 + 25, 100.0]), np.zeros(4))
    assert h[0] == pytest.approx(4) and 0 < h[2] < 4 and h[3] == 0 and h[1] == pytest.approx(4)
    assert earthworks.height([hill], 10.0, 0.0) == pytest.approx(4)


def test_island_stays_as_it_was_and_edits_add_up():
    hollow = Earthwork(id="p", centre_xy=(0, 0), height_m=-3, radius_m=60, inner_m=8, edge_m=8)
    h = earthworks.height([hollow], np.array([0.0, 4.0, 8.0, 30.0, 70.0]), np.zeros(5))
    assert h[0] == 0 and h[1] == 0 and h[3] == pytest.approx(-3) and h[4] == 0 and -3 < earthworks.height([hollow], 12.0, 0.0) < 0
    both = earthworks.height([hollow, hollow], 30.0, 0.0)
    assert both == pytest.approx(-6)
    with pytest.raises(ValueError, match="inner_m"):
        Earthwork(id="x", centre_xy=(0, 0), height_m=1, radius_m=5, inner_m=5)


def test_older_projects_load_and_edits_move_with_the_origin(project, tmp_path):
    import json

    data = json.loads(project.model_dump_json())
    data["schema_version"] = "1.3"
    data["environment"].pop("terrain_edits")
    path = tmp_path / "old.json"
    path.write_text(json.dumps(data))
    loaded = load_project(path)
    assert loaded.schema_version == "1.4" and loaded.environment.terrain_edits == []
    loaded.environment.terrain_edits.append(Earthwork(id="h", centre_xy=(1, 2), height_m=1, radius_m=9))
    shift(loaded, 10, 20)
    assert loaded.environment.terrain_edits[0].centre_xy == (11, 22)


@pytest.mark.nec
def test_a_hill_without_elevation_data_shields_that_side():
    from bowsim.antenna import templates
    from bowsim.core_em.engine import make_engine
    from bowsim.core_em.simulate import simulate_frequency
    from bowsim.schema.models import Coax, Origin, ProjectMeta, RfStation

    project = Project(project_meta=ProjectMeta(name="h", origin_wgs84=Origin(lat=45, lon=7)),
                      antenna=templates.build("vertical_radials", (0, 0, 5)),
                      rf_station=RfStation(coax=Coax(path_xyz=[(2, 2, 1), (0, 0, 4)])))
    project.environment.terrain_edits.append(
        Earthwork(id="hill", centre_xy=(400, 0), height_m=80, radius_m=250, edge_m=120))
    result = simulate_frequency(project, 14.1, "balanced", make_engine(), convergence=False)
    assert result.full.flat_pattern is not None
    assert any("terrain edit" in a for a in result.full.assumptions)
    low = result.difference[result.difference[:, 1] == 5]
    east, west = (low[low[:, 0] == a][0, 4] for a in (90, 270))
    assert east < west - 2
    flat = simulate_frequency(project, 14.1, "draft", make_engine(), convergence=False)
    assert flat.full.flat_pattern is None and any("terrain edits" in w for w in flat.full.warnings)


if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    from bowsim.gui.document import Document
    from bowsim.gui.main import MainWindow
    from bowsim.schema.models import Building, Roof

    @pytest.fixture
    def window(qtbot, project, monkeypatch):
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        w = MainWindow(Document(project))
        w.show()
        qtbot.waitExposed(w)
        yield w
        w.doc.saved_revision = w.doc.revision
        w.close()

    def test_hill_tool_adds_an_edit_that_raises_the_3d_ground(window, monkeypatch):
        answers = iter([(5.0, True), (40.0, True)])
        monkeypatch.setattr(QInputDialog, "getDouble", lambda *a, **k: next(answers))
        window.set_tool("earthwork")
        window.click(window.views["plan"], np.array([30.0, 10.0, 0.0]), None)
        edit = window.doc.project.environment.terrain_edits[0]
        assert (edit.height_m, edit.radius_m, edit.centre_xy) == (5.0, 40.0, (30.0, 10.0))
        assert window.doc.selection == [("earthwork", edit.id)]
        window.view3d.refresh()
        assert window.view3d.actors["ground"].GetMapper().GetInput().bounds[5] > 4
        window.doc.undo()
        assert window.doc.project.environment.terrain_edits == []

    def test_downpipe_snaps_to_the_nearest_wall(window):
        window.doc.edit(lambda p: p.environment.buildings.append(
            Building(id="b", footprint_xy=[(0, 0), (10, 0), (10, 8), (0, 8)], eave_height_m=5)))
        window.doc.select(("building", "b"))  # without a selection the nearest building of the scene is used
        window.set_tool("downpipe")
        window.click(window.views["plan"], np.array([4.0, -1.2, 0.0]), None)  # outside, near the south wall
        assert window.doc.project.environment.buildings[-1].downpipes_xy == [(4.0, 0.0)]
        window.click(window.views["plan"], np.array([50.0, 50.0, 0.0]), None)  # far from every wall
        assert len(window.doc.project.environment.buildings[-1].downpipes_xy) == 1

    def test_a_pitched_roof_chosen_in_the_form_gets_a_ridge_and_is_drawn(window):
        from bowsim.gui.view3d import building_mesh

        window.doc.edit(lambda p: p.environment.buildings.append(
            Building(id="l", footprint_xy=[(0, 0), (12, 0), (12, 4), (6, 4), (6, 9), (0, 9)], eave_height_m=5)))
        window._commit(("building", "l"), "roof", lambda: Roof(type="gable"))
        building = window.doc.project.environment.buildings[-1]
        assert building.roof.ridge_height_m == 7.0  # two metres above the eaves
        walls, roof = building_mesh(building)
        assert roof[0].bounds[5] == pytest.approx(7.0) and walls[0].bounds[5] == pytest.approx(7.0)  # an L-shape too


def test_a_pole_standing_in_a_fence_does_not_break_the_model(project):
    from bowsim.core_em.mesher import mesh
    from bowsim.core_em.validator import check_model
    from bowsim.schema.models import Feature, Obstacle

    project.environment.features = [Feature(id="fence_1", type="fence", points_xy=[(-8, -16), (-8, -6)], height_m=1.8)]
    project.environment.obstacles = [Obstacle(id="pole_1", type="pole", base_xyz=(-8, -16, 0), height_m=10,
                                              diameter_mm=100)]
    model = mesh(project, 14.1, "balanced")  # the draft preset leaves out objects this far from the antenna
    assert not [i for i in check_model(model, 14.1) if i.code == "overlap"]
    assert any(w.source == "pole_1" for w in model.wires)  # the pole is kept
    assert any("pole beside a fence" in n for n in model.warnings + model.assumptions)
