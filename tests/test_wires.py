"""Multi-band wire antennas: fan dipoles, doublets, folded and terminated folded dipoles, end-fed with counterpoise."""

import numpy as np
import pytest
from test_advisor import site
from test_families import simulate

from bowsim.advisor import search
from bowsim.antenna import templates

NEW = ("multiband_fan", "doublet", "folded_dipole", "t2fd", "end_fed_counterpoise", "cage_dipole", "bobtail",
       "inverted_l", "t_vertical", "ef_vertical", "fan_vertical", "multiband_yagi", "x_beam",
       "stub_vertical", "linear_vertical", "terminated_vertical", "cobra", "butterfly")


@pytest.mark.parametrize("family", NEW)
def test_the_new_wire_families_are_offered_by_the_advisor_and_search_their_template(family):
    project = site(components=False)
    assert family in search.FAMILIES and family in templates.TEMPLATES
    x = np.array([b[0] for b in search.bounds(project, family)])
    antenna = search.decode(project, family, x)[2]
    assert antenna.family == family and antenna.conductors


def test_a_multiband_fan_has_one_dipole_per_element_from_the_same_feedpoint():
    antenna = templates.build("multiband_fan", (0, 0, 10), elements=4, length_1_m=36.0, length_2_m=20.0,
                              length_3_m=10.0, length_4_m=7.0)
    assert len(antenna.conductors) == 8 and antenna.feed.conductor_id == "right1"
    lengths = {c.id: np.linalg.norm(np.array(antenna.nodes[0].xyz) - np.array(next(
        n.xyz for n in antenna.nodes if n.id == c.to))) for c in antenna.conductors}
    assert lengths["right1"] == pytest.approx(18.0, rel=1e-3) and lengths["left4"] == pytest.approx(3.5, rel=1e-3)


def test_the_fan_starts_with_a_half_wave_element_per_band_longest_first():
    guess = search.fan_guess(site(target_bands_m=[40, 20, 15, 10]), "multiband_fan")
    assert guess["elements"] == 4
    assert guess["length_1_m"] == pytest.approx(0.95 * 299.79 / 2 / 7.1, rel=0.01)
    assert guess["length_1_m"] > guess["length_2_m"] > guess["length_3_m"] > guess["length_4_m"]
    assert search.fan_guess(site(target_bands_m=[20, 10]), "multiband_fan") is None


def test_a_fan_finds_a_start_that_fits_the_site():
    project = site(target_bands_m=[20, 15, 10])
    start = search.feasible_start(project, "multiband_fan", 10, np.random.default_rng(0))
    assert start is not None


def test_a_t2fd_is_a_closed_folded_dipole_with_a_resistor_in_its_top_wire():
    antenna = templates.build("t2fd", (0, 0, 10), length_m=18.0, height_m=0.9, termination_ohm=390.0)
    assert [(x.type, x.r_ohm) for x in antenna.lumped_loads] == [("resistor", 390.0)]
    ends = {}
    for c in antenna.conductors:
        for node in (c.from_, c.to):
            ends[node] = ends.get(node, 0) + 1
    assert set(ends.values()) == {2}  # every node joins exactly two wires: a closed loop
    assert antenna.feed.transformer.ratio == 6.0


def test_a_folded_dipole_has_no_resistor_and_is_fed_through_a_4_to_1_unun_by_default():
    antenna = templates.build("folded_dipole", (0, 0, 10))
    assert not antenna.lumped_loads and antenna.feed.transformer.ratio == 4.0


def test_a_doublet_is_fed_by_a_ladder_line():
    antenna = templates.build("doublet", (0, 0, 10))
    assert antenna.feed.matching_line.z0_ohm == 450 and antenna.feed.matching_line.velocity_factor == 0.95


def test_an_end_fed_wire_has_its_counterpoise_at_the_feedpoint():
    antenna = templates.build("end_fed_counterpoise", (0, 0, 10), length_m=25.6, counterpoise_m=5.18)
    assert {c.id for c in antenna.conductors} == {"wire", "counterpoise"} and antenna.feed.counterpoise.type == "none"


@pytest.mark.nec
def test_a_t2fd_is_usable_on_most_of_the_hf_bands_without_retuning():
    swr = [simulate("t2fd", f).swr_shack for f in (7.1, 14.2, 21.2, 28.5)]
    assert all(s < 3.2 for s in swr), swr  # the broadband reason for the terminated design


def test_a_cage_is_modelled_as_one_wire_of_the_equivalent_diameter():
    # three 2 mm wires on a circle of 300 mm: r_eq = (3 * 1 * 150^2)^(1/3) mm = 40.7 mm
    assert templates.cage_equivalent_diameter_mm(3, 2.0, 300.0) == pytest.approx(81.5, abs=0.1)
    assert templates.cage_equivalent_diameter_mm(1, 2.0, 300.0) == pytest.approx(2.0)  # one wire is itself
    antenna = templates.build("cage_dipole", (0, 0, 10), length_m=20.0)
    assert antenna.conductors[0].diameter_mm == pytest.approx(81.5, abs=0.1)


def test_a_bobtail_has_three_verticals_half_a_wave_apart_and_only_the_middle_one_fed():
    antenna = templates.build("bobtail", (0, 0, 0.5), azimuth_deg=90.0, height_m=5.0, spacing_m=10.5)
    nodes = {n.id: np.array(n.xyz) for n in antenna.nodes}
    assert nodes["tip_top_a"][0] - nodes["tip_top_b"][0] == pytest.approx(21.0)
    assert antenna.feed.conductor_id == "middle" and antenna.lumped_loads[0].type == "capacitor"


def test_an_inverted_l_bends_over_at_the_top_and_a_t_has_two_arms():
    l_shape = templates.build("inverted_l", (0, 0, 0.5), height_m=6.0, top_m=4.0)
    t_shape = templates.build("t_vertical", (0, 0, 0.5), height_m=6.0, top_m=2.0)
    assert {"top_wire"} <= {c.id for c in l_shape.conductors}
    assert {"top_a", "top_b"} <= {c.id for c in t_shape.conductors}


def test_an_end_fed_vertical_has_a_transformer_and_a_fan_vertical_one_wire_per_band():
    ef = templates.build("ef_vertical", (0, 0, 0.5))
    assert ef.feed.transformer.ratio == 49
    fan = templates.build("fan_vertical", (0, 0, 0.5), elements=4)
    assert sum(c.id.startswith("element") for c in fan.conductors) == 4


def test_the_vertical_fan_guess_is_a_quarter_wave_per_band():
    guess = search.fan_guess(site(target_bands_m=[40, 20, 10]), "fan_vertical")
    assert guess["height_1_m"] == pytest.approx(0.95 * 299.792458 / 4 / 7.1, rel=0.02)
    assert guess["elements"] == 3


@pytest.mark.nec
def test_a_cage_dipole_is_less_narrow_than_a_wire_dipole():
    wire = [simulate("dipole", f, length_m=20.4).swr_feed for f in (6.9, 7.5)]
    cage = [simulate("cage_dipole", f, length_m=20.4).swr_feed for f in (6.9, 7.5)]
    assert max(cage) < max(wire), (wire, cage)


@pytest.mark.nec
def test_a_bobtail_is_matched_at_its_design_frequency():
    result = simulate("bobtail", 14.2, height=0.5, height_m=5.02, spacing_m=10.56, foot_m=0.5)
    assert result.swr_feed < 1.5


def test_a_fan_yagi_has_a_driven_element_and_a_reflector_for_each_band():
    antenna = templates.build("multiband_yagi", (0, 0, 12), elements=4)
    ids = {c.id for c in antenna.conductors}
    assert {f"{name}_{k}_{side}" for name in ("driven", "reflector") for k in (1, 2, 3, 4) for side in "ab"} == ids
    assert antenna.feed.conductor_id == "driven_1_a"


def test_the_yagi_guess_cuts_a_reflector_longer_than_the_driven_element_per_band():
    guess = search.yagi_guess(site(target_bands_m=[20, 15, 10]), "multiband_yagi")
    assert guess["elements"] == 3 and guess["reflector_1_m"] > guess["driven_1_m"] > guess["driven_2_m"]


def test_an_x_beam_has_two_bent_elements_that_open_in_opposite_directions():
    antenna = templates.build("x_beam", (0, 0, 12), azimuth_deg=0.0, bend_deg=30.0)
    nodes = {n.id: np.array(n.xyz) for n in antenna.nodes}
    assert nodes["driven_a"][1] > nodes["driven_c"][1] > nodes["reflector_c"][1] > nodes["reflector_a"][1]


def test_a_stub_vertical_is_a_closed_loop_with_an_optional_band_capacitor():
    with_c = templates.build("stub_vertical", (0, 0, 0.5), c_pf=8.5, ratio=4.0)
    without = templates.build("stub_vertical", (0, 0, 0.5), c_pf=0.0, ratio=4.0)
    assert {"base", "radiator", "stub", "return"} <= {c.id for c in with_c.conductors}
    assert len(with_c.lumped_loads) == 1 and not without.lumped_loads


@pytest.mark.nec
def test_the_fan_yagi_has_gain_and_a_front_to_back_ratio_on_its_design_band():
    from test_families import front_to_back
    result = simulate("multiband_yagi", 14.2, height=12.0, elements=3)
    assert front_to_back(result) > 3.0


def test_a_linear_load_is_a_shorted_two_wire_stub_in_the_radiator():
    antenna = templates.build("linear_vertical", (0, 0, 0.5), stub_m=3.0, stub_gap_m=0.15)
    ids = {c.id for c in antenna.conductors}
    assert {"stub_a", "stub_b", "stub_short", "lower", "upper"} <= ids
    nodes = {n.id: np.array(n.xyz) for n in antenna.nodes}
    assert nodes["tip_a2"][2] - nodes["tip_a1"][2] == pytest.approx(3.0)
    assert np.linalg.norm(nodes["tip_b2"] - nodes["tip_a2"]) == pytest.approx(0.15)


def test_a_terminated_vertical_closes_its_folded_wire_through_a_resistor_to_the_base():
    antenna = templates.build("terminated_vertical", (0, 0, 0.5), termination_ohm=330.0)
    load = antenna.lumped_loads[0]
    assert load.type == "resistor" and load.r_ohm == 330.0 and load.conductor_id == "termination"
    assert antenna.feed.transformer.ratio == pytest.approx(3.4)


@pytest.mark.nec
def test_a_terminated_vertical_keeps_a_usable_match_on_three_bands():
    swr = [simulate("terminated_vertical", f, height=0.5).swr_feed for f in (14.2, 21.2, 28.5)]
    assert all(s < 5.0 for s in swr), swr


def test_a_butterfly_is_a_closed_loop_fed_at_the_top_with_a_resistor_at_the_bottom():
    antenna = templates.build("butterfly", (0, 0, 12), azimuth_deg=0.0)
    nodes = {n.id: np.array(n.xyz) for n in antenna.nodes}
    assert nodes["feed"][2] - nodes["ml"][2] == pytest.approx(1.2)  # the gap of the published design
    assert np.linalg.norm(nodes["top_r"] - nodes["feed"]) == pytest.approx(13.7, abs=0.01)  # an arm
    assert antenna.lumped_loads[0].r_ohm == 1000.0 and antenna.feed.transformer.ratio == 16
    with pytest.raises(ValueError, match="too short"):
        templates.build("butterfly", (0, 0, 12), arm_m=3.0, side_m=20.0)


def test_a_cobra_is_a_doublet_of_thick_ribbon_legs_on_ladder_line():
    antenna = templates.build("cobra", (0, 0, 12))
    assert antenna.feed.matching_line.z0_ohm == 450
    assert antenna.conductors[0].diameter_mm > 20  # three wires on a 200 mm ribbon, as one equivalent wire


@pytest.mark.nec
def test_the_published_butterfly_is_matched_on_every_band_from_80_to_10_metres():
    swr = [simulate("butterfly", f).swr_shack for f in (3.6, 7.1, 14.2, 21.2, 28.5)]
    assert all(s < 3.0 for s in swr), swr
