"""Terrain propagation checks: UTD against theory, flat ground against NEC (spec 3.6), continuity."""

import numpy as np
import pytest

from bowsim.antenna import templates
from bowsim.core_em.deck import PatternGrid, write_deck
from bowsim.core_em.engine import Nec2ppEngine
from bowsim.core_em.mesher import mesh
from bowsim.schema.models import Coax, Ground, Project, ProjectMeta, RfStation
from bowsim.terrain_gis import farfield
from bowsim.terrain_gis.diffraction import coefficient

ELEVATIONS = np.arange(0.0, 90.01, 1.0)


def flat(_azimuth):
    return np.linspace(-5000, 5000, 101), np.zeros(101)


def test_utd_is_half_the_incident_field_on_the_shadow_boundary():
    incidence, length, k = np.radians(60), 200.0, 2 * np.pi / 20
    boundary = np.pi + incidence
    for side, expected in ((-1e-6, -0.5), (1e-6, 0.5)):
        hard, soft = coefficient(np.array([boundary + side]), incidence, 2.0, k, length, None)
        for d in (hard[0], soft[0]):
            assert d / np.sqrt(length) == pytest.approx(expected, abs=0.05)


def test_pattern_is_continuous_across_shadow_and_reflection_boundaries():
    """A vertical dipole-like element behind a hill: no jumps where rays appear or vanish."""
    ends = np.array([[[0.0, 0, 9.5], [0.0, 0, 10.5]]])
    hill = (np.array([-3000.0, 100, 300, 500, 3000]), np.array([0.0, 0, 40, 40, 40]))
    elevations = np.arange(1.0, 30.0, 0.05)
    out = farfield.pattern(ends, np.array([1 + 0j]), 1.0, 14.0, 13.0, 0.005, np.array([0.0]), elevations,
                           lambda _: hill)
    gain = out[:, 4]
    strong = np.maximum(gain[:-1], gain[1:]) > gain.max() - 10  # steep sides of nulls excluded
    assert np.abs(np.diff(gain))[strong].max() < 1.0
    # Geometrical shadow of the crest (seen at 5.7 degrees): at least the 6 dB of the shadow boundary
    # below what the same current would radiate in free space.
    k = 2 * np.pi * 14e6 / farfield.C0
    free_space = 10 * np.log10(k**2 * farfield.ETA / (8 * np.pi))
    assert np.all(gain[elevations < 4] < free_space - 6)


def test_collinear_profile_points_change_nothing():
    ends = np.array([[[0.0, -5, 10], [0.0, 5, 10]]])
    args = (ends, np.array([1 + 0j]), 1.0, 14.0, 13.0, 0.005, np.array([0.0, 90.0]), ELEVATIONS)
    two = farfield.pattern(*args, lambda _: (np.array([-10.0, 10.0]), np.zeros(2)))
    many = farfield.pattern(*args, flat)
    assert np.allclose(two[:, 4], many[:, 4], atol=1e-6)


def test_profile_simplification_keeps_the_shape():
    d = np.linspace(0, 1000, 101)
    h = np.where(d < 500, 0.0, (d - 500) * 0.1)
    xs, hs = farfield.simplify(d, h, 1.0)
    assert list(xs) == [0, 500, 1000] and list(hs) == [0, 0, 50]


@pytest.mark.nec
@pytest.mark.parametrize("name,f", [("dipole", 14.1), ("dipole", 28.5), ("vertical_radials", 14.1),
                                    ("delta_loop", 21.2)])
def test_flat_terrain_matches_nec_radiation_pattern(name, f):
    """Specification 3.6: within 0.5 dB above 3 degrees of elevation, away from nulls."""
    ground = Ground()
    project = Project(project_meta=ProjectMeta(name=name), antenna=templates.build(name, (0, 0, 10)),
                      rf_station=RfStation(coax=Coax(path_xyz=[(2, 2, 1), (0, 0, 9)])))
    model = mesh(project, f, "balanced")
    nec = Nec2ppEngine().run(write_deck(model, f, ground, PatternGrid(5)))
    starts, ends, *_ = model.segment_arrays()
    elevations = 90 - np.unique(nec.pattern[:, 0])
    azimuths = np.arange(0.0, 360, 15)
    mine = farfield.pattern(np.stack((starts, ends), axis=1), nec.currents, nec.input_power_w, f, ground.eps_r,
                            ground.sigma_s_m, azimuths, elevations, flat)
    reference = {((90 - phi) % 360, 90 - theta): total for theta, phi, _, _, total in nec.pattern}
    peak = max(reference.values())
    errors = [abs(total - reference[(az, el)]) for az, el, _, _, total in mine
              if el > 3 and reference[(az, el)] > peak - 15]
    assert len(errors) > 100
    assert max(errors) < 0.5


def write_dem(path, lat, lon, height):
    """Synthetic GeoTIFF of 0.2 x 0.2 degrees; ``height(east_m, north_m)`` in metres."""
    import rasterio
    from rasterio.transform import from_origin

    from bowsim.terrain_gis.enu import to_enu

    step = 0.0005
    lats = lat + 0.1 - step * (np.arange(400) + 0.5)
    lons = lon - 0.1 + step * (np.arange(400) + 0.5)
    la, lo = np.meshgrid(lats, lons, indexing="ij")
    x, y = to_enu(lat, lon, la, lo)
    with rasterio.open(path, "w", driver="GTiff", height=400, width=400, count=1, dtype="float32",
                       crs="EPSG:4326", transform=from_origin(lon - 0.1, lat + 0.1, step, step)) as out:
        out.write((200 + height(x, y)).astype("float32"), 1)


def test_dem_sampling(tmp_path):
    from bowsim.terrain_gis.dem import Dem

    write_dem(tmp_path / "t.tif", 45.0, 7.0, lambda x, y: np.where(x > 500, 80.0, 0.0))
    dem = Dem(tmp_path / "t.tif", 45.0, 7.0)
    assert dem.ground_alt == pytest.approx(200)
    assert dem.height(1000, 0) == pytest.approx(80) and dem.height(-1000, 0) == pytest.approx(0)
    d, h = dem.profile(90, 2000)
    assert h[d > 700].min() == pytest.approx(80) and np.all(h[d < 300] == 0)


def test_building_is_added_to_the_profile():
    from bowsim.schema.models import Building
    from bowsim.terrain_gis.scenario import add_buildings

    b = Building(id="b", footprint_xy=[(100, -5), (120, -5), (120, 5), (100, 5)], eave_height_m=12)
    d, h = add_buildings(np.array([-500.0, 500]), np.zeros(2), 90.0, [b])
    assert np.interp(110, d, h) == 12 and np.interp(90, d, h) == 0
    d, h = add_buildings(np.array([-500.0, 500]), np.zeros(2), 0.0, [b])
    assert np.all(h == 0)


@pytest.mark.nec
def test_simulation_over_a_hill_differs_only_towards_the_hill(tmp_path):
    from bowsim.core_em.simulate import simulate_frequency
    from bowsim.schema.models import Origin

    write_dem(tmp_path / "hill.tif", 45.0, 7.0, lambda x, y: np.clip(x - 300, 0, 100))  # rises to the East
    project = Project(project_meta=ProjectMeta(name="h", origin_wgs84=Origin(lat=45, lon=7)),
                      antenna=templates.build("vertical_radials", (0, 0, 5)),
                      rf_station=RfStation(coax=Coax(path_xyz=[(2, 2, 1), (0, 0, 4)])))
    project.environment.dem_geotiff_path = str(tmp_path / "hill.tif")
    result = simulate_frequency(project, 14.1, "balanced", Nec2ppEngine(), convergence=False)
    assert result.full.flat_pattern is not None and result.reference.flat_pattern is None
    low = result.difference[result.difference[:, 1] == 5]
    east, west = (low[low[:, 0] == a][0, 4] for a in (90, 270))
    assert east < west - 3  # the hill shields the East at low elevation
    fine = simulate_frequency(project, 14.1, "high_accuracy", Nec2ppEngine(), convergence=False)
    assert set(np.diff(np.unique(fine.full.pattern[:, 0]))) == {5.0} and len(fine.difference) == len(fine.full.pattern)
    flat = simulate_frequency(project, 14.1, "draft", Nec2ppEngine(), convergence=False)
    assert flat.full.flat_pattern is None and any("draft" in w for w in flat.full.warnings)


def test_reference_is_interpolated_onto_the_terrain_azimuths():
    from bowsim.core_em.simulate import align

    reference = np.array([[a, 10.0, -999, 0.0, 0.0 if a == 4 else 10.0] for a in (0.0, 2.0, 4.0, 6.0)])
    full = np.array([[5.0, 10.0, 0, 0, 0]])
    out = align(reference, full)
    assert out[0, 4] == pytest.approx(10 * np.log10((1 + 10) / 2)) and out[0, 2] == -999
