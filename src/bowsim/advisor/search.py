"""Antenna Advisor (FR-06): fit antenna families into the allowed places and rank the results.

The score is a ranking aid, not a physical quantity: the mean realised gain (dBi) towards the
wanted elevations, minus penalties for SWR above the tolerance and for current on the coax shield.
Impedances, currents and gains themselves come from NEC-2 through ``simulate.evaluate``.
"""

from __future__ import annotations

import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from functools import partial
from math import log2, sqrt

import numpy as np
from scipy.optimize import differential_evolution

from bowsim.advisor import cable
from bowsim.advisor.placement import VERTICALS, violation
from bowsim.antenna import templates
from bowsim.core_em.engine import Cancelled, EngineError, make_engine
from bowsim.core_em.simulate import Scenario, average_gain, evaluate
from bowsim.core_em.validator import check_project
from bowsim.schema.catalogues import BANDS
from bowsim.schema.models import Antenna, Coax, Project

FAMILIES = {"dipole": "Dipole", "dipole_inv_v": "Inverted V", "fan_dipole": "Fan dipole", "efhw": "End-fed half wave",
            "ocf_windom": "Off-centre fed (Windom)", "random_wire": "Random wire with unun",
            "delta_loop": "Delta loop", "horizontal_loop": "Horizontal loop",
            "vertical_radials": "Vertical with radials", "directional": "Yagi (2-3 elements, one set per band)",
            "dipole_v": "V dipole", "sloper": "Sloper", "g5rv": "G5RV", "ground_plane": "Ground plane",
            "trap_dipole": "Trap dipole", "loaded_dipole": "Coil-loaded dipole", "hat_dipole": "Dipole with coils and hats",
            "cap_dipole": "Dipole with series capacitors", "loaded_efhw": "Coil-loaded end-fed",
            "hat_vertical": "Vertical with top hat and coil", "multitrap_dipole": "Multi-trap dipole",
            "multitrap_vertical": "Multi-trap vertical", "multiband_fan": "Multi-band fan dipole",
            "doublet": "Doublet with ladder line", "folded_dipole": "Folded dipole",
            "t2fd": "T2FD (terminated folded dipole)", "end_fed_counterpoise": "End-fed with counterpoise (W3EDP)", "trap_vertical": "Trap vertical",
            "cage_dipole": "Cage dipole", "bobtail": "Bobtail curtain", "inverted_l": "Inverted L",
            "t_vertical": "T vertical", "ef_vertical": "End-fed vertical with unun", "fan_vertical": "Fan vertical",
            "multiband_yagi": "Yagi (one set of elements per band)", "x_beam": "X-Beam", "stub_vertical": "Stub vertical", "cobra": "Cobra (ribbon doublet)",
            "butterfly": "Broadband butterfly (terminated)",
            "linear_vertical": "Linear-loaded vertical", "terminated_vertical": "Terminated (broadband) vertical",
            "loaded_vertical": "Coil-loaded vertical"}
# Designs with components, and the setting that gives the Q of the component they use.
LOADED = {"trap_dipole": "trap_q", "loaded_dipole": "coil_q", "hat_dipole": "coil_q", "cap_dipole": "capacitor_q",
          "loaded_efhw": "coil_q", "hat_vertical": "coil_q", "trap_vertical": "trap_q",
          "loaded_vertical": "coil_q",
          "multitrap_dipole": "trap_q", "multitrap_vertical": "trap_q"}

def base_of(family: str) -> str:
    """The antenna a loaded variant is made from ("dipole_v+coil" is a V dipole with coils)."""
    return family.split("+")[0]


for _base in templates.LOADABLE:
    for _kind, _what in templates.KINDS.items():
        _name = templates.variant_name(_base, _kind)
        FAMILIES[_name] = f"{FAMILIES[_base]} with {_what}"
        LOADED[_name] = templates.Q_SETTING[_kind]

EFFORT = {"quick": (10, 4), "normal": (20, 9), "thorough": (30, 19)}  # candidates per generation, generations
RATIOS = {"butterfly": (9.0, 16.0), "terminated_vertical": (3.4, 4.0, 6.0), "stub_vertical": (1.0, 4.0, 6.0), "ef_vertical": (49.0, 64.0), "folded_dipole": (4.0, 6.0), "t2fd": (4.0, 6.0, 9.0), "efhw": (49.0, 64.0), "loaded_efhw": (49.0, 64.0), "ocf_windom": (4.0, 6.0), "random_wire": (4.0, 9.0)}
TUNING = {"quick": 1500, "normal": 2500, "thorough": 4000}  # evaluations of the tuning of a multi-trap design
SEARCH_PRESET, CHECK_PRESET = "draft", "balanced"
INFEASIBLE = 1000.0
MAX_SIDE_M = 6.0  # how far from a vertical its cable may rise before it arrives level


@dataclass
class BandScore:
    band: int
    f_mhz: float
    swr: float
    gain_dx_dbi: float
    gain_nvis_dbi: float
    efficiency: float
    common_mode_a: float
    score: float
    stress: dict[str, dict[str, float]] = field(default_factory=dict)  # per component, at TX power


@dataclass
class Candidate:
    family: str
    params: dict[str, float]
    position: tuple[float, float, float]
    antenna: Antenna
    coax: Coax
    score: float
    bands: list[BandScore]
    warnings: list[str] = field(default_factory=list)


@dataclass
class Outcome:
    candidates: list[Candidate]
    rejected: dict[str, str]  # family -> why there is no result


def selected(project: Project) -> list[str]:
    """The antenna types the user chose, as listed in the window (one Yagi, whatever the number of bands)."""
    cfg = project.advisor_config
    out: list[str] = []
    for f in cfg.family_priorities or FAMILIES:
        f = "directional" if f == "multiband_yagi" else f  # files saved before the two were joined
        if f in FAMILIES and f not in LOADED and f not in out:
            out.append(f)
    return out


def families(project: Project) -> list[str]:
    cfg = project.advisor_config
    # a Yagi is multi-band as far as the bands chosen ask for it: one driven element and reflector per band
    multiband = len(cfg.target_bands_m) >= 2
    plain = ["multiband_yagi" if f == "directional" and multiband else f for f in selected(project)]
    if not cfg.components:
        return plain
    # every chosen antenna also with each kind of component, so that a V dipole stays a V dipole
    return plain + [templates.variant_name(f, k) for f in plain if f in templates.LOADABLE for k in templates.KINDS]


def band_weights(project: Project) -> dict[int, float]:
    cfg = project.advisor_config
    return {b: 2.0 if b in cfg.priority_bands else 1.0 for b in cfg.target_bands_m}


SIDE_MIN_M = 0.5  # a smaller offset is the same as no offset


def cable_to(project: Project, feed: np.ndarray, side_m: float = 0.0, bearing_deg: float | None = None) -> Coax:
    """A route from the shack: level run to the foot of the feedpoint, then straight up.

    With buildings it leaves the wall nearest the shack and runs outdoors, round them.

    With ``side_m`` the cable rises that far from the feedpoint, towards ``bearing_deg`` (compass), and arrives
    level at the height of the feedpoint, so that it does not hang beneath the antenna.
    """
    start = np.array(project.rf_station.shack_xyz, float)
    feed = np.asarray(feed, float)
    first, _ = cable.outside_route(project, feed[:2])
    toward = (first[-1] if first else start[:2]) - feed[:2]
    if side_m >= SIDE_MIN_M and feed[2] > start[2] + 0.5:
        if bearing_deg is None:
            toward = toward / np.linalg.norm(toward) if np.linalg.norm(toward) > 1e-6 else np.array([1.0, 0.0])
        else:
            toward = np.array([np.sin(np.radians(bearing_deg)), np.cos(np.radians(bearing_deg))])
        climb = feed[:2] + side_m * toward
        waypoints, climb = cable.outside_route(project, climb)
    else:
        waypoints, climb = cable.outside_route(project, feed[:2])
    path = [start]
    for point in [np.array([*w, start[2]]) for w in waypoints] \
            + [np.array([*climb, start[2]]), np.array([*climb, feed[2]]), feed]:
        if np.linalg.norm(point - path[-1]) > 0.05:
            path.append(point)
    old = project.rf_station.coax or Coax(path_xyz=[(0, 0, 0), (0, 0, 1)])
    return old.model_copy(update={"path_xyz": [tuple(round(float(v), 3) for v in p) for p in path], "chokes": []})


def with_antenna(project: Project, antenna: Antenna, coax: Coax) -> Project:
    out = project.model_copy(deep=True)
    out.antenna, out.rf_station.coax = antenna, coax
    return out


# --- variables ----------------------------------------------------------------

def bounds(project: Project, family: str) -> list[tuple[float, float]]:
    """x, y, z of the feedpoint, a site selector, then the template parameters."""
    points = [p for z in project.constraints.zones for p in z.points_xy] \
        + [a.xyz[:2] for a in project.constraints.anchors]
    low, high = np.min(points, axis=0), np.max(points, axis=0) + 0.01
    top = max([z.max_height_m for z in project.constraints.zones]
              + [a.xyz[2] + a.max_mast_add_m for a in project.constraints.anchors])
    bottom = 0.5 if base_of(family) in VERTICALS else project.advisor_config.min_wire_height_m
    sites = len([a for a in project.constraints.anchors if a.allow_feedpoint])
    fixed = dict(zip((f"band_{k}_m" for k in range(1, templates.MAX_TAPS + 1)), tap_bands(project), strict=False))
    return [(float(low[0]), float(high[0])), (float(low[1]), float(high[1])), (bottom, max(top, bottom + 0.1)),
            (-float(max(sites, 1)), float(sites))] \
        + [(fixed.get(name, 0.0), fixed.get(name, 0.0)) if name in fixed or (family.endswith("+tapped") and name.startswith("band_"))
           else (p.low, p.high) for name, p in templates.TEMPLATES[family].params.items() if name != "q_factor"] \
        + ([(0.0, MAX_SIDE_M)] if base_of(family) in VERTICALS else [])


def tap_bands(project: Project) -> list[float]:
    """The bands a tapped design is set for, highest frequency first, at most MAX_TAPS."""
    bands = sorted(project.advisor_config.target_bands_m)
    if len(bands) > templates.MAX_TAPS:
        bands = [bands[i] for i in np.linspace(0, len(bands) - 1, templates.MAX_TAPS).round().astype(int)]
    return [float(b) for b in bands]


def decode(project: Project, family: str, x) -> tuple[np.ndarray, dict[str, float], Antenna]:
    position = np.array(x[:3], float)
    anchors = [a for a in project.constraints.anchors if a.allow_feedpoint]
    if anchors and x[3] >= 0:  # the feedpoint hangs from an anchor
        a = anchors[min(int(x[3]), len(anchors) - 1)]
        position = np.array([a.xyz[0], a.xyz[1], min(position[2], a.xyz[2] + a.max_mast_add_m)])
    searched = [name for name in templates.TEMPLATES[family].params if name != "q_factor"]
    values = dict(zip(searched, (float(v) for v in x[4:4 + len(searched)]), strict=True))
    if family in LOADED:  # the Q of a component is an assumption of the user, not something to optimise
        values["q_factor"] = getattr(project.advisor_config, LOADED[family])
    for name in ("radials", "elements", "rings", "traps", "wires", "loads"):
        if name in values:
            values[name] = float(round(values[name]))
    if base_of(family) in RATIOS:
        values["ratio"] = min(RATIOS[base_of(family)], key=lambda r: abs(r - values["ratio"]))
    if family == "delta_loop":
        values["elements"] = 1.0  # a single loop here; arrays are for the editor
    values = {k: round(v, 2) for k, v in values.items()}
    position = np.round(position, 2)
    antenna = templates.build(family, tuple(position), **values)
    if base_of(family) in VERTICALS:
        values["cable_side_m"] = round(float(x[4 + len(searched)]), 2)
    return position, values, antenna


def route(project: Project, values: dict[str, float], position: np.ndarray) -> Coax:
    """The cable of a design: beneath the feedpoint, or arriving level from the side for a vertical."""
    side = values.get("cable_side_m", 0.0)
    bearing = None
    if side >= SIDE_MIN_M:  # in the gap between two radials, on the side of the shack
        n = max(round(values.get("radials", 1)), 1)
        way, _ = cable.outside_route(project, position[:2])  # it arrives from the last bend, not from the shack
        toward = np.degrees(np.arctan2(*((way[-1] if way else np.array(project.rf_station.shack_xyz[:2])) - position[:2])))
        gaps = values.get("azimuth_deg", 0.0) + (np.arange(n) + 0.5) * 360 / n
        bearing = float(gaps[np.argmin(np.abs((gaps - toward + 180) % 360 - 180))])
    return cable_to(project, position, side, bearing)


def trap_guess(project: Project, family: str) -> dict[str, float] | None:
    """A first guess for a multi-trap design: a trap and a section of length 0.95 of a quarter wave per band.

    The arm up to the trap of a band is about a quarter wave there (the end effect and the trap inductance are left
    to the search); the tail carries the lowest band. None when there are fewer than three bands.
    """
    bands = sorted(project.advisor_config.target_bands_m)
    variant = family.endswith("+multitrap")
    if not (variant or family in ("multitrap_dipole", "multitrap_vertical")) or len(bands) < 3:
        return None
    if len(bands) > templates.MAX_TRAPS + 1:  # spread the traps over the bands
        picks = np.linspace(0, len(bands) - 1, templates.MAX_TRAPS + 1).round().astype(int)
        bands = [bands[i] for i in picks]
    freqs = sorted((sum(BANDS[b]) / 2 for b in bands), reverse=True)
    arms = [0.95 * 299.792458 / 4 / f for f in freqs]  # metres
    traps = len(freqs) - 1
    # a small inductance: below its resonance a trap is a coil, and a large one shortens the arm too much
    guess = {"traps": float(traps), "tail_m": arms[-1] - arms[-2], "l_uh": 1.0}
    for k in range(1, traps + 1):
        guess[f"section_{k}_m"] = arms[k - 1] - (arms[k - 2] if k > 1 else 0.0)
        guess[f"f_trap_{k}_mhz"] = freqs[k - 1]
    return guess


def tap_guess(project: Project, family: str) -> dict[str, float] | None:
    """A first guess for a tapped design: the sections give a quarter wave on the highest bands, one band after the other,
    and the last section a little over half the quarter wave of the lowest band (the coil does the rest)."""
    if not family.endswith("+tapped"):
        return None
    bands = tap_bands(project)
    arms = sorted(0.95 * 299.792458 / 4 / (sum(BANDS[int(b)]) / 2) for b in bands)  # the highest band first
    cuts = arms[:-1] + [0.55 * arms[-1]] if len(arms) > 1 else arms
    cuts = (cuts + [cuts[-1] + 0.3 * (k + 1) for k in range(4)])[:templates.MAX_TRAPS]
    guess, before = {}, 0.0
    for k, cut in enumerate(cuts, 1):
        guess[f"section_{k}_m"] = max(cut - before, 0.3)
        before += guess[f"section_{k}_m"]
    for k in range(1, templates.MAX_TAPS + 1):  # the coil and the capacitor start out of the way
        guess[f"l_uh_{k}"], guess[f"c_pf_{k}"] = 0.5, 2000.0
    return guess


def is_multitrap(family: str) -> bool:
    return family.endswith("+multitrap") or family in ("multitrap_dipole", "multitrap_vertical")


def trap_bands(project: Project) -> list[int]:
    """The bands that the sections of a multi-trap design are cut for, highest frequency first."""
    bands = sorted(project.advisor_config.target_bands_m)
    if len(bands) > templates.MAX_TRAPS + 1:
        picks = np.linspace(0, len(bands) - 1, templates.MAX_TRAPS + 1).round().astype(int)
        bands = [bands[i] for i in picks]
    return bands


class _CoverageCost:
    """The excess of the SWR over a little inside the limit, summed over the bands, of a design with some of its values
    replaced. A class so that a process pool can pickle it."""

    def __init__(self, project: Project, family: str, start: np.ndarray, columns: list[int], executable: str):
        self.project, self.family, self.start, self.columns = project, family, start, columns
        self.executable = "pynec-inline" if executable == "pynec" else executable  # the pool workers are processes already
        self.goal = 0.8 * project.advisor_config.max_swr

    def __call__(self, values: np.ndarray) -> float:
        vector = self.start.copy()
        vector[self.columns] = values
        return self.of(vector)

    def of(self, vector: np.ndarray) -> float:
        try:
            position, found, antenna = decode(self.project, self.family, vector)
            if violation(self.project, antenna, self.project.advisor_config.min_wire_height_m) > 0:
                return INFEASIBLE
            trial = with_antenna(self.project, antenna, route(self.project, found, position))
            scores = assess(trial, "tuning", self.executable)
        except (ValueError, EngineError):
            return INFEASIBLE
        return float(sum(np.log(max(min(b.swr, 100.0) / self.goal, 1.0)) ** 2 for b in scores))


DISCRETE = ("radials", "elements", "rings", "traps", "wires", "loads", "ratio", "q_factor")


def tuning_share(family: str, bands: int) -> float:
    """The part of the tuning budget a design is worth. Only traps in series make a design for several bands, so they get
    all of it; chains of coils or capacitors half; a single coil, capacitor, trap, hat or linear load is tuned only when
    there are two bands at most, since with more it cannot cover them and the time is better kept for the others."""
    if is_multitrap(family):
        return 1.0
    if family.endswith(("+multicoil", "+multicap", "+tapped")):
        return 0.5
    return 0.25 if bands <= 2 else 0.0


def needs_coverage(family: str) -> bool:
    """Designs with components are tuned until they work on every band, as a builder does by trimming them."""
    return "+" in family or family in LOADED


def tune_coverage(project: Project, family: str, x: np.ndarray, executable: str, evaluations: int = 300,
                  mapper=map, progress=None, seed: int = 1) -> np.ndarray:
    """Adjust a design with components for all the bands together, with a global search.

    The SWR of a design with traps, coils, capacitors or hats is rugged in every one of its values (a trap does not
    isolate what lies beyond it completely, a section cut for one band moves the others), so a local search stops in the
    first dip. Differential evolution (Storn and Price 1997) over a box around the first guess finds designs that work on
    every band, as cutting sections and trimming capacitors does by hand. For a multi-trap design the values are the
    sections, the tail, the inductance and the resonance of each trap. Only the excess over 0.8 of the SWR limit counts, so
    a band that is good enough is not pushed further at the cost of another one, and the search stops as soon as every
    band is inside.
    """
    names = [n for n in templates.TEMPLATES[family].params if n != "q_factor"]
    limits = np.array(bounds(project, family))
    start = np.array(x, float)
    if is_multitrap(family):
        traps = len(trap_bands(project)) - 1
        start[4 + names.index("traps")] = traps
        wanted = [*[f"section_{k}_m" for k in range(1, traps + 1)], "tail_m", "l_uh",
                  *[f"f_trap_{k}_mhz" for k in range(1, traps + 1)]]
    else:
        wanted = [n for n in names if n not in DISCRETE and not n.startswith("band_")]
    columns = [4 + names.index(n) for n in wanted]
    # a box around the guess: lengths vary by a factor of two, traps resonate within 25 % of their band
    box = []
    for n, c in zip(wanted, columns, strict=True):
        wide = (0.75, 1.25) if n.startswith("f_trap") else (0.5, 2.0)
        edges = sorted((wide[0] * start[c], wide[1] * start[c]))  # a negative value (a droop) flips them
        low, high = max(limits[c][0], edges[0]), min(limits[c][1], edges[1])
        if n.startswith(("l_uh_", "c_pf_", "coil_pos", "cap_pos")):  # the values of a tapped design move freely
            low, high = limits[c]
        if family.endswith("+tapped") and n.startswith("section_"):  # the last section is for the lowest band
            low, high = limits[c][0], min(limits[c][1], max(2.0 * start[c], 2.5))
        if n == "l_uh" and is_multitrap(family):
            high = min(high, 6.0)
        box.append((min(low, high), max(low, high)))
    first = np.clip(start[columns], [lo for lo, _ in box], [hi for _, hi in box])
    popsize, dims = 6, len(columns)
    reports = 0

    def stop(intermediate_result) -> bool:
        nonlocal reports
        reports += 1
        if progress:
            progress(f"tuning the components, step {reports}")
        return intermediate_result.fun <= 0.0

    # the ratio of the transformer is a choice among a few, so each one gets its own search and a share of the budget
    ratios = RATIOS.get(base_of(family), ()) if "ratio" in names else ()
    best, best_cost = start.copy(), float("inf")
    best[columns] = first
    for ratio in ratios or (None,):
        begin = start.copy()
        if ratio is not None:
            begin[4 + names.index("ratio")] = ratio
        cost = _CoverageCost(project, family, begin, columns, executable)
        try:
            fit = differential_evolution(cost, box, x0=first, seed=seed, popsize=popsize, polish=False, tol=0.0,
                                         atol=0.0, init="sobol", workers=mapper, updating="deferred", callback=stop,
                                         maxiter=max(2, evaluations // (len(ratios) or 1) // (popsize * dims)))
        except BrokenProcessPool:  # the solver crashed in a worker: keep the design as it was
            return best
        if fit.fun < best_cost and fit.fun <= cost(first):
            best_cost, best = fit.fun, begin.copy()
            best[columns] = fit.x
        if best_cost <= 0.0:
            break
    return np.clip(best, limits[:, 0], limits[:, 1])  # a search can end a rounding error outside its box


# the elements of a fan and the part of a wavelength each one is cut to
FANS = {"multiband_fan": ("length_{}_m", 0.5), "fan_vertical": ("height_{}_m", 0.25)}


def fan_guess(project: Project, family: str) -> dict[str, float] | None:
    """A first guess for a multi-band fan: one element per band, 0.95 of a half wave (a quarter wave for a vertical)
    long, longest first."""
    bands = sorted(project.advisor_config.target_bands_m, reverse=True)
    if family not in FANS or len(bands) < 3:
        return None
    name, fraction = FANS[family]
    if len(bands) > templates.MAX_FAN:
        picks = np.linspace(0, len(bands) - 1, templates.MAX_FAN).round().astype(int)
        bands = [bands[i] for i in picks]
    guess = {"elements": float(len(bands))}
    for k, band in enumerate(bands, 1):
        guess[name.format(k)] = 0.95 * 299.792458 * fraction / (sum(BANDS[band]) / 2)
    return guess


def yagi_guess(project: Project, family: str) -> dict[str, float] | None:
    """A first guess for a multi-band Yagi: per band a driven element (0.95 of a half wave), a reflector 5 % longer
    than a half wave and 0.15 wavelength behind it; the lowest band comes first."""
    bands = sorted(project.advisor_config.target_bands_m, reverse=True)
    if family != "multiband_yagi" or len(bands) < 2:
        return None
    if len(bands) > templates.MAX_FAN:
        picks = np.linspace(0, len(bands) - 1, templates.MAX_FAN).round().astype(int)
        bands = [bands[i] for i in picks]
    guess = {"elements": float(len(bands))}
    for k, band in enumerate(bands, 1):
        half_wave = 299.792458 / 2 / (sum(BANDS[band]) / 2)
        guess[f"driven_{k}_m"] = 0.95 * half_wave
        guess[f"reflector_{k}_m"] = 1.05 * half_wave
        guess[f"spacing_{k}_m"] = 0.15 * 2 * half_wave
    return guess


def band_guess(project: Project, family: str) -> dict[str, float] | None:
    return trap_guess(project, family) or tap_guess(project, family) or fan_guess(project, family) \
        or yagi_guess(project, family)


def near_guess(project: Project, family: str, x: np.ndarray, rng: np.random.Generator, spread: float) -> np.ndarray:
    """``x`` with the template parameters of the band-based guess, each scaled by up to ``spread`` either way."""
    guess = band_guess(project, family)
    if guess is None:
        return x
    limits = np.array(bounds(project, family))
    names = [n for n in templates.TEMPLATES[family].params if n != "q_factor"]
    out = np.array(x, float)
    for name, value in guess.items():
        column = 4 + names.index(name)
        factor = 1.0 if name in ("traps", "elements") else 1 + rng.uniform(-spread, spread)
        out[column] = np.clip(value * factor, *limits[column])
    return out


def seeded(project: Project, family: str, start: np.ndarray) -> np.ndarray:
    """``start`` with its first rows near the band-based guess (the first one exactly on it)."""
    if band_guess(project, family) is None:
        return start
    rng = np.random.default_rng(0)
    out = np.array(start, float)
    for row in range(min(len(out), 1 + len(out) // 3)):
        out[row] = near_guess(project, family, out[row], rng, 0.0 if row == 0 else 0.15)
    return out


def feasible_start(project: Project, family: str, count: int, rng: np.random.Generator,
                   tries: int = 6000) -> np.ndarray | None:
    """Random designs that fit the site, the closest misses filling up; None if nothing fits."""
    limits = np.array(bounds(project, family))
    found, misses = [], []
    for attempt in range(tries):
        x = limits[:, 0] + rng.random(len(limits)) * (limits[:, 1] - limits[:, 0])
        if attempt % 3:  # random lengths almost never fit with several traps: most draws start near the guess
            x = near_guess(project, family, x, rng, 0.1 + 0.4 * attempt / tries)
        try:
            error = violation(project, decode(project, family, x)[2], project.advisor_config.min_wire_height_m)
        except ValueError:  # a geometry that cannot be built (e.g. arms too short): not a fit
            continue
        if error == 0:
            found.append(x)
            if len(found) == count:
                return np.array(found)
        elif len(misses) < count or error < misses[-1][0]:
            misses.append((error, len(misses), x))
            misses = sorted(misses, key=lambda m: m[0])[:count]
    if not found:
        return None
    return np.array((found + [m[2] for m in misses] + found * count)[:max(count, 5)])


# --- score --------------------------------------------------------------------

def mean_gain_dbi(pattern: np.ndarray, low: float, high: float, azimuths=()) -> float:
    """Mean realised power gain between two elevations, over all or some azimuths."""
    rows = (pattern[:, 1] >= low) & (pattern[:, 1] <= high)
    if azimuths:
        step = np.diff(np.unique(pattern[:, 0])).min()
        near = np.zeros(len(pattern), bool)
        for az in azimuths:
            near |= np.abs((pattern[:, 0] - az + 180) % 360 - 180) <= max(15.0, step / 2)
        rows &= near
    gain = pattern[rows, 4]
    power = np.where(gain <= -900, 0.0, 10 ** (gain / 10))
    return float(10 * np.log10(max(power.mean(), 1e-6)))


def band_score(project: Project, band: int, f_mhz: float, s: Scenario) -> BandScore:
    cfg = project.advisor_config
    dx_weight = cfg.mode_weights.get("dx", 0.5)
    nvis_weight = cfg.mode_weights.get("nvis", 0.5)
    dx = mean_gain_dbi(s.pattern, 5, 20, cfg.dx_azimuths_deg)
    nvis = mean_gain_dbi(s.pattern, 60, 90)
    swr = s.swr_shack
    score = (dx_weight * dx + nvis_weight * nvis) / max(dx_weight + nvis_weight, 1e-9)
    if project.rf_station.atu.location == "none":  # with a tuner its losses are already in the gain
        score -= 6.0 * max(0.0, log2(swr / cfg.max_swr))
    matched_current = sqrt(project.rf_station.tx_power_w / 50.0)
    score -= cfg.cmc_penalty_weight * 6.0 * min(s.max_common_mode_a / matched_current, 1.0)
    return BandScore(band, f_mhz, swr, dx, nvis, s.efficiency, s.max_common_mode_a, float(score),
                     dict(s.component_stress))


def total(project: Project, bands: list[BandScore]) -> float:
    weights = band_weights(project)
    return float(sum(weights[b.band] * b.score for b in bands) / sum(weights[b.band] for b in bands))


def usable_bands(project: Project, bands: list[BandScore]) -> list[int]:
    """Bands the radio can use: within the accepted SWR, or any band when there is a tuner."""
    tuner = project.rf_station.atu.location != "none"
    return [b.band for b in bands if tuner or b.swr <= project.advisor_config.max_swr]


def rank(project: Project, c: Candidate) -> tuple[float, float]:
    """Usable bands (priority ones counting double) come before the score."""
    weights = band_weights(project)
    return sum(weights[b] for b in usable_bands(project, c.bands)), c.score


def centre(band: int) -> float:
    return round(sum(BANDS[band]) / 2, 4)


def _assess_band(band: int, project: Project, preset: str, executable: str) -> BandScore:
    scenario = evaluate(project, centre(band), make_engine(executable), preset)
    return band_score(project, band, centre(band), scenario)


def assess(project: Project, preset: str, executable: str, mapper=map) -> list[BandScore]:
    """Every target band at its centre frequency."""
    job = partial(_assess_band, project=project, preset=preset, executable=executable)
    return list(mapper(job, project.advisor_config.target_bands_m))


def _probe(x: np.ndarray, project: Project, family: str, executable: str) -> tuple[float, int]:
    """Cost of a design, and how many target bands it can use (0 when it does not fit or cannot be run)."""
    try:
        position, values, antenna = decode(project, family, x)
    except ValueError:  # a geometry that cannot be built
        return 2 * INFEASIBLE, 0
    error = violation(project, antenna, project.advisor_config.min_wire_height_m)
    if error > 0:
        return INFEASIBLE + error, 0
    try:
        trial = with_antenna(project, antenna, route(project, values, position))
        bands = assess(trial, SEARCH_PRESET, executable)
        return -total(project, bands), len(usable_bands(project, bands))
    except (ValueError, EngineError):  # a geometry NEC cannot model
        return 2 * INFEASIBLE, 0


def _cost(x: np.ndarray, project: Project, family: str, executable: str) -> float:
    return _probe(x, project, family, executable)[0]


# --- search -------------------------------------------------------------------

class StationError(ValueError):
    """The station itself cannot be simulated; ``objects`` are the ids of the things to fix."""

    def __init__(self, message: str, objects: list[str]) -> None:
        super().__init__(message)
        self.objects = objects


def station_faults(project: Project) -> None:
    """Refuse to search when two objects of the station overlap: NEC rejects every design built on them."""
    far = templates.build("dipole", (0.0, 0.0, 200.0), length_m=10.0)  # a probe, out of the way of the station
    probe = with_antenna(project, far, cable_to(project, np.array([0.0, 0.0, 200.0])))
    band = project.advisor_config.target_bands_m[0]
    found = [i for i in check_project(probe, centre(band), CHECK_PRESET) if i.code == "overlap"]
    if found:
        objects = sorted({part.split("/")[0] for i in found for part in i.item.split("|")})
        raise StationError("The station has objects that overlap, so no antenna can be simulated:\n"
                           + "\n".join(i.message for i in found[:5]) + "\nThey are selected in the drawing.", objects)


def interruptible(mapper, workers: int, check_cancel):
    """``mapper`` in small batches, so that a cancel is noticed within a few evaluations."""
    def run(func, values):
        values, out = list(values), []
        for first in range(0, len(values), 2 * workers):
            check_cancel()
            out += list(mapper(func, values[first:first + 2 * workers]))
        return out
    return run


def search(project: Project, workers: int | None = None, executable: str | None = None, progress=None,
           cancel=None, found=None) -> Outcome:
    """Optimise every family, then check the best of each with the balanced preset.

    ``progress(done, total, text)`` is called between generations; ``cancel`` is a threading.Event;
    ``found(candidate)`` is called as soon as a family has a design that passed the detailed check, so that a
    caller can show results while the search goes on.
    """
    if not project.constraints.zones and not project.constraints.anchors:
        raise ValueError("define where the antenna may go first: draw an antenna area or anchor points "
                         "in the Station workspace")
    if not project.advisor_config.target_bands_m:
        raise ValueError("choose at least one band")
    executable = make_engine(executable).executable
    station_faults(project)
    cfg = project.advisor_config
    size, generations = EFFORT[cfg.effort]
    chosen = families(project)
    steps = len(chosen) * (size * (generations + 1) + 1)
    done = 0
    pool = None
    workers = workers or os.cpu_count() or 1
    if workers > 1:
        os.environ.setdefault("NUMBA_NUM_THREADS", "1")  # inherited by the workers: one core each
        pool = ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"))
    rng = np.random.default_rng(cfg.seed)
    outcome = Outcome([], {})
    tried = promising = 0

    def check_cancel() -> None:
        if cancel is not None and cancel.is_set():
            raise Cancelled("search cancelled")

    def report(text: str, step: int = 0) -> None:
        nonlocal done
        done += step
        if progress:
            progress(done, steps, text)

    try:
        for number, family in enumerate(chosen):
            check_cancel()
            name = FAMILIES[family]
            report(f"{name}: looking for designs that fit")
            start = feasible_start(project, family, size, rng)
            if start is None:
                outcome.rejected[family] = "no design fits the antenna areas, boundary and heights"
                done = (number + 1) * (steps // len(chosen))
                continue
            start = seeded(project, family, start)

            def mapper(_func, values, name=name, family=family):
                nonlocal tried, promising
                out = []
                values = list(values)
                for chunk in range(0, len(values), workers):
                    check_cancel()
                    part = values[chunk:chunk + workers]
                    probe = partial(_probe, project=project, family=family, executable=executable)
                    results = list(pool.map(probe, part) if pool else map(probe, part))
                    out += [cost for cost, _ in results]
                    tried += len(part)
                    promising += sum(1 for _, usable in results if usable > 0)
                    report(f"{name}: optimising. {promising} of {tried} designs tried could work "
                           "(they fit the site and have a usable band)", len(part))
                return out

            result = differential_evolution(
                partial(_cost, project=project, family=family, executable=executable), bounds(project, family),
                init=start, maxiter=generations, seed=rng, workers=mapper, updating="deferred", polish=False,
                tol=0.0)
            done = (number + 1) * (steps // len(chosen)) - 1
            if result.fun >= INFEASIBLE:
                outcome.rejected[family] = "no design fits the site and can be simulated"
                continue
            check_cancel()
            report(f"{name}: checking the best design")
            finalists = _finalists(result)
            share = tuning_share(family, len(project.advisor_config.target_bands_m))
            if needs_coverage(family) and len(project.advisor_config.target_bands_m) >= 2 and share:
                tuned = tune_coverage(project, family, result.x, executable, int(TUNING[cfg.effort] * share),
                                   interruptible(pool.map if pool else map, workers, check_cancel),
                                   lambda text, name=name: (check_cancel(), report(f"{name}: {text}", 0)))
                finalists.insert(0, tuned)
            for x in finalists:  # the next best design when the best fails the detailed check
                check_cancel()
                candidate = _verify(project, family, x, executable, pool.map if pool else map)
                if not isinstance(candidate, str):
                    break
            if isinstance(candidate, str):
                outcome.rejected[family] = candidate
            else:
                outcome.candidates.append(candidate)
                if found:
                    found(candidate)
            report(f"{name}: done. {promising} of {tried} designs tried so far could work", 1)
    finally:
        if pool:
            pool.shutdown(cancel_futures=True)
    outcome.candidates.sort(key=lambda c: rank(project, c), reverse=True)
    return outcome


def _finalists(result, count: int = 5) -> list:
    """The best distinct designs of the last generation."""
    out = [result.x]
    for i in np.argsort(result.population_energies):
        x = result.population[i]
        if result.population_energies[i] < INFEASIBLE and len(out) < count and not any(np.allclose(x, y) for y in out):
            out.append(x)
    return out


def _verify(project: Project, family: str, x, executable: str, mapper) -> Candidate | str:
    try:
        position, values, antenna = decode(project, family, x)
        coax = route(project, values, position)
        trial = with_antenna(project, antenna, coax)
        bands = assess(trial, CHECK_PRESET, executable, mapper)
        engine, f = make_engine(executable), bands[0].f_mhz
        gain = average_gain(trial, f, engine, CHECK_PRESET, objects=False)
        with_objects = average_gain(trial, f, engine, CHECK_PRESET) if trial.environment.buildings \
            or trial.environment.obstacles or trial.environment.features else gain
    except (ValueError, EngineError) as error:
        return f"the best design fails the detailed check: {str(error).splitlines()[-1].strip()}"
    # the model of the antenna and cable alone must be sound; the station around it is only reported
    tolerance = project.project_meta.gain_tolerance
    if abs(gain - 1) > tolerance:
        return f"the best design fails the average gain test ({gain:.2f}, tolerance {tolerance:g})"
    warnings = [] if abs(gain - 1) <= 0.05 else [f"average gain test {gain:.2f}: gains are uncertain"]
    if abs(with_objects - 1) > tolerance:
        warnings.append(f"with the buildings and objects of the station the average gain test gives "
                        f"{with_objects:.2f} (1.00 expected): the surroundings make the NEC model unreliable, "
                        "so gains and impedances are uncertain")
    return Candidate(family, values, tuple(float(v) for v in position), antenna, coax, total(trial, bands), bands,
                     warnings)
