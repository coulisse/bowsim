import numpy as np
import pytest

from bowsim.antenna import templates
from bowsim.core_em.deck import read_deck, write_deck
from bowsim.core_em.geometry import close_pairs, segment_distance
from bowsim.core_em.loads import insulation_inductance, load_impedance
from bowsim.core_em.mesher import mesh, wavelength
from bowsim.core_em.validator import check_model, check_project
from bowsim.schema.models import Box, Coax, LumpedLoad, Project, ProjectMeta, RfStation


def _p(*v):
    return np.array(v, float)


def test_segment_distance():
    assert segment_distance(_p(0, 0, 0), _p(1, 0, 0), _p(0, 1, 0), _p(1, 1, 0)) == pytest.approx(1)
    assert segment_distance(_p(0, 0, 0), _p(2, 0, 0), _p(1, -1, 0), _p(1, 1, 0)) == pytest.approx(0)
    assert segment_distance(_p(0, 0, 0), _p(1, 0, 0), _p(3, 0, 0), _p(4, 0, 0)) == pytest.approx(2)


def test_crossing_wires_detected():
    starts, ends = np.array([[0.0, 0, 0], [1, -1, 0]]), np.array([[2.0, 0, 0], [1, 1, 0]])
    nodes = np.array([[0, 1], [2, 3]])
    assert len(close_pairs(starts, ends, np.array([0.001, 0.001]), nodes, 3.0)) == 1


def test_coil_and_trap_impedance():
    coil = LumpedLoad(id="c", type="coil", conductor_id="w", position_norm=0.5, l_uh=34, q_factor=180)
    z = load_impedance(coil, 3.6)
    assert z.imag == pytest.approx(2 * np.pi * 3.6e6 * 34e-6) and z.real == pytest.approx(z.imag / 180)
    trap = LumpedLoad(id="t", type="trap", conductor_id="w", position_norm=0.5, l_uh=8, q_factor=200, c_pf=60)
    f0 = 1 / (2 * np.pi * np.sqrt(8e-6 * 60e-12)) / 1e6
    assert abs(load_impedance(trap, f0)) > 50 * abs(load_impedance(trap, f0 / 2))


def test_insulation_inductance():
    assert insulation_inductance(0.001, 0.001, 1.0) == 0
    assert insulation_inductance(0.00075, 0.0005, 3.0) == pytest.approx(2e-7 * (2 / 3) * np.log(1.25 / 0.75))


@pytest.mark.parametrize("name", sorted(templates.TEMPLATES))
@pytest.mark.parametrize("f", [7.1, 28.5])
def test_every_template_meshes_without_errors(name, f):
    antenna = templates.build(name, (0, 0, 15))
    station = RfStation(coax=Coax(type="RG-213", path_xyz=[(1, 1, 1), (0.5, 0.5, 14)]))
    project = Project(project_meta=ProjectMeta(name=name), antenna=antenna, rf_station=station)
    model = mesh(project, f, "balanced")
    errors = [i.message for i in check_model(model, f) if i.level == "error"]
    assert not errors


@pytest.mark.parametrize("preset", ["draft", "balanced"])
def test_building_grid_meets_only_at_nodes(project, preset):
    model = mesh(project, 14.1, preset)
    assert any(i["id"] == "home_main" for i in model.included)
    collisions = [i for i in check_model(model, 14.1) if i.code == "collision"]
    assert not collisions, collisions


def test_included_and_excluded_objects(project):
    model = mesh(project, 14.1, "draft")
    assert [i["id"] for i in model.included] == ["home_main"]
    assert {i["id"] for i in model.excluded} == {"home_main/roof", "tree_1"}
    project.environment.obstacles[0].trunk_sigma_s_m = 0.1
    project.environment.obstacles[0].base_xyz = (40, 8, 0)
    far = mesh(project, 28.5, "balanced")
    assert "tree_1" in {i["id"] for i in far.excluded}


def test_segment_length_follows_preset(project):
    for preset, div in (("draft", 10), ("high_accuracy", 25)):
        for w in mesh(project, 14.1, preset, objects=False).wires:
            length = np.linalg.norm(np.subtract(w.end, w.start)) / w.segments
            assert length <= wavelength(14.1) / div * 1.0001


def test_choke_and_balun_on_shield(project):
    model = mesh(project, 14.1, "balanced")
    labels = {l.label: model.wires[l.wire].role for l in model.loads if l.kind == 4}
    assert labels["choke:0"] == labels["balun_cm"] == "shield"
    assert labels["load:coil_80m"] == "antenna" and labels["ground_rod"] == "ground"


def test_no_objects_gives_identical_decks(project):
    project.environment.buildings = []
    project.environment.obstacles = []
    ground = project.environment.ground_type
    assert write_deck(mesh(project, 14.1, objects=True), 14.1, ground) == \
        write_deck(mesh(project, 14.1, objects=False), 14.1, ground)


def test_validation_of_constraints(project):
    project.constraints.forbidden_boxes_3d = [Box(id="nofly", min_xyz=(10, 0, 5), max_xyz=(15, 8, 15))]
    project.constraints.anchors[0].allow_feedpoint = False
    codes = {i.code for i in check_project(project, 14.1, "draft")}
    assert {"forbidden", "feed_anchor"} <= codes


def test_wire_below_ground_is_an_error(project):
    project.antenna.nodes[2].xyz = (24, 14, -1)
    assert any(i.code == "ground" and i.level == "error" for i in check_project(project, 14.1, "draft"))


def test_deck_import_round_trip(project):
    project.rf_station.coax = None
    model = mesh(project, 14.1, objects=False)
    antenna, f, warnings = read_deck(write_deck(model, 14.1, project.environment.ground_type))
    assert f == pytest.approx(14.1) and len(antenna.conductors) == len(model.wires)
    assert any("LD card" in w for w in warnings)
    ends = {n.id: n.xyz for n in antenna.nodes}
    assert ends[antenna.conductors[0].from_] == pytest.approx(model.wires[0].start, abs=1e-5)


@pytest.mark.parametrize("preset", ["draft", "balanced", "high_accuracy"])
@pytest.mark.parametrize("f", [1.85, 3.6, 7.1, 14.1, 21.2, 28.5])
def test_example_project_is_valid(project, preset, f):
    errors = [i.message for i in check_project(project, f, preset) if i.level == "error"]
    assert not errors


def test_radials_are_raised_and_reported(project):
    from bowsim.schema.models import Radial

    project.rf_station.coax.path_xyz[0] = (-3, -3, 1.5)
    project.rf_station.ground_system.radials = [Radial(length_m=5, azimuth_deg=a) for a in (90, 180, 270)]
    model = mesh(project, 14.1, "balanced")
    radials = [w for w in model.wires if w.source.startswith("radial")]
    assert len(radials) == 3 and all(w.start[2] >= 0.001 * wavelength(14.1) for w in radials)
    assert any("raised" in w for w in model.warnings)


def test_source_without_return_path_is_rejected():
    project = Project(project_meta=ProjectMeta(name="x"), antenna=templates.build("efhw", (0, 0, 15)))
    assert any(i.code == "no_return" for i in check_project(project, 14.1, "balanced"))


def _reference_collides(a, b, radius, taken, factor=3.0):
    """The plain Python test the compiled one replaces."""
    import numpy as np

    from bowsim.core_em.geometry import segment_distance

    for c, d, other in taken:
        limit = factor * max(radius, other)
        if np.any(np.minimum(a, b) > np.maximum(c, d) + limit) or np.any(np.minimum(c, d) > np.maximum(a, b) + limit):
            continue
        shared = [(p, q, s, t) for p, q in ((a, b), (b, a)) for s, t in ((c, d), (d, c)) if np.allclose(p, s, atol=2e-3)]
        if shared:
            p, q, s, t = shared[0]
            if (q - p) @ (t - s) > np.cos(np.radians(15)) * np.linalg.norm(q - p) * np.linalg.norm(t - s):
                return True
        elif segment_distance(a, b, c, d) < limit:
            return True
    return False


def test_the_compiled_edge_collision_test_agrees_with_the_python_one():
    import numpy as np

    from bowsim.core_em.mesher import _collides, _Edges

    rng = np.random.default_rng(3)
    grid = rng.integers(0, 6, size=(60, 2, 3)).astype(float) * 0.5  # points on a grid, so that edges meet at nodes
    taken = _Edges()
    plain = []
    for c, d in grid[:40]:
        if np.allclose(c, d):
            continue
        taken.append((c, d, 0.02))
        plain.append((c, d, 0.02))
    checked = hits = 0
    for a, b in grid[40:]:
        if np.allclose(a, b):
            continue
        for factor in (1.0, 3.0):
            expected = _reference_collides(a, b, 0.02, plain, factor)
            assert _collides(a, b, 0.02, taken, factor) == expected
            checked += 1
            hits += expected
    assert checked > 20 and 0 < hits < checked  # both outcomes were exercised
