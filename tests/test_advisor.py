import numpy as np
import pytest
from PySide6.QtWidgets import QMessageBox

from bowsim.advisor import placement, search
from bowsim.advisor.report import build_sheet
from bowsim.antenna import templates
from bowsim.core_em.engine import make_engine
from bowsim.gui import environment
from bowsim.gui import items as scene
from bowsim.gui.advisor import AdvisorDialog
from bowsim.gui.document import Document, new_project
from bowsim.gui.main import MainWindow
from bowsim.schema.models import Anchor, Building, Zone, load_project
from bowsim.schema.station import Station

GARDEN = [(-25.0, -10.0), (25.0, -10.0), (25.0, 20.0), (-25.0, 20.0)]


def site(**config):
    project = new_project()
    project.constraints.zones = [Zone(id="garden", points_xy=GARDEN, max_height_m=12)]
    project.constraints.boundary_xy = [(-30, -15), (30, -15), (30, 25), (-30, 25)]
    project.advisor_config = project.advisor_config.model_copy(update=config)
    return project


@pytest.fixture
def engine():
    return make_engine()


def test_rules_of_the_site():
    project = site()
    fits = templates.build("dipole", (0.0, 5.0, 10.0), length_m=20.0)
    assert placement.violation(project, fits, 2.5) == 0
    for wrong in (templates.build("dipole", (20.0, 5.0, 10.0), length_m=20.0),   # one end outside
                  templates.build("dipole", (0.0, 5.0, 14.0), length_m=20.0),   # too high
                  templates.build("dipole", (0.0, 5.0, 2.0), length_m=20.0)):   # too low
        assert placement.violation(project, wrong, 2.5) > 0
    project.environment.buildings = [Building(id="h", footprint_xy=[(-3, 2), (3, 2), (3, 8), (-3, 8)],
                                              eave_height_m=11)]
    assert placement.violation(project, fits, 2.5) > 0  # the wire crosses the house
    project.environment.buildings[0].eave_height_m = 9
    close = templates.build("dipole", (0.0, 1.3, 7.0), length_m=20.0)  # 0.7 m from the wall
    assert placement.violation(project, close, 2.5) > 0
    project.environment.buildings[0].eave_height_m = 11
    over = templates.build("dipole", (0.0, 5.0, 11.8), length_m=20.0)
    assert placement.violation(project, over, 2.5) < placement.violation(project, fits, 2.5)
    project.constraints.zones = []
    project.constraints.anchors = [Anchor(id=f"a{i}", xyz=(x, 0, 9), max_load_kg=50)
                                   for i, x in enumerate((-10, 0, 10))]
    project.environment.buildings = []
    hung = templates.build("dipole", (0.0, 0.0, 9.0), length_m=20.0, azimuth_deg=90)
    assert placement.violation(project, hung, 2.5) == 0


@pytest.mark.nec
def test_search_returns_ranked_antennas_that_fit(engine):
    project = site(target_bands_m=[20, 10], family_priorities=["dipole", "efhw"], components=False,
                   effort="quick")
    steps = []
    outcome = search.search(project, workers=1, executable=engine.executable,
                            progress=lambda done, total, text: steps.append((done, total)))
    assert outcome.candidates and steps[-1][0] <= steps[-1][1]
    ranks = [search.rank(project, c) for c in outcome.candidates]
    assert ranks == sorted(ranks, reverse=True)
    for c in outcome.candidates:
        assert placement.violation(project, c.antenna, project.advisor_config.min_wire_height_m) == 0
        assert [b.band for b in c.bands] == [20, 10]
        text = build_sheet(project, c)
        assert "cut length" in text and "20 m" in text
    again = search.search(project, workers=1, executable=engine.executable)
    assert [c.params for c in again.candidates] == [c.params for c in outcome.candidates]  # seeded


@pytest.mark.nec
def test_too_small_a_site_is_reported(engine):
    project = site(target_bands_m=[80], family_priorities=["dipole"], components=False, effort="quick")
    project.constraints.zones = [Zone(id="yard", points_xy=[(0, 0), (2, 0), (2, 2), (0, 2)], max_height_m=4)]
    outcome = search.search(project, workers=1, executable=engine.executable)
    assert not outcome.candidates and "fits" in outcome.rejected["dipole"]
    project.constraints.zones = []
    with pytest.raises(ValueError, match="where the antenna may go"):
        search.search(project, executable=engine.executable)


def test_zones_are_station_data_and_survive_save(tmp_path):
    project = new_project()
    scene.add_zone(project, GARDEN, 9)
    scene.set_boundary(project, GARDEN)
    station = Station.from_project(project, "Home")
    assert station.apply(new_project()).constraints == project.constraints
    project.save(tmp_path / "p.json")
    assert load_project(tmp_path / "p.json").constraints == project.constraints
    scene.delete(project, ("boundary", 0))
    scene.delete(project, ("zone", "area_1"))
    assert not project.constraints.zones and not project.constraints.boundary_xy


@pytest.fixture
def window(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(environment, "data_directory", lambda: tmp_path)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    w = MainWindow(Document(site()))
    w.show()
    qtbot.waitExposed(w)
    yield w
    w.doc.saved_revision = w.doc.revision
    w.station = None
    w.close()


@pytest.mark.nec
def test_dialog_searches_and_loads_the_choice(window, qtbot, engine, monkeypatch):
    monkeypatch.setenv("BOWSIM_NEC2", engine.executable)
    dialog = AdvisorDialog(window)
    dialog.components.setChecked(False)
    qtbot.addWidget(dialog)
    for band, (use, _) in dialog.bands.items():
        use.setChecked(band == 10)
    for key, box in dialog.families.items():
        box.setChecked(key == "efhw")
    dialog.effort.setCurrentIndex(dialog.effort.findData("quick"))
    dialog.start(workers=2)
    qtbot.waitUntil(lambda: dialog.start_button.isEnabled(), timeout=300000)
    assert dialog.table.rowCount() == 1, dialog.status.text()
    assert "Wires" in dialog.sheet.toPlainText()
    dialog.load(verify=False)
    assert window.doc.project.antenna.family == "efhw"
    assert window.doc.project.rf_station.coax is not None
    assert window.doc.project.advisor_config.target_bands_m == [10]


def test_drawing_an_area_and_a_boundary(window, monkeypatch):
    window.edit_station(Station(name="Home"))
    monkeypatch.setattr(window, "_ask", lambda title, value: 8.0)
    for tool in ("zone", "boundary"):
        window.set_tool(tool)
        for x, y in ((0, 0), (5, 0), (5, 5)):
            window.click(window.views["plan"], np.array([x, y, 0.0]), None)
        window.finish(window.views["plan"])
    constraints = window.doc.project.constraints
    assert constraints.zones[0].max_height_m == 8 and len(constraints.boundary_xy) == 3


@pytest.mark.nec
def test_progress_counts_the_designs_that_could_work(engine):
    texts = []
    project = site(target_bands_m=[20], family_priorities=["dipole"], components=False, effort="quick")
    project.rf_station.atu.location = "shack"  # with a tuner every design that can be simulated has a usable band
    search.search(project, workers=1, progress=lambda done, total, text: texts.append(text))
    counted = [t for t in texts if "designs tried" in t]
    assert counted and any(" of " in t and not t.split(". ")[1].startswith("0 of") for t in counted)


def test_overlapping_station_objects_stop_the_search_with_their_names():
    from bowsim.schema.models import Obstacle

    project = site(target_bands_m=[20])
    project.environment.obstacles = [Obstacle(id="pole_1", type="pole", base_xyz=(-8, -12, 0), height_m=10, diameter_mm=100),
                                     Obstacle(id="mast_2", type="pole", base_xyz=(-8, -12, 2), height_m=6, diameter_mm=100)]
    with pytest.raises(ValueError, match="pole_1 and mast_2 overlap|mast_2 and pole_1 overlap"):
        search.search(project, workers=1)


def test_dialog_explains_overlapping_objects_and_selects_them(window, qtbot):
    from bowsim.schema.models import Obstacle

    window.doc.edit(lambda p: p.environment.obstacles.extend([
        Obstacle(id="pole_1", type="pole", base_xyz=(-8, -12, 0), height_m=10, diameter_mm=100),
        Obstacle(id="mast_2", type="pole", base_xyz=(-8, -12, 2), height_m=6, diameter_mm=100)]))
    dialog = AdvisorDialog(window)
    qtbot.addWidget(dialog)
    for band, (use, _) in dialog.bands.items():
        use.setChecked(band == 20)
    dialog.start(workers=1)
    qtbot.waitUntil(lambda: dialog.start_button.isEnabled(), timeout=60000)
    text = dialog.status.text()
    assert "overlap" in text and "ValueError" not in text and "selected" in text
    assert sorted(r[1] for r in window.doc.selection) == ["mast_2", "pole_1"]


@pytest.mark.nec
def test_each_design_is_reported_as_soon_as_it_passes_the_check(engine):
    events = []
    project = site(target_bands_m=[20], family_priorities=["dipole", "efhw"], components=False, effort="quick")
    project.rf_station.atu.location = "shack"
    outcome = search.search(project, workers=1, progress=lambda d, t, text: events.append(("progress", text)),
                            found=lambda c: events.append(("found", c.family)))
    found = [e for e in events if e[0] == "found"]
    assert [f for _, f in found] == [c.family for c in sorted(outcome.candidates, key=lambda c: c.family != "dipole")]
    first = events.index(found[0])
    assert any("EFHW" in t or "End-fed" in t for k, t in events[first:] if k == "progress")  # the search went on after it


@pytest.mark.nec
def test_dialog_table_fills_while_the_search_runs(window, qtbot, engine, monkeypatch):
    monkeypatch.setenv("BOWSIM_NEC2", engine.executable)
    dialog = AdvisorDialog(window)
    dialog.components.setChecked(False)
    qtbot.addWidget(dialog)
    for band, (use, _) in dialog.bands.items():
        use.setChecked(band == 20)
    for key, box in dialog.families.items():
        box.setChecked(key in ("dipole", "efhw"))
    dialog.effort.setCurrentIndex(dialog.effort.findData("quick"))
    dialog.start(workers=1)
    qtbot.waitUntil(lambda: dialog.table.rowCount() >= 1, timeout=300000)
    assert not dialog.start_button.isEnabled()  # the first row is there while the search is still running
    assert dialog.sheet.toPlainText()
    qtbot.waitUntil(lambda: dialog.start_button.isEnabled(), timeout=300000)
    assert dialog.table.rowCount() == 2


def test_long_status_does_not_stretch_the_dialog(window, qtbot):
    dialog = AdvisorDialog(window)
    qtbot.addWidget(dialog)
    dialog.show()
    before = dialog.sizeHint().height()
    dialog.status.setText("\n".join(f"Antenna {i}: the best design fails the average gain test (0.00)"
                                    for i in range(80)))
    qtbot.wait(50)
    assert dialog.sizeHint().height() <= before + 5
    assert dialog.height() <= dialog.screen().availableGeometry().height()


def test_table_is_alphabetical_and_options_lock_while_searching(window, qtbot, monkeypatch):
    from types import SimpleNamespace

    from bowsim.advisor.search import Outcome
    from bowsim.gui import advisor as gui

    dialog = AdvisorDialog(window)
    qtbot.addWidget(dialog)
    monkeypatch.setattr(gui, "rank", lambda project, c: c.score)
    names = ["vertical_radials", "dipole", "sloper", "dipole"]
    dialog.outcome = Outcome([SimpleNamespace(family=f, score=s) for f, s in zip(names, (1, 2, 3, 5), strict=True)], {})
    dialog._sort()
    order = [(c.family, c.score) for c in dialog.outcome.candidates]
    assert order == [("dipole", 5), ("dipole", 2), ("sloper", 3), ("vertical_radials", 1)]

    dialog.panel.setEnabled(False)  # as start() does
    assert not dialog.families["dipole"].isEnabled() and not dialog.max_swr.isEnabled()
    dialog._finished()
    assert dialog.families["dipole"].isEnabled() and not dialog.cancel_button.isEnabled()


def test_cancel_is_noticed_within_one_batch():
    import threading

    from bowsim.advisor.search import interruptible
    from bowsim.core_em.engine import Cancelled

    stop, calls = threading.Event(), []

    def check():
        if stop.is_set():
            raise Cancelled("stop")

    def mapper(func, values):
        calls.append(len(values))
        stop.set()
        return map(func, values)

    run = interruptible(mapper, 2, check)
    with pytest.raises(Cancelled):
        run(lambda v: v, range(20))
    assert calls == [4]
