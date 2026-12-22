"""Comparison of kept runs and the printable report."""

import os

import pytest

if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    pytest.skip("GUI tests need a display (xvfb-run)", allow_module_level=True)

from PySide6.QtWidgets import QFileDialog
from test_gui import window  # noqa: F401  (fixture)

from bowsim.gui.compare import run_label
from bowsim.gui.report import SURROUNDINGS, cut_list, drawings, write_report
from bowsim.schema.models import Earthwork


def test_run_labels_are_unique():
    assert run_label([], "dipole") == "dipole"
    assert run_label(["dipole", "dipole (2)"], "dipole") == "dipole (3)"


def test_cut_list_names_wires_and_materials(window):  # noqa: F811
    text = cut_list(window.doc.project)
    for wire in window.doc.project.antenna.conductors:
        assert f"<td>{wire.id}</td>" in text
    assert "Cut list" in text and "Materials" in text and "coax" in text


def test_report_without_results(window, tmp_path):  # noqa: F811
    images = drawings(window)
    assert set(images) == {"plan", "front", "side"} and all(v.startswith(b"\x89PNG") for v in images.values())
    write_report(window, tmp_path / "r.html")
    html = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "data:image/png;base64," in html and ".png'" not in html and "No simulation results" in html
    write_report(window, tmp_path / "r.pdf")
    assert (tmp_path / "r.pdf").read_bytes().startswith(b"%PDF")


def test_report_to_an_unwritable_place_is_an_error(window, tmp_path):  # noqa: F811
    with pytest.raises(OSError):
        write_report(window, tmp_path / "missing" / "r.pdf")


@pytest.mark.nec
def test_keep_compare_and_report_results(qtbot, window, tmp_path, monkeypatch):  # noqa: F811
    window.pin_results()
    assert not window.pinned  # nothing simulated yet
    assert window.start_simulation([14.1, 14.2], "draft", convergence=False)
    qtbot.waitUntil(lambda: len(window.results) == 2, timeout=60000)
    window.pin_results()
    assert window.comparison.table.rowCount() == 2
    window.doc.edit(lambda p: setattr(p.rf_station, "tx_power_w", 50.0))
    assert window.start_simulation([14.1], "draft", convergence=False)
    qtbot.waitUntil(lambda: len(window.results) == 1, timeout=60000)
    window.pin_results()
    table = window.comparison.table
    names = [table.item(row, 1).text() for row in range(table.rowCount())]
    assert table.rowCount() == 3 and len(set(names)) == 2
    assert [table.item(row, 0).text() for row in range(3)] == ["14.1", "14.1", "14.2"]
    checked = [window.patterns.series.item(i).text() for i in range(window.patterns.series.count())
               if window.patterns.series.item(i).checkState().value]
    assert len(checked) == 2  # the current run and the kept one at the same frequency
    swr = window.charts["swr"].figure.axes[0]
    assert any(line.get_label().startswith("kept:") for line in swr.get_lines())
    window.comparison.write_csv(str(tmp_path / "c.csv"))
    assert len((tmp_path / "c.csv").read_text().splitlines()) == 4

    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "out"), "Web page (*.html)"))
    window.export_report()
    html = (tmp_path / "out.html").read_text(encoding="utf-8")
    assert "Simulation results" in html and "Comparison" in html and html.count("data:image/png") == 5
    write_report(window, tmp_path / "out.pdf")
    assert (tmp_path / "out.pdf").stat().st_size > 20000

    window._clear_results()  # as when another antenna is opened: the comparison stays reachable
    assert window.comparison.table.rowCount() == 3
    window.clear_pinned()
    assert window.comparison.table.rowCount() == 0


def test_a_wide_hill_does_not_shrink_the_drawing(window):  # noqa: F811
    canvas = window.views["plan"]
    canvas.fit()
    close = canvas.scale
    window.doc.edit(lambda p: p.environment.terrain_edits.append(
        Earthwork(id="hill", centre_xy=(900, 400), height_m=90, radius_m=500)))
    canvas.fit()
    assert canvas.scale < close / 5
    canvas.fit(skip=SURROUNDINGS)
    assert canvas.scale == pytest.approx(close)
