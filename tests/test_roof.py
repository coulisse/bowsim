import numpy as np
import pytest

from bowsim.core_em.mesher import mesh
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
