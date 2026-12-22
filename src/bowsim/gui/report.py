"""Printable report of the open antenna: drawings, what to cut and buy, and the simulation results."""

from __future__ import annotations

import base64
import io
import itertools
import tempfile
from datetime import date
from html import escape
from pathlib import Path

import matplotlib
import numpy as np
from matplotlib.figure import Figure
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QMarginsF, QSizeF, QUrl
from PySide6.QtGui import QImage, QPageLayout, QPageSize, QPdfWriter, QTextDocument

from bowsim import units
from bowsim.advisor.report import describe
from bowsim.antenna.mechanics import cut_length
from bowsim.core_em.export import write_png
from bowsim.gui import theme
from bowsim.gui.canvas import Canvas
from bowsim.gui.compare import COLUMNS, compare_rows
from bowsim.gui.plots import plain_log_axis
from bowsim.schema.models import Project

IMAGE_WIDTH = 680  # points on an A4 page at the resolution used for the PDF
# Wide areas that would shrink the antenna to a dot; what falls inside the frame is still drawn.
SURROUNDINGS = ("earthwork", "zone", "boundary")


def _table(header, rows) -> str:
    head = "".join(f"<th align='left'>{escape(str(h))}</th>" for h in header)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in row) + "</tr>" for row in rows)
    return f"<table border='1' cellspacing='0' cellpadding='4'><tr>{head}</tr>{body}</table>"


def cut_list(project: Project) -> str:
    """Supports, wires, components, feed and the materials to buy."""
    a = project.antenna
    nodes = {n.id: np.array(n.xyz, float) for n in a.nodes}
    length = units.length_symbol()

    def n(metres: float) -> str:
        return f"{units.to_display(metres):.2f}"

    parts = ["<h2>Points</h2>",
             f"<p>East and North of the station point, height above ground, in {units.UNITS[units.unit()]}.</p>",
             _table(("Point", "East", "North", "Height"), [(k, *(n(v) for v in p)) for k, p in nodes.items()])]
    wires, totals = [], {}
    for w in a.conductors:
        cut = cut_length(w, nodes[w.from_], nodes[w.to])
        size = f"{units.mm_to_display(w.diameter_mm):.3g} {units.small_symbol()}"
        wires.append((w.id, w.from_, w.to, n(cut), size, w.material))
        totals[(w.material, size)] = totals.get((w.material, size), 0.0) + cut
    parts += ["<h2>Cut list</h2>",
              "<p>Cut length includes sag; add your own allowance for knots and trimming.</p>",
              _table(("Wire", "From", "To", f"Cut length ({length})", "Diameter", "Material"), wires)]
    materials = [(f"{material} conductor, {size}", f"{n(total)} {length}")
                 for (material, size), total in totals.items()]
    coax = project.rf_station.coax
    if coax:
        run = sum(float(np.linalg.norm(np.subtract(q, p))) for p, q in itertools.pairwise(coax.path_xyz))
        materials.append((f"coax {coax.type}", f"{n(run)} {length}"))
        if coax.chokes:
            materials.append(("common-mode choke", str(len(coax.chokes))))
    transformer = a.feed.transformer
    if transformer.type != "none":
        materials.append((f"{transformer.ratio:g}:1 {transformer.type}", "1"))
    for load in a.lumped_loads:
        materials.append((f"{load.type} {load.id}: {describe(load)}", "1"))
    materials.append(("support points", str(len(nodes))))
    if a.lumped_loads:
        parts += ["<h2>Components</h2>",
                  _table(("Component", "Wire", "At", "Value"),
                         [(q.id, q.conductor_id, f"{100 * q.position_norm:.0f} % of the wire", describe(q))
                          for q in a.lumped_loads])]
    parts += ["<h2>Materials</h2>", _table(("Item", "Quantity"), materials)]
    return "".join(parts)


def _png_of_widget(widget) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    widget.grab().save(buffer, "PNG")
    return bytes(data.data())


def drawings(window) -> dict[str, bytes]:
    """Plan and elevations, drawn for paper: light colours and no map, which would show where you live."""
    out = {}
    for projection in ("plan", "front", "side"):
        canvas = Canvas(window.doc, window, projection)
        canvas.colours, canvas.show_map = theme.LIGHT, False
        canvas.resize(900, 600)
        canvas.fit(skip=SURROUNDINGS)
        out[projection] = _png_of_widget(canvas)
        canvas.deleteLater()
    return out


def charts(window) -> dict[str, bytes]:
    """SWR over the simulated frequencies and the two pattern cuts of each one."""
    out = {}
    with matplotlib.rc_context({**matplotlib.rcParamsDefault, "backend": matplotlib.rcParams["backend"]}):
        results = window.results
        figure = Figure(figsize=(9, 4), layout="constrained")
        axis = figure.add_subplot()
        axis.plot([r.f_mhz for r in results], [r.full.swr_feed for r in results], "o-", label="at the feedpoint")
        axis.plot([r.f_mhz for r in results], [r.full.swr_shack for r in results], "s-", label="at the radio")
        axis.set_xlabel("MHz")
        axis.set_ylabel("SWR")
        axis.set_yscale("log")
        plain_log_axis(axis.yaxis)
        axis.legend()
        stream = io.BytesIO()
        figure.savefig(stream, format="png", dpi=110)
        out["swr"] = stream.getvalue()
        elevation, azimuth = window.cut_angles()
        with tempfile.TemporaryDirectory() as folder:
            for index, r in enumerate(results):
                path = Path(folder) / f"{index}.png"
                write_png(path, r, elevation, azimuth)
                out[f"pattern{index}"] = path.read_bytes()
    return out


def build(window) -> tuple[str, dict[str, bytes]]:
    """The report as HTML whose images are named ``<key>.png``, and those images."""
    project = window.doc.project
    images = drawings(window)

    def picture(key: str) -> str:
        width = QImage.fromData(images[key]).width()
        return f"<p><img src='{key}.png' width='{min(width, IMAGE_WIDTH)}'></p>"

    parts = [f"<h1>{escape(project.project_meta.name)}</h1>",
             f"<p>BowSim report, {date.today().isoformat()}. Antenna family: {escape(project.antenna.family)}.</p>",
             "<h2>Drawings</h2>", *[picture(k) for k in ("plan", "front", "side")], cut_list(project)]
    results = window.results
    if results:
        images.update(charts(window))
        parts.append("<h2>Simulation results</h2>")
        if window.result_revision != window.doc.revision:
            parts.append("<p><b>WARNING: the model changed after this simulation, these results are STALE.</b></p>")
        parts.append(_table(("MHz", "Feed impedance (ohm)", "SWR feed", "SWR radio", "Max gain dBi", "Take-off °"),
                            [(f"{r.f_mhz:g}", f"{r.full.z_feed.real:.1f} {r.full.z_feed.imag:+.1f}j",
                              f"{r.full.swr_feed:.2f}", f"{r.full.swr_shack:.2f}", f"{r.full.max_gain_dbi:.1f}",
                              f"{r.full.takeoff_deg:.0f}") for r in results]))
        parts += [picture("swr"), *[picture(f"pattern{i}") for i in range(len(results))]]
        warnings = list(dict.fromkeys(w for r in results for w in r.full.warnings))
        assumptions = list(dict.fromkeys(a for r in results for a in r.full.assumptions))
        for title, lines in (("Warnings", warnings), ("Assumptions", assumptions)):
            if lines:
                parts.append(f"<h2>{title}</h2><ul>" + "".join(f"<li>{escape(x)}</li>" for x in lines) + "</ul>")
    else:
        parts.append("<p>No simulation results: run a simulation to include them.</p>")
    if window.pinned:
        parts += ["<h2>Comparison</h2>", _table(COLUMNS, compare_rows(window.pinned, window.cut_angles()[1]))]
    parts.append("<p><i>Computed figures, not measurements: they have not been validated on the air. Check lengths "
                 "with an analyser and mechanical loads on your own.</i></p>")
    return "".join(parts), images


def write_report(window, path: str | Path) -> None:
    """PDF when ``path`` ends in ``.pdf``, otherwise one self-contained HTML file."""
    body, images = build(window)
    path = Path(path)
    if path.suffix.lower() != ".pdf":
        for key, data in images.items():
            body = body.replace(f"src='{key}.png'", f"src='data:image/png;base64,{base64.b64encode(data).decode()}'")
        title = escape(window.doc.project.project_meta.name)
        path.write_text(f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{title}</title><style>"
                        "body{font-family:sans-serif;max-width:720px;margin:2em auto}img{max-width:100%;height:auto}"
                        f"table{{border-collapse:collapse}}</style></head><body>{body}</body></html>",
                        encoding="utf-8")
        return
    path.write_bytes(b"")  # QPdfWriter fails silently: find out here that the file cannot be written
    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(12, 12, 12, 12), QPageLayout.Unit.Millimeter)
    writer.setResolution(96)
    document = QTextDocument()
    for key, data in images.items():
        document.addResource(QTextDocument.ResourceType.ImageResource, QUrl(f"{key}.png"), QImage.fromData(data))
    document.setHtml(f"<html><body>{body}</body></html>")
    document.setPageSize(QSizeF(writer.width(), writer.height()))
    document.print_(writer)
