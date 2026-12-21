"""Designs with components: how the loads behave, what NEC says about them and how the Advisor uses them."""

from itertools import pairwise
from math import pi

import numpy as np
import pytest
from pydantic import ValidationError
from test_advisor import site
from test_families import simulate

from bowsim.advisor import placement, search
from bowsim.antenna import templates
from bowsim.core_em.loads import load_impedance
from bowsim.schema.models import LumpedLoad

LOADED = tuple(search.LOADED)


def test_capacitor_impedance_is_a_reactance_with_a_series_loss():
    c = LumpedLoad(id="c", type="capacitor", conductor_id="w", position_norm=0.5, c_pf=100, q_factor=200)
    z = load_impedance(c, 7.1)
    xc = 1 / (2 * pi * 7.1e6 * 100e-12)
    assert z.imag == pytest.approx(-xc) and z.real == pytest.approx(xc / 200)
    with pytest.raises(ValidationError, match="c_pf"):
        LumpedLoad(id="c", type="capacitor", conductor_id="w", position_norm=0.5, q_factor=200)


def test_trap_capacitance_resonates_at_the_wanted_frequency():
    c = templates.trap_capacitance_pf(10.0, 7.1)
    trap = LumpedLoad(id="t", type="trap", conductor_id="w", position_norm=0.5, l_uh=10, q_factor=150, c_pf=c)
    peak = abs(load_impedance(trap, 7.1))
    assert peak > 20 * abs(load_impedance(trap, 5.0)) and peak > 20 * abs(load_impedance(trap, 10.0))
    assert peak == pytest.approx(150 * 2 * pi * 7.1e6 * 10e-6, rel=0.01)  # Q times the reactance at resonance


@pytest.mark.parametrize("family", LOADED)
def test_every_loaded_design_builds_and_has_its_loads_on_its_wires(family):
    antenna = templates.build(family, (0, 0, 10))
    wires = {c.id for c in antenna.conductors}
    assert (antenna.lumped_loads or family.endswith("+linear")) and all(load.conductor_id in wires for load in antenna.lumped_loads)


def current_beyond(result, start_m, stop_m):
    """Mean current in the segments of the right arm between two distances from the feedpoint."""
    mid = result.segment_ends.mean(axis=1)
    distance = np.hypot(mid[:, 0], mid[:, 1])  # the antenna is centred on the origin
    arm = np.array([s == "right" for s in result.segment_source])
    inside = arm & (distance > start_m) & (distance < stop_m)
    return float(result.segment_current_a[inside].mean())


@pytest.mark.nec
def test_a_trap_at_its_resonance_blocks_the_current_beyond_it():
    # The trap is the only difference: tuned to the operating frequency it is a very high impedance, tuned far
    # away it is a modest reactance. The loss in a trap near the wire end is large (high voltage, finite Q), so the
    # impedance itself is not a clean indicator; the current in the outer wire is.
    common = {"inner_m": 4.9, "outer_m": 6.0, "l_uh": 5.0}
    ratios = {}
    for f_trap in (14.2, 30.0):
        result = simulate("trap_dipole", 14.2, f_trap_mhz=f_trap, **common)
        ratios[f_trap] = current_beyond(result, 5.4, 10.9) / current_beyond(result, 0.5, 4.4)
    assert ratios[14.2] < 0.5 * ratios[30.0]


@pytest.mark.nec
def test_a_loading_coil_shortens_a_dipole_electrically():
    plain = simulate("dipole", 7.1, length_m=10.0).z_antenna
    loaded = simulate("loaded_dipole", 7.1, length_m=10.0, l_uh=80.0).z_antenna
    assert plain.imag < -300 and loaded.imag > plain.imag + 200  # a 10 m dipole is far too short for 40 m


@pytest.mark.nec
def test_a_capacitive_hat_lowers_the_resonance():
    small = simulate("hat_dipole", 7.1, length_m=10.0, hat_m=0.3, l_uh=40.0).z_antenna
    large = simulate("hat_dipole", 7.1, length_m=10.0, hat_m=3.0, l_uh=40.0).z_antenna
    assert large.imag > small.imag + 20


@pytest.mark.nec
def test_a_series_capacitor_cancels_the_reactance_of_a_long_dipole():
    # A 24 m dipole is longer than a half wave on 40 m and so inductive; a smaller capacitor takes more away.
    big = simulate("cap_dipole", 7.1, length_m=24.0, c_pf=2000.0).z_antenna
    small = simulate("cap_dipole", 7.1, length_m=24.0, c_pf=100.0).z_antenna
    assert small.imag < big.imag - 100


def test_the_q_of_a_component_comes_from_the_settings_and_is_not_searched():
    project = site(coil_q=90.0, capacitor_q=300.0)
    for family, setting in search.LOADED.items():
        x = np.array([b[0] for b in search.bounds(project, family)])
        extra = 1 if search.base_of(family) in search.VERTICALS else 0  # verticals also search how their cable arrives
        assert len(x) == 4 + len(templates.TEMPLATES[family].params) - 1 + extra  # no variable for the Q
        _, values, antenna = search.decode(project, family, x)
        assert values["q_factor"] == getattr(project.advisor_config, setting)
        assert {load.q_factor for load in antenna.lumped_loads} <= {values["q_factor"]}  # a linear load has none


def test_components_can_be_switched_off():
    on = search.families(site(components=True))
    off = search.families(site(components=False))
    assert not set(search.LOADED) & set(off)
    assert {f for f in on if f in search.LOADED} and set(off) < set(on)


def test_hats_and_coils_do_not_need_their_own_supports():
    hat = templates.build("hat_dipole", (0, 0, 10))
    assert placement.supported_nodes(hat, {n.id for n in hat.nodes}) == {"feed", "a", "b"}
    vertical = templates.build("hat_vertical", (0, 0, 1))
    supports = placement.supported_nodes(vertical, {n.id for n in vertical.nodes})
    assert supports == {"feed"}


@pytest.mark.nec
def test_the_sheet_lists_the_components_with_their_stress():
    from bowsim.advisor.report import build_sheet
    from bowsim.core_em.engine import make_engine

    project = site(target_bands_m=[40])
    position, values, antenna = search.decode(
        project, "trap_dipole", np.array([0, 5, 8, -1, 90, 4.9, 3.0, 10.0, 7.1]))
    trial = search.with_antenna(project, antenna, search.cable_to(project, position))
    bands = search.assess(trial, "draft", make_engine().executable)
    candidate = search.Candidate("trap_dipole", values, tuple(position), antenna, trial.rf_station.coax, 0.0, bands)
    text = build_sheet(project, candidate)
    assert "trap_left on left" in text and "resonant at 7.10 MHz" in text and "dissipated" in text


def test_the_dialog_saves_the_component_settings(qtbot):
    from bowsim.gui.advisor import AdvisorDialog
    from bowsim.gui.document import Document
    from bowsim.gui.main import MainWindow

    window = MainWindow(Document(site()))
    qtbot.addWidget(window)
    dialog = AdvisorDialog(window)
    qtbot.addWidget(dialog)
    dialog.components.setChecked(False)
    dialog.q["coil_q"].setValue(220)
    assert dialog.request()
    cfg = window.doc.project.advisor_config
    assert cfg.components is False and cfg.coil_q == 220
    assert not set(search.LOADED) & set(cfg.family_priorities)
    assert not set(search.LOADED) & set(dialog.families)  # no list of them: the option covers all
    dialog.components.setChecked(True)
    for box in dialog.families.values():
        box.setChecked(False)
    assert dialog.request()  # the designs with components alone are a valid choice
    assert any(f in search.LOADED for f in search.families(window.doc.project))
    window.doc.saved_revision = window.doc.revision


@pytest.mark.parametrize("family", ["ground_plane", "vertical_radials", "hat_vertical", "vertical_dipole",
                                    "loaded_vertical"])
def test_a_vertical_cannot_be_taller_than_the_allowed_height(family):
    project = site()  # the antenna area allows 12 m
    height = "length_m" if family == "vertical_dipole" else "height_m"
    flat = {} if family == "vertical_dipole" else {"radial_droop_deg": 0.0}
    base = 6.0 if family == "vertical_dipole" else 1.0
    ok = templates.build(family, (0.0, 5.0, base), **{height: 8.0}, **flat)
    tall = templates.build(family, (0.0, 5.0, base), **{height: 14.0}, **flat)
    assert placement.violation(project, ok, 2.5) == 0 or family == "vertical_dipole"
    assert placement.violation(project, tall, 2.5) >= 1.5  # 14 m + 1 m foot is 3 m above the limit


def test_the_dialog_can_select_and_clear_all_bands_and_types(qtbot):
    from PySide6.QtWidgets import QPushButton

    from bowsim.gui.advisor import AdvisorDialog
    from bowsim.gui.document import Document
    from bowsim.gui.main import MainWindow

    window = MainWindow(Document(site()))
    qtbot.addWidget(window)
    dialog = AdvisorDialog(window)
    qtbot.addWidget(dialog)

    def press(text, index):
        [b for b in dialog.findChildren(QPushButton) if b.text() == text][index].click()

    press("Clear all", 0)
    assert not any(use.isChecked() for use, _ in dialog.bands.values())
    press("Select all", 0)
    assert all(use.isChecked() for use, _ in dialog.bands.values())
    press("Clear all", 1)
    assert not any(box.isChecked() for box in dialog.families.values())
    press("Select all", 1)
    assert all(box.isChecked() for box in dialog.families.values())
    window.doc.saved_revision = window.doc.revision


def test_a_trap_vertical_is_as_tall_as_its_two_parts_and_the_trap_sits_between_them():
    antenna = templates.build("trap_vertical", (0, 0, 1), inner_m=3.0, outer_m=2.0)
    top = next(n for n in antenna.nodes if n.id == "top")
    assert top.xyz[2] == pytest.approx(6.0) and antenna.lumped_loads[0].position_norm == pytest.approx(0.6)


@pytest.mark.nec
def test_a_loading_coil_makes_a_short_vertical_less_capacitive():
    plain = simulate("vertical_radials", 7.1, height=2.0, height_m=4.0, radial_droop_deg=0.0).z_antenna
    loaded = simulate("loaded_vertical", 7.1, height=2.0, height_m=4.0, l_uh=40.0, radial_droop_deg=0.0).z_antenna
    assert plain.imag < -150 and loaded.imag > plain.imag + 150


def umbrella(droop):
    from bowsim.schema.models import Coax, GroundSystem, Project, ProjectMeta, RfStation

    antenna = templates.build("vertical_radials", (0, 0, 4.3), height_m=3.67, radials=8, radial_length_m=1.8,
                              radial_droop_deg=droop)
    station = RfStation(coax=Coax(type="RG-213", path_xyz=[(0, 0, 2.3), (0, 0, 4.3)]),
                        ground_system=GroundSystem(type="none"))
    return Project(project_meta=ProjectMeta(name="umbrella"), antenna=antenna, rf_station=station)


def test_the_gain_test_error_names_the_tightest_junction():
    from bowsim.core_em.mesher import mesh
    from bowsim.core_em.simulate import _junction_hint
    from bowsim.core_em.validator import tightest_junction

    angle, wires = tightest_junction(mesh(umbrella(59.0), 14.2, "draft", True))
    assert angle == pytest.approx(23, abs=1.5) and "radial" in wires  # neighbouring radials, 23 degrees apart
    hint = _junction_hint(umbrella(59.0), 14.2, "draft", None)
    assert "degrees, between" in hint and "Flatten the radials" in hint
    flat_angle, _ = tightest_junction(mesh(umbrella(0.0), 14.2, "draft", True))
    assert flat_angle == pytest.approx(45, abs=1.5)  # flat radials: only the neighbours, 45 degrees apart


@pytest.mark.nec
def test_sloping_radials_above_a_hanging_cable_raise_the_gain_test():
    from bowsim.core_em.engine import make_engine
    from bowsim.core_em.simulate import average_gain

    engine = make_engine()
    flat = average_gain(umbrella(0.0), 14.2, engine, "balanced")
    steep = average_gain(umbrella(59.0), 14.2, engine, "balanced")
    assert abs(flat - 1) < 0.05 and steep > flat + 0.1


def test_a_cable_can_arrive_level_from_the_side_instead_of_hanging_beneath():
    project = site()
    project.rf_station.shack_xyz = (10.0, 0.0, 1.5)
    feed = np.array([0.0, 0.0, 4.3])
    under = search.cable_to(project, feed).path_xyz
    assert under[-1] == (0.0, 0.0, 4.3) and under[-2][:2] == (0.0, 0.0)  # straight up beneath the feedpoint
    side = [np.array(p) for p in search.cable_to(project, feed, side_m=3.0).path_xyz]
    assert np.allclose(side[-1], feed) and np.allclose(side[-2], [3.0, 0.0, 4.3])  # level for 3 m, towards the shack
    assert np.allclose(side[1], [3.0, 0.0, 1.5])  # rises away from the antenna
    assert search.cable_to(project, feed, side_m=0.2).path_xyz == under  # a tiny offset is no offset


def test_the_cable_of_a_vertical_arrives_between_two_radials():
    project = site()
    project.rf_station.shack_xyz = (10.0, 0.0, 1.5)
    position = np.array([0.0, 0.0, 4.3])
    values = {"radials": 4.0, "azimuth_deg": 0.0, "cable_side_m": 3.0}  # radials at 0, 90, 180, 270: the shack is east
    coax = search.route(project, values, position)
    tail = np.array(coax.path_xyz[-2]) - np.array(coax.path_xyz[-1])
    bearing = np.degrees(np.arctan2(tail[0], tail[1])) % 360
    assert min(abs(bearing - 45.0), abs(bearing - 135.0)) < 1  # a gap between radials, not along one


def test_only_verticals_search_their_cable():
    project = site()
    assert len(search.bounds(project, "dipole")) == 4 + len(templates.TEMPLATES["dipole"].params)
    x = np.array([b[0] for b in search.bounds(project, "ground_plane")])
    assert search.decode(project, "ground_plane", x)[1]["cable_side_m"] == 0.0
    assert "cable_side_m" not in search.decode(project, "dipole", np.array([b[0] for b in search.bounds(project, "dipole")]))[1]


@pytest.mark.nec
def test_a_cable_arriving_from_the_side_cures_the_gain_test_of_sloping_radials():
    from bowsim.core_em.engine import make_engine
    from bowsim.core_em.simulate import average_gain

    project = umbrella(59.0)
    project.rf_station.shack_xyz = (10.0, 0.0, 1.5)
    feed = np.array([0.0, 0.0, 4.3])
    values = {"radials": 8.0, "azimuth_deg": 0.0, "cable_side_m": 3.0}
    engine = make_engine()
    under = average_gain(search.with_antenna(project, project.antenna, search.cable_to(project, feed)), 14.2, engine, "balanced")
    side = average_gain(search.with_antenna(project, project.antenna, search.route(project, values, feed)), 14.2, engine, "balanced")
    assert under > 1.1 and abs(side - 1) < abs(under - 1) - 0.05


def test_a_multitrap_dipole_has_a_trap_per_section_on_each_arm():
    from bowsim.core_em.loads import load_impedance

    antenna = templates.build("multitrap_dipole", (0, 0, 10), traps=3, section_1_m=2.4, section_2_m=1.2,
                              section_3_m=1.5, tail_m=2.0, l_uh=5.0, f_trap_1_mhz=28.4, f_trap_2_mhz=21.2,
                              f_trap_3_mhz=14.2)
    total = 2.4 + 1.2 + 1.5 + 2.0
    for arm in ("left", "right"):
        loads = sorted((x for x in antenna.lumped_loads if x.conductor_id == arm), key=lambda x: x.position_norm)
        assert [round(x.position_norm * total, 2) for x in loads] == [2.4, 3.6, 5.1]  # the end of each section
        for load, f in zip(loads, (28.4, 21.2, 14.2), strict=True):  # each one is a parallel resonance at its band
            peak = abs(load_impedance(load, f))
            assert peak > 10 * abs(load_impedance(load, f * 0.7)) and peak > 10 * abs(load_impedance(load, f * 1.4))
    arm_length = max(np.linalg.norm(np.array(a.xyz) - np.array(antenna.nodes[0].xyz)) for a in antenna.nodes)
    assert arm_length == pytest.approx(total, rel=1e-3)


def test_the_number_of_traps_is_searched_as_a_whole_number():
    project = site()
    x = np.array([b[0] for b in search.bounds(project, "multitrap_dipole")])
    names = ["azimuth_deg", *list(templates.TEMPLATES["multitrap_dipole"].params)[1:]]
    x[4 + names.index("traps")] = 3.4
    assert search.decode(project, "multitrap_dipole", x)[1]["traps"] == 3.0
    x[4 + names.index("traps")] = 2.0
    antenna = search.decode(project, "multitrap_dipole", x)[2]
    assert len([load for load in antenna.lumped_loads if load.conductor_id == "left"]) == 2


def test_a_multitrap_vertical_is_as_tall_as_its_sections():
    antenna = templates.build("multitrap_vertical", (0, 0, 1), traps=2, section_1_m=2.0, section_2_m=1.5, tail_m=2.5)
    top = max(n.xyz[2] for n in antenna.nodes)
    assert top == pytest.approx(1 + 6.0, rel=1e-3) and len(antenna.lumped_loads) == 2


def test_every_antenna_of_the_table_can_be_saved_with_its_sheet(qtbot, tmp_path):
    from bowsim.advisor.search import Candidate, Outcome
    from bowsim.gui.advisor import AdvisorDialog
    from bowsim.gui.document import Document
    from bowsim.gui.main import MainWindow
    from bowsim.schema.models import Coax, load_project

    window = MainWindow(Document(site()))
    qtbot.addWidget(window)
    dialog = AdvisorDialog(window)
    qtbot.addWidget(dialog)
    assert dialog.save_all(str(tmp_path)) == 0 and not dialog.save_all_button.isEnabled()
    coax = Coax(path_xyz=[(0, 0, 1), (0, 0, 9)])
    dialog.project = window.doc.project
    dialog.outcome = Outcome([Candidate(f, {}, (0, 0, 9), templates.build(f, (0, 0, 9)), coax, 1.0, [])
                              for f in ("dipole", "multitrap_dipole")], {})
    dialog._fill()
    assert dialog.save_all_button.isEnabled() and dialog.save_all(str(tmp_path)) == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["01_dipole.json", "01_dipole.txt", "02_multitrap_dipole.json",
                                                          "02_multitrap_dipole.txt"]
    saved = load_project(tmp_path / "02_multitrap_dipole.json")
    assert saved.antenna.family == "multitrap_dipole" and saved.project_meta.name == "Multi-trap dipole 2"
    assert "Wires" in (tmp_path / "01_dipole.txt").read_text()
    window.doc.saved_revision = window.doc.revision


def test_a_multitrap_search_starts_from_a_trap_and_a_quarter_wave_per_band():
    project = site(target_bands_m=[20, 17, 15, 12, 10])
    guess = search.trap_guess(project, "multitrap_dipole")
    assert guess["traps"] == 4 and guess["f_trap_1_mhz"] == pytest.approx(28.85, abs=0.01)  # the highest band first
    assert guess["section_1_m"] == pytest.approx(0.95 * 299.79 / 4 / 28.85, rel=0.01)  # a quarter wave there
    assert guess["f_trap_4_mhz"] == pytest.approx(18.118, abs=0.01)
    assert search.trap_guess(site(target_bands_m=[20, 10]), "multitrap_dipole") is None
    assert search.trap_guess(project, "dipole") is None
    start = np.array([[b[0] for b in search.bounds(project, "multitrap_dipole")]] * 6)
    out = search.seeded(project, "multitrap_dipole", start)
    names = list(templates.TEMPLATES["multitrap_dipole"].params)
    assert out[0, 4 + names.index("traps")] == 4 and (out[:, :4] == start[:, :4]).all()
    assert (out[0] != out[1]).any() and (out[5] == start[5]).all()  # some rows near the guess, the rest random


@pytest.mark.parametrize("family", ["multitrap_dipole", "multitrap_vertical"])
def test_a_multitrap_design_finds_a_start_that_fits_the_site(family):
    project = site(target_bands_m=[20, 15, 10])
    start = search.feasible_start(project, family, 10, np.random.default_rng(0))
    assert start is not None
    fitting = [x for x in start if search.violation(project, search.decode(project, family, x)[2],
                                                    project.advisor_config.min_wire_height_m) == 0]
    assert len(fitting) >= 3


def test_the_option_loads_only_the_antennas_that_were_chosen():
    project = site(components=True, family_priorities=["dipole_v"])
    chosen = search.families(project)
    assert chosen[0] == "dipole_v"
    assert {f.split("+")[0] for f in chosen} == {"dipole_v"}  # nothing but V dipoles
    assert {f.split("+")[1] for f in chosen[1:]} == set(templates.KINDS)  # with coils, capacitors, traps, hats...
    assert search.families(site(components=False, family_priorities=["dipole_v"])) == ["dipole_v"]


@pytest.mark.parametrize("kind", templates.KINDS)
def test_a_loaded_variant_keeps_the_shape_of_its_base_and_adds_components(kind):
    extra = {"length_m": 20.0}
    if kind == "multitrap":
        extra = {"section_1_m": 2.0, "section_2_m": 1.0, "section_3_m": 1.5, "tail_m": 5.5}
    if kind == "tapped":  # the sections add up to the 10 m of an arm
        extra = {"section_1_m": 2.0, "section_2_m": 1.0, "section_3_m": 1.5, "section_4_m": 5.5}
    base = templates.build("dipole_v", (0, 0, 12), length_m=20.0, rise_deg=30.0)
    variant = templates.build(f"dipole_v+{kind}", (0, 0, 12), rise_deg=30.0, **extra)
    assert variant.family == "dipole_v"
    assert [n.xyz for n in variant.nodes[:len(base.nodes)]] == [n.xyz for n in base.nodes]
    assert (kind == "linear") != bool(variant.lumped_loads) and not base.lumped_loads
    assert {load.conductor_id for load in variant.lumped_loads} <= {"left", "right"}
    assert (kind == "hat") == any(c.id.startswith("hat") for c in variant.conductors)
    assert (kind == "linear") == any(c.id.startswith("fold") for c in variant.conductors)


def test_the_sections_of_a_multitrap_variant_set_the_length_of_its_arms():
    antenna = templates.build("dipole+multitrap", (0, 0, 12), traps=3, section_1_m=2.0, section_2_m=1.0,
                              section_3_m=1.5, tail_m=5.5, azimuth_deg=90.0)
    nodes = {n.id: np.array(n.xyz) for n in antenna.nodes}
    assert nodes["a"][0] - nodes["b"][0] == pytest.approx(2 * 10.0)  # 2 + 1 + 1.5 + 5.5 per arm
    arm = [x for x in antenna.lumped_loads if x.conductor_id == "left"]
    assert [x.position_norm for x in arm] == [0.2, 0.3, 0.45]  # at the end of each section


def test_the_multitrap_variant_starts_from_one_trap_per_band_on_the_chosen_shape():
    project = site(target_bands_m=[40, 20, 15, 10], family_priorities=["dipole_v"], components=True)
    guess = search.trap_guess(project, "dipole_v+multitrap")
    arm = sum(guess[f"section_{k}_m"] for k in (1, 2, 3)) + guess["tail_m"]
    assert guess["traps"] == 3 and arm == pytest.approx(0.95 * 299.792458 / 4 / 7.1, rel=0.02)
    start = search.feasible_start(project, "dipole_v+multitrap", 6, np.random.default_rng(0))
    assert start is not None
    antenna = search.decode(project, "dipole_v+multitrap", start[0])[2]
    assert antenna.family == "dipole_v" and antenna.lumped_loads


def test_the_tuning_of_traps_stays_within_the_limits_and_never_makes_the_design_worse(monkeypatch):
    from types import SimpleNamespace
    project = site(target_bands_m=[40, 20, 15, 10], family_priorities=["dipole_v"], components=True)
    family = "dipole_v+multitrap"

    def fake(trial, preset, executable, mapper=map):  # the SWR is best when the arm is 10 m long
        arm = sum(abs(x.position_norm) for x in trial.antenna.lumped_loads[:1])
        length = max(c.diameter_mm for c in trial.antenna.conductors)  # any number that depends on the design
        return [SimpleNamespace(swr=1.0 + abs(arm - 0.3) + 0.01 * length) for _ in trial.advisor_config.target_bands_m]

    monkeypatch.setattr(search, "assess", fake)
    monkeypatch.setattr(search, "_assess_band", lambda band, trial, preset, exe: fake(trial, preset, exe)[0])
    start = search.near_guess(project, family, search.feasible_start(project, family, 6, np.random.default_rng(1))[0],
                              np.random.default_rng(0), 0.0)
    tuned = search.tune_coverage(project, family, start, "unused", evaluations=60)
    limits = np.array(search.bounds(project, family))
    assert tuned.shape == start.shape and np.all(tuned >= limits[:, 0]) and np.all(tuned <= limits[:, 1])


def test_the_tuning_preset_is_internal_and_has_the_segmentation_of_the_check():
    from bowsim.schema.catalogues import INTERNAL_PRESETS, PRESETS
    assert "tuning" in INTERNAL_PRESETS
    assert PRESETS["tuning"].segment_div == PRESETS["balanced"].segment_div
    assert PRESETS["tuning"].terrain_azimuth_step_deg is None  # flat ground: no terrain sweep inside a tuning loop


def test_the_inline_engine_is_chosen_by_its_name():
    from bowsim.core_em.engine import make_engine
    from bowsim.core_em.pynec_engine import InlineEngine
    assert isinstance(make_engine("pynec-inline"), InlineEngine)


def test_a_linear_load_turns_the_end_of_each_arm_back_along_it():
    antenna = templates.build("dipole+linear", (0, 0, 12), length_m=20.0, fold_m=1.5, gap_m=0.3)
    nodes = {n.id: np.array(n.xyz) for n in antenna.nodes}
    tip, bend, end = nodes["a"], nodes["fold_a1"], nodes["fold_a2"]
    assert bend - tip == pytest.approx([0.0, 0.0, 0.3])  # above the end of a horizontal arm
    assert np.linalg.norm(bend - end) == pytest.approx(1.5) and abs(end[0]) < abs(tip[0])  # back toward the feedpoint


@pytest.mark.parametrize("kind", ["multicoil", "multicap"])
def test_a_chain_of_coils_or_capacitors_is_spread_along_each_arm_in_order(kind):
    antenna = templates.build(f"dipole+{kind}", (0, 0, 12), loads=3, pos_1=0.5, pos_2=0.5, pos_3=0.2)
    right = sorted((x for x in antenna.lumped_loads if x.conductor_id == "right"), key=lambda x: x.position_norm)
    assert len(right) == 3 and len(antenna.lumped_loads) == 6
    assert all(b.position_norm - a.position_norm >= 0.029 for a, b in pairwise(right))
    assert {x.type for x in antenna.lumped_loads} == {"coil" if kind == "multicoil" else "capacitor"}


def test_the_number_of_loads_of_a_chain_is_rounded_and_kept_in_range():
    project = site(components=True)
    x = np.array([b[0] for b in search.bounds(project, "dipole+multicoil")])
    x[4 + [n for n in templates.TEMPLATES["dipole+multicoil"].params if n != "q_factor"].index("loads")] = 2.6
    assert len(search.decode(project, "dipole+multicoil", x)[2].lumped_loads) == 6


def test_a_load_with_a_value_per_band_uses_the_value_of_the_band_that_holds_the_frequency():
    from bowsim.core_em.loads import load_impedance
    coil = LumpedLoad(id="c", type="coil", conductor_id="x", position_norm=0.5, l_uh=1.0, q_factor=100.0,
                      per_band={40: 20.0, 20: 5.0})
    assert load_impedance(coil, 7.1).imag == pytest.approx(2 * pi * 7.1 * 20.0)
    assert load_impedance(coil, 14.2).imag == pytest.approx(2 * pi * 14.2 * 5.0)
    assert load_impedance(coil, 21.2).imag == pytest.approx(2 * pi * 21.2 * 1.0)  # a band without a value: its own
    cap = LumpedLoad(id="k", type="capacitor", conductor_id="x", position_norm=0.5, c_pf=5000.0, q_factor=100.0,
                     per_band={40: 100.0})
    assert load_impedance(cap, 7.1).imag == pytest.approx(-1 / (2 * pi * 7.1e6 * 100e-12))


def test_a_per_band_value_needs_a_coil_or_a_capacitor_and_positive_values():
    with pytest.raises(ValidationError):
        LumpedLoad(id="r", type="resistor", conductor_id="x", position_norm=0.5, r_ohm=5, per_band={40: 1.0})
    with pytest.raises(ValidationError):
        LumpedLoad(id="c", type="coil", conductor_id="x", position_norm=0.5, l_uh=1, q_factor=100, per_band={40: -1.0})


def test_a_tapped_variant_sets_a_coil_and_a_capacitor_for_each_band_of_the_project():
    project = site(target_bands_m=[40, 20, 10], components=True)
    family = "dipole_v+tapped"
    limits = search.bounds(project, family)
    names = [n for n in templates.TEMPLATES[family].params if n != "q_factor"]
    for k, band in ((1, 10), (2, 20), (3, 40), (4, 0)):  # the highest frequency first
        assert limits[4 + names.index(f"band_{k}_m")] == (band, band)
    x = np.array([lo for lo, _ in limits])
    antenna = search.decode(project, family, x)[2]
    assert {x.type for x in antenna.lumped_loads} == {"coil", "capacitor"}
    assert all(set(x.per_band) == {40, 20, 10} for x in antenna.lumped_loads)


def test_the_sections_of_a_tapped_arm_beyond_the_reach_of_a_band_are_switched_off_for_it():
    antenna = templates.build("dipole+tapped", (0, 0, 12), section_1_m=2.4, section_2_m=1.1, section_3_m=1.5,
                              section_4_m=3.0, band_1_m=10, band_2_m=15, band_3_m=20, band_4_m=40)
    switches = {x.id: x.per_band for x in antenna.lumped_loads if x.id.startswith("switch") and x.id.endswith("right")}
    assert switches["switch_1_right"] == {10: 0.02, 15: 5000.0, 20: 5000.0, 40: 5000.0}  # 10 m: the first section only
    assert switches["switch_2_right"][15] == 0.02 and switches["switch_2_right"][20] == 5000.0
    assert switches["switch_3_right"][20] == 0.02 and switches["switch_3_right"][40] == 5000.0  # 40 m: every section
    nodes = {n.id: np.array(n.xyz) for n in antenna.nodes}
    assert nodes["a"][0] - nodes["b"][0] == pytest.approx(2 * 8.0)  # the sections add up to the arm


def test_the_tapped_guess_cuts_a_section_per_band_with_the_last_for_the_lowest():
    guess = search.tap_guess(site(target_bands_m=[40, 20, 15, 10]), "dipole_v+tapped")
    assert guess["section_1_m"] == pytest.approx(0.95 * 299.79 / 4 / 28.85, rel=0.02)
    assert sum(guess[f"section_{k}_m"] for k in range(1, 5)) == pytest.approx(0.55 * 0.95 * 299.79 / 4 / 7.1, rel=0.02)
    assert search.tap_guess(site(), "dipole_v") is None

def test_the_tuning_box_of_a_negative_value_stays_inside_the_limits(monkeypatch):
    from types import SimpleNamespace
    project = site(target_bands_m=[40, 20, 15, 10], family_priorities=["efhw"], components=True)
    family = "efhw+tapped"
    names = [n for n in templates.TEMPLATES[family].params if n != "q_factor"]
    monkeypatch.setattr(search, "assess", lambda trial, preset, executable, mapper=map: [
        SimpleNamespace(swr=2.0 + abs(trial.antenna.conductors[0].diameter_mm)) for _ in trial.advisor_config.target_bands_m])
    start = np.array([lo for lo, _ in search.bounds(project, family)])
    start[4 + names.index("droop_deg")] = -34.0
    tuned = search.tune_coverage(project, family, start, "unused", evaluations=40)
    limits = np.array(search.bounds(project, family))
    assert np.all(tuned >= limits[:, 0]) and np.all(tuned <= limits[:, 1])


def test_verify_reports_a_design_that_cannot_be_built(monkeypatch):
    """A geometry that fails to build must reject that family, not abort the whole search."""
    def broken(*_args):
        raise ValueError("the arms are too short to reach the corners of the butterfly")

    monkeypatch.setattr(search, "decode", broken)
    project = site()
    result = search._verify(project, "dipole", np.zeros(1), "pynec", map)
    assert isinstance(result, str) and "too short" in result


def test_unbuildable_geometry_does_not_abort_the_search(monkeypatch):
    """feasible_start and _probe skip a design that cannot be built (the butterfly with short arms)."""
    def broken(*_args):
        raise ValueError("the arms are too short to reach the corners of the butterfly")

    monkeypatch.setattr(search, "decode", broken)
    project = site()
    assert search.feasible_start(project, "dipole", 4, np.random.default_rng(1), tries=20) is None
    cost, usable = search._probe(np.zeros(1), project, "dipole", "pynec")
    assert cost >= search.INFEASIBLE and usable == 0


def test_one_yagi_is_multiband_when_several_bands_are_chosen():
    one = site(target_bands_m=[20], family_priorities=["directional"], components=False)
    many = site(target_bands_m=[20, 15, 10], family_priorities=["directional"], components=False)
    old = site(target_bands_m=[20], family_priorities=["multiband_yagi"], components=False)
    assert search.families(one) == ["directional"]
    assert search.families(many) == ["multiband_yagi"]
    assert search.selected(old) == ["directional"]  # files saved before the two were joined


def test_surroundings_that_spoil_the_gain_test_only_warn(monkeypatch):
    """The gate judges the antenna and cable alone; a crowded station is reported, not a reason to reject."""
    from bowsim.schema.models import Obstacle

    project = site()
    project.environment.obstacles.append(
        Obstacle(id="pole_1", type="pole", base_xyz=(-8, -12, 0), height_m=10, diameter_mm=100))
    monkeypatch.setattr(search, "average_gain", lambda *a, objects=True, **k: 0.97 if not objects else 0.0)
    monkeypatch.setattr(search, "assess", lambda *a, **k: [type("B", (), {"f_mhz": 14.2})()])
    monkeypatch.setattr(search, "total", lambda *a, **k: 1.0)
    start = search.feasible_start(project, "dipole", 3, np.random.default_rng(1), tries=500)
    result = search._verify(project, "dipole", start[0], "pynec", map)
    assert not isinstance(result, str), result
    assert any("buildings and objects" in w for w in result.warnings)


def test_gain_tolerance_is_a_project_setting(monkeypatch):
    project = site()
    assert project.project_meta.gain_tolerance == 0.2
    project.project_meta.gain_tolerance = 0.5
    monkeypatch.setattr(search, "average_gain", lambda *a, **k: 1.4)
    monkeypatch.setattr(search, "assess", lambda *a, **k: [type("B", (), {"f_mhz": 14.2})()])
    monkeypatch.setattr(search, "total", lambda *a, **k: 1.0)
    start = search.feasible_start(project, "dipole", 3, np.random.default_rng(1), tries=500)
    assert not isinstance(search._verify(project, "dipole", start[0], "pynec", map), str)
    project.project_meta.gain_tolerance = 0.2
    assert "tolerance 0.2" in search._verify(project, "dipole", start[0], "pynec", map)


def test_closed_fence_of_one_wavelength_is_named_in_the_gain_error():
    from bowsim.core_em.simulate import _loop_hint
    from bowsim.schema.models import Feature

    project = site()
    ring = [(0, 0), (22, 0), (22, 22), (0, 22), (0, 0)]  # 88 m round: one wavelength at 3.4 MHz
    project.environment.features.append(Feature(id="fence_1", type="fence", points_xy=ring, height_m=1.8))
    assert "fence_1 (88 m)" in _loop_hint(project, 3.4)
    assert _loop_hint(project, 14.2) == ""


@pytest.mark.nec
def test_a_station_that_nec_cannot_solve_is_reported_not_refused(monkeypatch):
    """The antenna and cable alone decide; a crowded station only puts a warning on the result."""
    from bowsim.core_em import simulate as simulation
    from bowsim.core_em.engine import make_engine
    from bowsim.schema.models import Obstacle

    engine = make_engine()
    project = site()
    project.environment.obstacles.append(
        Obstacle(id="pole_1", type="pole", base_xyz=(-8, -12, 0), height_m=10, diameter_mm=100))
    start = search.feasible_start(project, "dipole", 3, np.random.default_rng(1), tries=500)
    position, values, antenna = search.decode(project, "dipole", start[0])
    project = search.with_antenna(project, antenna, search.route(project, values, position))
    monkeypatch.setattr(simulation, "average_gain", lambda *a, objects=True, **k: 0.99 if not objects else 9.0)
    result = simulation.simulate_frequency(project, 14.2, "draft", engine, 14.2, True)
    assert any("buildings, fences and other objects" in w for w in result.full.warnings)
    assert result.convergence["average_gain_with_station"] == 9.0
    monkeypatch.setattr(simulation, "average_gain", lambda *a, objects=True, **k: 3.0 if not objects else 1.0)
    with pytest.raises(simulation.ValidationError, match="antenna and cable"):
        simulation.simulate_frequency(project, 14.2, "draft", engine, 14.2, True)


def test_build_sheet_follows_the_length_unit():
    from bowsim import units
    from bowsim.advisor.report import build_sheet

    project = site(target_bands_m=[20], family_priorities=["dipole"], components=False)
    start = search.feasible_start(project, "dipole", 3, np.random.default_rng(1), tries=500)
    position, values, antenna = search.decode(project, "dipole", start[0])
    coax = search.route(project, values, position)
    candidate = search.Candidate("dipole", values, tuple(position), antenna, coax, 0.0, [], [])
    metric = build_sheet(project, candidate)
    assert "metres East" in metric and " m from " in metric
    units.set_unit("ft")
    imperial = build_sheet(project, candidate)
    assert "feet East" in imperial and " ft from " in imperial and " mm " not in imperial
    assert " in " in imperial  # the wire diameter
