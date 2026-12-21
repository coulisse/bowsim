import numpy as np

from bowsim.core_em.world_gain import bearing_deg, gain_map


def test_bearing_known_routes():
    # London to New York: initial great-circle bearing about 288 degrees.
    assert abs(float(bearing_deg(51.5, -0.12, np.array(40.7), np.array(-74.0))) - 288.3) < 0.5
    assert abs(float(bearing_deg(0, 0, np.array(0.0), np.array(30.0))) - 90) < 1e-9
    assert abs(float(bearing_deg(0, 0, np.array(10.0), np.array(0.0)))) < 1e-9


def _pattern(peak_az: float) -> np.ndarray:
    rows = [(az, el, 0, 0, 10 * np.cos(np.radians(az - peak_az)) - el / 10)
            for az in range(0, 360, 5) for el in range(0, 91, 5)]
    return np.array(rows, dtype=float)


def test_gain_is_highest_towards_the_lobe():
    lons, lats, gain = gain_map(_pattern(90.0), 0.0, 0.0, 10.0, step_deg=5.0)
    east = gain[lats == 0][0][lons == 30][0]
    west = gain[lats == 0][0][lons == -30][0]
    assert east > 8.5 and west < -8.5
    assert np.isfinite(gain).all()
