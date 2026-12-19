"""Designs with components: how the loads behave, what NEC says about them and how the Advisor uses them."""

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
    assert antenna.lumped_loads and all(load.conductor_id in wires for load in antenna.lumped_loads)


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
        extra = 1 if family in search.VERTICALS else 0  # verticals also search how their cable arrives
        assert len(x) == 4 + len(templates.TEMPLATES[family].params) - 1 + extra  # no variable for the Q
        _, values, antenna = search.decode(project, family, x)
        assert values["q_factor"] == getattr(project.advisor_config, setting)
        assert {load.q_factor for load in antenna.lumped_loads} == {values["q_factor"]}


def test_components_can_be_switched_off():
    on = search.families(site(components=True))
    off = search.families(site(components=False))
    assert set(search.LOADED) <= set(on) and not set(search.LOADED) & set(off)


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
    assert set(search.LOADED) <= set(search.families(window.doc.project))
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
