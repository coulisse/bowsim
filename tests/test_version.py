from PySide6.QtWidgets import QMessageBox

from bowsim import version
from bowsim.gui.main import MainWindow


def test_pre_releases_are_marked():
    assert version.label("0.1.0a1") == "0.1.0a1 ALPHA"
    assert version.label("0.2.0b3") == "0.2.0b3 BETA"
    assert version.label("1.0.0rc1") == "1.0.0rc1 RELEASE CANDIDATE"
    assert version.label("1.0.0") == "1.0.0"


def test_title_and_about_show_the_version(qtbot, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "about", lambda parent, title, text: shown.append(text))
    window = MainWindow()
    qtbot.addWidget(window)
    expected = version.label(version.installed())

    window.about()

    assert window.windowTitle().startswith(f"BowSim {expected}: ")
    assert expected in shown[0]
