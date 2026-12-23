import pytest

from bowsim.core_em.engine import EngineError
from bowsim.core_em.mesher import mesh
from bowsim.core_em.pynec_engine import PyNecEngine
from bowsim.core_em.validator import check_model
from bowsim.gui import items as scene
from bowsim.gui.document import new_project


def hand_drawn(cable, half=10.0, preset="draft", f_mhz=7.1):
    project = new_project()
    scene.add_wire(project, [((-half, 0.0, 10.0), None), ((half, 0.0, 10.0), None)])
    scene.set_cable(project, cable)
    return mesh(project, f_mhz, preset)


def errors(model, f_mhz=7.1):
    return [i for i in check_model(model, f_mhz) if i.level == "error"]


@pytest.mark.parametrize("preset", ["draft", "balanced", "high_accuracy"])
@pytest.mark.parametrize("half, f_mhz", [(10.0, 7.1), (40.0, 3.6), (2.5, 28.5)])
def test_cable_ending_on_the_feedpoint_of_a_hand_drawn_antenna_is_valid(half, f_mhz, preset):
    model = hand_drawn([(0.0, 0.0, 1.0), (0.0, 0.0, 10.0)], half, preset, f_mhz)

    assert [i for i in errors(model, f_mhz) if "coax" in i.message] == []


def test_ground_rod_stub_keeps_away_from_a_cable_lying_on_the_ground():
    model = hand_drawn([(0.0, 0.0, 0.0), (5.0, 0.0, 0.0), (5.0, 0.0, 9.0), (0.0, 0.0, 10.0)])

    assert [i for i in errors(model) if "rod" in i.message] == []


def test_cable_going_back_over_itself_is_reported():
    model = hand_drawn([(0.0, 0.0, 1.0), (5.0, 0.0, 1.0), (0.0, 0.0, 1.0), (0.0, 0.0, 10.0)])

    assert any(i.code == "overlap" and "coax and coax" in i.message for i in errors(model))


def test_geometry_refused_by_the_solver_gives_a_plain_message():
    deck = "CE\nGW 1 9 0 0 -5 0 0 5 0.001\nGE 1\nEX 0 1 5 0 1 0\nFR 0 1 0 0 7.1 0\nXQ\nEN\n"

    with pytest.raises(EngineError, match="refused the geometry") as caught:
        PyNecEngine().run(deck)

    assert "Traceback" not in str(caught.value)


@pytest.mark.parametrize("end", [(0.2, 0.0, 1.0), (0.2, 0.05, 1.0), (3.0, 0.0, 1.0)])
def test_cable_drawn_past_the_feedpoint_ends_on_it(end):
    project = new_project()
    scene.add_wire(project, [((0.0, 0.0, 1.0), None), ((0.0, 0.0, 9.0), None)])
    project.antenna.feed.position_norm = 0.0
    scene.set_cable(project, [(-5.0, 0.0, 1.0), end])

    assert errors(mesh(project, 7.1)) == []
