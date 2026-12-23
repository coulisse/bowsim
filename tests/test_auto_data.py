import pytest

from bowsim.gui import environment
from bowsim.gui.main import MainWindow


@pytest.fixture
def fetched(monkeypatch):
    """Downloads asked for, without going online."""
    calls = []
    monkeypatch.setattr(environment, "AUTO_DATA_DEFAULT", True)
    monkeypatch.setattr(MainWindow, "start_download",
                        lambda self, km, radius, automatic=False: calls.append((km, radius, automatic)))
    monkeypatch.setattr(MainWindow, "toggle_map", lambda self: None)
    return calls


@pytest.fixture
def window(qtbot, fetched):
    from PySide6.QtCore import QSettings

    QSettings("BowSim", "BowSim").remove("auto_station_data")
    window = MainWindow()
    # pytest-qt closes the window before the fixture ends: nothing to ask about by then
    qtbot.addWidget(window, before_close_func=lambda w: setattr(w.doc, "saved_revision", w.doc.revision))
    yield window
    window.settings.remove("auto_station_data")


def position(window, lat: float) -> None:
    window.doc.edit(lambda p: environment.set_origin(p, lat, 7.0))
    window.auto_station_data()


def test_a_positioned_station_gets_terrain_and_map_once(window, fetched):
    position(window, 45.0)
    window.auto_station_data()
    assert fetched == [(environment.TERRAIN_KM, environment.BUILDINGS_M, True)]
    assert window.map_action.isChecked()
    window.map_action.setChecked(False)  # switched off by hand: it stays off for this place
    window.auto_station_data()
    assert not window.map_action.isChecked() and len(fetched) == 1
    position(window, 46.0)
    assert window.map_action.isChecked() and len(fetched) == 2


def test_automatic_data_can_be_switched_off(window, fetched):
    window.auto_data_action.trigger()
    position(window, 45.0)
    assert fetched == [] and not window.map_action.isChecked()
    window.auto_data_action.trigger()
    assert len(fetched) == 1 and window.map_action.isChecked()


def test_station_name_stays_on_the_left_of_the_status_bar(window, qtbot):
    window.show()
    qtbot.waitExposed(window)
    before = window.workspace_label.x()
    window.statusBar().showMessage("a much longer message than any other, " * 5)
    window.env_label.setText("Elevation: loaded | OSM buildings: 120")
    qtbot.wait(50)
    assert window.workspace_label.isVisible() and window.workspace_label.x() == before < 20
    assert window.statusBar().currentMessage().startswith("a much longer")
