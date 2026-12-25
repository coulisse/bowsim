"""GUI interaction tests (pytest-qt). They need a display: use xvfb-run on a headless machine."""

import os
from types import SimpleNamespace

import numpy as np
import pytest
from matplotlib.figure import Figure

if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    pytest.skip("GUI tests need a display (xvfb-run)", allow_module_level=True)

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QComboBox, QInputDialog, QLabel, QMessageBox

from bowsim.gui import items as scene
from bowsim.gui.document import LAYERS, Document
from bowsim.gui.items import LAYER_OF, Item
from bowsim.gui.main import MainWindow
from bowsim.gui.plots import TERRAIN_HEIGHTS, beamwidth, swr_figure
from bowsim.gui.workspace import ANTENNA_LAYERS, STATION_LAYERS

LEFT = Qt.MouseButton.LeftButton


@pytest.fixture
def window(qtbot, project, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(f"unexpected warning: {a[2]}"))
    w = MainWindow(Document(project))
    w.show()
    qtbot.waitExposed(w)
    plan = w.views["plan"]
    plan.scale, plan.centre = 10.0, np.array([10.0, 5.0])
    yield w
    w.doc.saved_revision = w.doc.revision
    w.close()


def at(canvas, x, y, z=0.0) -> QPoint:
    return canvas.to_screen((x, y, z)).toPoint()


def click(qtbot, window, *points, view="plan"):
    canvas = window.views[view]
    for p in points:
        qtbot.mouseClick(canvas, LEFT, pos=at(canvas, *p))


def drag(qtbot, window, start, end, view="plan"):
    canvas = window.views[view]
    qtbot.mousePress(canvas, LEFT, pos=at(canvas, *start))
    qtbot.mouseMove(canvas, at(canvas, *end))
    qtbot.mouseRelease(canvas, LEFT, pos=at(canvas, *end))


def test_draw_and_extrude_building_then_undo(qtbot, window, monkeypatch):
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *a, **k: (4.5, True))
    window.set_tool("building")
    click(qtbot, window, (16, -6), (22, -6), (22, -2), (16, -2))
    qtbot.keyClick(window.views["plan"], Qt.Key.Key_Return)
    added = window.doc.project.environment.buildings[-1]
    assert added.eave_height_m == 4.5 and added.footprint_xy == [(16, -6), (22, -6), (22, -2), (16, -2)]
    assert window.doc.selection == [("building", added.id)]
    window.doc.undo()
    assert len(window.doc.project.environment.buildings) == 1
    window.doc.redo()
    assert len(window.doc.project.environment.buildings) == 2


def test_place_point_objects_and_forbidden_volume(qtbot, window, monkeypatch):
    for tool, position in (("tree", (26, -4)), ("pole", (28, -4)), ("anchor", (20, -4))):
        window.set_tool(tool)
        click(qtbot, window, position)
    env = window.doc.project.environment
    assert [o.type for o in env.obstacles] == ["tree", "tree", "pole"]
    assert window.doc.project.constraints.anchors[-1].xyz == (20, -4, 8)
    heights = iter([0.0, 3.0])
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *a, **k: (next(heights), True))
    window.set_tool("box")
    click(qtbot, window, (16, -8), (20, -6))
    assert window.doc.project.constraints.forbidden_boxes_3d[0].max_xyz == (20, -6, 3)


def test_drag_node_snaps_to_anchor_and_updates_length(qtbot, window):
    before = window.mechanics.wires["w2"]["cut_length_m"]
    drag(qtbot, window, (24, 14, 6), (26, 13, 6))
    node = next(n for n in window.doc.project.antenna.nodes if n.id == "n_end")
    assert node.xyz == (26, 13, 6) and node.anchor_id is None
    qtbot.waitUntil(lambda: window.mechanics.wires["w2"]["cut_length_m"] != before)
    drag(qtbot, window, (26, 13, 6), (24.2, 14.1, 6))
    node = next(n for n in window.doc.project.antenna.nodes if n.id == "n_end")
    assert node.xyz == (24, 14, 6) and node.anchor_id == "anc_fence"


def test_collision_is_highlighted_on_the_object(qtbot, window):
    assert window.doc.edit(lambda p: setattr(p.antenna.nodes[2], "xyz", (24, 14, -1)))
    qtbot.waitUntil(lambda: ("conductor", "w2") in window.problem_refs())


def test_wire_feed_coil_and_choke(qtbot, window):
    window.set_tool("wire")
    click(qtbot, window, (24, 14, 6), (28, 14))
    wire = window.doc.project.antenna.conductors[-1]
    assert wire.from_ == "n_end" and len(window.doc.project.antenna.nodes) == 4
    window.set_tool("coil")
    click(qtbot, window, (26, 14))
    load = window.doc.project.antenna.lumped_loads[-1]
    assert load.conductor_id == wire.id and load.position_norm == pytest.approx(0.5, abs=0.05)
    window.set_tool("feed")
    click(qtbot, window, (26, 14))
    assert window.doc.project.antenna.feed.conductor_id == wire.id
    window.set_tool("choke")
    click(qtbot, window, (4.5, 5))
    assert len(window.doc.project.rf_station.coax.chokes) == 2


def test_cable_route_and_numeric_entry(qtbot, window):
    window.set_tool("cable")
    click(qtbot, window, (2, 2), (6, 2))
    window.entry.setText("6,5,11")
    qtbot.keyClick(window.entry, Qt.Key.Key_Return)
    qtbot.keyClick(window.views["plan"], Qt.Key.Key_Return)
    path = window.doc.project.rf_station.coax.path_xyz
    assert path == [(2, 2, 8), (6, 2, 8), (6, 5, 11)]
    assert window.doc.project.rf_station.shack_xyz == (2, 2, 8)


def test_selection_is_shared_and_properties_edit_the_model(qtbot, window):
    click(qtbot, window, (12, 3, 0))  # an edge of the building
    assert window.doc.selection == [("building", "home_main")]
    assert [i.text(0) for i in window.tree.selectedItems()] == ["home_main"]
    combo = next(c for c in window.properties.widget().findChildren(QComboBox)
                 if c.currentText() == "reinforced_concrete")
    combo.setCurrentText("brick")
    combo.textActivated.emit("brick")
    assert window.doc.project.environment.buildings[0].wall_material == "brick"


def test_every_settings_entry_has_a_form(window):
    for kind in ("meta", "ground", "station", "cable", "feed"):
        window.doc.select((kind, 0))
        assert window.properties.widget().findChildren(QComboBox) or kind == "station"


def test_delete_move_and_copy(window):
    from bowsim.gui import items

    window.doc.select(("obstacle", "tree_1"))
    window.delete_selection()
    assert not window.doc.project.environment.obstacles
    window.doc.edit(lambda p: items.transform(p, [("building", "home_main")], (20, 0, 0), copy=True))
    assert window.doc.project.environment.buildings[1].footprint_xy[0] == (20, 0)
    window.doc.edit(lambda p: items.transform(p, [("building", "home_main")], (0, 0, 0), 90))
    assert window.doc.project.environment.buildings[0].footprint_xy[0] == pytest.approx((11, -1))


def test_fed_conductor_cannot_be_deleted(window):
    window.doc.select(("conductor", "w1"))
    window.delete_selection()
    assert len(window.doc.project.antenna.conductors) == 2


def test_locked_layer_cannot_be_picked(qtbot, window):
    window.layer_boxes["buildings"][1].setChecked(True)
    click(qtbot, window, (12, 3, 0))
    assert window.doc.selection == []


def test_template_and_save_reopen(window, tmp_path, monkeypatch):
    from bowsim.gui import dialogs

    monkeypatch.setattr(dialogs.TemplateDialog, "exec", lambda self: (self.name.setCurrentText("delta_loop"), 1)[1])
    window.insert_template()
    assert window.doc.project.antenna.family == "delta_loop"
    window.doc.save(str(tmp_path / "p.json"))
    window.open(str(tmp_path / "p.json"))
    assert window.doc.project.antenna.family == "delta_loop" and not window.doc.dirty


def test_beamwidth():
    angle = np.arange(0, 360, 5.0)
    gain = -((angle - 180) / 30) ** 2 * 3  # -3 dB at 180 +/- 30 degrees
    assert beamwidth(angle, gain, True) == pytest.approx(60, abs=2)
    assert beamwidth(angle, np.zeros_like(angle), True) is None


@pytest.mark.nec
def test_background_simulation_results_and_stale_mark(qtbot, window, tmp_path):
    assert window.start_simulation([14.1, 14.2], "draft", convergence=False)
    qtbot.waitUntil(lambda: len(window.results) == 2, timeout=60000)
    assert window.summary.columnCount() == 4 and not window.stale.isVisible()
    for name, chart in window.charts.items():
        chart.refresh()
        if name == "terrain":
            continue  # flat ground: there is no profile to plot
        assert len(chart.rows) > 1, name
    window.patterns.elevation.setValue(30)
    window.patterns.write_csv(str(tmp_path / "cut.csv"))
    assert (tmp_path / "cut.csv").stat().st_size > 1000
    for mode in ("Reference", "Difference", "Full scenario"):
        window.view3d.mode.setCurrentText(mode)
        assert "lobe" in window.view3d.actors
    window.pin_results()
    assert window.patterns.series.count() == 4  # both frequencies of the run are kept
    window.doc.edit(lambda p: setattr(p.rf_station, "tx_power_w", 50.0))
    assert window.stale.isVisible()


@pytest.mark.nec
def test_cancel_simulation(qtbot, window):
    assert window.start_simulation([14.0 + i / 100 for i in range(30)], "high_accuracy")
    with qtbot.waitSignal(window.worker.cancelled, timeout=60000):
        window.cancel_simulation()
    assert not window.results


def test_sections_and_line_ends_are_edited_with_widgets(window):
    from PySide6.QtWidgets import QCheckBox, QLineEdit, QPushButton

    from bowsim.schema.models import AntennaLine, Tap

    window.doc.select(("conductor", "w1"))
    form = window.properties.widget()
    assert not [e for e in form.findChildren(QLineEdit) if e.text().startswith("[")]
    next(b for b in form.findChildren(QPushButton) if b.text() == "Add row").click()
    assert window.doc.project.antenna.conductors[0].sections[0].fraction == 1
    window.doc.edit(lambda p: p.antenna.lines.append(
        AntennaLine(id="s", z0_ohm=450, length_m=5, start=Tap(conductor_id="w1", position_norm=0.5))))
    window.doc.select(("line", 0))
    next(c for c in window.properties.widget().findChildren(QCheckBox) if c.text() == "Enabled").setChecked(True)
    assert window.doc.project.antenna.lines[0].end.conductor_id == "w2"


def test_locator_sets_station_position(window):
    from PySide6.QtWidgets import QLineEdit

    window.doc.select(("meta", 0))
    field = next(e for e in window.properties.widget().findChildren(QLineEdit) if e.placeholderText() == "e.g. JJ00aa")
    field.setText("io91wm")
    field.editingFinished.emit()
    origin = window.doc.project.project_meta.origin_wgs84
    assert (origin.lat, origin.lon) == (pytest.approx(51.520833), pytest.approx(-0.125))


def test_station_position_and_moving_it_drops_imported_data(qtbot, window, monkeypatch):
    from bowsim.gui import environment
    from bowsim.schema.models import Building

    window.doc.edit(lambda p: environment.set_origin(p, 45.0, 7.0))
    window.doc.edit(lambda p: p.environment.buildings.append(
        Building(id="osm_1", footprint_xy=[(30, 0), (34, 0), (34, 4)], eave_height_m=5, source="openstreetmap")))
    window.set_tool("origin")
    click(qtbot, window, (10, 10))
    origin = window.doc.project.project_meta.origin_wgs84
    assert origin.lat > 45.0 and origin.lon > 7.0 and window.tool == "select"
    # A move of a few metres keeps everything where it is on Earth.
    moved = {b.id: b for b in window.doc.project.environment.buildings}
    assert moved["osm_1"].footprint_xy[0] == pytest.approx((20, -10), abs=0.1)
    window.doc.edit(lambda p: environment.set_origin(p, 45.2, 7.0))
    assert [b.id for b in window.doc.project.environment.buildings] == ["home_main"]


def test_download_applies_terrain_and_buildings(qtbot, window, monkeypatch, tmp_path):
    from test_terrain import write_dem

    from bowsim.gui import environment
    from bowsim.terrain_gis import dem, osm

    def fake_download(lat, lon, radius, destination):
        write_dem(tmp_path / "glo30_fake.tif", lat, lon, lambda x, y: 0.02 * x)
        return tmp_path / "glo30_fake.tif"

    ring = [(45.0006, 7.0006), (45.0006, 7.0008), (45.0008, 7.0008), (45.0006, 7.0006)]
    response = {"elements": [{"type": "way", "id": 7, "tags": {"building:levels": "3"},
                              "geometry": [{"lat": a, "lon": b} for a, b in ring]}]}
    monkeypatch.setattr(dem, "download", fake_download)
    monkeypatch.setattr(osm, "fetch", lambda *a: response)
    monkeypatch.setattr(environment, "data_directory", lambda: tmp_path)
    window.doc.edit(lambda p: environment.set_origin(p, 45.0, 7.0))
    window.start_download(1.0, 100.0)
    assert "Downloading" in window.env_label.text() and not window.download_bar.isHidden()
    qtbot.waitUntil(lambda: window.doc.project.environment.dem_geotiff_path is not None, timeout=20000)
    imported = window.doc.project.environment.buildings[-1]
    assert imported.id == "osm_7" and imported.eave_height_m == 9 and imported.estimated == ["height", "material"]  # levels x 3 m
    window.doc.edit(lambda p: setattr(p.environment.buildings[-1], "eave_height_m", 11.0))
    assert window.doc.project.environment.buildings[-1].estimated == ["material"]
    assert window.dem() is not None
    qtbot.waitUntil(lambda: window.download_bar.isHidden(), timeout=5000)
    assert window.env_label.text() == ""
    window.view3d.refresh()
    assert window.view3d.actors["ground"].GetMapper().GetInput().bounds[5] > 1  # not a flat plane
    window.view3d.extent.setCurrentIndex(window.view3d.extent.findData(3000.0))
    assert window.view3d.actors["ground"].GetMapper().GetInput().bounds[1] == pytest.approx(3000)


def test_map_tiles_are_drawn_and_credited(window, qtbot):
    from PySide6.QtGui import QColor, QImage

    from bowsim.gui import environment, tiles

    class Offline(tiles.TileSource):
        def get(self, zoom, x, y):
            image = QImage(256, 256, QImage.Format.Format_RGB888)
            image.fill(QColor("#3366cc"))
            return image

    window.doc.edit(lambda p: environment.set_origin(p, 45.0, 7.0))
    window.tiles = Offline()
    window.map_action.setChecked(True)
    window.toggle_map()
    colour = window.views["plan"].grab().toImage().pixelColor(30, 60)
    assert colour.blue() > colour.red()
    assert "ground_credit" in window.view3d.actors


def test_tile_arithmetic():
    from bowsim.gui.tiles import corner_of, tile_of, zoom_for

    x, y = tile_of(0.0, 0.0, 3)
    assert (x, y) == (4.0, pytest.approx(4.0))
    assert corner_of(*tile_of(45.0, 7.0, 15), 15) == (pytest.approx(45.0), pytest.approx(7.0))
    assert zoom_for(156543.03, 0.0) == 1 and zoom_for(0.001, 45.0) == 19


def test_map_status_reports_progress_and_failures():
    from bowsim.gui.tiles import TileSource

    source = TileSource()
    source.pending.add((1, 0, 0))
    assert "downloading 1" in source.status()
    source.pending.clear()
    source.failed.add((1, 0, 0))
    assert "FAILED" in source.status()


def test_3d_map_gets_sharper_where_the_camera_looks(window):
    from PySide6.QtGui import QColor, QImage

    from bowsim.gui import environment, tiles

    zooms = []

    class Offline(tiles.TileSource):
        def get(self, zoom, x, y):
            zooms.append(zoom)
            image = QImage(256, 256, QImage.Format.Format_RGB888)
            image.fill(QColor("#3366cc"))
            return image

    window.doc.edit(lambda p: environment.set_origin(p, 45.0, 7.0))
    window.tiles = Offline()
    window.map_action.setChecked(True)
    window.toggle_map()
    view = window.view3d
    view.extent.setCurrentIndex(view.extent.findData(6000.0))
    coarse = min(zooms)  # the texture covering all 12 km
    zooms.clear()
    view.look_at(2000.0, 1000.0)
    view.plotter.camera.zoom(40)
    view.update_detail()
    assert max(zooms) >= coarse + 3
    x0, x1, y0, y1, *_ = view.actors["detail"].GetMapper().GetInput().bounds
    assert x0 < 2000 < x1 and y0 < 1000 < y1 and x1 - x0 < 1000
    view.set_view("xy")
    view.plotter.camera.parallel_scale = 20
    view.look_at(0.0, 0.0)
    assert view.actors["detail"].GetMapper().GetInput().bounds[5] < 0.2  # does not bury the station


def test_3d_double_click_sets_the_station_when_that_tool_is_active(window):
    from bowsim.gui import environment

    window.doc.edit(lambda p: environment.set_origin(p, 45.0, 7.0))
    window.set_tool("origin")
    window.view3d._double_clicked((100.0, 200.0, 0.0))
    origin = window.doc.project.project_meta.origin_wgs84
    assert origin.lat > 45.0 and origin.lon > 7.0 and window.tool == "select"


def test_the_property_form_of_a_load_with_values_per_band_does_not_break(qtbot):
    from bowsim.gui.forms import ModelForm
    from bowsim.schema.models import LumpedLoad

    load = LumpedLoad(id="c", type="coil", conductor_id="x", position_norm=0.5, l_uh=1.0, q_factor=100.0,
                      per_band={40: 20.0})
    form = ModelForm(load, lambda name, value: None, {})
    qtbot.addWidget(form)
    assert "per_band" not in form.editors and "l_uh" in form.editors


def test_licence_dialog_shows_the_gpl_and_the_third_party_list(qtbot):
    from bowsim.gui.licenses import LicenseDialog

    dialog = LicenseDialog(None)
    qtbot.addWidget(dialog)
    assert "GNU GENERAL PUBLIC LICENSE" in dialog.text.toPlainText()
    dialog.which.setCurrentIndex(1)
    assert "PyNEC" in dialog.text.toPlainText()


def test_chart_axes_write_numbers_out():
    from matplotlib.figure import Figure
    from matplotlib.ticker import ScalarFormatter

    from bowsim.gui import plots  # noqa: F401  (sets the matplotlib defaults)

    axis = Figure().subplots()
    axis.plot([0, 1], [12000.0, 15000.0])
    formatter = axis.yaxis.get_major_formatter()
    assert isinstance(formatter, ScalarFormatter)
    axis.figure.canvas.draw()
    assert formatter.get_offset() == ""
    assert all("e" not in label.get_text() and "×" not in label.get_text() for label in axis.get_yticklabels())


def test_3d_view_buttons_turn_zoom_and_keep_the_horizon_level(window):
    import numpy as np

    view = window.view3d
    view.set_view("iso")
    camera = view.plotter.camera
    before = np.array(camera.position)
    view.turn_by(30, 0)
    assert not np.allclose(before, camera.position) and camera.up == (0.0, 0.0, 1.0)
    distance = np.linalg.norm(np.subtract(camera.position, camera.focal_point))
    view.zoom_by(2.0)
    assert np.linalg.norm(np.subtract(camera.position, camera.focal_point)) < distance
    for _ in range(20):  # looking up from below the ground or past the zenith is stopped
        view.turn_by(0, 10)
    offset = np.subtract(camera.position, camera.focal_point)
    assert 0 <= np.degrees(np.arctan2(offset[2], np.hypot(*offset[:2]))) <= 89.6
    for _ in range(30):
        view.turn_by(0, -10)
    offset = np.subtract(camera.position, camera.focal_point)
    assert np.degrees(np.arctan2(offset[2], np.hypot(*offset[:2]))) >= -0.01


def test_length_unit_shows_feet_and_inches_and_keeps_metres_inside(window):
    from PySide6.QtWidgets import QDoubleSpinBox

    from bowsim import units
    from bowsim.gui.forms import ModelForm, label
    from bowsim.schema.models import Building

    building = Building(id="b", footprint_xy=[(0, 0), (4, 0), (4, 3)], eave_height_m=3.048)
    changes = []
    form = ModelForm(building, lambda name, value: changes.append((name, value)), {})
    spin = form.editors["eave_height_m"]
    assert isinstance(spin, QDoubleSpinBox) and spin.text().startswith("3.048") and spin.text().endswith(" m")
    window.set_length_unit("ft")
    assert spin.text() == "10 ft" and spin.value() == 3.048 and label("eave_height_m") == "Eave height (ft)"
    spin.lineEdit().setText("12 ft")
    spin.interpretText()
    assert abs(changes[-1][1] - 12 * 0.3048) < 1e-9
    window.set_length_unit("in")
    assert units.fmt(0.0254 * 5) == "5 in" and abs(units.mm_to_display(25.4) - 1.0) < 1e-12
    window.set_length_unit("m")
    assert units.length_symbol() == "m"


def test_log_axis_ticks_are_plain_numbers():
    from matplotlib.figure import Figure

    from bowsim.gui.plots import plain_log_axis

    axis = Figure().subplots()
    axis.plot([1, 2], [1.0, 8.0])
    axis.set_yscale("log")
    plain_log_axis(axis.yaxis)
    axis.figure.canvas.draw()
    labels = [t.get_text() for t in axis.get_yticklabels(minor=True)] + [t.get_text() for t in axis.get_yticklabels()]
    assert not any("10^" in t or "×" in t or "\\times" in t for t in labels)


def test_theme_choice_is_stored_and_never_restyles_open_windows(window):
    from PySide6.QtWidgets import QApplication

    from bowsim.gui import theme
    before = (theme.mode(), QApplication.instance().palette())
    window.set_theme("dark")
    assert window.settings.value("theme") == "dark"
    assert (theme.mode(), QApplication.instance().palette()) == before
    window.settings.setValue("theme", "system")


def test_stored_dark_theme_reaches_charts_plan_and_3d_at_start(qtbot):
    import matplotlib
    from PySide6.QtCore import QSettings

    from bowsim.gui import theme
    from bowsim.gui.main import MainWindow

    settings = QSettings("BowSim", "BowSim")
    settings.setValue("theme", "dark")
    try:
        window = MainWindow()
        qtbot.addWidget(window)
        assert theme.dark()
        assert matplotlib.rcParams["figure.facecolor"] == theme.DARK.chart_background
        assert window.charts["swr"].figure.get_facecolor()[:3] != (1.0, 1.0, 1.0)
    finally:
        settings.setValue("theme", "system")
        theme.apply("light")


def test_chart_zoom_buttons(window):
    chart = window.charts["swr"]
    chart.zoom_by(1.25)
    assert chart.zoom == 1.25 and chart.canvas.width() > chart.frame.width()
    chart.zoom_by(None)
    assert chart.zoom == 1.0 and chart.canvas.geometry() == chart.frame.rect()
    for _ in range(30):
        chart.zoom_by(1.25)
    assert chart.zoom == chart.frame.ZOOM_RANGE[1]


def test_wheel_zooms_every_chart_around_the_pointer_and_left_drag_moves_it(window, qtbot):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent, QWheelEvent
    from PySide6.QtWidgets import QApplication

    def mouse(canvas, kind, at, button, buttons):
        QApplication.sendEvent(canvas, QMouseEvent(kind, QPointF(at), QPointF(canvas.mapToGlobal(at)), button,
                                                   buttons, Qt.KeyboardModifier.NoModifier))

    window.show()
    for chart in [window.patterns, *window.charts.values()]:
        window.area.show_view(next(n for n in window.area.names() if window.area.widget(n) is chart))
        qtbot.wait(20)
        chart.zoom_by(None)
        anchor = QPoint(100, 80)
        wheel = QWheelEvent(QPointF(anchor), QPointF(chart.canvas.mapToGlobal(anchor)), QPoint(), QPoint(0, 120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
                            False)
        QApplication.sendEvent(chart.canvas, wheel)
        assert chart.zoom > 1
        # the point of the drawing under the pointer stays there
        moved = chart.canvas.pos() + anchor * chart.zoom
        assert abs(moved.x() - anchor.x()) <= 2 and abs(moved.y() - anchor.y()) <= 2

        start = chart.canvas.pos()
        grab = QPoint(200, 200)
        left, none = LEFT, Qt.MouseButton.NoButton
        target = chart.canvas.mapToGlobal(grab) + QPoint(30, 40)
        mouse(chart.canvas, QMouseEvent.Type.MouseButtonPress, grab, left, left)
        mouse(chart.canvas, QMouseEvent.Type.MouseMove, chart.canvas.mapFromGlobal(target), none, left)
        mouse(chart.canvas, QMouseEvent.Type.MouseButtonRelease, grab, left, none)
        assert chart.canvas.pos() == start + QPoint(30, 40)
        chart.zoom_by(None)
        assert chart.canvas.pos() == QPoint(0, 0)


def test_3d_view_turns_about_the_station(window):
    import numpy as np

    from bowsim.gui.view3d import STATION

    def seen(camera):  # the station in camera coordinates: unchanged means it did not move on screen
        forward = np.subtract(camera.focal_point, camera.position)
        forward /= np.linalg.norm(forward)
        right = np.cross(forward, camera.up)
        right /= np.linalg.norm(right)
        offset = STATION - np.array(camera.position)
        return np.array([offset @ right, offset @ np.cross(right, forward), offset @ forward])

    view = window.view3d
    view.set_view("iso")
    camera = view.plotter.camera
    view.look_at(40.0, -25.0)  # pan away from the station
    before = seen(camera)
    view.turn_by(30, 10)
    assert np.allclose(seen(camera), before, atol=1e-6)

    view._remember_camera()  # a mouse drag: the trackball turns about the focal point
    camera.Azimuth(20)
    view._interacting()
    assert np.allclose(seen(camera), before, atol=1e-6)

    view._remember_camera()  # a pan must be left alone
    shifted = (np.add(camera.position, (5, 0, 0)), np.add(camera.focal_point, (5, 0, 0)))
    camera.position, camera.focal_point = map(tuple, shifted)
    view._interacting()
    assert np.allclose(camera.position, shifted[0]) and np.allclose(camera.focal_point, shifted[1])


def test_recent_files_title_and_tile_url(window, tmp_path):
    from bowsim.gui import tiles
    window.settings.setValue("recent_files", [])
    for name in ("a.json", "b.json", "a.json"):
        window._remember(str(tmp_path / name))
    assert [p.rsplit("/", 1)[1] for p in window.recent_files()] == ["a.json", "b.json"]
    window.doc.path = str(tmp_path / "mine.json")
    window._title()
    assert "[mine.json]" in window.windowTitle()
    assert tiles.valid_url(tiles.URL) and not tiles.valid_url("https://x/{z}/{x}.png")
    assert window.tile_url() == tiles.URL
    window.settings.setValue("recent_files", [])


def test_world_map_chart_draws_gain_towards_places(window, monkeypatch):
    from types import SimpleNamespace

    from test_world_gain import _pattern

    from bowsim.schema.models import Origin
    fake = SimpleNamespace(f_mhz=14.0, full=SimpleNamespace(pattern=_pattern(90.0), terrain_profiles=None))
    chart = window.charts["world"]
    meta = window.doc.project.project_meta
    meta.origin_wgs84 = None  # set directly: an edit would redraw every view with the fake result
    window.results = [fake]
    monkeypatch.setattr(window, "current_result", lambda: fake)
    chart.refresh()
    assert not chart.rows  # asks for a position instead of inventing one
    meta.origin_wgs84 = Origin(lat=45.0, lon=8.0, alt_m=100)
    chart.refresh()
    assert chart.rows[0] == ["longitude", "latitude", "gain_dbi"] and len(chart.rows) > 1000
    window.results = []


def test_menus_say_whether_they_act_on_the_antenna_or_the_station(window):
    menus = {a.text().replace("&", ""): [x.text() for x in a.menu().actions() if x.text()]
             for a in window.menuBar().actions()}
    assert {"Open antenna…", "Save antenna", "Save antenna as…", "Export antenna (.nec)…"} <= set(menus["File"])
    assert {"Open station…", "Save station", "Change station of this antenna…"} <= set(menus["Station"])
    assert "Work on the antenna" in menus["Antenna"] and "Work on the antenna" not in menus["Station"]
    assert "NEC-2 solver…" in menus["Settings"] and "NEC-2 solver…" not in menus["Simulate"]
    assert not any("Working on" in label.text() for label in window.main_bar.findChildren(QLabel))


def test_change_station_of_the_open_antenna(window):
    from bowsim.schema.station import Station

    station = Station(name="Field day")
    window.use_station(station)
    meta = window.doc.project.project_meta
    assert (meta.station_id, meta.station_name) == (station.id, "Field day")
    assert window.doc.dirty and "Field day" in window.workspace_label.text()


def test_every_view_belongs_to_the_window_before_it_is_first_shown(window):
    assert all(window.area.widget(name).window() is window for name in window.area.names())


def test_terrain_charts_live_in_the_terrain_view_only(window, monkeypatch):
    from types import SimpleNamespace

    distance = np.linspace(-2000, 2000, 81)
    profiles = {float(a): (distance, np.abs(distance) / 40) for a in range(0, 360, 30)}
    angles = np.array([[a, e, 0, 0, 5.0 - e / 30] for a in range(0, 360, 10) for e in range(0, 91, 10)], float)
    full = SimpleNamespace(pattern=angles, flat_pattern=None, terrain_profiles=profiles, max_gain_dbi=5.0,
                           takeoff_deg=10.0, segment_role=["antenna"], segment_ends=np.full((1, 2, 3), 8.0))
    fake = SimpleNamespace(f_mhz=14.0, full=full, reference=full, difference=angles)
    window.results = [fake]
    monkeypatch.setattr(window, "current_result", lambda: fake)
    window.patterns.refresh()
    assert [a.name for a in window.patterns.figure.axes] == ["polar", "polar"]
    window.charts["terrain"].refresh()
    titles = [a.get_title() for a in window.charts["terrain"].figure.axes]
    assert any("horizon" in title for title in titles) and any(title.startswith("Relief") for title in titles)
    chart = window.charts["terrain"]
    window.show()
    window.area.show_view("terrain")
    QApplication.processEvents()
    boxes = [a.get_position() for a in chart.figure.axes if a.get_title()]
    assert len({round(b.x0 + b.width / 2, 1) for b in boxes}) <= 2  # stacked, not side by side
    assert chart.canvas.height() >= sum(TERRAIN_HEIGHTS[1:])
    if chart.canvas.height() > chart.frame.height():
        assert chart.scrollbar.isVisible()
        chart.scrollbar.setValue(chart.scrollbar.maximum())
        assert chart.canvas.y() == -chart.scrollbar.maximum()
    window.results = []
    chart.refresh()
    assert chart.canvas.geometry() == chart.frame.rect() and not chart.scrollbar.isVisible()
    window.results = []


def test_toolbar_and_tools_have_icons(window):
    from bowsim.gui import icons

    actions = [a for a in window.main_bar.actions() if a.text() and not a.isSeparator()]
    assert actions and all(not a.icon().isNull() for a in actions if a.isEnabled() or a.text())
    assert all(not a.icon().isNull() for a in window.tool_actions.values())
    assert set(window.tool_actions) <= set(icons.NAMES)
    for key in icons.NAMES:  # every name exists in the icon font
        assert not icons.icon(key).pixmap(16, 16).isNull()


def test_draw_an_antenna_from_nothing(qtbot, window):
    window.new_antenna(None)
    messages = []
    window.doc.message.connect(messages.append)
    window.views["plan"].scale, window.views["plan"].centre = 10.0, np.array([10.0, 5.0])
    window.set_tool("wire")
    click(qtbot, window, (0, 0), (10, 0))
    antenna = window.doc.project.antenna
    assert len(antenna.conductors) == 1, messages
    assert antenna.feed.conductor_id == antenna.conductors[0].id and antenna.feed.position_norm == 0.5
    click(qtbot, window, (10, 0), (16, 4))
    assert len(window.doc.project.antenna.conductors) == 2
    assert window.doc.project.antenna.feed.conductor_id == antenna.conductors[0].id  # the feedpoint stays

    window.doc.select(("conductor", antenna.conductors[0].id))
    window.delete_selection()  # the fed wire cannot go while others remain
    assert len(window.doc.project.antenna.conductors) == 2
    window.doc.select(*[("conductor", c.id) for c in window.doc.project.antenna.conductors])  # fed wire first
    window.delete_selection()
    assert not window.doc.project.antenna.conductors and not window.doc.project.antenna.feed.conductor_id


@pytest.mark.parametrize("points, path", [
    ([(0.4, 0.0, 8.0), (10.0, 0.0, 8.0)], [(0.0, 0.0, 1.0), (10.0, 0.0, 8.0)]),
    ([(5.0, 0.0, 8.0), (10.0, 0.0, 8.0)], [(0.0, 0.0, 1.0), (5.0, 0.0, 8.0), (10.0, 0.0, 8.0)]),
    ([(10.0, 0.0, 8.0), (0.0, 0.3, 8.0)], [(0.0, 0.0, 1.0), (10.0, 0.0, 8.0)]),
])
def test_cable_of_an_antenna_starts_at_the_shack_of_its_station(points, path):
    doc = Document()
    doc.project.project_meta.station_id = "0" * 32
    doc.project.rf_station.shack_xyz = (0.0, 0.0, 1.0)

    assert doc.edit(lambda p: scene.set_cable(p, points))

    assert doc.project.rf_station.coax.path_xyz == path
    assert doc.project.rf_station.shack_xyz == (0.0, 0.0, 1.0)


@pytest.mark.parametrize(("text", "offset"), [("@10,5", (10, 5, 0)), ("@10,5,2", (10, 5, 2)),
                                              ("@10<90", (10, 0, 0)), ("@10<0,3", (0, 10, 3))])
def test_typed_point_relative_to_the_last_one(window, text, offset):
    window.set_tool("wire")
    canvas = window.views["plan"]
    window.click(canvas, np.array([1.0, 2.0, 8.0]), None)

    window.entry.setText(text)
    window.numeric_entry()

    antenna = window.doc.project.antenna
    end = next(n.xyz for n in antenna.nodes if n.id == antenna.conductors[-1].to)
    assert np.allclose(end, np.array([1.0, 2.0, 8.0]) + offset)
    assert window.entry.text() == ""


@pytest.mark.parametrize("text", ["@10", "@1,2,3,4", "@a,b"])
def test_wrong_typed_point_is_kept_and_reported(window, text):
    window.set_tool("wire")
    canvas = window.views["plan"]
    window.click(canvas, np.array([1.0, 2.0, 8.0]), None)

    window.entry.setText(text)
    window.numeric_entry()

    assert len(canvas.points) == 1
    assert window.entry.text() == text
    assert "@dx,dy" in window.statusBar().currentMessage()


def test_station_lines_are_thinner_than_the_antenna(window):
    canvas = window.views["plan"]
    building, wire = Item(("building", "b"), []), Item(("conductor", "w"), [])

    assert canvas.line_width(building) < canvas.line_width(wire)
    assert canvas.line_width(building) < canvas.line_width(building, selected=True)


def test_every_kind_of_item_has_a_layer_in_one_workspace():
    for kind, layer in LAYER_OF.items():
        assert (layer in STATION_LAYERS) != (layer in ANTENNA_LAYERS), kind
    assert LAYER_OF["zone"] in STATION_LAYERS and LAYER_OF["boundary"] in STATION_LAYERS
    assert set(LAYER_OF.values()) <= set(LAYERS)


def test_swr_chart_has_one_gridded_panel_per_band_with_values():
    figure = Figure(layout="constrained")
    f = [14.1, 7.0, 7.1, 7.2, 9.0]

    swr_figure(figure, [("feed", "o-", f, [40.2, 70.9, 68.4, 65.3, 1.5])], labelled=1)

    assert [a.get_title() for a in figure.axes] == ["40 m", "out of band", "20 m"]
    forty = figure.axes[0]
    assert [t.get_text() for t in forty.texts] == ["70.9", "68.4", "65.3"]
    assert list(forty.get_xticks()) == [7.0, 7.1, 7.2]
    assert forty.xaxis.get_gridlines()[0].get_visible()
    assert [t.get_text() for t in figure.axes[1].texts] == ["1.50"]


def test_long_sweep_labels_only_ends_and_best_match():
    figure = Figure()
    f = [14.0 + 0.035 * i for i in range(11)]

    swr_figure(figure, [("feed", "o-", f, [abs(x - 14.14) + 1.1 for x in f])], labelled=1)

    assert len(figure.axes[0].texts) == 3


def test_impedance_chart_is_split_by_band_with_grid_and_values(window):
    result = SimpleNamespace(f_mhz=7.1, full=SimpleNamespace(z_feed=complex(52.5, -310.0)))
    chart = window.charts["rx"]
    chart.figure.clear()

    chart._rx([result])

    panel, = chart.figure.axes
    assert panel.get_title() == "40 m" and panel.xaxis.get_gridlines()[0].get_visible()
    assert [t.get_text() for t in panel.texts] == ["52.5", "-310"]
