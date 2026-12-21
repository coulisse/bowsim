"""Pattern export (FR-05.4): CSV, JSON, PNG and interactive 3D HTML, plus the exact NEC decks."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from bowsim.core_em.simulate import FrequencyResult, align, summary

# Axis numbers are written out ("12000", not "1.2 x 10^4" or an offset "+1e3"); scientific notation only for
# values smaller than 1e-6 or from 1e9 up.
PLAIN_NUMBERS = {"axes.formatter.useoffset": False, "axes.formatter.limits": (-6, 9)}

HEADER = ["f_mhz", "azimuth_deg", "elevation_deg"] + [
    f"{s}_{p}_dbi" for s in ("full", "reference") for p in ("vertical", "horizontal", "total")
] + ["difference_total_db"]


def write_csv(path: Path, results: list[FrequencyResult]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        for r in results:
            reference = align(r.reference.pattern, r.full.pattern)
            for full, ref, delta in zip(r.full.pattern, reference, r.difference):
                writer.writerow([r.f_mhz, *np.round(full[:2], 2), *np.round(full[2:], 3),
                                 *np.round(ref[2:], 3), round(float(delta[4]), 3)])


def write_png(path: Path, r: FrequencyResult, elevation: float = 20.0, azimuth: float = 0.0) -> None:
    """Azimuth cut at one elevation and elevation cut through one azimuth, reference vs full."""
    import matplotlib
    from matplotlib.figure import Figure

    matplotlib.rcParams.update(PLAIN_NUMBERS)

    figure = Figure(figsize=(11, 5.5))
    az_axis, el_axis = (figure.add_subplot(1, 2, i, projection="polar") for i in (1, 2))
    top = max(r.full.max_gain_dbi, r.reference.max_gain_dbi)
    for scenario, label in ((r.reference, "reference"), (r.full, "full scenario")):
        p = scenario.pattern
        el = np.unique(p[:, 1])[np.abs(np.unique(p[:, 1]) - elevation).argmin()]
        cut = p[p[:, 1] == el]
        cut = cut[np.argsort(cut[:, 0])]
        cut = np.vstack((cut, cut[:1]))
        az_axis.plot(np.radians(cut[:, 0]), np.maximum(cut[:, 4], top - 30), label=label)
        front = p[p[:, 0] == np.unique(p[:, 0])[np.abs(np.unique(p[:, 0]) - azimuth).argmin()]]
        back = p[p[:, 0] == np.unique(p[:, 0])[np.abs(np.unique(p[:, 0]) - (azimuth + 180) % 360).argmin()]]
        angle = np.concatenate((front[:, 1], 180 - back[:, 1]))
        gain = np.concatenate((front[:, 4], back[:, 4]))
        order = np.argsort(angle)
        el_axis.plot(np.radians(angle[order]), np.maximum(gain[order], top - 30), label=label)
    az_axis.set_theta_zero_location("N")
    az_axis.set_theta_direction(-1)
    az_axis.set_title(f"Azimuth cut, elevation {elevation:g}°")
    el_axis.set_thetamin(0)
    el_axis.set_thetamax(180)
    el_axis.set_title(f"Elevation cut, azimuth {azimuth:g}° (left) / {(azimuth + 180) % 360:g}°")
    for axis in (az_axis, el_axis):
        axis.set_rlim(top - 30, top + 2)
        axis.legend(loc="lower center", bbox_to_anchor=(0.5, -0.2))
    figure.suptitle(f"{r.f_mhz:g} MHz, realised gain (dBi)")
    figure.savefig(path, dpi=120, bbox_inches="tight")


def write_html(path: Path, r: FrequencyResult) -> None:
    """Self-contained 3D lobes (works offline)."""
    import plotly.graph_objects as go

    figure = go.Figure()
    for scenario, label in ((r.full, "full scenario"), (r.reference, "reference")):
        p = scenario.pattern
        az, el = np.unique(p[:, 0]), np.unique(p[:, 1])
        table = np.full((len(el), len(az)), -999.0)
        table[np.searchsorted(el, p[:, 1]), np.searchsorted(az, p[:, 0])] = p[:, 4]
        table = np.column_stack((table, table[:, 0]))
        a, e = np.meshgrid(np.radians(np.append(az, az[0])), np.radians(el))
        radius = np.clip(table - (scenario.max_gain_dbi - 30), 0, None)
        figure.add_surface(x=radius * np.cos(e) * np.sin(a), y=radius * np.cos(e) * np.cos(a),
                           z=radius * np.sin(e), surfacecolor=table, name=label, showlegend=True,
                           visible=True if label == "full scenario" else "legendonly",
                           cmin=scenario.max_gain_dbi - 30, cmax=scenario.max_gain_dbi,
                           colorbar={"title": "dBi"}, opacity=0.9)
    figure.update_layout(title=f"{r.f_mhz:g} MHz realised gain (X East, Y North)",
                         scene={"aspectmode": "data"})
    figure.write_html(path, include_plotlyjs=True)


def export_all(directory: str | Path, results: list[FrequencyResult], elevation: float = 20.0,
               azimuth: float = 0.0) -> None:
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(
        json.dumps({"results": [summary(r) for r in results]}, indent=2), encoding="utf-8")
    write_csv(out / "pattern.csv", results)
    for r in results:
        tag = f"{r.f_mhz:.3f}MHz"
        (out / f"full_{tag}.nec").write_text(r.full.deck, encoding="ascii")
        (out / f"reference_{tag}.nec").write_text(r.reference.deck, encoding="ascii")
        write_png(out / f"pattern_{tag}.png", r, elevation, azimuth)
        write_html(out / f"pattern_{tag}.html", r)
