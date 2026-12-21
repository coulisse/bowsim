"""Orchestrates mesher, NEC engine and RF chain for one project (FR-05)."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, field, replace

import numpy as np

from bowsim.core_em.deck import PatternGrid, write_deck
from bowsim.core_em.engine import NecEngine, make_engine
from bowsim.core_em.mesher import mesh
from bowsim.core_em.model import WireModel
from bowsim.core_em.parser import NecResult
from bowsim.core_em.validator import check_model, tightest_junction
from bowsim.rf_chain.chain import solve
from bowsim.schema.catalogues import PRESETS
from bowsim.schema.models import Project
from bowsim.terrain_gis import farfield
from bowsim.terrain_gis import scenario as terrain_scenario


class ValidationError(ValueError):
    pass


def cable_length(project: Project) -> float:
    coax = project.rf_station.coax
    if coax is None:
        return 0.0
    return float(np.linalg.norm(np.diff(np.array(coax.path_xyz, float), axis=0), axis=1).sum())


def sky_fraction(pattern: np.ndarray, step_deg: float) -> float:
    """(1/4 pi) * integral of the total power gain over the computed directions."""
    theta, phi = np.unique(pattern[:, 0]), np.unique(pattern[:, 1])
    gain = 10 ** (pattern[:, 4] / 10)
    gain[pattern[:, 4] <= -900] = 0.0
    table = np.zeros((len(theta), len(phi)))
    table[np.searchsorted(theta, pattern[:, 0]), np.searchsorted(phi, pattern[:, 1])] = gain
    ring = table.sum(axis=1) * np.radians(step_deg)
    return float(np.trapezoid(ring * np.sin(np.radians(theta)), np.radians(theta)) / (4 * np.pi))


def load_powers(model: WireModel, currents: np.ndarray) -> dict[str, float]:
    """Power (W, at the NEC excitation) dissipated in the lumped and distributed loads."""
    first = np.cumsum([0] + [w.segments for w in model.wires])
    out: dict[str, float] = {}
    for load in model.loads:
        if load.kind == 5:
            continue
        w = model.wires[load.wire]
        i2 = np.abs(currents[first[load.wire] + load.first - 1: first[load.wire] + load.last]) ** 2
        r = load.values[0]
        if load.kind == 2:
            r *= float(np.linalg.norm(np.subtract(w.end, w.start))) / w.segments
        out[load.label] = out.get(load.label, 0.0) + float(0.5 * r * i2.sum())
    return out


@dataclass
class Scenario:
    z_antenna: complex
    z_feed: complex
    z_shack: complex
    swr_feed: float
    swr_shack: float
    budget_w: dict[str, float]
    efficiency: float
    efficiency_db: float
    max_common_mode_a: float
    shack_current_a: float
    component_stress: dict[str, dict[str, float]]
    pattern: np.ndarray  # azimuth, elevation, gain_v, gain_h, gain_total (realised, dBi)
    max_gain_dbi: float
    takeoff_deg: float
    segments: int
    deck: str
    included: list[dict[str, str]]
    excluded: list[dict[str, str]]
    warnings: list[str]
    assumptions: list[str]
    segment_ends: np.ndarray  # (N, 2, 3)
    segment_current_a: np.ndarray  # RMS at TX power
    segment_role: list[str]
    segment_source: list[str]
    flat_pattern: np.ndarray | None = None  # set when ``pattern`` is terrain-corrected
    terrain_profiles: dict | None = None  # azimuth -> (distance, height)


def apply_terrain(project: Project, f_mhz: float, preset: str, scenario: Scenario, nec_currents: np.ndarray,
                  input_power: float, realised_db: float) -> None:
    """Replace the flat-ground pattern by the one over the elevation profiles (spec 3.6)."""
    far = {e["id"] for e in scenario.excluded if e.get("far")}
    if terrain_scenario.surface_model(project.environment.dem_geotiff_path) and preset != "draft":
        for entry in scenario.excluded:
            if entry.get("far"):
                entry["reason"] += "; its height is already part of the GLO-30 surface profile"
    terrain = terrain_scenario.prepare(project, preset, f_mhz, far)
    if terrain is None:
        if project.environment.dem_geotiff_path or project.environment.terrain_edits:
            scenario.warnings.append("the draft preset uses flat ground: the elevation data and terrain edits "
                                     "were not used")
        return
    azimuths = np.arange(0.0, 360.0, terrain.azimuth_step_deg)
    elevations = np.unique(scenario.pattern[:, 1])
    profiles = {float(a): terrain.profile(float(a)) for a in azimuths}
    ground = project.environment.ground_type
    raw = farfield.pattern(scenario.segment_ends, nec_currents, input_power, f_mhz, ground.eps_r,
                           ground.sigma_s_m, azimuths, elevations, profiles.__getitem__)
    raw[:, 2:] = np.where(raw[:, 2:] <= -900, -999.0, raw[:, 2:] + realised_db)
    scenario.flat_pattern, scenario.pattern, scenario.terrain_profiles = scenario.pattern, raw, profiles
    best = int(np.argmax(raw[:, 4]))
    scenario.max_gain_dbi, scenario.takeoff_deg = float(raw[best, 4]), float(raw[best, 1])
    for b in terrain.obstacles:
        scenario.excluded = [e for e in scenario.excluded if e["id"] != b.id]
        scenario.included.append({"id": b.id, "method": "diffraction (estimate)", "parts": "flat-topped block"})
    scenario.assumptions += [
        (f"terrain: 2.5-D profiles every {terrain.azimuth_step_deg:g} deg out to {terrain.radius_m / 1000:g} km, "
        "one reflection and one diffraction per ray, no Earth curvature"),
        "NEC currents and the power budget assume flat ground around the antenna"]
    if project.environment.terrain_edits:
        scenario.assumptions.append(
            f"{len(project.environment.terrain_edits)} terrain edit(s) added to the elevation profiles; they change "
            "the far field only, not the NEC currents (flat ground under the antenna)")
    if terrain_scenario.surface_model(project.environment.dem_geotiff_path):
        scenario.warnings.append("GLO-30 is a surface model (includes roofs and trees) with 30 m spacing; "
                                 "the first 60 m around the station are taken as flat")
    if project.environment.dem_geotiff_path and min(p[0][-1] for p in profiles.values()) < terrain.radius_m - 100:
        scenario.warnings.append("the elevation file does not cover the whole terrain radius of this preset")


def evaluate(project: Project, f_mhz: float, engine: NecEngine, preset: str, objects: bool = True,
             design_f_mhz: float | None = None, refine: float = 1.0) -> Scenario:
    model = mesh(project, f_mhz, preset, objects, refine, design_f_mhz)
    issues = check_model(model, f_mhz)
    errors = [i.message for i in issues if i.level == "error"]
    if errors:
        raise ValidationError("model is not valid:\n  " + "\n  ".join(errors))
    step = PRESETS[preset].pattern_step_deg
    deck = write_deck(model, f_mhz, project.environment.ground_type, PatternGrid(step),
                      f"BowSim {project.project_meta.name} {preset}")
    nec: NecResult = engine.run(deck)
    if len(nec.currents) != model.segment_count:
        raise ValidationError(f"NEC returned {len(nec.currents)} currents for {model.segment_count} segments")
    if not (nec.impedance.real > 0 and nec.input_power_w > 0):
        raise ValidationError(f"non-physical result: Z = {nec.impedance}, P = {nec.input_power_w} W")

    station = project.rf_station
    chain = solve(nec.impedance, f_mhz, station, project.antenna.feed.transformer, cable_length(project),
                  project.antenna.feed.matching_line)
    tx = station.tx_power_w
    to_antenna = tx * chain.fractions["to_antenna"]
    scale = to_antenna / nec.input_power_w  # power scale from the NEC excitation to the station
    warnings = model.warnings + [i.message for i in issues] + chain.warnings

    budget = {k: tx * v for k, v in chain.fractions.items() if k != "to_antenna"}
    lumped = load_powers(model, nec.currents)
    groups = {"coils_traps": "load:", "chokes": "choke:", "balun_common_mode": "balun_cm",
              "ground_rod": "ground_rod", "buildings_objects": "object:"}
    for name, prefix in groups.items():
        budget[name] = scale * sum(v for k, v in lumped.items() if k.startswith(prefix))
    # NEC's structure loss also holds wire resistance and every load above.
    lumped_total = sum(budget[n] for n in groups)
    budget["wire_resistance"] = max(scale * nec.structure_loss_w - lumped_total, 0.0)
    structure = lumped_total + budget["wire_resistance"]
    radiated = to_antenna * sky_fraction(nec.pattern, step)
    ground = to_antenna - structure - radiated
    if ground < -0.01 * tx:
        warnings.append(f"power budget error: radiated plus structure losses exceed the input by {-ground:.1f} W; "
                        "the average gain test failed and the results are not reliable")
    budget["ground"] = max(ground, 0.0)
    budget["radiated"] = radiated
    closure = sum(budget.values()) - tx
    if abs(closure) > 0.01 * tx:
        warnings.append(f"power budget does not close: {closure:+.2f} W")

    starts, ends, _, _, owner = model.segment_arrays()
    roles = np.array([model.wires[i].role for i in owner])
    amps = np.abs(nec.currents) * np.sqrt(scale) / np.sqrt(2)  # RMS at TX power
    shield = np.flatnonzero(roles == "shield")
    stress = {}
    first = np.cumsum([0] + [w.segments for w in model.wires])
    for load in model.loads:
        if load.label.startswith(("load:", "choke:", "balun_cm")):
            i = float(amps[first[load.wire] + load.first - 1])
            z = complex(load.values[0], load.values[1])
            stress[load.label] = {"current_a": i, "voltage_v": i * abs(z), "power_w": i * i * z.real}

    theta, phi, gv, gh, gt = nec.pattern.T
    realised = 10 * np.log10(to_antenna / tx)
    gains = [np.where(g <= -900, -999.0, g + realised) for g in (gv, gh, gt)]
    pattern = np.column_stack(((90 - phi) % 360, 90 - theta, *gains))
    best = int(np.argmax(pattern[:, 4]))
    scenario = Scenario(
        nec.impedance, chain.z_feed, chain.z_shack, chain.swr_feed, chain.swr_shack, budget,
        radiated / tx, float(10 * np.log10(max(radiated / tx, 1e-12))),
        float(amps[shield].max()) if len(shield) else 0.0,
        float(amps[shield[-1]]) if len(shield) else 0.0,
        stress, pattern, float(pattern[best, 4]), float(pattern[best, 1]), model.segment_count, deck,
        model.included, model.excluded, list(dict.fromkeys(warnings)), model.assumptions,
        np.stack((starts, ends), axis=1), amps, roles.tolist(), [model.wires[i].source for i in owner],
    )
    if objects:  # the reference stays on flat ground (FR-05.4)
        apply_terrain(project, f_mhz, preset, scenario, nec.currents, nec.input_power_w, float(realised))
        used = {e["id"] for e in scenario.included}
        for what in ("height", "material"):
            guessed = sorted(b.id for b in project.environment.buildings if b.id in used and what in b.estimated)
            if guessed:
                scenario.warnings.append(f"{what} ESTIMATED (not measured) for: {', '.join(guessed)}")
    return scenario


@dataclass
class FrequencyResult:
    f_mhz: float
    full: Scenario
    reference: Scenario
    difference: np.ndarray  # azimuth, elevation, d_v, d_h, d_total (full - reference, dB)
    convergence: dict[str, float] = field(default_factory=dict)


def align(reference: np.ndarray, full: np.ndarray) -> np.ndarray:
    """Reference rows in the directions of ``full``.

    A terrain pattern may use azimuths that the NEC grid does not contain: gains are then
    interpolated linearly in power between the two neighbouring NEC azimuths.
    """
    if np.array_equal(full[:, :2], reference[:, :2]):
        return reference
    out = full.copy()
    for elevation in np.unique(full[:, 1]):
        rows = full[:, 1] == elevation
        known = reference[reference[:, 1] == elevation]
        if not known.size:
            raise ValueError("full and reference patterns have different elevations")
        for column in (2, 3, 4):
            power = np.where(known[:, column] <= -900, 0.0, 10 ** (known[:, column] / 10))
            value = np.interp(full[rows, 0], known[:, 0], power, period=360)
            out[rows, column] = np.where(value > 1e-30, 10 * np.log10(np.maximum(value, 1e-30)), -999.0)
    return out


def difference(full: np.ndarray, reference: np.ndarray) -> np.ndarray:
    reference = align(reference, full)
    if not np.array_equal(full[:, :2], reference[:, :2]):
        raise ValueError("patterns use different direction grids")
    delta = full[:, 2:] - reference[:, 2:]
    delta[(full[:, 2:] <= -900) | (reference[:, 2:] <= -900)] = 0.0
    return np.column_stack((full[:, :2], delta))


def simulate_frequency(project: Project, f_mhz: float, preset: str, engine: NecEngine,
                       design_f_mhz: float | None = None, convergence: bool = True) -> FrequencyResult:
    full = evaluate(project, f_mhz, engine, preset, True, design_f_mhz)
    reference = evaluate(project, f_mhz, engine, preset, False, design_f_mhz)
    result = FrequencyResult(f_mhz, full, reference, difference(full.pattern, reference.pattern))
    if convergence:
        # the antenna and its cable alone must give a sound model; the station around it (hundreds of wires of
        # buildings, gutters, fences) can make NEC-2 unreliable, which is reported on the result, not refused
        has_objects = bool(project.environment.buildings or project.environment.obstacles
                           or project.environment.features)
        gain = average_gain(project, f_mhz, engine, preset, design_f_mhz, objects=False)
        around = average_gain(project, f_mhz, engine, preset, design_f_mhz) if has_objects else gain
        result.convergence["average_gain"] = gain
        result.convergence["average_gain_with_station"] = around
        tolerance = project.project_meta.gain_tolerance
        if abs(gain - 1) > tolerance:
            raise ValidationError(f"non-physical model: average gain test of the antenna and cable gives {gain:.2f} "
                                  f"(1.00 expected, tolerance {tolerance:g}; it can be changed in the Simulate window)"
                                  + _junction_hint(project, f_mhz, preset, design_f_mhz))
        if abs(gain - 1) > 0.05:
            full.warnings.append(f"average gain test gives {gain:.2f} (1.00 expected): gains are uncertain")
        if abs(around - 1) > tolerance:
            full.warnings.append(
                f"with the buildings, fences and other objects of the station the average gain test gives "
                f"{around:.2f} (1.00 expected): NEC-2 does not solve this model reliably, so impedance, SWR and "
                "gain here are uncertain" + _loop_hint(project, f_mhz))
        flat = project.model_copy(deep=True)
        flat.environment.dem_geotiff_path = None  # only impedances are compared
        fine = evaluate(flat, f_mhz, engine, preset, True, design_f_mhz, refine=2.0)
        za, zb = full.z_antenna, fine.z_antenna
        floor = 5.0  # ohm: absolute threshold for quantities near zero (resonance)
        for name, a, b in (("R", za.real, zb.real), ("X", za.imag, zb.imag)):
            result.convergence[f"delta_{name}_ohm"] = b - a
            if abs(b - a) > max(0.05 * abs(a), floor):
                full.warnings.append(f"convergence: {name} changes from {a:.1f} to {b:.1f} ohm when the "
                                     "segmentation is doubled")
    return result


def _loop_hint(project: Project, f_mhz: float) -> str:
    """A closed metal fence of about one wavelength all round is a resonant loop, which NEC-2 handles poorly."""
    wavelength_m = 299.792458 / f_mhz
    names = []
    for item in project.environment.features:
        if item.type != "fence" or item.material != "metal" or item.points_xy[0] != item.points_xy[-1]:
            continue
        points = np.array(item.points_xy, float)
        perimeter = float(np.linalg.norm(np.diff(points, axis=0), axis=1).sum())
        if 0.7 <= perimeter / wavelength_m <= 1.3:
            names.append(f"{item.id} ({perimeter:.0f} m)")
    if not names:
        return ""
    return ("\nClosed metal fence of about one wavelength all round: " + ", ".join(names) + ". A loop of that size "
            f"is close to resonance at {f_mhz:g} MHz and NEC-2 cannot solve it reliably together with the buildings (the "
            "average gain test is the symptom). Open the fence at the gate or set it to wood to compare.")


def _junction_hint(project: Project, f_mhz: float, preset: str, design_f_mhz: float | None) -> str:
    """Wires meeting at a small angle (a cable hanging under sloping radials, for example) degrade NEC-2."""
    tight = tightest_junction(mesh(project, f_mhz, preset, True, design_f_mhz=design_f_mhz))
    if tight is None or tight[0] > 60:
        return ""
    return (f"\nThe tightest junction in the model is {tight[0]:.0f} degrees, between {tight[1]}. Wires that meet at "
            "small angles lower NEC-2 accuracy; in tests, sloping radials above a cable that hangs below them "
            "raised the average gain test by 5 to 20 %. Flatten the radials or route the cable away from them.")


def average_gain(project: Project, f_mhz: float, engine: NecEngine, preset: str,
                 design_f_mhz: float | None = None, objects: bool = True) -> float:
    """NEC average gain test (FR-08.6): lossless structure over perfect ground must radiate its input.

    Returns the radiated-to-input power ratio, ideally 1. ``objects=False`` tests the antenna and its cable alone
    (the reference scenario): the lossy walls and grids of buildings make the full model depart from 1. Guidance: NEC-2 User's Guide and
    L. B. Cebik, "The average gain test".
    """
    model = replace(mesh(project, f_mhz, preset, objects, design_f_mhz=design_f_mhz), loads=[])
    step = PRESETS[preset].pattern_step_deg
    return sky_fraction(engine.run(write_deck(model, f_mhz, "perfect", PatternGrid(step))).pattern, step)


def _job(args: tuple) -> FrequencyResult:
    project, f, preset, design, executable, convergence = args
    return simulate_frequency(project, f, preset, make_engine(executable), design, convergence)


def simulate(project: Project, frequencies: list[float], preset: str | None = None, workers: int = 1,
             convergence: bool = True, progress=None) -> list[FrequencyResult]:
    """Run all frequencies; each NEC evaluation is its own process."""
    preset = preset or project.project_meta.quality_preset
    engine = make_engine()
    jobs = [(project, f, preset, f, engine.executable, convergence) for f in frequencies]
    results = []
    if workers > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(workers) as pool:
            for r in pool.map(_job, jobs):
                results.append(r)
                if progress:
                    progress(len(results), len(jobs))
    else:
        for job in jobs:
            results.append(_job(job))
            if progress:
                progress(len(results), len(jobs))
    return results


def summary(result: FrequencyResult) -> dict:
    """JSON-serialisable summary without the pattern arrays and decks."""
    out: dict = {"f_mhz": result.f_mhz, "convergence": result.convergence}
    for name, scenario in (("full", result.full), ("reference", result.reference)):
        data = asdict(scenario)
        for key in ("pattern", "deck", "segment_ends", "segment_current_a", "segment_role", "segment_source",
                    "flat_pattern", "terrain_profiles"):
            data.pop(key)
        for key in ("z_antenna", "z_feed", "z_shack"):
            z = data[key]
            data[key] = {"r": z.real, "x": z.imag}
        out[name] = data
    return out
