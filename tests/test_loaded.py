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
        assert len(x) == 4 + len(templates.TEMPLATES[family].params) - 1  # no variable for the Q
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
