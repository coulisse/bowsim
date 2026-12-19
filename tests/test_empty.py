"""A new project has no antenna: nothing is drawn, and nothing that needs one crashes."""

import pytest
from PySide6.QtWidgets import QMessageBox

from bowsim.advisor import search
from bowsim.gui import items as scene
from bowsim.gui.document import Document, new_project
from bowsim.gui.main import MainWindow
from bowsim.schema.models import load_project


def test_a_new_project_has_no_antenna(qtbot, tmp_path):
    doc = Document()
    assert not doc.project.antenna.conductors and not doc.project.antenna.nodes
    path = tmp_path / "p.json"
    path.write_text(doc.project.model_dump_json(by_alias=True))
    assert not load_project(path).antenna.conductors


def test_the_window_opens_empty_and_survives_its_views(qtbot, monkeypatch):
    shown = []
    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: shown.append(a[2:]) or QMessageBox.StandardButton.Ok)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.fit()
    qtbot.wait(300)
    assert not [i for i in scene.items(window.doc.project) if i.ref[0] in ("conductor", "feed", "node")]
    window.view3d.refresh()
    window.start_simulation([14.2], "draft", False)
    qtbot.waitUntil(lambda: window.worker is None or not window.worker.isRunning(), timeout=60000)
    qtbot.wait(300)
    assert any("antenna is empty" in str(m) for m in shown)
    window.doc.saved_revision = window.doc.revision


def test_simulating_an_empty_antenna_says_what_is_missing():
    from bowsim.core_em.simulate import evaluate

    with pytest.raises(ValueError, match="antenna is empty"):
        evaluate(new_project(), 14.2, None, "draft")


def test_the_advisor_does_not_need_an_antenna():
    project = new_project()
    assert search.families(project)  # the search starts from the site, not from the drawn antenna
