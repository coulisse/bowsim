import json
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from bowsim.antenna import mechanics, templates
from bowsim.schema.catalogues import CABLES, band_frequencies
from bowsim.schema.models import Conductor, Project, load_project


def test_project_round_trip(project, tmp_path):
    project.save(tmp_path / "p.json")
    assert load_project(tmp_path / "p.json") == project


def test_migration_and_unknown_version(project, tmp_path):
    data = json.loads(project.model_dump_json(by_alias=True))
    data["schema_version"] = "0.9"
    data["project_meta"]["preset"] = data["project_meta"].pop("quality_preset")
    path = tmp_path / "old.json"
    path.write_text(json.dumps(data))
    assert load_project(path).project_meta.quality_preset == "balanced"
    data["schema_version"] = "9.9"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="unsupported schema_version"):
        load_project(path)


def test_bad_reference_rejected(project):
    data = project.antenna.model_dump(by_alias=True)
    data["conductors"][0]["to"] = "nowhere"
    with pytest.raises(ValidationError, match="unknown node"):
        type(project.antenna).model_validate(data)


@pytest.mark.parametrize("name", sorted(CABLES))
def test_cable_fit_reproduces_source_points(name):
    cable = CABLES[name]
    k1, k2 = cable.k1_k2()
    assert cable.source and k1 >= 0 and k2 >= 0
    for f, loss in cable.points:
        error = (k1 * f**0.5 + k2 * f) / loss - 1
        if abs(error) > 0.05:  # a poor fit is allowed only if the user is told
            assert any("differs from the source data" in w for w in cable.fit_warnings(f))


def test_band_frequencies():
    assert band_frequencies(20, "draft") == [14.0, 14.175, 14.35]
    assert len(band_frequencies(20, "high_accuracy")) == 11


def test_cut_length_exceeds_span_and_matches_parabola():
    wire = Conductor(id="w", **{"from": "a"}, to="b", diameter_mm=2.0, tension_n=40.0)
    a, b = np.array([0.0, 0, 10]), np.array([20.0, 0, 10])
    weight = 8960 * np.pi * 0.001**2 * mechanics.G
    assert mechanics.sag(wire, a, b) == pytest.approx(weight * 400 / 320)
    assert mechanics.cut_length(wire, a, b) > 20.0


def test_anchor_overload_is_reported(project):
    project.constraints.anchors[1].max_load_kg = 0.1
    result = mechanics.analyse(project)
    assert any("anc_tree_1" in w and "exceeds" in w for w in result.warnings)


def test_template_limits():
    with pytest.raises(ValueError, match="outside"):
        templates.build("efhw", length_m=500)
    with pytest.raises(ValueError, match="no parameter"):
        templates.build("dipole", height=3)


def test_specification_example_is_accepted():
    text = (Path(__file__).parents[1] / "bowsim.md").read_text(encoding="utf-8")
    Project.model_validate_json(text.split("```json")[1].split("```")[0])


def test_maidenhead_locator():
    from bowsim.schema.locator import from_latlon, to_latlon
    from bowsim.schema.models import Origin

    assert to_latlon("JJ00aa") == pytest.approx((1 / 48, 1 / 24), abs=1e-6)  # stored with 6 decimals
    assert to_latlon("jj00") == (0.5, 1.0)
    for text in ("AA00aa", "JJ00aa", "IO91wm", "RR99xx"):
        assert from_latlon(*to_latlon(text)) == text
    origin = Origin(locator="io91WM", alt_m=10)
    assert (origin.lat, origin.lon) == to_latlon("IO91wm")
    for bad in ("JJ0", "ZZ00", "JJ00zz", ""):
        with pytest.raises(ValueError, match="Maidenhead"):
            to_latlon(bad)
