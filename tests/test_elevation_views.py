import numpy as np

from bowsim.gui.canvas import RIDGE, ridge_edges, roof_edges
from bowsim.gui.document import Document
from bowsim.gui.main import MainWindow
from bowsim.schema.models import Building, Earthwork, Roof


def house(roof: Roof) -> Building:
    return Building(id="house", footprint_xy=[(0, 0), (8, 0), (8, 6), (0, 6)], eave_height_m=6, roof=roof)


def test_pitched_roofs_reach_their_ridge():
    edges = roof_edges(house(Roof(type="gable", ridge_height_m=9.0)))

    assert max(p[2] for edge in edges for p in edge) == 9.0
    assert roof_edges(house(Roof())) == []


def test_elevation_views_show_the_ground_through_the_station(qtbot, project):
    project.environment.terrain_edits = [Earthwork(id="hill_1", centre_xy=(0, 0), height_m=2.0, radius_m=11,
                                                   edge_m=12.5)]
    project.environment.buildings = [house(Roof(type="gable", ridge_height_m=9.0))]
    window = MainWindow(Document(project))
    qtbot.addWidget(window)
    for name in ("front", "side"):
        view = window.views[name]
        view.resize(600, 400)
        profile = view.ground_profile()

        assert profile[:, 2].max() > 1.9
        assert not view.grab().isNull()
    assert window.views["plan"].ground_profile() is None


def test_plan_view_shows_the_ridge(qtbot, project):
    b = house(Roof(type="gable", ridge_height_m=9.0))
    project.environment.buildings = [b]
    ridge = ridge_edges(b, roof_edges(b))
    assert ridge and all(p[1] == 3.0 for edge in ridge for p in edge)  # along X, through the middle

    window = MainWindow(Document(project))
    qtbot.addWidget(window)
    plan = window.views["plan"]
    plan.resize(600, 400)
    plan.scale, plan.centre = 30.0, np.array([4.0, 3.0])
    image = plan.grab().toImage()
    at = plan.to_screen((6.0, 3.0, 0.0)).toPoint()
    ratio = image.devicePixelRatio()
    colours = {image.pixelColor(int(at.x() * ratio), int((at.y() + d) * ratio)).name() for d in (-1, 0, 1)}

    assert RIDGE in colours
