"""Parametric antenna templates (FR-08.3), shared by the editor and the future Advisor.

Each template builds an Antenna whose feedpoint sits at ``(x, y, z)``. ``azimuth_deg`` is the
compass direction (clockwise from true North) of the main element. Default lengths are
textbook starting points, not tuned values.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from math import cos, log10, radians, sin, sqrt

import numpy as np

from bowsim.schema.catalogues import BANDS
from bowsim.schema.models import (
    Antenna,
    Conductor,
    Counterpoise,
    Feed,
    LumpedLoad,
    MatchingLine,
    Node,
    Transformer,
)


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
             tension: float | None = 40.0, diameter: float = 2.0, material: str = "copper",
             matching_line: MatchingLine | None = None, loads: list[LumpedLoad] | None = None) -> Antenna:
    transformer = Transformer(type="none") if ratio == 1.0 else Transformer(type="unun", ratio=ratio)
    return Antenna(
        family=family,
        nodes=[Node(id=k, xyz=tuple(float(round(v, 4)) for v in p)) for k, p in points.items()],
        conductors=[Conductor(id=i, **{"from": a}, to=b, tension_n=tension, diameter_mm=diameter,
                              material=material) for i, a, b in wires],
        feed=Feed(conductor_id=feed, position_norm=position, transformer=transformer,
                  counterpoise=Counterpoise(type=counterpoise), matching_line=matching_line),
        lumped_loads=loads or [],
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


def _loop_array(family, o, p, sides, forward, along):
    """Closed loops in vertical planes: a driven loop fed at the middle of its bottom side, and for 2-3 elements a
    reflector (a little larger) and a director (a little smaller) spaced along ``forward``.

    ``along`` is the direction of the bottom wire. Several loops share one mast, so they are rigid and need no sag.
    """
    count = round(p["elements"])
    side0 = p["perimeter_m"] / sides
    elements = [("", 0.0, 1.0)]
    if count >= 2:
        elements.append(("reflector_", -p["spacing_m"], p["reflector_ratio"]))
    if count == 3:
        elements.append(("director_", p["spacing_m"], p["director_ratio"]))
    up = np.array([0.0, 0.0, 1.0])
    points, wires = {}, []
    for prefix, offset, ratio in elements:
        side = side0 * ratio
        centre = o + offset * forward
        points[f"{prefix}feed"] = centre
        points[f"{prefix}a"], points[f"{prefix}b"] = centre + side / 2 * along, centre - side / 2 * along
        if sides == 3:
            points[f"{prefix}top"] = centre + side * sqrt(3) / 2 * up
            path = [f"{prefix}feed", f"{prefix}a", f"{prefix}top", f"{prefix}b"]
        else:
            points[f"{prefix}a2"] = points[f"{prefix}a"] + side * up
            points[f"{prefix}b2"] = points[f"{prefix}b"] + side * up
            path = [f"{prefix}feed", f"{prefix}a", f"{prefix}a2", f"{prefix}b2", f"{prefix}b"]
        names = (["bottom_right", "right", "left", "bottom_left"] if sides == 3
                 else ["bottom_right", "right", "top", "left", "bottom_left"])
        wires += [(prefix + name, a, b) for name, a, b in zip(names, path, [*path[1:], path[0]], strict=True)]
    rigid = count > 1
    return _antenna(family, points, wires, "bottom_right", tension=None if rigid else 40.0,
                    diameter=3.0 if rigid else 2.0)


def _delta_loop(o, p):
    # Triangle in a vertical plane, apex up; the bottom wire runs along the azimuth and the beam is at right angles.
    return _loop_array("delta_loop", o, p, 3, _dir(p["azimuth_deg"] + 90), _dir(p["azimuth_deg"]))


def _quad_loop(o, p):
    # Square loops standing on a corner-free side; the beam fires along the azimuth.
    return _loop_array("quad_loop", o, p, 4, _dir(p["azimuth_deg"]), _dir(p["azimuth_deg"] + 90))


def _horizontal_loop(o, p):
    side = p["perimeter_m"] / 4
    u, v = _dir(p["azimuth_deg"]), _dir(p["azimuth_deg"] + 90)
    points = {"feed": o, "a": o + side * u, "b": o + side * (u + v), "c": o + side * v}
    wires = [("s1", "feed", "a"), ("s2", "a", "b"), ("s3", "b", "c"), ("s4", "c", "feed")]
    return _antenna("horizontal_loop", points, wires, "s1")


def _vertical(o, p, family="vertical_radials"):
    points = {"feed": o, "top": o + np.array([0.0, 0.0, p["height_m"]])}
    wires = [("radiator", "feed", "top")]
    n = round(p["radials"])
    for i in range(n):
        points[f"r{i + 1}"] = o + p["radial_length_m"] * _dir(p["azimuth_deg"] + i * 360 / n, p["radial_droop_deg"])
        wires.append((f"radial{i + 1}", "feed", f"r{i + 1}"))
    return _antenna(family, points, wires, "radiator", counterpoise="wires", ratio=p.get("ratio", 1.0),
                    tension=None, diameter=25.0, material="aluminium")


def _ground_plane(o, p):
    return _vertical(o, p, "ground_plane")


def _vertical_dipole(o, p):
    half = p["length_m"] / 2
    points = {"feed": o, "top": o + [0, 0, half], "bottom": o - [0, 0, half]}
    return _antenna("vertical_dipole", points, [("lower", "feed", "bottom"), ("upper", "feed", "top")], "upper",
                    tension=None, diameter=20.0, material="aluminium")


def _sloper(o, p):
    # A dipole on a slant: the upper end hangs from a support, the lower end is tied off near the ground.
    half = p["length_m"] / 2
    along = _dir(p["azimuth_deg"], -p["slope_deg"])
    points = {"feed": o, "a": o + half * along, "b": o - half * along}
    return _antenna("sloper", points, [("lower", "feed", "b"), ("upper", "feed", "a")], "upper")


def _dipole_v(o, p):
    return _dipole(o, p, -p["rise_deg"], "dipole_v")


def _g5rv(o, p):
    half = p["length_m"] / 2
    points = {"feed": o, "a": o + half * _dir(p["azimuth_deg"]), "b": o + half * _dir(p["azimuth_deg"] + 180)}
    line = MatchingLine(z0_ohm=p["line_z0_ohm"], length_m=p["line_length_m"], velocity_factor=p["line_vf"])
    return _antenna("g5rv", points, [("left", "feed", "b"), ("right", "feed", "a")], "right", matching_line=line)


MAX_FAN = 6


def _multiband_fan(o, p):
    """Several dipoles of different lengths on one feedpoint, fanned out so that they do not touch.

    Each one is resonant on its own band; the others hang open (the usual multi-band fan dipole).
    """
    count = min(max(round(p["elements"]), 3), MAX_FAN)
    points, wires = {"feed": o}, []
    for i in range(1, count + 1):
        droop = p["droop_deg"] + (i - 1) * p["spread_deg"]
        for side, az in (("right", 0), ("left", 180)):
            points[f"{side}{i}"] = o + p[f"length_{i}_m"] / 2 * _dir(p["azimuth_deg"] + az, droop)
            wires.append((f"{side}{i}", "feed", f"{side}{i}"))
    return _antenna("multiband_fan", points, wires, "right1")


def _doublet(o, p):
    """A centre-fed doublet on open-wire (ladder) line, to be matched by a tuner at the shack."""
    half = p["length_m"] / 2
    points = {"feed": o, "a": o + half * _dir(p["azimuth_deg"]), "b": o + half * _dir(p["azimuth_deg"] + 180)}
    line = MatchingLine(z0_ohm=p["line_z0_ohm"], length_m=p["line_length_m"], velocity_factor=p["line_vf"])
    return _antenna("doublet", points, [("left", "feed", "b"), ("right", "feed", "a")], "right", matching_line=line)


def _folded(family, o, p, terminated):
    """A folded dipole in a vertical plane; ``terminated`` opens the top wire at its middle for a resistor (T2FD)."""
    u, up = _dir(p["azimuth_deg"]), np.array([0.0, 0.0, 1.0])
    half, height = p["length_m"] / 2, p["height_m"]
    points = {"feed": o, "bl": o - half * u, "br": o + half * u, "tl": o - half * u + height * up,
              "tr": o + half * u + height * up}
    wires = [("bottom_left", "feed", "bl"), ("bottom_right", "feed", "br"), ("end_left", "bl", "tl"),
             ("end_right", "br", "tr")]
    loads = []
    top = o + height * up
    if terminated:
        points["ml"], points["mr"] = top - 0.05 * u, top + 0.05 * u
        wires += [("top_left", "tl", "ml"), ("top_right", "mr", "tr"), ("termination", "ml", "mr")]
        loads = [LumpedLoad(id="termination_r", type="resistor", conductor_id="termination", position_norm=0.5,
                            r_ohm=p["termination_ohm"])]
    else:
        points["mid"] = top
        wires += [("top_left", "tl", "mid"), ("top_right", "mid", "tr")]
    return _antenna(family, points, wires, "bottom_right", ratio=p["ratio"], tension=None, loads=loads)


def _folded_dipole(o, p):
    return _folded("folded_dipole", o, p, False)


def _t2fd(o, p):
    return _folded("t2fd", o, p, True)


def _end_fed_counterpoise(o, p):
    """A long wire fed at its end against a short counterpoise wire (the W3EDP arrangement), for a tuner."""
    u = _dir(p["azimuth_deg"])
    points = {"feed": o, "end": o + p["length_m"] * _dir(p["azimuth_deg"], p["droop_deg"]),
              "poise": o - p["counterpoise_m"] * u}
    return _antenna("end_fed_counterpoise", points, [("wire", "feed", "end"), ("counterpoise", "feed", "poise")],
                    "wire", counterpoise="none", tension=None)


def cage_equivalent_diameter_mm(wires: int, wire_mm: float, cage_mm: float) -> float:
    """Diameter of the single wire that has the same radius of the field as a cage of ``wires`` parallel wires
    on a circle of diameter ``cage_mm``: r_eq = (n r a^(n-1))^(1/n) (Balanis, Antenna Theory, the equivalent
    radius of a bundle; valid while the cage is small against the wavelength)."""
    r, a = wire_mm / 2, cage_mm / 2
    return 2 * (wires * r * a ** (wires - 1)) ** (1 / wires)


def _cage_dipole(o, p):
    """A dipole made of a cage of wires, modelled as one wire of the equivalent diameter (broader bandwidth)."""
    diameter = cage_equivalent_diameter_mm(round(p["wires"]), p["wire_mm"], p["cage_mm"])
    half = p["length_m"] / 2
    u = _dir(p["azimuth_deg"])
    points = {"feed": o, "a": o + half * u, "b": o - half * u}
    return _antenna("cage_dipole", points, [("left", "feed", "b"), ("right", "feed", "a")], "right",
                    tension=None, diameter=round(diameter, 2))


def _bobtail(o, p):
    """Bobtail curtain: three vertical wires half a wavelength apart, joined at the top by a horizontal wire.

    Only the middle one is fed (at its foot); the outer feet hang free. Radiation is broadside to the plane. The foot
    is a high, inductive impedance, which the published design matches with a tapped coil and a capacitor: here a
    series capacitor and a transformer stand for that network (an approximation of it, not a copy).
    """
    u = _dir(p["azimuth_deg"])
    up = np.array([0.0, 0.0, 1.0])
    h, s = p["height_m"], p["spacing_m"]
    points = {"feed": o, "top": o + h * up, "tip_top_a": o + h * up + s * u, "tip_top_b": o + h * up - s * u,
              "tip_foot_a": o + s * u + p["foot_m"] * up, "tip_foot_b": o - s * u + p["foot_m"] * up}
    wires = [("middle", "feed", "top"), ("beam_a", "top", "tip_top_a"), ("beam_b", "top", "tip_top_b"),
             ("end_a", "tip_top_a", "tip_foot_a"), ("end_b", "tip_top_b", "tip_foot_b")]
    match = LumpedLoad(id="match_c", type="capacitor", conductor_id="middle", position_norm=0.02, c_pf=p["match_c_pf"],
                       q_factor=500.0)
    return _antenna("bobtail", points, wires, "middle", counterpoise="none", tension=None, ratio=p["ratio"],
                    loads=[match])


def _inverted_l(o, p):
    """A vertical wire bent over at the top into a horizontal one, with radials at the foot."""
    base = _vertical(o, p, "inverted_l")
    top = np.array(base.nodes[1].xyz)
    end = top + p["top_m"] * _dir(p["azimuth_deg"] + 180)
    nodes = [*base.nodes, Node(id="end", xyz=tuple(float(round(v, 4)) for v in end))]
    conductors = [*base.conductors, Conductor(id="top_wire", **{"from": "top"}, to="end", diameter_mm=2.0,
                                              material="copper", tension_n=40.0)]
    return base.model_copy(update={"nodes": nodes, "conductors": conductors})


def _t_vertical(o, p):
    """A vertical wire with a horizontal wire at the top, to both sides (top loading), and radials."""
    base = _vertical(o, p, "t_vertical")
    top = np.array(base.nodes[1].xyz)
    nodes, conductors = list(base.nodes), list(base.conductors)
    for name, az in (("a", 90), ("b", -90)):
        end = top + p["top_m"] * _dir(p["azimuth_deg"] + az)
        nodes.append(Node(id=f"end_{name}", xyz=tuple(float(round(v, 4)) for v in end)))
        conductors.append(Conductor(id=f"top_{name}", **{"from": "top"}, to=f"end_{name}", diameter_mm=2.0,
                                    material="copper", tension_n=40.0))
    return base.model_copy(update={"nodes": nodes, "conductors": conductors})


def _ef_vertical(o, p):
    """A vertical (a fishing rod or a wire) fed at the foot through an unun, against a few short radials."""
    return _vertical(o, {**p, "radial_droop_deg": 0.0}, "ef_vertical")


def _fan_vertical(o, p):
    """Several vertical wires of different heights on one feedpoint, splayed out so that they do not touch."""
    count = min(max(round(p["elements"]), 3), MAX_FAN)
    points, wires = {"feed": o}, []
    for i in range(1, count + 1):
        tilt = radians(p["spread_deg"]) * (1 if i > 1 else 0)
        az = p["azimuth_deg"] + (i - 1) * 360 / count
        height = p[f"height_{i}_m"]
        horizontal = np.array([sin(radians(az)), cos(radians(az)), 0.0])
        points[f"tip{i}"] = o + height * (cos(tilt) * np.array([0.0, 0.0, 1.0]) + sin(tilt) * horizontal)
        wires.append((f"element{i}", "feed", f"tip{i}"))
    n = round(p["radials"])
    for k in range(n):
        points[f"r{k + 1}"] = o + p["radial_length_m"] * _dir(p["azimuth_deg"] + k * 360 / n, p["radial_droop_deg"])
        wires.append((f"radial{k + 1}", "feed", f"r{k + 1}"))
    return _antenna("fan_vertical", points, wires, "element1", counterpoise="wires", tension=None, diameter=3.0)


def _multiband_yagi(o, p):
    """A fan of driven dipoles on one feedpoint with a parasitic reflector for each band on a common boom.

    Band k has a driven element, a reflector ``spacing_k_m`` behind it and the same tilt, so that the wires of
    different bands do not touch. Fan-driven beams of this kind are real; their gain per band is what NEC says,
    since the coupling between bands is not removed by any trap.
    """
    count = min(max(round(p["elements"]), 2), MAX_FAN)
    u, across = _dir(p["azimuth_deg"]), p["azimuth_deg"] + 90
    points, wires = {"driven_c": o}, []
    for k in range(1, count + 1):
        tilt = (k - 1) * p["spread_deg"]
        for name, offset, length in (("driven", 0.0, p[f"driven_{k}_m"]),
                                     ("reflector", -p[f"spacing_{k}_m"], p[f"reflector_{k}_m"])):
            centre = o + offset * u
            if name == "reflector":
                points[f"reflector_{k}_c"] = centre
            for side, az in (("a", across), ("b", across + 180)):
                points[f"{name}_{k}_{side}"] = centre + length / 2 * _dir(az, tilt)
                wires.append((f"{name}_{k}_{side}", "driven_c" if name == "driven" else f"reflector_{k}_c",
                              f"{name}_{k}_{side}"))
    return _antenna("multiband_yagi", points, wires, "driven_1_a", tension=None, diameter=12.0, material="aluminium")


def _x_beam(o, p):
    """Two bent elements whose bends meet in the middle (the X-Beam): the driven one opens forward, the reflector back."""
    u, across = _dir(p["azimuth_deg"]), _dir(p["azimuth_deg"] + 90)
    bend = radians(p["bend_deg"])
    points, wires = {}, []
    for name, sign, arm in (("driven", 1.0, p["driven_arm_m"]), ("reflector", -1.0, p["reflector_arm_m"])):
        apex = o - p["gap_m"] * u if name == "reflector" else o
        points[f"{name}_c"] = apex
        for side, s_ in (("a", 1), ("b", -1)):
            points[f"{name}_{side}"] = apex + arm * (cos(bend) * s_ * across + sin(bend) * sign * u)
            wires.append((f"{name}_{side}", f"{name}_c", f"{name}_{side}"))
    return _antenna("x_beam", points, wires, "driven_a", tension=None, diameter=20.0, material="aluminium")


def _stub_vertical(o, p):
    """A vertical made of two parallel wires joined at the top (a folded, shorted stub), fed between the foot of one
    of them and the counterpoise; an optional capacitor in the other wire retunes it for a second band (c_pf = 0 is the
    switch closed: the 20 m state; the published 8.5 pF is the other state). The base is a few hundred ohms
    at resonance, so a transformer ratio is a parameter."""
    across, up = _dir(p["azimuth_deg"] + 90), np.array([0.0, 0.0, 1.0])
    foot = o - p["gap_m"] * across
    points = {"feed": o, "tip_foot": foot, "top": o + p["height_m"] * up, "tip_top_foot": foot + p["height_m"] * up}
    wires = [("base", "feed", "tip_foot"), ("radiator", "feed", "top"), ("stub", "top", "tip_top_foot"),
             ("return", "tip_top_foot", "tip_foot")]
    n = round(p["radials"])
    for i in range(n):
        points[f"r{i + 1}"] = foot + p["radial_length_m"] * _dir(p["azimuth_deg"] + 90 + (i + 0.5) * 360 / n)  # never along the base wire
        wires.append((f"radial{i + 1}", "tip_foot", f"r{i + 1}"))
    loads = []
    if p["c_pf"] > 0.5:
        loads = [LumpedLoad(id="band_c", type="capacitor", conductor_id="radiator", position_norm=0.05,
                            c_pf=p["c_pf"], q_factor=500.0)]
    return _antenna("stub_vertical", points, wires, "base", position=0.0, counterpoise="wires", tension=None,
                    diameter=3.0, loads=loads, ratio=p["ratio"])


def _linear_vertical(o, p):
    """A vertical with a linear load: a stretch of the radiator is a shorted two-wire stub, which acts as a coil.

    The lower radiator goes up the first wire of the stub, the wires are joined at the top of the stub, and the
    upper radiator continues from the foot of the second wire, jogging outwards so that it passes the stub at the
    same distance as its wires are apart.
    """
    side, up = _dir(p["azimuth_deg"] + 90), np.array([0.0, 0.0, 1.0])
    low, stub, gap = p["lower_m"], p["stub_m"], p["stub_gap_m"]
    points = {"feed": o, "tip_a1": o + low * up, "tip_a2": o + (low + stub) * up,
              "tip_b2": o + (low + stub) * up + gap * side, "tip_b1": o + low * up + gap * side,
              "tip_jog": o + low * up + 2 * gap * side, "top": o + (low + p["upper_m"]) * up + 2 * gap * side}
    wires = [("lower", "feed", "tip_a1"), ("stub_a", "tip_a1", "tip_a2"), ("stub_short", "tip_a2", "tip_b2"),
             ("stub_b", "tip_b2", "tip_b1"), ("jog", "tip_b1", "tip_jog"), ("upper", "tip_jog", "top")]
    n = round(p["radials"])
    for i in range(n):
        points[f"r{i + 1}"] = o + p["radial_length_m"] * _dir(p["azimuth_deg"] + i * 360 / n)
        wires.append((f"radial{i + 1}", "feed", f"r{i + 1}"))
    return _antenna("linear_vertical", points, wires, "lower", counterpoise="wires", tension=None, diameter=3.0)


def _terminated_vertical(o, p):
    """A folded vertical whose return wire ends in a resistor at the base (the terminated, broadband vertical).

    A resistor takes the current that returns on the folded wire, so the standing wave is damped and the match
    holds over several bands, at the price of the power the resistor burns.
    """
    side, up = _dir(p["azimuth_deg"] + 90), np.array([0.0, 0.0, 1.0])
    points = {"feed": o, "top": o + p["height_m"] * up, "tip_top_return": o + p["height_m"] * up + p["spacing_m"] * side,
              "tip_foot_return": o + p["spacing_m"] * side}
    wires = [("radiator", "feed", "top"), ("fold", "top", "tip_top_return"),
             ("return", "tip_top_return", "tip_foot_return"), ("termination", "tip_foot_return", "feed")]
    n = round(p["radials"])
    for i in range(n):
        points[f"r{i + 1}"] = o + p["radial_length_m"] * _dir(p["azimuth_deg"] - 90 + (i + 0.5) * 180 / n)
        wires.append((f"radial{i + 1}", "feed", f"r{i + 1}"))
    load = LumpedLoad(id="termination_r", type="resistor", conductor_id="termination", position_norm=0.5,
                      r_ohm=p["termination_ohm"])
    return _antenna("terminated_vertical", points, wires, "radiator", counterpoise="wires", tension=None,
                    diameter=3.0, ratio=p["ratio"], loads=[load])


def _cobra(o, p):
    """The Cobra: a doublet whose legs are three parallel wires in a flat ribbon, fed by ladder line for a tuner.

    The ribbon is modelled as one wire of the equivalent diameter of three wires on a circle of the ribbon's width
    (cage formula); a flat ribbon is not a circle, so this is an approximation, visible in the diameter it sets.
    """
    diameter = cage_equivalent_diameter_mm(3, p["wire_mm"], p["ribbon_mm"])
    half = p["length_m"] / 2
    u = _dir(p["azimuth_deg"])
    points = {"feed": o, "a": o + half * u, "b": o - half * u}
    line = MatchingLine(z0_ohm=p["line_z0_ohm"], length_m=p["line_length_m"], velocity_factor=p["line_vf"])
    return _antenna("cobra", points, [("left", "feed", "b"), ("right", "feed", "a")], "right", matching_line=line,
                    tension=None, diameter=round(diameter, 2))


def _butterfly(o, p):
    """The broadband butterfly (bow-tie) dipole: a closed loop in a vertical plane, fed at the top, with a resistor
    in the bottom, so that the current that returns is dissipated and the match is broad."""
    u, up = _dir(p["azimuth_deg"]), np.array([0.0, 0.0, 1.0])
    gap, side, arm = p["gap_m"], p["side_m"], p["arm_m"]
    drop = side / 2 - gap / 2
    if arm <= drop:
        raise ValueError("the arms are too short to reach the corners of the butterfly")
    reach = sqrt(arm**2 - drop**2)
    top, bottom = o, o - gap * up
    points = {"feed": top, "ml": bottom - 0.05 * u, "mr": bottom + 0.05 * u}
    for name, sign in (("l", -1), ("r", 1)):
        points[f"top_{name}"] = top + sign * reach * u + drop * up
        points[f"bottom_{name}"] = bottom + sign * reach * u - drop * up
    wires = [("arm_top_left", "feed", "top_l"), ("arm_top_right", "feed", "top_r"),
             ("side_left", "top_l", "bottom_l"), ("side_right", "top_r", "bottom_r"),
             ("arm_bottom_left", "bottom_l", "ml"), ("arm_bottom_right", "bottom_r", "mr"),
             ("termination", "ml", "mr")]
    load = LumpedLoad(id="termination_r", type="resistor", conductor_id="termination", position_norm=0.5,
                      r_ohm=p["termination_ohm"])
    return _antenna("butterfly", points, wires, "arm_top_right", ratio=p["ratio"], tension=None, loads=[load])


def _beverage(o, p):
    # A long wire with a resistor at the far end, dropped to a stake just above the ground (receiving antenna).
    end = o + p["length_m"] * _dir(p["azimuth_deg"])
    points = {"feed": o, "end": end, "stake": np.array([end[0], end[1], 0.15])}
    loads = [LumpedLoad(id="termination", type="resistor", conductor_id="drop", position_norm=0.5,
                        r_ohm=p["termination_ohm"])]
    return _antenna("beverage", points, [("wire", "feed", "end"), ("drop", "end", "stake")], "wire", ratio=p["ratio"],
                    tension=None, loads=loads)


def _cobweb(o, p):
    """Nested square dipoles in one horizontal plane, their feed points joined at the middle of the outer ones.

    Each dipole is bent into three sides of a square (perimeter = its length) with its ends left open opposite
    the feed. The joined feed points are a simplification of the real Cobweb's parallel feed lines.
    """
    rings = round(p["rings"])
    ratios = [1.0, p["ring_2_ratio"], p["ring_3_ratio"]][:rings]
    u, across = _dir(p["azimuth_deg"]), _dir(p["azimuth_deg"] + 90)  # u: from the feed side to the far side
    outer = p["perimeter_m"] / 4
    points, wires = {"feed": o}, []
    for i, ratio in enumerate(ratios, 1):
        side = outer * ratio
        centre = o + (outer - side) / 2 * u
        points[f"c{i}"] = centre if i > 1 else o
        for tag, sign in (("a", 1), ("b", -1)):
            corner = centre + sign * side / 2 * across
            far = corner + side * u
            end = far - sign * (side / 2 - COBWEB_GAP_M / 2) * across
            for name, point in ((f"corner{i}{tag}", corner), (f"far{i}{tag}", far), (f"end{i}{tag}", end)):
                points[name] = point
            start = "feed" if i == 1 else f"c{i}"
            wires += [(f"s{i}{tag}1", start, f"corner{i}{tag}"), (f"s{i}{tag}2", f"corner{i}{tag}", f"far{i}{tag}"),
                      (f"s{i}{tag}3", f"far{i}{tag}", f"end{i}{tag}")]
        if i > 1:  # joins the ring's feed point to the outer one with a short stub
            wires.append((f"stub{i}", "feed", f"c{i}"))
    return _antenna("cobweb", points, wires, "s1a1", tension=None, diameter=3.0)


COBWEB_GAP_M = 0.1


def moxon_dimensions(f_mhz: float, wire_diameter_mm: float) -> dict[str, float]:
    """Moxon rectangle A (width), B (driver tail), C (gap), D (reflector tail) in metres.

    Regression equations of L. B. Cebik, W4RNL, "Designing Moxon Rectangles by Equation and by Model"
    (antenna2.github.io/cebik/content/moxon/moxgen.html), fitted to NEC models of a 50 ohm rectangle in free space.
    Valid for uniform wires of 1e-5 to 1e-2 wavelengths in diameter.
    """
    wavelength = 299.7925 / f_mhz
    log_d = log10(wire_diameter_mm / 1000 / wavelength)
    if not -5 <= log_d <= -2:
        raise ValueError(f"wire diameter {wire_diameter_mm} mm is {10 ** log_d:.1e} wavelengths: the Moxon equations "
                         "hold between 1e-5 and 1e-2")
    a = -0.0008571428571 * log_d**2 - 0.009571428571 * log_d + 0.3398571429
    b = -0.002142857143 * log_d**2 - 0.02035714286 * log_d + 0.008285714286
    c = 0.001809523381 * log_d**2 + 0.01780952381 * log_d + 0.05164285714
    d = 0.001 * log_d + 0.07178571429
    return {"width_m": a * wavelength, "driver_tail_m": b * wavelength, "gap_m": c * wavelength,
            "reflector_tail_m": d * wavelength}


def _moxon(o, p):
    u, across = _dir(p["azimuth_deg"]), _dir(p["azimuth_deg"] + 90)  # u: forward, towards the driven element
    depth = p["driver_tail_m"] + p["gap_m"] + p["reflector_tail_m"]
    half = p["width_m"] / 2
    back = o - depth * u
    points = {"driven_c": o, "reflector_c": back}
    wires = []
    for tag, sign in (("a", 1), ("b", -1)):
        points[f"driven_{tag}"] = o + sign * half * across
        points[f"driven_{tag}_tip"] = points[f"driven_{tag}"] - p["driver_tail_m"] * u
        points[f"reflector_{tag}"] = back + sign * half * across
        points[f"reflector_{tag}_tip"] = points[f"reflector_{tag}"] + p["reflector_tail_m"] * u
        wires += [(f"driven_{tag}", "driven_c", f"driven_{tag}"), (f"driven_{tag}_tail", f"driven_{tag}", f"driven_{tag}_tip"),
                  (f"reflector_{tag}", "reflector_c", f"reflector_{tag}"),
                  (f"reflector_{tag}_tail", f"reflector_{tag}", f"reflector_{tag}_tip")]
    return _antenna("moxon", points, wires, "driven_a", tension=None, diameter=p["wire_mm"], material="copper")


def _hexbeam(o, p):
    """Two elements in a horizontal plane, each a straight centre section with the ends bent away at an angle.

    The driven element's wings bend back towards the reflector, the reflector's wings bend forward, so the wire
    tips come close together as in a hex beam. A simplified single-band version: the dimensions are starting
    points to be tuned with the simulation, not a published design.
    """
    u, across = _dir(p["azimuth_deg"]), _dir(p["azimuth_deg"] + 90)
    angle = radians(p["wing_angle_deg"])
    points, wires, wings = {}, [], []
    for name, offset, length, toward in (("driven", 0.0, p["driven_m"], -1.0),
                                         ("reflector", -p["spacing_m"], p["reflector_m"], 1.0)):
        centre = o + offset * u
        middle = length * p["centre_fraction"]
        wing = (length - middle) / 2
        wings.append(wing * sin(angle))
        points[f"{name}_c"] = centre
        for tag, sign in (("a", 1), ("b", -1)):
            points[f"{name}_{tag}"] = centre + sign * middle / 2 * across
            points[f"{name}_{tag}_tip"] = (points[f"{name}_{tag}"] + wing * cos(angle) * sign * across
                                           + toward * wing * sin(angle) * u)
            wires += [(f"{name}_{tag}", f"{name}_c", f"{name}_{tag}"),
                      (f"{name}_{tag}_wing", f"{name}_{tag}", f"{name}_{tag}_tip")]
    if p["spacing_m"] - sum(wings) < HEX_MIN_TIP_GAP_M:
        raise ValueError("the wire tips of the two elements would touch: increase the spacing or the wing angle")
    return _antenna("hexbeam", points, wires, "driven_a", tension=None, diameter=5.0, material="aluminium")


HEX_MIN_TIP_GAP_M = 0.2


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


# --- designs with components ----------------------------------------------------
# Components are lumped loads (core_em/loads.py) on a wire, placed at a fraction of its length.

def trap_capacitance_pf(l_uh: float, f_mhz: float) -> float:
    """C that makes a trap of inductance L parallel-resonant at f: f = 1 / (2 pi sqrt(L C)) (Thomson)."""
    w = 2 * np.pi * f_mhz * 1e6
    return 1e12 / (w * w * l_uh * 1e-6)


def _loaded_arms(family, o, p, half, loads, extra_points=None, extra_wires=None, ratio=1.0, **kwargs):
    """A dipole whose two arms each carry the loads ``loads(arm_id)``."""
    u = _dir(p["azimuth_deg"])
    points = {"feed": o, "a": o + half * u, "b": o - half * u, **(extra_points or {})}
    wires = [("left", "feed", "b"), ("right", "feed", "a"), *(extra_wires or [])]
    return _antenna(family, points, wires, "right", loads=[x for arm in ("left", "right") for x in loads(arm)],
                    ratio=ratio, **kwargs)


def _trap_dipole(o, p):
    c = trap_capacitance_pf(p["l_uh"], p["f_trap_mhz"])
    along = p["inner_m"] / (p["inner_m"] + p["outer_m"])
    return _loaded_arms("trap_dipole", o, p, p["inner_m"] + p["outer_m"], lambda arm: [LumpedLoad(
        id=f"trap_{arm}", type="trap", conductor_id=arm, position_norm=round(along, 4), l_uh=p["l_uh"],
        q_factor=p["q_factor"], c_pf=round(c, 2))])


MAX_TRAPS = 4


def _trap_length(p) -> float:
    traps = min(max(round(p["traps"]), 2), MAX_TRAPS)
    return sum(p[f"section_{k}_m"] for k in range(1, traps + 1)) + p["tail_m"]


def _trap_chain(p, conductor: str, name: str) -> tuple[float, list[LumpedLoad]]:
    """Traps in series along one wire: the length of the wire and a trap at the end of each of the first sections.

    Section k is cut for the band of trap k, whose parallel resonance (Thomson) isolates what lies beyond it.
    """
    traps = min(max(round(p["traps"]), 2), MAX_TRAPS)
    sections = [p[f"section_{k}_m"] for k in range(1, traps + 1)]
    total = _trap_length(p)
    loads, reach = [], 0.0
    for k, section in enumerate(sections, 1):
        reach += section
        loads.append(LumpedLoad(
            id=f"trap_{k}_{name}", type="trap", conductor_id=conductor, position_norm=round(reach / total, 4),
            l_uh=p["l_uh"], q_factor=p["q_factor"], c_pf=round(trap_capacitance_pf(p["l_uh"], p[f"f_trap_{k}_mhz"]), 2)))
    return total, loads


def _multitrap_dipole(o, p):
    total, _ = _trap_chain(p, "left", "left")
    return _loaded_arms("multitrap_dipole", o, p, total, lambda arm: _trap_chain(p, arm, arm)[1])


def _loaded_dipole(o, p):
    return _loaded_arms("loaded_dipole", o, p, p["length_m"] / 2, lambda arm: [LumpedLoad(
        id=f"coil_{arm}", type="coil", conductor_id=arm, position_norm=p["coil_pos"], l_uh=p["l_uh"],
        q_factor=p["q_factor"])])


def _cap_dipole(o, p):
    return _loaded_arms("cap_dipole", o, p, p["length_m"] / 2, lambda arm: [LumpedLoad(
        id=f"capacitor_{arm}", type="capacitor", conductor_id=arm, position_norm=p["cap_pos"], c_pf=p["c_pf"],
        q_factor=p["q_factor"])])


def _hat_dipole(o, p):
    """A shortened dipole: each end carries a capacitive hat of two crossed wires, and each arm a coil."""
    half = p["length_m"] / 2
    u, across = _dir(p["azimuth_deg"]), _dir(p["azimuth_deg"] + 90)
    points, wires = {}, []
    for end, sign in (("a", 1), ("b", -1)):
        tip = o + sign * half * u
        for k, side in enumerate((1, -1), 1):
            points[f"hat_{end}{k}"] = tip + side * p["hat_m"] * across
            wires.append((f"hat_{end}{k}", end, f"hat_{end}{k}"))
    return _loaded_arms("hat_dipole", o, p, half, lambda arm: [LumpedLoad(
        id=f"coil_{arm}", type="coil", conductor_id=arm, position_norm=p["coil_pos"], l_uh=p["l_uh"],
        q_factor=p["q_factor"])], points, wires)


def _loaded_efhw(o, p):
    points = {"feed": o, "end": o + p["length_m"] * _dir(p["azimuth_deg"], p["droop_deg"])}
    coil = LumpedLoad(id="coil_1", type="coil", conductor_id="w1", position_norm=p["coil_pos"], l_uh=p["l_uh"],
                      q_factor=p["q_factor"])
    return _antenna("loaded_efhw", points, [("w1", "feed", "end")], "w1", ratio=p["ratio"], loads=[coil])


def _vertical_with(family, o, p, height, loads):
    base = _vertical(o, {**p, "height_m": height}, family)
    return base.model_copy(update={"lumped_loads": loads})


def _trap_vertical(o, p):
    """A vertical whose radiator carries a trap, so that it is shorter on the higher band (like a W3DZZ stood up)."""
    c = trap_capacitance_pf(p["l_uh"], p["f_trap_mhz"])
    height = p["inner_m"] + p["outer_m"]
    trap = LumpedLoad(id="trap_1", type="trap", conductor_id="radiator", position_norm=round(p["inner_m"] / height, 4),
                      l_uh=p["l_uh"], q_factor=p["q_factor"], c_pf=round(c, 2))
    return _vertical_with("trap_vertical", o, p, height, [trap])


def _multitrap_vertical(o, p):
    """A vertical with several traps in the radiator: it is shorter on each higher band."""
    height, loads = _trap_chain(p, "radiator", "radiator")
    return _vertical_with("multitrap_vertical", o, p, height, loads)


def _loaded_vertical(o, p):
    """A short vertical with a loading coil in the radiator."""
    coil = LumpedLoad(id="coil_1", type="coil", conductor_id="radiator", position_norm=p["coil_pos"], l_uh=p["l_uh"],
                      q_factor=p["q_factor"])
    return _vertical_with("loaded_vertical", o, p, p["height_m"], [coil])


def _hat_vertical(o, p):
    """A short vertical with a top hat of four spokes, a loading coil in the radiator and radials."""
    base = _vertical(o, p, "hat_vertical")
    top = np.array(base.nodes[1].xyz)
    nodes, conductors = list(base.nodes), list(base.conductors)
    for i in range(4):
        tip = top + p["hat_m"] * _dir(p["azimuth_deg"] + i * 90)
        nodes.append(Node(id=f"hat{i + 1}", xyz=tuple(float(round(v, 4)) for v in tip)))
        conductors.append(Conductor(id=f"hat{i + 1}", **{"from": "top"}, to=f"hat{i + 1}", diameter_mm=5.0,
                                    material="aluminium"))
    coil = LumpedLoad(id="coil_1", type="coil", conductor_id="radiator", position_norm=p["coil_pos"],
                      l_uh=p["l_uh"], q_factor=p["q_factor"])
    return base.model_copy(update={"nodes": nodes, "conductors": conductors, "lumped_loads": [coil]})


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
        _t("dipole_v", _dipole_v, length_m=(20.0, 3, 160, "m"), rise_deg=(30, 0, 60, "deg")),
        _t("vertical_dipole", _vertical_dipole, length_m=(10.1, 2, 80, "m")),
        _t("sloper", _sloper, length_m=(20.2, 3, 160, "m"), slope_deg=(45, 10, 80, "deg")),
        _t("multiband_fan", _multiband_fan, elements=(6, 3, 6, ""), length_1_m=(36.9, 1.5, 160, "m"), length_2_m=(20.1, 1.5, 160, "m"), length_3_m=(10.06, 1.5, 160, "m"), length_4_m=(7.78, 1.5, 160, "m"), length_5_m=(6.76, 1.5, 160, "m"), length_6_m=(4.93, 1.5, 160, "m"),
           droop_deg=(15, 0, 45, "deg"), spread_deg=(10, 4, 20, "deg")),
        _t("doublet", _doublet, length_m=(30.0, 8, 80, "m"), line_length_m=(7.0, 2, 30, "m"),
           line_z0_ohm=(450, 300, 600, "ohm"), line_vf=(0.95, 0.5, 1, "")),
        _t("folded_dipole", _folded_dipole, length_m=(20.0, 3, 80, "m"), height_m=(0.3, 0.1, 1.0, "m"),
           ratio=(4, 1, 9, ":1")),
        _t("t2fd", _t2fd, length_m=(18.0, 5, 60, "m"), height_m=(0.9, 0.3, 3, "m"), ratio=(6, 1, 12, ":1"),
           termination_ohm=(390, 100, 1000, "ohm")),
        _t("end_fed_counterpoise", _end_fed_counterpoise, length_m=(25.6, 5, 90, "m"),
           counterpoise_m=(5.18, 1, 30, "m"), droop_deg=(10, -60, 60, "deg")),
        _t("cage_dipole", _cage_dipole, length_m=(20.0, 3, 160, "m"), wires=(3, 2, 8, ""),
           wire_mm=(2.0, 0.5, 10, "mm"), cage_mm=(300, 50, 1000, "mm")),
        _t("bobtail", _bobtail, height_m=(5.0, 1, 15, "m"), spacing_m=(10.0, 2, 40, "m"),
           foot_m=(0.5, 0.2, 3, "m"), match_c_pf=(16, 5, 300, "pF"), ratio=(6, 1, 16, ":1")),
        _t("inverted_l", _inverted_l, height_m=(6.0, 2, 30, "m"), top_m=(4.2, 1, 40, "m"), radials=(4, 2, 16, ""),
           radial_length_m=(10.0, 1, 40, "m"), radial_droop_deg=(0, 0, 60, "deg")),
        _t("t_vertical", _t_vertical, height_m=(7.0, 2, 30, "m"), top_m=(2.5, 1, 20, "m"), radials=(4, 2, 16, ""),
           radial_length_m=(10.0, 1, 40, "m"), radial_droop_deg=(0, 0, 60, "deg")),
        _t("ef_vertical", _ef_vertical, height_m=(9.0, 2, 30, "m"), ratio=(49, 16, 81, ":1"), radials=(2, 1, 8, ""),
           radial_length_m=(5.0, 1, 40, "m")),
        _t("fan_vertical", _fan_vertical, elements=(5, 3, 6, ""), height_1_m=(10.4, 1, 30, "m"),
           height_2_m=(5.2, 1, 30, "m"), height_3_m=(3.5, 1, 30, "m"), height_4_m=(2.6, 1, 30, "m"),
           height_5_m=(1.7, 1, 30, "m"), height_6_m=(1.3, 1, 30, "m"), spread_deg=(10, 3, 25, "deg"),
           radials=(4, 2, 16, ""), radial_length_m=(10.0, 1, 40, "m"), radial_droop_deg=(0, 0, 60, "deg")),
        _t("multiband_yagi", _multiband_yagi, elements=(3, 2, 6, ""), driven_1_m=(10.0, 1, 40, "m"),
           driven_2_m=(6.7, 1, 40, "m"), driven_3_m=(5.0, 1, 40, "m"), driven_4_m=(4.0, 1, 40, "m"),
           driven_5_m=(3.5, 1, 40, "m"), driven_6_m=(3.0, 1, 40, "m"),
           reflector_1_m=(10.6, 1, 40, "m"), reflector_2_m=(7.1, 1, 40, "m"), reflector_3_m=(5.3, 1, 40, "m"),
           reflector_4_m=(4.2, 1, 40, "m"), reflector_5_m=(3.7, 1, 40, "m"), reflector_6_m=(3.2, 1, 40, "m"),
           spacing_1_m=(3.1, 0.3, 15, "m"), spacing_2_m=(2.1, 0.3, 15, "m"), spacing_3_m=(1.6, 0.3, 15, "m"),
           spacing_4_m=(1.3, 0.3, 15, "m"), spacing_5_m=(1.1, 0.3, 15, "m"), spacing_6_m=(1.0, 0.3, 15, "m"),
           spread_deg=(6, 2, 15, "deg")),
        _t("x_beam", _x_beam, driven_arm_m=(5.6, 1, 20, "m"), reflector_arm_m=(5.9, 1, 20, "m"),
           bend_deg=(25, 5, 60, "deg"), gap_m=(0.4, 0.1, 3, "m")),
        _t("stub_vertical", _stub_vertical, height_m=(4.86, 3.5, 12, "m"), gap_m=(0.68, 0.3, 2, "m"),
           c_pf=(0.0, 0, 60, "pF"), ratio=(4, 1, 9, ":1"), radials=(4, 2, 16, ""),
           radial_length_m=(5.0, 1, 40, "m")),
        _t("linear_vertical", _linear_vertical, lower_m=(2.0, 0.3, 12, "m"), stub_m=(3.0, 0.3, 12, "m"),
           stub_gap_m=(0.15, 0.1, 0.5, "m"), upper_m=(3.0, 0.3, 15, "m"), radials=(4, 2, 16, ""),
           radial_length_m=(10.0, 1, 40, "m")),
        _t("terminated_vertical", _terminated_vertical, height_m=(7.5, 2, 20, "m"), spacing_m=(0.4, 0.1, 2, "m"),
           termination_ohm=(330, 50, 1000, "ohm"), ratio=(3.4, 1, 16, ":1"), radials=(4, 2, 16, ""),
           radial_length_m=(5.0, 1, 40, "m")),
        _t("cobra", _cobra, length_m=(42.7, 8, 90, "m"), wire_mm=(2.0, 0.5, 6, "mm"), ribbon_mm=(200, 50, 400, "mm"),
           line_length_m=(12.0, 2, 40, "m"), line_z0_ohm=(450, 300, 600, "ohm"), line_vf=(0.95, 0.5, 1, "")),
        _t("butterfly", _butterfly, side_m=(13.7, 3, 40, "m"), arm_m=(13.7, 3, 40, "m"), gap_m=(1.2, 0.3, 4, "m"),
           termination_ohm=(1000, 100, 3000, "ohm"), ratio=(16, 1, 16, ":1")),
        _t("g5rv", _g5rv, length_m=(31.1, 10, 80, "m"), line_length_m=(10.36, 2, 30, "m"),
           line_z0_ohm=(300, 100, 600, "ohm"), line_vf=(0.85, 0.5, 1, "")),
        _t("delta_loop", _delta_loop, perimeter_m=(21.5, 8, 170, "m"), elements=(1, 1, 3, ""),
           spacing_m=(4.0, 0.3, 20, "m"), reflector_ratio=(1.05, 1.0, 1.2, ""), director_ratio=(0.95, 0.8, 1.0, "")),
        _t("quad_loop", _quad_loop, perimeter_m=(21.5, 8, 170, "m"), elements=(2, 1, 3, ""),
           spacing_m=(4.0, 0.3, 20, "m"), reflector_ratio=(1.05, 1.0, 1.2, ""), director_ratio=(0.95, 0.8, 1.0, "")),
        _t("cobweb", _cobweb, rings=(2, 1, 3, ""), perimeter_m=(10.7, 3, 90, "m"), ring_2_ratio=(0.67, 0.3, 0.95, ""),
           ring_3_ratio=(0.5, 0.2, 0.9, "")),
        _t("moxon", _moxon, **{k: (round(v, 3), 0.01, 60, "m") for k, v in moxon_dimensions(14.2, 2.0).items()},
           wire_mm=(2.0, 0.5, 30, "mm")),
        _t("hexbeam", _hexbeam, driven_m=(9.8, 3, 45, "m"), reflector_m=(10.3, 3, 45, "m"),
           centre_fraction=(0.4, 0.1, 0.8, ""), wing_angle_deg=(25, 5, 60, "deg"), spacing_m=(3.0, 0.5, 12, "m")),
        _t("ground_plane", _ground_plane, height_m=(5.1, 1, 30, "m"), radials=(4, 2, 16, ""),
           radial_length_m=(5.2, 1, 40, "m"), radial_droop_deg=(45, 0, 60, "deg")),
        _t("beverage", _beverage, length_m=(80.0, 20, 300, "m"), termination_ohm=(500, 100, 1000, "ohm"),
           ratio=(9, 1, 16, ":1")),
        _t("trap_dipole", _trap_dipole, inner_m=(10.3, 1.5, 40, "m"), outer_m=(8.0, 0.3, 30, "m"),
           l_uh=(20.4, 1, 100, "uH"), f_trap_mhz=(7.05, 1.8, 30, "MHz"), q_factor=(150, 10, 1000, "")),
        _t("multitrap_dipole", _multitrap_dipole, traps=(3, 2, 4, ""), section_1_m=(2.4, 0.3, 30, "m"), section_2_m=(1.2, 0.3, 30, "m"),
           section_3_m=(1.5, 0.3, 30, "m"), section_4_m=(2.0, 0.3, 30, "m"), tail_m=(2.5, 0.3, 30, "m"),
           f_trap_1_mhz=(28.4, 1.8, 30, "MHz"), f_trap_2_mhz=(21.2, 1.8, 30, "MHz"), f_trap_3_mhz=(14.2, 1.8, 30, "MHz"),
           f_trap_4_mhz=(7.1, 1.8, 30, "MHz"), l_uh=(1.5, 0.3, 30, "uH"), q_factor=(150, 10, 1000, "")),
        _t("loaded_dipole", _loaded_dipole, length_m=(20.0, 3, 160, "m"), coil_pos=(0.6, 0.15, 0.9, ""),
           l_uh=(30, 1, 300, "uH"), q_factor=(150, 10, 1000, "")),
        _t("hat_dipole", _hat_dipole, length_m=(10.0, 3, 80, "m"), hat_m=(1.0, 0.3, 4, "m"),
           coil_pos=(0.6, 0.15, 0.9, ""), l_uh=(20, 1, 300, "uH"), q_factor=(150, 10, 1000, "")),
        _t("cap_dipole", _cap_dipole, length_m=(24.0, 3, 160, "m"), cap_pos=(0.5, 0.15, 0.9, ""),
           c_pf=(200, 10, 2000, "pF"), q_factor=(200, 10, 1000, "")),
        _t("loaded_efhw", _loaded_efhw, length_m=(12.0, 4, 90, "m"), droop_deg=(10, -60, 60, "deg"),
           ratio=(49, 16, 81, ":1"), coil_pos=(0.5, 0.15, 0.9, ""), l_uh=(30, 1, 300, "uH"), q_factor=(150, 10, 1000, "")),
        _t("trap_vertical", _trap_vertical, inner_m=(3.5, 1.0, 15, "m"), outer_m=(2.5, 0.3, 12, "m"),
           l_uh=(10, 1, 100, "uH"), f_trap_mhz=(14.2, 1.8, 30, "MHz"), radials=(4, 2, 16, ""),
           radial_length_m=(5.2, 1, 40, "m"), radial_droop_deg=(45, 0, 60, "deg"), q_factor=(150, 10, 1000, "")),
        _t("multitrap_vertical", _multitrap_vertical, traps=(3, 2, 4, ""),
           section_1_m=(2.4, 0.3, 12, "m"), section_2_m=(1.2, 0.3, 12, "m"),
           section_3_m=(1.5, 0.3, 12, "m"), section_4_m=(2.0, 0.3, 12, "m"), tail_m=(2.5, 0.3, 12, "m"),
           f_trap_1_mhz=(28.4, 1.8, 30, "MHz"), f_trap_2_mhz=(21.2, 1.8, 30, "MHz"), f_trap_3_mhz=(14.2, 1.8, 30, "MHz"),
           f_trap_4_mhz=(7.1, 1.8, 30, "MHz"), l_uh=(1.5, 0.3, 30, "uH"), q_factor=(150, 10, 1000, ""),
           radials=(4, 2, 16, ""), radial_length_m=(5.2, 1, 40, "m"), radial_droop_deg=(45, 0, 60, "deg")),
        _t("loaded_vertical", _loaded_vertical, height_m=(5.0, 1, 15, "m"), coil_pos=(0.4, 0.15, 0.9, ""),
           l_uh=(20, 1, 300, "uH"), radials=(4, 2, 16, ""),
           radial_length_m=(5.2, 1, 40, "m"), radial_droop_deg=(45, 0, 60, "deg"), q_factor=(150, 10, 1000, "")),
        _t("hat_vertical", _hat_vertical, height_m=(4.0, 1, 15, "m"), hat_m=(1.5, 0.3, 5, "m"),
           coil_pos=(0.5, 0.15, 0.9, ""), l_uh=(20, 1, 300, "uH"), radials=(4, 2, 16, ""),
           radial_length_m=(5.2, 1, 40, "m"), radial_droop_deg=(45, 0, 60, "deg"), q_factor=(150, 10, 1000, "")),
        _t("horizontal_loop", _horizontal_loop, perimeter_m=(42.5, 8, 170, "m")),
        _t("vertical_radials", _vertical, height_m=(5.1, 1, 30, "m"), radials=(4, 2, 16, ""),
           radial_length_m=(5.2, 1, 40, "m"), radial_droop_deg=(0, 0, 60, "deg")),
        _t("directional", _yagi, elements=(3, 2, 3, ""), driven_m=(10.1, 3, 45, "m"),
           reflector_m=(10.6, 3, 45, "m"), director_m=(9.6, 3, 45, "m"),
           reflector_spacing_m=(3.1, 0.5, 12, "m"), director_spacing_m=(2.6, 0.5, 12, "m")),
    )
}


# --- loaded variants of any simple antenna -------------------------------------------
# A variant keeps the geometry of its base and adds components to its arms: a coil, a series capacitor, a trap,
# several traps (one per band) or capacitive hats with a coil. The components are lumped loads, so the base wires
# are not changed.

# the template parameter that sets the length of the radiating part, and how many arms share it
LOADABLE = {"dipole": ("length_m", 2), "dipole_inv_v": ("length_m", 2), "dipole_v": ("length_m", 2),
            "sloper": ("length_m", 2), "ocf_windom": ("length_m", 2), "efhw": ("length_m", 1),
            "vertical_radials": ("height_m", 1), "ground_plane": ("height_m", 1)}
KINDS = {"coil": "coil", "cap": "capacitors", "trap": "trap", "multitrap": "traps for every band", "hat": "hats and coil",
         "linear": "linear loading (ends folded back)", "tapped": "a coil and a capacitor set for each band",
         "multicoil": "several coils", "multicap": "several capacitors"}
# a linear load has no component, but every variant takes a Q setting; this one is not used by it
Q_SETTING = {"coil": "coil_q", "cap": "capacitor_q", "trap": "trap_q", "multitrap": "trap_q", "hat": "coil_q",
             "linear": "coil_q", "tapped": "coil_q", "multicoil": "coil_q", "multicap": "capacitor_q"}


def variant_name(base: str, kind: str) -> str:
    return f"{base}+{kind}"


def _arms(antenna: Antenna) -> list[Conductor]:
    """The radiating wires of a simple antenna: those that end free, not counting radials and hats."""
    ends: dict[str, int] = {}
    for c in antenna.conductors:
        for node in (c.from_, c.to):
            ends[node] = ends.get(node, 0) + 1
    return [c for c in antenna.conductors if not c.id.startswith(("radial", "hat")) and c.to != "feed"
            and ends[c.to] == 1]


def _arm_loads(arm: Conductor, kind: str, p: dict[str, float]) -> list[LumpedLoad]:
    q = p["q_factor"]
    if kind in ("coil", "hat"):
        return [LumpedLoad(id=f"coil_{arm.id}", type="coil", conductor_id=arm.id, position_norm=p["coil_pos"],
                           l_uh=p["l_uh"], q_factor=q)]
    if kind == "cap":
        return [LumpedLoad(id=f"capacitor_{arm.id}", type="capacitor", conductor_id=arm.id,
                           position_norm=p["cap_pos"], c_pf=p["c_pf"], q_factor=q)]
    if kind == "trap":
        spots = [(p["trap_pos"], p["f_trap_mhz"])]
    else:  # a trap at the end of each section: the one nearest the feedpoint is for the highest band
        return _trap_chain(p, arm.id, arm.id)[1]
    return [LumpedLoad(id=f"trap_{k}_{arm.id}", type="trap", conductor_id=arm.id, position_norm=round(pos, 4),
                       l_uh=p["l_uh"], q_factor=q, c_pf=round(trap_capacitance_pf(p["l_uh"], f), 2))
            for k, (pos, f) in enumerate(spots, 1)]


MAX_TAPS = 6  # bands a tapped design is set for


def _tap_length(p) -> float:
    return sum(p[f"section_{k}_m"] for k in range(1, MAX_TRAPS + 1))


def _reach(p, band: int) -> int:
    """The sections that are connected on a band: the shortest arm that is at least 0.9 of a quarter wave there (0.95 of
    a free-space quarter wave is the usual cut), or all of them."""
    quarter = 0.95 * 299.792458 / 4 / (sum(BANDS[band]) / 2)
    reach = 0.0
    for k in range(1, MAX_TRAPS + 1):
        reach += p[f"section_{k}_m"]
        if reach >= 0.9 * quarter:
            return k
    return MAX_TRAPS


def _tapped_loads(arm: Conductor, p: dict[str, float]) -> list[LumpedLoad]:
    """A telescopic arm with a coil and a capacitor, set for each band (a Buddipole is used the same way).

    The arm is in four sections and for each band the reach is the shortest one that is about a quarter wave there; the
    sections beyond it are cut off by a switch (a capacitor of 0.02 pF, an open circuit, per band; 5000 pF closes it). The
    coil and the capacitor have a value for each band. A band whose number is 0 is not used.
    """
    bands = [(round(p[f"band_{k}_m"]), k) for k in range(1, MAX_TAPS + 1) if round(p[f"band_{k}_m"]) > 0]
    total = _tap_length(p)
    loads = []
    for j in range(1, MAX_TRAPS):  # the switch at the end of section j
        reach = {band: _reach(p, band) for band, _ in bands}
        values = {band: (5000.0 if reach[band] > j else 0.02) for band, _ in bands}
        if bands:
            loads.append(LumpedLoad(
                id=f"switch_{j}_{arm.id}", type="capacitor", conductor_id=arm.id, q_factor=p["q_factor"], c_pf=5000.0,
                position_norm=round(sum(p[f"section_{k}_m"] for k in range(1, j + 1)) / total, 4), per_band=values))
    coil_pos = p["coil_pos"]
    cap_pos = p["cap_pos"] if abs(p["cap_pos"] - coil_pos) >= 0.03 else min(coil_pos + 0.03, 0.98)
    return [*loads,
            LumpedLoad(id=f"coil_{arm.id}", type="coil", conductor_id=arm.id, position_norm=round(coil_pos, 4), l_uh=1.0,
                       q_factor=p["q_factor"], per_band={b: p[f"l_uh_{k}"] for b, k in bands} or None),
            LumpedLoad(id=f"capacitor_{arm.id}", type="capacitor", conductor_id=arm.id, position_norm=round(cap_pos, 4),
                       c_pf=5000.0, q_factor=p["q_factor"], per_band={b: p[f"c_pf_{k}"] for b, k in bands} or None)]


def _spread(p: dict[str, float]) -> list[tuple[int, float]]:
    """The number and positions (along the arm, nearest the feedpoint first) of a chain of coils or capacitors, kept apart."""
    count = min(max(round(p["loads"]), 2), MAX_TRAPS)
    positions = sorted(p[f"pos_{k}"] for k in range(1, count + 1))
    for k in range(1, count):
        positions[k] = max(positions[k], positions[k - 1] + 0.03)
    return [(k, min(pos, 0.98)) for k, pos in enumerate(positions, 1)]


def _chain_loads(arm: Conductor, kind: str, p: dict[str, float]) -> list[LumpedLoad]:
    """Several coils (or several capacitors) in series along an arm, each with its own value."""
    loads = []
    for k, pos in _spread(p):
        if kind == "multicoil":
            loads.append(LumpedLoad(id=f"coil_{k}_{arm.id}", type="coil", conductor_id=arm.id, position_norm=round(pos, 4),
                                    l_uh=p[f"l_uh_{k}"], q_factor=p["q_factor"]))
        else:
            loads.append(LumpedLoad(id=f"capacitor_{k}_{arm.id}", type="capacitor", conductor_id=arm.id,
                                    position_norm=round(pos, 4), c_pf=p[f"c_pf_{k}"], q_factor=p["q_factor"]))
    return loads


def _hats(antenna: Antenna, arms: list[Conductor], length_m: float) -> tuple[list[Node], list[Conductor]]:
    """Two wires across each free end of an arm, level with the arm's end and at right angles to it."""
    nodes = {n.id: np.array(n.xyz) for n in antenna.nodes}
    new_nodes, new_wires = [], []
    for arm in arms:
        tip, root = nodes[arm.to], nodes[arm.from_]
        along = (tip - root) * np.array([1.0, 1.0, 0.0])
        across = (np.array([-along[1], along[0], 0.0]) / np.linalg.norm(along) if np.linalg.norm(along) > 1e-6
                  else np.array([1.0, 0.0, 0.0]))
        for k, sign in enumerate((1, -1), 1):
            end = tip + sign * length_m * across
            name = f"hat_{arm.to}{k}"
            new_nodes.append(Node(id=name, xyz=tuple(float(round(v, 4)) for v in end)))
            new_wires.append(Conductor(id=name, **{"from": arm.to}, to=name, diameter_mm=5.0, material="aluminium"))
    return new_nodes, new_wires


def _fold_backs(antenna: Antenna, arms: list[Conductor], gap_m: float, fold_m: float) -> tuple[list[Node], list[Conductor]]:
    """The end of each arm turned back on itself: a wire ``gap_m`` above the end (to the side for a vertical arm) and then
    ``fold_m`` back along the arm. The arm is electrically longer than it is wide, the usual linear loading."""
    nodes = {n.id: np.array(n.xyz) for n in antenna.nodes}
    new_nodes, new_wires = [], []
    for arm in arms:
        tip, root = nodes[arm.to], nodes[arm.from_]
        along = (tip - root) / np.linalg.norm(tip - root)
        side = np.array([0.0, 0.0, 1.0]) if abs(along[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
        first, last = tip + gap_m * side, tip + gap_m * side - fold_m * along
        for name, point in ((f"fold_{arm.to}1", first), (f"fold_{arm.to}2", last)):
            new_nodes.append(Node(id=name, xyz=tuple(float(round(v, 4)) for v in point)))
        for name, start, end in ((f"fold_{arm.to}a", arm.to, f"fold_{arm.to}1"),
                                 (f"fold_{arm.to}b", f"fold_{arm.to}1", f"fold_{arm.to}2")):
            new_wires.append(Conductor(id=name, **{"from": start}, to=end, diameter_mm=arm.diameter_mm,
                                       material=arm.material))
    return new_nodes, new_wires


def _make_variant(base: str, kind: str) -> Template:
    template = TEMPLATES[base]
    length_param, _ = LOADABLE[base]
    params = dict(template.params)
    extra = {
        "coil": {"l_uh": Param(30, 1, 300, "uH"), "coil_pos": Param(0.6, 0.15, 0.9, "")},
        "cap": {"c_pf": Param(200, 10, 2000, "pF"), "cap_pos": Param(0.5, 0.15, 0.9, "")},
        "trap": {"l_uh": Param(20.4, 1, 100, "uH"), "f_trap_mhz": Param(7.05, 1.8, 30, "MHz"),
                 "trap_pos": Param(0.5, 0.1, 0.95, "")},
        "multitrap": {"traps": Param(3, 2, MAX_TRAPS, ""), "l_uh": Param(1.0, 0.3, 30, "uH"),
                      **{f"section_{k}_m": Param((2.4, 1.2, 1.5, 2.0)[k - 1], 0.3, 30, "m")
                         for k in range(1, MAX_TRAPS + 1)},
                      "tail_m": Param(2.5, 0.3, 30, "m"),
                      **{f"f_trap_{k}_mhz": Param(round(28.4 / 2 ** (k - 1), 1), 1.8, 30, "MHz")
                         for k in range(1, MAX_TRAPS + 1)}},
        "hat": {"l_uh": Param(20, 1, 300, "uH"), "coil_pos": Param(0.6, 0.15, 0.9, ""),
                "hat_m": Param(1.0, 0.3, 4, "m")},
        "multicoil": {"loads": Param(3, 2, MAX_TRAPS, ""),
                      **{f"l_uh_{k}": Param(20, 1, 300, "uH") for k in range(1, MAX_TRAPS + 1)},
                      **{f"pos_{k}": Param((0.2, 0.4, 0.6, 0.8)[k - 1], 0.05, 0.95, "") for k in range(1, MAX_TRAPS + 1)}},
        "multicap": {"loads": Param(3, 2, MAX_TRAPS, ""),
                     **{f"c_pf_{k}": Param(200, 10, 2000, "pF") for k in range(1, MAX_TRAPS + 1)},
                     **{f"pos_{k}": Param((0.2, 0.4, 0.6, 0.8)[k - 1], 0.05, 0.95, "") for k in range(1, MAX_TRAPS + 1)}},
        "tapped": {"coil_pos": Param(0.85, 0.05, 0.95, ""), "cap_pos": Param(0.05, 0.03, 0.95, ""),
                   **{f"section_{k}_m": Param((2.4, 1.1, 1.5, 3.0)[k - 1], 0.3, 30, "m") for k in range(1, MAX_TRAPS + 1)},
                   **{f"band_{k}_m": Param((40, 20, 15, 10, 0, 0)[k - 1], 0, 160, "m") for k in range(1, MAX_TAPS + 1)},
                   **{f"l_uh_{k}": Param(10, 0.01, 300, "uH") for k in range(1, MAX_TAPS + 1)},
                   **{f"c_pf_{k}": Param(1000, 10, 5000, "pF") for k in range(1, MAX_TAPS + 1)}},
        "linear": {"fold_m": Param(1.0, 0.3, 6, "m"), "gap_m": Param(0.2, 0.1, 1.0, "m")},
    }[kind]
    params.update(extra)
    params["q_factor"] = Param(150, 10, 1000, "")
    if kind in ("multitrap", "tapped"):  # the sections set the length of the arms
        del params[length_param]

    def build_variant(o: np.ndarray, p: dict[str, float]) -> Antenna:
        base_values = {k: p[k] for k in template.params if k in p}
        if kind in ("multitrap", "tapped"):
            base_values[length_param] = (_trap_length(p) if kind == "multitrap" else _tap_length(p)) * LOADABLE[base][1]
        antenna = template.build(o, base_values)
        arms = _arms(antenna)
        if kind == "tapped":
            loads = [x for arm in arms for x in _tapped_loads(arm, p)]
        elif kind in ("multicoil", "multicap"):
            loads = [x for arm in arms for x in _chain_loads(arm, kind, p)]
        else:
            loads = [] if kind == "linear" else [x for arm in arms for x in _arm_loads(arm, kind, p)]
        update: dict = {"lumped_loads": [*antenna.lumped_loads, *loads],
                        "family": base}
        if kind == "hat":
            nodes, wires = _hats(antenna, arms, p["hat_m"])
            update |= {"nodes": [*antenna.nodes, *nodes], "conductors": [*antenna.conductors, *wires]}
        if kind == "linear":
            nodes, wires = _fold_backs(antenna, arms, p["gap_m"], p["fold_m"])
            update |= {"nodes": [*antenna.nodes, *nodes], "conductors": [*antenna.conductors, *wires]}
        return antenna.model_copy(update=update)

    return Template(variant_name(base, kind), params, build_variant)


for _base in LOADABLE:
    for _kind in KINDS:
        TEMPLATES[variant_name(_base, _kind)] = _make_variant(_base, _kind)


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
