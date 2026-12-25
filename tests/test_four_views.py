import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt

from bowsim.gui.document import Document, new_project
from bowsim.gui.main import MainWindow
from bowsim.schema.models import Building


@pytest.fixture
def window(qtbot):
    window = MainWindow(Document(new_project()))
    # pytest-qt closes the window before the fixture ends: nothing to ask about by then
    qtbot.addWidget(window, before_close_func=lambda w: setattr(w.doc, "saved_revision", w.doc.revision))
    window.resize(1400, 900)
    window.show()
    qtbot.waitExposed(window)
    window.area.set_quad(True)
    qtbot.wait(50)
    return window


def click(qtbot, canvas, xyz):
    at = canvas.to_screen(xyz).toPoint()
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=QPoint(at.x(), at.y()))


def views(window):
    return (window.views[name] for name in ("plan", "front", "side"))


def test_the_four_views_are_shown_and_aligned(window):
    assert window.area.shown() == ["plan", "front", "side", "3d"]
    assert all(window.area.widget(n).isVisible() for n in window.area.shown())
    cells = window.area.cells
    assert max(c.width() for c in cells) - min(c.width() for c in cells) <= 2
    assert max(c.height() for c in cells) - min(c.height() for c in cells) <= 2
    assert not window.view3d.controls.isVisible()


def test_moving_one_view_moves_the_others_until_they_are_separated(window):
    plan, front, side = views(window)
    plan.centre = np.array([7.0, 3.0])
    plan.scale = 20.0

    assert front.centre[0] == 7.0 and side.centre[0] == 3.0 and front.scale == side.scale == 20.0

    window.area.show_view("front")
    assert window.area.shown() == ["front"] and not plan.linked()
    front.centre = np.array([1.0, 1.0])
    assert plan.centre[0] == 7.0


def test_a_point_placed_in_plan_takes_its_height_from_an_elevation(window, qtbot):
    plan, front, _ = views(window)
    plan.scale, plan.centre = 20.0, np.array([0.0, 0.0])
    front.camera.focus[2] = 6.0
    window.height_box.setValue(8.0)
    window.set_tool("wire")

    click(qtbot, plan, (-5.0, 2.0, 8.0))
    click(qtbot, front, (-5.0, 0.0, 3.0))  # first end, still being drawn
    assert [list(p) for p in front.points] == [[-5.0, 2.0, 3.0]]

    click(qtbot, plan, (5.0, 2.0, 8.0))  # completes the wire
    click(qtbot, front, (5.0, 0.0, 9.0))  # second end, already a node

    nodes = sorted(n.xyz for n in window.doc.project.antenna.nodes)
    assert nodes == [(-5.0, 2.0, 3.0), (5.0, 2.0, 9.0)]
    assert len(window.doc.project.antenna.conductors) == 1 and not plan.points


def test_an_elevation_point_keeps_the_hidden_coordinate_of_the_previous_one(window, qtbot):
    plan, front, _ = views(window)
    plan.scale, plan.centre = 20.0, np.array([0.0, 0.0])
    front.camera.focus[2] = 6.0
    window.set_tool("wire")

    click(qtbot, plan, (-5.0, 2.0, 8.0))
    click(qtbot, front, (4.0, 0.0, 10.0))

    ends = sorted(n.xyz for n in window.doc.project.antenna.nodes)
    assert ends == [(-5.0, 2.0, 8.0), (4.0, 2.0, 10.0)]


def test_full_screen_follows_its_menu_entry(window, qtbot):
    qtbot.keyClick(window, Qt.Key.Key_F11)
    assert window.windowState() & Qt.WindowState.WindowFullScreen
    assert not window.menuBar().isVisible() and not window.main_bar.isVisible()
    window.area.set_quad(False)
    qtbot.keyClick(window, Qt.Key.Key_F4)  # other shortcuts still work with the menus hidden
    assert window.area.is_quad()
    qtbot.keyClick(window, Qt.Key.Key_F11)
    assert not window.windowState() & Qt.WindowState.WindowFullScreen
    assert window.menuBar().isVisible() and window.main_bar.isVisible()


def test_the_crosshair_crosses_the_whole_view(window, qtbot):
    plan, front, _ = views(window)
    plan.scale, plan.centre = 20.0, np.array([0.0, 0.0])
    at = plan.to_screen((3.0, 2.0, 0.0)).toPoint()
    qtbot.mouseMove(plan, at)

    assert plan.camera.cursor[0] == "plan"
    image = plan.grab().toImage()
    ratio = image.devicePixelRatio()
    blue = lambda x, y: any(image.pixelColor(int((x + d) * ratio), int(y * ratio)).blue() >
                            image.pixelColor(int((x + d) * ratio), int(y * ratio)).red() + 60 for d in (-1, 0, 1))
    snapped = plan.to_screen(plan.hover)
    assert sum(blue(snapped.x(), y) for y in range(20, plan.height() - 60)) > 20
    assert front.camera.cursor is plan.camera.cursor


def test_a_ridge_is_drawn_in_plan_with_two_clicks(window, qtbot):
    from bowsim.schema.models import Building

    window.open_station_workspace = lambda: None
    window.doc.edit(lambda p: p.environment.buildings.append(
        Building(id="home", footprint_xy=[(-5, -4), (5, -4), (5, 4), (-5, 4)], eave_height_m=6)))
    plan = window.views["plan"]
    plan.scale, plan.centre = 20.0, np.array([0.0, 0.0])
    window.set_tool("ridge")

    click(qtbot, plan, (-4.0, 1.0, 0.0))
    click(qtbot, plan, (4.0, 1.0, 0.0))

    roof = window.doc.project.environment.buildings[0].roof
    assert (roof.type, roof.ridge_height_m, roof.ridge_offset_m, roof.ridge_angle_deg) == ("gable", 8.0, 1.0, 0.0)


def test_a_pool_on_a_hill_stays_above_the_ground(window):
    from bowsim.schema.models import Earthwork, Feature

    def add(p):
        p.environment.terrain_edits.append(Earthwork(id="hill", centre_xy=(20, 20), height_m=4, radius_m=15))
        p.environment.features.append(Feature(id="pool", type="pool", points_xy=[(18, 18), (22, 18), (22, 22)],
                                                      height_m=0.0))

    window.doc.edit(add)
    window.view3d.refresh()

    assert window.view3d.actors["feature:pool#0"].GetBounds()[4] > 4.0


def test_a_form_keeps_its_place_while_it_is_edited(window, qtbot):
    from PySide6.QtWidgets import QScrollArea, QWidget

    from bowsim.gui.forms import replace_form

    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidgetResizable(True)
    scroll.resize(200, 100)
    scroll.show()

    def tall():
        widget = QWidget()
        widget.setMinimumHeight(600)
        return widget

    replace_form(scroll, tall(), "house")
    scroll.verticalScrollBar().setValue(150)
    replace_form(scroll, tall(), "house")
    qtbot.wait(20)
    assert scroll.verticalScrollBar().value() == 150
    replace_form(scroll, tall(), "another")
    qtbot.wait(20)
    assert scroll.verticalScrollBar().value() == 0


def test_the_light_theme_does_not_follow_a_dark_system(qtbot, monkeypatch):
    from PySide6.QtWidgets import QApplication, QStyle

    from bowsim.gui import theme

    app = QApplication.instance()
    before = theme.mode()
    monkeypatch.setattr(QStyle, "standardPalette", lambda self: theme.dark_palette())  # a dark desktop
    try:
        app.setPalette(theme.dark_palette())
        theme.apply("light")
        assert not theme.dark()
        theme.apply("dark")
        assert theme.dark()
    finally:
        theme.apply(before)


@pytest.mark.parametrize("quad", [False, True])
def test_the_window_can_be_made_narrow(window, qtbot, quad):
    window.area.set_quad(quad)
    qtbot.wait(20)

    assert window.minimumSizeHint().width() < 1000
    window.resize(960, 800)
    qtbot.waitUntil(lambda: window.width() == 960, timeout=2000)
    if not quad:  # wrapped, not cut: every view button stays inside the view area
        shown = [b for b in window.area._buttons.values() if b.isVisible()]
        assert shown and all(window.area.rect().contains(b.geometry()) for b in shown)


def turned_house(window, degrees: float):
    a = np.radians(degrees)
    corners = [(np.cos(a) * u - np.sin(a) * v, np.sin(a) * u + np.cos(a) * v)
               for u, v in ((-5, -3), (5, -3), (5, 3), (-5, 3))]
    window.doc.edit(lambda p: p.environment.buildings.append(Building(
        id="house", footprint_xy=corners, eave_height_m=6.0, is_host=True)))
    return corners


@pytest.mark.parametrize("degrees", [0.0, 20.0, -35.0, 110.0])
def test_views_stand_square_to_the_house(window, degrees):
    corners = turned_house(window, degrees)
    plan, front = window.views["plan"], window.views["front"]

    seen = [plan.to_screen((x, y, 0.0)) for x, y in corners]

    for a, b in zip(seen, seen[1:] + seen[:1], strict=True):
        assert min(abs(a.x() - b.x()), abs(a.y() - b.y())) < 1e-6
    # a facade is seen whole: two corners share each edge of the front view
    assert len({round(front.to_screen((x, y, 0.0)).x(), 3) for x, y in corners}) == 2


def test_turned_view_keeps_world_coordinates_and_snaps_along_the_walls(window):
    turned_house(window, 20.0)
    plan = window.views["plan"]
    plan.scale, plan.centre = 20.0, np.array([0.0, 0.0])
    window.grid_box.setValue(1.0)

    point = (7.3, 4.1, 8.0)
    assert np.allclose(plan.to_world(plan.to_screen(point), point), point)
    snapped = plan.view(plan.snap(plan.to_screen(plan.world((8.2, 7.1, 8.0))))[0])

    assert np.allclose(snapped, (8, 7, 8))


def test_alignment_can_be_switched_off(window):
    turned_house(window, 20.0)
    assert np.degrees(window.view_angle()) == pytest.approx(20.0)

    window.align_action.trigger()

    assert window.view_angle() == 0.0 and window.views["plan"].title() == "Plan (X East, Y North)"
    window.align_action.trigger()


def test_no_house_keeps_north_up(window):
    assert window.view_angle() == 0.0
