import pytest

from bowsim.core_em.mesher import mesh
from bowsim.core_em.validator import check_model
from bowsim.schema.models import Project


def make(gap: float) -> Project:
    """A vertical wire ``gap`` metres outside a brick wall."""
    return Project.model_validate({
        "project_meta": {"name": "t", "quality_preset": "balanced"},
        "environment": {"buildings": [{"id": "house", "footprint_xy": [[0, 0], [8, 0], [8, 8], [0, 8]],
                                       "eave_height_m": 6}]},
        "antenna": {"nodes": [{"id": "a", "xyz": [-gap, 4, 1]}, {"id": "b", "xyz": [-gap, 4, 11]}],
                    "conductors": [{"id": "w", "from": "a", "to": "b", "diameter_mm": 2}],
                    "feed": {"conductor_id": "w", "position_norm": 0.5}},
    })


def errors(model) -> list[str]:
    return [i.message for i in check_model(model, 7.1) if i.level == "error"]


def house(model) -> list:
    return [w for w in model.wires if w.role == "house"]


@pytest.mark.parametrize("gap", [0.6, 0.3, 0.1])
def test_wire_close_to_a_wall_thins_the_grid_there(gap):
    model = mesh(make(gap), 7.1)
    assert not errors(model)
    assert len(house(model)) == len(house(mesh(make(3.0), 7.1)))
    assert min(w.radius for w in house(model)) <= gap / 3
    assert any("thinned" in text for text in model.assumptions)


def test_wire_on_the_wall_opens_the_grid():
    model = mesh(make(0.005), 7.1)
    assert not errors(model)
    assert len(house(model)) < len(house(mesh(make(3.0), 7.1)))


def test_wire_away_from_the_wall_leaves_the_grid_alone():
    model = mesh(make(3.0), 7.1)
    assert len({round(w.radius, 6) for w in house(model)}) == 1
