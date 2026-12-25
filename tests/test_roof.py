import numpy as np
import pytest

from bowsim.core_em.mesher import _Grid, mesh
from bowsim.core_em.roof import PitchedRoof, ridge_along_walls, ridge_through
from bowsim.core_em.validator import check_model
from bowsim.schema.models import Project

L_SHAPE = [[0, 0], [10, 0], [10, 4], [6, 4], [6, 8], [0, 8]]


def make(kind: str, footprint=L_SHAPE, material="sheet_metal", angle: float = 0.0, axis: str = "X") -> Project:
    c, s = np.cos(angle), np.sin(angle)
    return Project.model_validate({
        "project_meta": {"name": "t", "quality_preset": "balanced"},
        "environment": {"buildings": [{
            "id": "house", "footprint_xy": [[c * x - s * y, s * x + c * y] for x, y in footprint],
            "eave_height_m": 6, "roof": {"type": kind, "ridge_height_m": 9, "material": material,
                                         "ridge_axis": axis}}]},
        "antenna": {"nodes": [{"id": "a", "xyz": [-4, 0, 12]}, {"id": "b", "xyz": [14, 0, 12]}],
                    "conductors": [{"id": "w", "from": "a", "to": "b", "diameter_mm": 2}],
                    "feed": {"conductor_id": "w", "position_norm": 0.5}},
    })


def roof_wires(model) -> list:
    return [w for w in model.wires if w.role == "house" and max(w.start[2], w.end[2]) > 6.001]


@pytest.mark.parametrize("kind", ["gable", "shed"])
@pytest.mark.parametrize("angle, axis", [(0.0, "X"), (0.3, "X"), (1.0, "Y")])
def test_metal_pitched_roof_on_any_footprint_is_simulated(kind, angle, axis):
    model = mesh(make(kind, angle=angle, axis=axis), 7.1)

    wires = roof_wires(model)
    assert len(wires) > 20
    assert max(max(w.start[2], w.end[2]) for w in wires) == pytest.approx(9.0, abs=0.01)
    assert not [e for e in model.excluded if e["id"] == "house/roof"]
    assert not [i.message for i in check_model(model, 7.1) if i.level == "error"]
    # the whole roof is one piece
    ends = [(tuple(np.round(w.start, 2)), tuple(np.round(w.end, 2))) for w in wires]
    reached = set(ends[0])
    while grown := {p for pair in ends if reached & set(pair) for p in pair} - reached:
        reached |= grown
    assert all(a in reached for a, _ in ends)


def test_tiled_roof_stays_out_of_the_model():
    assert roof_wires(mesh(make("gable", material="tiles"), 7.1)) == []


def test_hip_roof_is_listed_as_excluded():
    model = mesh(make("hip"), 7.1)

    assert [e for e in model.excluded if e["id"] == "house/roof"]


def test_the_ridge_can_follow_the_walls_of_a_turned_house():
    rectangle = [[0, 0], [10, 0], [10, 6], [0, 6]]
    project = make("gable", rectangle, angle=0.3)
    b = project.environment.buildings[0]

    b.roof.ridge_angle_deg = ridge_along_walls(b)

    assert b.roof.ridge_angle_deg == pytest.approx(np.degrees(0.3), abs=0.1)
    roof = PitchedRoof(b)
    fp = np.array(b.footprint_xy)
    assert roof.height((fp[0] + fp[3]) / 2)[0] == pytest.approx(9.0, abs=0.05)  # the ridge reaches the gable ends
    assert roof.height(fp[0])[0] == pytest.approx(6.0, abs=0.05)
    ridge_z = [w for w in roof_wires(mesh(project, 7.1)) if min(w.start[2], w.end[2]) > 8.9]
    assert ridge_z  # the simulated ridge turns with it
    b.roof.ridge_angle_deg = ridge_along_walls(b)  # pressed again: across
    assert b.roof.ridge_angle_deg == pytest.approx(np.degrees(0.3) - 90, abs=0.1) or \
        b.roof.ridge_angle_deg == pytest.approx(np.degrees(0.3) + 90, abs=0.1)


def test_a_ridge_drawn_off_centre_gives_two_different_slopes():
    project = make("gable", [[0, 0], [10, 0], [10, 6], [0, 6]])
    b = project.environment.buildings[0]
    for name, value in ridge_through(b, (1, 2), (9, 2)).items():
        setattr(b.roof, name, value)

    roof = PitchedRoof(b)

    assert (b.roof.ridge_angle_deg, b.roof.ridge_offset_m) == (0.0, -1.0)
    assert [float(roof.height((5, y))[0]) for y in (0, 2, 6)] == pytest.approx([6.0, 9.0, 6.0])
    assert float(roof.height((5, 1))[0]) == pytest.approx(7.5)
    assert max(max(w.start[2], w.end[2]) for w in roof_wires(mesh(project, 7.1))) == pytest.approx(9.0)


@pytest.mark.parametrize("y", [1.0, 5.0])
def test_a_line_drawn_on_a_shed_roof_is_its_high_side(y):
    b = make("shed", [[0, 0], [10, 0], [10, 6], [0, 6]]).environment.buildings[0]
    for name, value in ridge_through(b, (1, y), (9, y)).items():
        setattr(b.roof, name, value)

    heights = PitchedRoof(b).height(np.array([(5, y), (5, 6 - y)]))

    assert heights[0] > heights[1]


@pytest.mark.parametrize("kind", ["gable", "shed"])
def test_a_turned_roof_never_puts_its_wires_inside_each_other(kind):
    # An irregular house with gutters, as imported: some angles used to leave nodes 1 mm apart.
    project = make(kind, [[-8, 3], [-1.7, 5.1], [-1.5, 4.5], [3.3, 5.9], [4.2, 2.5], [5.3, 2.8], [7.3, -4.8],
                          [-0.9, -7.2], [-1.3, -5.8], [-5.7, -7], [-7.4, -1], [-6.8, -0.9]])
    b = project.environment.buildings[0]
    b.metal_gutters, b.roof.ridge_axis = True, "Y"
    failing = []
    for offset in (0.0, 1.5) if kind == "gable" else (0.0,):
        for angle in range(-90, 91, 5):
            b.roof.ridge_angle_deg, b.roof.ridge_offset_m = angle, offset
            if any(i.code == "overlap" for i in check_model(mesh(project, 14.15), 14.15) if i.level == "error"):
                failing.append((angle, offset))

    assert not failing


def test_grid_nodes_a_millimetre_apart_are_one_node():
    grid = _Grid()

    grid.edge(np.array([0.0, 0.4525, 6.0]), np.array([1.0, 0.0, 6.0]), 0.08, None)
    grid.edge(np.array([0.0, 0.45349, 6.0]), np.array([-1.0, 0.0, 6.0]), 0.08, None)

    assert len({end for edge in grid.edges for end in edge}) == 3
