import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt

from bowsim.gui import environment
from bowsim.gui import items as scene
from bowsim.gui.document import Document
from bowsim.gui.main import MainWindow


@pytest.fixture
def window(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(environment, "data_directory", lambda: tmp_path)
    w = MainWindow(Document())
    w.resize(1400, 900)
    w.show()
    qtbot.waitExposed(w)
    w.doc.edit(lambda p: scene.add_wire(p, [((-10.0, 0.0, 8.0), None), ((10.0, 0.0, 8.0), None)]))
    w.doc.edit(lambda p: scene.add_wire(p, [((-10.0, 6.0, 8.0), None), ((10.0, 6.0, 8.0), None)]))
    w.area.show_view("3d")
    qtbot.wait(100)
    yield w
    w.doc.saved_revision = w.doc.revision
    w.close()


def node(window, *xyz):
    return next(n.id for n in window.doc.project.antenna.nodes if np.allclose(n.xyz, xyz))


def drag(qtbot, window, start, end):
    drag3d = window.view3d.node_drag
    widget = window.view3d.plotter
    a, b = (QPoint(*np.round(drag3d.to_screen(p)).astype(int)) for p in (start, end))
    qtbot.mousePress(widget, Qt.MouseButton.LeftButton, pos=a)
    drag3d.move(np.array([b.x(), b.y()], float), False)
    qtbot.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=b)


def test_dragging_a_node_in_3d_moves_it_and_keeps_its_height(qtbot, window):
    moved = node(window, 10, 6, 8)

    drag(qtbot, window, (10, 6, 8), (14, 6, 8))

    xyz = next(n.xyz for n in window.doc.project.antenna.nodes if n.id == moved)
    assert xyz[2] == 8.0 and xyz[0] == pytest.approx(14, abs=0.6)


def test_dragging_a_node_onto_another_in_3d_joins_the_wires(qtbot, window):
    moved, target = node(window, -10, 6, 8), node(window, -10, 0, 8)

    drag(qtbot, window, (-10, 6, 8), (-10, 0, 8))

    ids = [n.id for n in window.doc.project.antenna.nodes]
    assert moved not in ids and len(ids) == 3
    assert all(c.from_ == target for c in window.doc.project.antenna.conductors)


def test_a_click_on_a_node_selects_it(qtbot, window):
    drag3d = window.view3d.node_drag
    spot = QPoint(*np.round(drag3d.to_screen((10, 0, 8))).astype(int))

    qtbot.mouseClick(window.view3d.plotter, Qt.MouseButton.LeftButton, pos=spot)

    assert window.doc.selection == [("node", node(window, 10, 0, 8))]
