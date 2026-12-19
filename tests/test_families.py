"""The antenna families beyond the basic ones: geometry, published dimensions and what NEC says about them."""

import numpy as np
import pytest
from test_advisor import site

from bowsim.advisor import placement, search
from bowsim.antenna import templates
from bowsim.core_em.engine import make_engine
from bowsim.core_em.simulate import evaluate
from bowsim.schema.models import Coax, Project, ProjectMeta, RfStation


def nodes(antenna):
    return {n.id: np.array(n.xyz) for n in antenna.nodes}


def simulate(name, f_mhz, height=12.0, cable=None, **values):
    antenna = templates.build(name, (0, 0, height), **values)
    station = RfStation(coax=Coax(type="RG-213", path_xyz=cable or [(1, 1, 1), (0.5, 0.5, height - 0.1)]))
    project = Project(project_meta=ProjectMeta(name=name), antenna=antenna, rf_station=station)
    return evaluate(project, f_mhz, make_engine(), "draft")


def front_to_back(result):
    pattern = result.pattern
    best = np.argmax(pattern[:, 4])
    back = pattern[np.isclose(pattern[:, 0], (pattern[best, 0] + 180) % 360) & np.isclose(pattern[:, 1], pattern[best, 1])]
    return pattern[best, 4] - back[:, 4].max()


def test_moxon_equations_match_the_models_they_were_fitted_to():
    # Cebik's table of NEC-modelled dimensions, in wavelengths, for a wire of 1e-3 wavelengths
    wavelength = 299.7925 / 14.2
    d = templates.moxon_dimensions(14.2, 1e-3 * wavelength * 1000)
    for key, expected in (("width_m", 0.360), ("driver_tail_m", 0.051), ("gap_m", 0.013), ("reflector_tail_m", 0.069)):
        assert d[key] / wavelength == pytest.approx(expected, abs=0.002)  # the table has three digits
    with pytest.raises(ValueError, match="1e-5 and 1e-2"):
        templates.moxon_dimensions(14.2, 300.0)


def test_moxon_geometry_follows_the_dimensions():
    antenna = templates.build("moxon", (0, 0, 10), azimuth_deg=0.0)
    n = nodes(antenna)
    p = {k: v.default for k, v in templates.TEMPLATES["moxon"].params.items()}
    assert np.linalg.norm(n["driven_a"] - n["driven_b"]) == pytest.approx(p["width_m"], abs=1e-3)
    assert np.linalg.norm(n["driven_a_tip"] - n["reflector_a_tip"]) == pytest.approx(p["gap_m"], abs=1e-3)
    assert n["reflector_c"][1] < n["driven_c"][1]  # the reflector is behind (north is forward at azimuth 0)


def test_sloper_and_vertical_dipole_shapes():
    sloper = nodes(templates.build("sloper", (0, 0, 10), length_m=20.0, slope_deg=45.0))
    assert sloper["a"][2] > 10 > sloper["b"][2]
    assert np.allclose(sloper["a"] - sloper["feed"], sloper["feed"] - sloper["b"])  # one straight wire
    assert np.degrees(np.arctan2(sloper["a"][2] - 10, np.hypot(*(sloper["a"][:2])))) == pytest.approx(45.0, abs=0.1)
    vertical = nodes(templates.build("vertical_dipole", (0, 0, 10), length_m=10.0))
    assert vertical["top"][2] == 15 and vertical["bottom"][2] == 5
    rising = nodes(templates.build("dipole_v", (0, 0, 10), length_m=20.0, rise_deg=30.0))
    assert rising["a"][2] > 10 and rising["b"][2] > 10  # the arms go up, unlike the inverted V


def test_g5rv_has_its_ladder_line():
    feed = templates.build("g5rv", (0, 0, 10)).feed
    assert feed.matching_line.length_m == 10.36 and feed.matching_line.z0_ohm == 300


def test_loop_arrays_have_a_loop_for_each_element():
    for name in ("quad_loop", "delta_loop"):
        for count in (1, 2, 3):
            antenna = templates.build(name, (0, 0, 10), elements=count)
            assert len([n for n in antenna.nodes if n.id.endswith("feed")]) == count
    single = nodes(templates.build("delta_loop", (0, 0, 10)))
    assert set(single) == {"feed", "a", "b", "top"}  # the single loop is as it always was


def test_hexbeam_refuses_tips_that_touch():
    with pytest.raises(ValueError, match="touch"):
        templates.build("hexbeam", (0, 0, 10), spacing_m=1.0)


def test_who_holds_each_family_up():
    holds = {name: placement.supported_nodes(templates.build(name, (0, 0, 10)), {n.id for n in templates.build(
        name, (0, 0, 10)).nodes}) for name in ("sloper", "moxon", "cobweb", "ground_plane", "dipole_v")}
    assert holds["sloper"] == {"a"} and holds["moxon"] == {"driven_c"} and holds["cobweb"] == {"feed"}
    assert "r1" not in holds["ground_plane"] and "top" not in holds["ground_plane"] and "feed" in holds["ground_plane"]
    assert holds["dipole_v"] == {"feed", "a", "b"}
    arrays = templates.build("quad_loop", (0, 0, 10), elements=3)
    assert placement.supported_nodes(arrays, {n.id for n in arrays.nodes}) == {"feed"}


@pytest.mark.nec
@pytest.mark.parametrize("name, f, resistance, back", [
    ("moxon", 14.2, (40, 70), 10), ("quad_loop", 14.2, (80, 200), 10), ("hexbeam", 14.2, (30, 100), 7)])
def test_beams_are_resonant_and_have_a_back(name, f, resistance, back):
    result = simulate(name, f)
    assert resistance[0] < result.z_antenna.real < resistance[1] and abs(result.z_antenna.imag) < 30
    assert front_to_back(result) > back


@pytest.mark.nec
def test_delta_array_beats_a_single_loop():
    single, pair = simulate("delta_loop", 14.2), simulate("delta_loop", 14.2, elements=2)
    assert pair.max_gain_dbi > single.max_gain_dbi + 2 and front_to_back(pair) > 8


@pytest.mark.nec
def test_cobweb_has_the_low_resistance_of_a_bent_dipole():
    result = simulate("cobweb", 14.2, rings=1)  # a dipole bent into a square is about 10 ohm, as the sources say
    assert 5 < result.z_antenna.real < 25 and abs(result.z_antenna.imag) < 20


@pytest.mark.nec
def test_new_wire_families_run():
    for name, kw in (("dipole_v", {}), ("sloper", {}), ("g5rv", {}), ("beverage", {"height": 3.0}),
                     ("ground_plane", {"height": 6.0}),
                     ("vertical_dipole", {"cable": [(3, 0, 1), (3, 0, 12), (0, 0, 12)], "length_m": 20.0})):
        result = simulate(name, 7.1 if name != "beverage" else 14.2, **kw)
        assert result.z_antenna.real > 0 and np.isfinite(result.max_gain_dbi)


@pytest.mark.nec
def test_advisor_places_the_new_simple_families():
    project = site(target_bands_m=[20], family_priorities=["dipole_v", "sloper", "g5rv", "ground_plane"],
                   components=False, effort="quick")
    project.rf_station.atu.location = "shack"
    outcome = search.search(project, workers=1)
    assert {c.family for c in outcome.candidates} == {"dipole_v", "sloper", "g5rv", "ground_plane"}, outcome.rejected
    for c in outcome.candidates:
        assert placement.violation(project, c.antenna, project.advisor_config.min_wire_height_m) == 0
