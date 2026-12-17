"""Acceptance cases of specification section 7 that need a real NEC-2 solver."""

from dataclasses import replace

import numpy as np
import pytest

from bowsim.core_em.deck import PatternGrid, write_deck
from bowsim.core_em.engine import Nec2ppEngine
from bowsim.core_em.mesher import mesh
from bowsim.core_em.model import WireModel
from bowsim.core_em.simulate import simulate_frequency
from bowsim.schema.models import (
    Antenna,
    AntennaLine,
    Choke,
    Coax,
    Conductor,
    Feed,
    Node,
    Project,
    ProjectMeta,
    RfStation,
    Source,
    Tap,
)

pytestmark = pytest.mark.nec
F = 14.0
LAM = 299_792_458 / 14.0e6


def _wire(start, end, segments, source_segment, ground="free", extra=()):
    model = WireModel()
    model.add(start, end, LAM * 1e-5, segments, "antenna")
    for a, b, n in extra:
        model.add(a, b, LAM * 1e-5, n, "antenna")
    model.source = (0, source_segment)
    return Nec2ppEngine().run(write_deck(model, F, ground, PatternGrid(5)))


def _dipole(length, **kwargs):
    return _wire((0, -length / 2 * LAM, 0), (0, length / 2 * LAM, 0), 51, 26, **kwargs)


def test_half_wave_dipole():
    result = _dipole(0.5)
    assert result.impedance.real == pytest.approx(73, abs=8)
    assert result.impedance.imag == pytest.approx(42, abs=8)
    assert result.pattern[:, 4].max() == pytest.approx(2.15, abs=0.1)


def test_resonant_dipole():
    lengths = np.linspace(0.46, 0.50, 17)
    z = [_dipole(float(v)).impedance for v in lengths]
    resonant = np.interp(0, [v.imag for v in z], lengths)
    assert 0.47 <= resonant <= 0.49
    assert 65 <= np.interp(resonant, lengths, [v.real for v in z]) <= 75


def test_quarter_wave_monopole():
    # The base touches perfect ground; the deck uses GE 1, which connects it.
    result = _wire((0, 0, 0), (0, 0, LAM / 4), 25, 1, ground="perfect")
    assert result.impedance.real == pytest.approx(36.5, abs=5)
    assert result.impedance.imag == pytest.approx(21, abs=5)
    assert result.pattern[:, 4].max() == pytest.approx(5.15, abs=0.2)


def test_reflector_makes_pattern_directional():
    x = -LAM / 4
    result = _dipole(0.5, extra=[((x, -0.25 * LAM, 0), (x, 0.25 * LAM, 0), 51)])
    horizon = result.pattern[np.isclose(result.pattern[:, 0], 90)]
    front = horizon[np.isclose(horizon[:, 1], 0), 4][0]
    back = horizon[np.isclose(horizon[:, 1], 180), 4][0]
    assert front > back + 3


def test_ideal_choke_cancels_common_mode():
    """Centre-fed dipole with the cable at right angles to it: by symmetry the antenna field induces
    no current on the shield, so what flows there is conducted and an ideal choke must stop it."""
    project = Project(
        project_meta=ProjectMeta(name="choke"),
        antenna=Antenna(
            nodes=[Node(id="a", xyz=(-5.1, 0, 15)), Node(id="b", xyz=(5.1, 0, 15))],
            conductors=[Conductor(id="w", **{"from": "a"}, to="b")],
            feed=Feed(conductor_id="w", position_norm=0.5),
        ),
        rf_station=RfStation(coax=Coax(path_xyz=[(0, 0, 1), (0, 0, 14)], shield_ground_at_shack=False)),
    )
    bare = simulate_frequency(project, F, "draft", Nec2ppEngine(), convergence=False).full
    project.rf_station.coax.chokes = [Choke(position_from_feed_m=0.0, z_cm_ohm=(1e7, 0))]
    choked = simulate_frequency(project, F, "draft", Nec2ppEngine(), convergence=False).full
    assert bare.max_common_mode_a > 0.05  # there is something to cancel
    assert choked.max_common_mode_a < 0.05 * bare.max_common_mode_a


def test_budget_and_empty_scenario(project):
    project.environment.buildings = []
    project.environment.obstacles = []
    result = simulate_frequency(project, F, "draft", Nec2ppEngine())
    assert sum(result.full.budget_w.values()) == pytest.approx(100, rel=0.01)
    assert not any("power budget" in w for w in result.full.warnings)
    assert np.all(result.difference[:, 2:] == 0)


def test_exported_deck_reruns_identically(project):
    engine = Nec2ppEngine()
    result = simulate_frequency(project, F, "draft", engine, convergence=False).full
    assert engine.run(result.deck).impedance == replace(result).z_antenna


def _dipole_project(**extra) -> Project:
    return Project(project_meta=ProjectMeta(name="d"), antenna=Antenna(
        nodes=[Node(id="a", xyz=(0, -5.2, 15)), Node(id="b", xyz=(0, 5.2, 15)), Node(id="c", xyz=(-5.35, -5.2, 15)),
               Node(id="d", xyz=(-5.35, 5.2, 15))],
        conductors=[Conductor(id="w", **{"from": "a"}, to="b"), Conductor(id="r", **{"from": "c"}, to="d")][
            : 2 if "sources" in extra else 1],
        feed=Feed(conductor_id="w", position_norm=0.5), **extra))


def _z(project):
    return Nec2ppEngine().run(write_deck(mesh(project, F, "balanced"), F, "free")).impedance


def test_quarter_wave_stubs_across_the_feed():
    plain = _z(_dipole_project())
    tap = Tap(conductor_id="w", position_norm=0.5)
    shorted, opened = (_z(_dipole_project(lines=[AntennaLine(id="s", z0_ohm=300, length_m=LAM / 4, start=tap,
                                                             termination=t)])) for t in ("short", "open"))
    assert shorted == pytest.approx(plain, rel=0.01)  # looks like an open circuit
    assert abs(opened) < 0.05 * abs(plain)  # looks like a short circuit


def test_phasing_a_second_source_steers_the_pattern():
    ratios = []
    for phase in (90, -90):
        project = _dipole_project(sources=[Source(at=Tap(conductor_id="r", position_norm=0.5), phase_deg=phase)])
        pattern = Nec2ppEngine().run(write_deck(mesh(project, F, "balanced"), F, "free")).pattern
        horizon = pattern[np.isclose(pattern[:, 0], 90)]
        front, back = (horizon[np.isclose(horizon[:, 1], a), 4][0] for a in (0, 180))
        ratios.append(front - back)
    assert abs(ratios[0]) > 3 and abs(ratios[1]) > 3 and ratios[0] * ratios[1] < 0
