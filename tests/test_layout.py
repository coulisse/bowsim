"""Main window layout: one working area with switchable views, tool palette, station altitude, terrain views."""

import os

import numpy as np
import pytest

if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    pytest.skip("GUI tests need a display (xvfb-run)", allow_module_level=True)

from PySide6.QtWidgets import QMessageBox

from bowsim.core_em.engine import make_engine
from bowsim.core_em.simulate import simulate_frequency
from bowsim.gui import environment
from bowsim.gui.document import Document
from bowsim.gui.main import MainWindow
from bowsim.gui.plots import horizon_angle
from bowsim.schema.models import Origin
from bowsim.schema.station import Station


@pytest.fixture
def window(qtbot, project, monkeypatch, tmp_path):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(environment, "data_directory", lambda: tmp_path / "data")
    w = MainWindow(Document(project))
    w.show()
    qtbot.waitExposed(w)
    yield w
    w.doc.saved_revision = w.doc.revision
    w.station = None
    w.close()


def test_one_area_shows_one_view_or_two_side_by_side(window):
    area = window.area
    assert area.shown() == ["plan"] and area.widget("plan").isVisible() and not area.widget("3d").isVisible()
    area.show_view("front")
    assert area.shown() == ["front"] and area.widget("front").isVisible() and not area.widget("plan").isVisible()
    area.set_secondary("3d")
    area.set_two_views(True)
    assert area.shown() == ["front", "3d"] and area.widget("3d").isVisible() and area.widget("front").isVisible()
    area.show_view("3d")  # choosing the other pane's view swaps the panes
    assert area.shown() == ["3d", "front"] and area.widget("3d").isVisible() and area.widget("front").isVisible()
    area.set_two_views(False)
    assert area.shown() == ["3d"] and area.widget("3d").isVisible() and not area.widget("front").isVisible()
    assert window.view3d.actors  # the 3D scene survived being moved between panes


def test_result_views_wait_for_results_and_vanish_in_the_station_workspace(window):
    area = window.area
    assert not area._buttons["pattern"].isEnabled() and area._buttons["checks"].isEnabled()
    station = Station(name="S", origin_wgs84=Origin(lat=54.6, lon=-3.13))
    window.edit_station(station)
    assert all(area._buttons[n].isHidden() for n in area.names("results"))
    assert "pattern" not in area.shown()
    window.open_antenna_workspace()
    assert not area._buttons["pattern"].isHidden()


def test_palette_offers_only_the_tools_of_the_workspace(window):
    def visible(tool):
        action = window.tool_actions[tool]
        return next(not b.isHidden() for _, row in window.palette._groups for b, a in row if a is action)

    assert visible("wire") and visible("select")
    window.edit_station(Station(name="S", origin_wgs84=Origin(lat=54.6, lon=-3.13)))
    assert visible("building") and visible("zone") and not visible("wire") and not visible("cable")
    headings = [h for h, row in window.palette._groups if not h.isHidden()]
    assert "FEED LINE" not in [h.text() for h in headings] and "ANTENNA" not in [h.text() for h in headings]


def test_menus_group_tasks(window):
    titles = [a.text().replace("&", "") for a in window.menuBar().actions()]
    assert titles == ["File", "Edit", "Station", "Antenna", "Simulate", "Draw", "View", "Settings", "Help"]
    assert window.find_action.shortcut().toString() == "Ctrl+F" and window.find_action in window.main_bar.actions()


def make_dem_station(window, tmp_path, height=lambda x, y: 0 * x):
    from test_terrain import write_dem

    path = tmp_path / "glo30_flat.tif"
    write_dem(path, 54.6, -3.13, height)
    station = Station(name="S", origin_wgs84=Origin(lat=54.6, lon=-3.13))
    station.environment.dem_geotiff_path = str(path)
    window.edit_station(station)
    return path


def test_station_altitude_comes_from_the_elevation_data_and_stays_editable(window, qtbot, tmp_path, monkeypatch):
    make_dem_station(window, tmp_path)
    qtbot.waitUntil(lambda: window.doc.project.project_meta.origin_wgs84.alt_m == pytest.approx(200.0, abs=0.1))
    window.update_environment_status()
    assert "Altitude: 200 m" in window.env_label.text()

    class Typed(environment.AltitudeDialog):
        def exec(self):
            self.altitude.setValue(431.5)
            return True

    monkeypatch.setattr(environment, "AltitudeDialog", Typed)
    window.altitude_dialog()
    assert window.doc.project.project_meta.origin_wgs84.alt_m == 431.5
    window.sync_altitude()
    assert window.doc.project.project_meta.origin_wgs84.alt_m == 431.5  # a typed value is never overwritten
    window.doc.edit(lambda p: environment.set_origin(p, 54.60001, -3.13001))
    assert window.doc.project.project_meta.origin_wgs84.alt_m == 431.5  # same site: same altitude


def test_horizon_angle_is_plain_geometry():
    d, h = np.array([100.0, 500.0, 1000.0]), np.array([0.0, 50.0, 60.0])
    angle, at = horizon_angle(d, h, 10.0)
    assert at == 500.0 and angle == pytest.approx(np.degrees(np.arctan2(40, 500)))
    assert horizon_angle(d, np.zeros(3), 10.0)[0] < 0 and horizon_angle(np.array([-5.0]), np.zeros(1), 1.0) == (0.0, 0.0)


@pytest.mark.nec
def test_pattern_and_terrain_views_show_the_relief(qtbot, project, tmp_path, monkeypatch):
    from test_terrain import write_dem

    from bowsim.antenna import templates
    from bowsim.schema.models import Coax, Project, ProjectMeta, RfStation

    write_dem(tmp_path / "glo30_hill.tif", 45.0, 7.0, lambda x, y: np.clip(x - 300, 0, 100))
    hill = Project(project_meta=ProjectMeta(name="h", origin_wgs84=Origin(lat=45, lon=7, alt_m=350.0)),
                   antenna=templates.build("vertical_radials", (0, 0, 5)),
                   rf_station=RfStation(coax=Coax(path_xyz=[(2, 2, 1), (0, 0, 4)])))
    hill.environment.dem_geotiff_path = str(tmp_path / "glo30_hill.tif")
    window = MainWindow(Document(hill))
    window.show()
    qtbot.waitExposed(window)
    result = simulate_frequency(hill, 14.1, "balanced", make_engine(), convergence=False)
    window._finished([result], window.doc.revision)
    assert window.area.shown() == ["plan", "pattern"]  # the first results appear next to the antenna
    assert "Terrain: INCLUDED" in window.patterns.info.text()
    assert len(window.patterns.figure.axes) == 2  # the relief is in the Terrain view only
    window.patterns.azimuth.setValue(90)  # the hill is to the East
    window.area.show_view("terrain")
    assert window.charts["terrain"].rows[0] == ["distance_m", "altitude_m"]
    assert len(window.charts["terrain"].figure.axes) >= 4  # relief map, colour bar, section, skyline
    rows = window.charts["terrain"].rows
    split = rows.index(["azimuth_deg", "skyline_elevation_deg"])  # the section comes first, then the skyline
    east = dict(rows[1:split])
    assert max(east.values()) == pytest.approx(450.0, abs=1.0)  # 350 m station altitude + a 100 m hill
    flat = simulate_frequency(hill, 14.1, "draft", make_engine(), convergence=False)
    window._finished([flat], window.doc.revision)
    assert "NOT included" in window.patterns.info.text() and len(window.patterns.figure.axes) == 2
    azimuth_axis = window.patterns.figure.axes[0]
    assert any(t.get_text().endswith(" dBi") for t in azimuth_axis.texts)  # the peak is written on the lobe
    assert all(label.get_text() for label in azimuth_axis.get_yticklabels()) and "dBi" in azimuth_axis.get_title()
    window.doc.saved_revision = window.doc.revision
    window.close()


def test_3d_view_turns_with_the_left_button(window, qtbot):
    from PySide6.QtCore import QPoint, Qt

    window.area.show_view("3d")
    view = window.view3d
    assert view.turn.isChecked() and "Left drag: turn" in view.plotter.toolTip() and "Shift" in view.hint.text()
    view.set_view("iso")
    window.show()
    qtbot.wait(100)
    before = np.array(view.plotter.camera.position)
    widget = view.plotter.interactor
    centre = QPoint(widget.width() // 2, widget.height() // 2)
    qtbot.mousePress(widget, Qt.MouseButton.LeftButton, pos=centre)
    for step in range(1, 6):
        qtbot.mouseMove(widget, centre + QPoint(30 * step, 0))
    qtbot.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=centre + QPoint(150, 0))
    after = np.array(view.plotter.camera.position)
    focal = np.array(view.plotter.camera.focal_point)
    assert np.linalg.norm(after - before) > 0.5  # the camera moved round the scene
    assert np.linalg.norm(after - focal) == pytest.approx(np.linalg.norm(before - focal), rel=0.05)  # it turned, not zoomed
    view.turn.setChecked(False)
    assert "Left drag or Shift + right drag: pan" in view.hint.text() and "Shift" in view.hint.text()


def test_every_template_can_be_inserted_from_the_dialog(qtbot):
    from bowsim.antenna import templates
    from bowsim.gui.dialogs import TemplateDialog

    dialog = TemplateDialog(None, [], (0.0, 0.0, 12.0))
    qtbot.addWidget(dialog)
    for name in templates.TEMPLATES:
        dialog.name.setCurrentText(name)
        assert dialog.build().family == name.split("+")[0]  # a loaded variant keeps the family of its base


def test_two_panes_are_alike_and_every_view_can_go_in_either(window, qtbot):
    area = window.area
    area.set_two_views(True)
    qtbot.wait(100)
    first, second = area.panes
    assert first.combo.isVisible() and second.combo.isVisible()  # one chooser in each pane, the same in both
    assert [first.combo.itemText(i) for i in range(first.combo.count())] == \
        [second.combo.itemText(i) for i in range(second.combo.count())]
    assert not any(b.isVisible() for b in area._buttons.values())  # the buttons are for one view only
    for name in ("3d", "plan", "front", "side"):
        for pane_number in (0, 1):
            (area.show_view if pane_number == 0 else area.set_secondary)(name)
            qtbot.wait(30)
            assert area.shown()[pane_number] == name and area.widget(name).isVisible()
            assert area.widget(name).width() > 50 and area.widget(name).height() > 50
    assert abs(first.width() - second.width()) <= 4  # equal panes
    area.set_two_views(False)
    assert all(b.isVisible() for n, b in area._buttons.items() if n in area.names("draw"))
