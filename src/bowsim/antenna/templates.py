"""Parametric antenna templates (FR-08.3), shared by the editor and the future Advisor.

Each template builds an Antenna whose feedpoint sits at ``(x, y, z)``. ``azimuth_deg`` is the
compass direction (clockwise from true North) of the main element. Default lengths are
textbook starting points, not tuned values.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from math import cos, radians, sin, sqrt

import numpy as np

from bowsim.schema.models import Antenna, Conductor, Counterpoise, Feed, Node, Transformer


@dataclass(frozen=True)
class Param:
    default: float
    low: float
    high: float
    unit: str


@dataclass(frozen=True)
class Template:
    name: str
    params: dict[str, Param]
    build: Callable[[np.ndarray, dict[str, float]], Antenna]


def _dir(azimuth_deg: float, down_deg: float = 0.0) -> np.ndarray:
    az, d = radians(azimuth_deg), radians(down_deg)
    return np.array([sin(az) * cos(d), cos(az) * cos(d), -sin(d)])


def _antenna(family: str, points: dict[str, np.ndarray], wires: list[tuple[str, str, str]], feed: str,
             position: float = 0.0, ratio: float = 1.0, counterpoise: str = "coax_shield",
             tension: float | None = 40.0, diameter: float = 2.0, material: str = "copper") -> Antenna:
    transformer = Transformer(type="none") if ratio == 1.0 else Transformer(type="unun", ratio=ratio)
    return Antenna(
        family=family,
        nodes=[Node(id=k, xyz=tuple(float(round(v, 4)) for v in p)) for k, p in points.items()],
        conductors=[Conductor(id=i, **{"from": a}, to=b, tension_n=tension, diameter_mm=diameter,
                              material=material) for i, a, b in wires],
        feed=Feed(conductor_id=feed, position_norm=position, transformer=transformer,
                  counterpoise=Counterpoise(type=counterpoise)),
    )


def _dipole(o, p, down=0.0, family="dipole"):
    half = p["length_m"] / 2
    points = {"feed": o, "a": o + half * _dir(p["azimuth_deg"], down),
              "b": o + half * _dir(p["azimuth_deg"] + 180, down)}
    return _antenna(family, points, [("left", "feed", "b"), ("right", "feed", "a")], "right")


def _inverted_v(o, p):
    return _dipole(o, p, p["droop_deg"], "dipole_inv_v")


def _fan(o, p):
    points, wires = {"feed": o}, []
    for i, length in enumerate((p["length_1_m"], p["length_2_m"]), 1):
        droop = p["droop_deg"] + (i - 1) * p["spread_deg"]
        for side, az in (("right", 0), ("left", 180)):
            points[f"{side}{i}"] = o + length / 2 * _dir(p["azimuth_deg"] + az, droop)
            wires.append((f"{side}{i}", "feed", f"{side}{i}"))
    return _antenna("fan_dipole", points, wires, "right1")


def _efhw(o, p):
    points = {"feed": o, "end": o + p["length_m"] * _dir(p["azimuth_deg"], p["droop_deg"])}
    return _antenna("efhw", points, [("w1", "feed", "end")], "w1", ratio=p["ratio"])


def _ocf(o, p):
    short = p["length_m"] * p["feed_fraction"]
    points = {"feed": o, "a": o + (p["length_m"] - short) * _dir(p["azimuth_deg"]),
              "b": o + short * _dir(p["azimuth_deg"] + 180)}
    return _antenna("ocf_windom", points, [("short", "feed", "b"), ("long", "feed", "a")], "long", ratio=p["ratio"])


def _random_wire(o, p):
    points = {"feed": o, "end": o + p["length_m"] * _dir(p["azimuth_deg"], p["droop_deg"])}
    return _antenna("random_wire", points, [("w1", "feed", "end")], "w1", ratio=p["ratio"])


def _delta_loop(o, p):
    # Equilateral triangle in a vertical plane, apex up, fed at the middle of the bottom side.
    side = p["perimeter_m"] / 3
    u, up = _dir(p["azimuth_deg"]), np.array([0.0, 0.0, side * sqrt(3) / 2])
    points = {"feed": o, "a": o + side / 2 * u, "b": o - side / 2 * u, "top": o + up}
    wires = [("bottom_right", "feed", "a"), ("right", "a", "top"), ("left", "top", "b"), ("bottom_left", "b", "feed")]
    return _antenna("delta_loop", points, wires, "bottom_right")


def _horizontal_loop(o, p):
    side = p["perimeter_m"] / 4
    u, v = _dir(p["azimuth_deg"]), _dir(p["azimuth_deg"] + 90)
    points = {"feed": o, "a": o + side * u, "b": o + side * (u + v), "c": o + side * v}
    wires = [("s1", "feed", "a"), ("s2", "a", "b"), ("s3", "b", "c"), ("s4", "c", "feed")]
    return _antenna("horizontal_loop", points, wires, "s1")


def _vertical(o, p):
    points = {"feed": o, "top": o + np.array([0.0, 0.0, p["height_m"]])}
    wires = [("radiator", "feed", "top")]
    n = round(p["radials"])
    for i in range(n):
        points[f"r{i + 1}"] = o + p["radial_length_m"] * _dir(p["azimuth_deg"] + i * 360 / n, p["radial_droop_deg"])
        wires.append((f"radial{i + 1}", "feed", f"r{i + 1}"))
    return _antenna("vertical_radials", points, wires, "radiator", counterpoise="wires",
                    tension=None, diameter=25.0, material="aluminium")


def _yagi(o, p):
    u, across = _dir(p["azimuth_deg"]), _dir(p["azimuth_deg"] + 90)  # u: forward
    points, wires = {}, []
    elements = [("driven", 0.0, p["driven_m"]), ("reflector", -p["reflector_spacing_m"], p["reflector_m"])]
    if round(p["elements"]) == 3:
        elements.append(("director", p["director_spacing_m"], p["director_m"]))
    for name, offset, length in elements:
        centre = o + offset * u
        points[f"{name}_c"] = centre
        for side, sign in (("a", 1), ("b", -1)):
            points[f"{name}_{side}"] = centre + sign * length / 2 * across
            wires.append((f"{name}_{side}", f"{name}_c", f"{name}_{side}"))
    return _antenna("directional", points, wires, "driven_a", tension=None, diameter=20.0, material="aluminium")


_AZ = Param(90.0, 0.0, 360.0, "deg")


def _t(name, build, **params):
    return Template(name, {"azimuth_deg": _AZ, **{k: Param(*v) for k, v in params.items()}}, build)


TEMPLATES: dict[str, Template] = {
    t.name: t
    for t in (
        _t("dipole", _dipole, length_m=(20.2, 3, 160, "m")),
        _t("dipole_inv_v", _inverted_v, length_m=(20.0, 3, 160, "m"), droop_deg=(30, 0, 60, "deg")),
        _t("fan_dipole", _fan, length_1_m=(20.0, 3, 160, "m"), length_2_m=(10.1, 3, 160, "m"),
           droop_deg=(20, 0, 45, "deg"), spread_deg=(15, 5, 30, "deg")),
        _t("efhw", _efhw, length_m=(20.4, 4, 90, "m"), droop_deg=(10, -60, 60, "deg"), ratio=(49, 16, 81, ":1")),
        _t("ocf_windom", _ocf, length_m=(40.8, 8, 90, "m"), feed_fraction=(0.33, 0.1, 0.45, ""),
           ratio=(4, 1, 9, ":1")),
        _t("random_wire", _random_wire, length_m=(16.2, 3, 80, "m"), droop_deg=(0, -60, 60, "deg"),
           ratio=(9, 1, 9, ":1")),
        _t("delta_loop", _delta_loop, perimeter_m=(21.5, 8, 170, "m")),
        _t("horizontal_loop", _horizontal_loop, perimeter_m=(42.5, 8, 170, "m")),
        _t("vertical_radials", _vertical, height_m=(5.1, 1, 30, "m"), radials=(4, 2, 16, ""),
           radial_length_m=(5.2, 1, 40, "m"), radial_droop_deg=(0, 0, 60, "deg")),
        _t("directional", _yagi, elements=(3, 2, 3, ""), driven_m=(10.1, 3, 45, "m"),
           reflector_m=(10.6, 3, 45, "m"), director_m=(9.6, 3, 45, "m"),
           reflector_spacing_m=(3.1, 0.5, 12, "m"), director_spacing_m=(2.6, 0.5, 12, "m")),
    )
}


def build(name: str, position: tuple[float, float, float] = (0.0, 0.0, 10.0), **values: float) -> Antenna:
    """Instantiate a template, rejecting unknown parameters and values outside the limits."""
    template = TEMPLATES[name]
    unknown = set(values) - set(template.params)
    if unknown:
        raise ValueError(f"template '{name}' has no parameter(s) {sorted(unknown)}")
    full = {k: values.get(k, p.default) for k, p in template.params.items()}
    for key, value in full.items():
        p = template.params[key]
        if not p.low <= value <= p.high:
            raise ValueError(f"{name}.{key} = {value} is outside {p.low}..{p.high} {p.unit}")
    return template.build(np.array(position, float), full)
