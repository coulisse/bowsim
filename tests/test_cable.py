"""The cable leaves the wall nearest the shack and runs outdoors, round the buildings."""

import itertools

import numpy as np
from test_advisor import site

from bowsim.advisor import cable, search
from bowsim.schema.models import Building

HOUSE = [(0.0, 0.0), (10.0, 0.0), (10.0, 6.0), (0.0, 6.0)]


def house_project():
    project = site()
    project.environment.buildings = [Building(id="house", is_host=True, footprint_xy=HOUSE, eave_height_m=6.0)]
    project.rf_station.shack_xyz = (8.0, 1.0, 1.5)  # a metre from the south wall
    return project


def plan(coax):
    return [np.array(p) for p in coax.path_xyz]


def test_the_cable_leaves_by_the_wall_nearest_the_shack():
    coax = search.cable_to(house_project(), np.array([30.0, -20.0, 5.0]))
    first = plan(coax)[1]
    assert np.allclose(first, [8.0, -cable.CLEARANCE_M, 1.5])  # straight out of the south wall, level


def test_the_cable_goes_round_the_house_not_through_it():
    project = house_project()
    coax = search.cable_to(project, np.array([5.0, 15.0, 5.0]))  # the antenna is behind the house
    points = plan(coax)
    footprint = np.array(HOUSE)
    for a, b in itertools.pairwise(points[1:-1]):  # the first leg is the one through the wall
        assert not cable._Walls([footprint]).blocked(a[:2], np.array([b[:2]]))[0]
    assert any(p[0] > 10 or p[0] < 0 for p in points)  # it passes a corner
    assert np.allclose(points[-1], [5.0, 15.0, 5.0])


def test_an_antenna_on_the_roof_is_reached_up_the_outside_of_the_wall():
    coax = search.cable_to(house_project(), np.array([5.0, 3.0, 8.0]))
    points = plan(coax)
    climb = points[-3]
    assert not cable.inside(climb[:2], np.array(HOUSE)) and climb[2] == 1.5
    assert np.allclose(points[-2][:2], climb[:2]) and points[-2][2] == 8.0  # straight up the wall, then across


def test_a_vertical_arrives_from_the_last_bend_of_the_outdoor_route():
    project = house_project()
    position = np.array([5.0, 15.0, 4.3])
    values = {"radials": 4.0, "azimuth_deg": 0.0, "cable_side_m": 3.0}
    points = plan(search.route(project, values, position))
    arrival = points[-2][:2] - position[:2]
    assert np.linalg.norm(arrival) > 2.9 and points[-2][2] == 4.3  # level, 3 m out
    assert not cable.inside(points[-3][:2], np.array(HOUSE))


def test_without_buildings_the_route_is_unchanged():
    project = site()
    project.rf_station.shack_xyz = (10.0, 0.0, 1.5)
    waypoints, end = cable.outside_route(project, np.array([0.0, 0.0]))
    assert waypoints == [] and np.allclose(end, [0.0, 0.0])


def test_a_street_of_buildings_does_not_slow_the_route_down():
    import time

    project = house_project()
    for i in range(60):  # a built-up station: many small houses
        x, y = 20.0 + 9 * (i % 10), -30.0 + 9 * (i // 10)
        project.environment.buildings.append(Building(
            id=f"h{i}", footprint_xy=[(x, y), (x + 6, y), (x + 6, y + 6), (x, y + 6)], eave_height_m=5.0))
    start = time.monotonic()
    coax = search.cable_to(project, np.array([55.0, 5.0, 6.0]))
    assert time.monotonic() - start < 1.0
    points = plan(coax)
    walls = cable._Walls([np.array(b.footprint_xy, float) for b in project.environment.buildings])
    for a, b in itertools.pairwise(points[1:-2]):  # the stretches at the height of the shack
        assert not walls.blocked(a[:2], b[None, :2])[0]
