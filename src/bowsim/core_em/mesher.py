"""Turn a project into a NEC-2 wire model.

Feedpoint topology (the antenna conductor is split, and the source sits on a short gap wire):

    other arm / counterpoise wires          antenna conductor
    ...------------------------o C ==[EX]== H o------------------------...
                               |
                             [balun Z_cm]   (LD 4 on the first shield segment)
                               |
                             shield (one wire along the cable route)
                               |
                             [chokes]       (LD 4 on the matching segments)
                               |
                             shack end --- down-lead --- [rod R] (above ground)

C is the gap end nearer to the conductor's ``from`` node. The differential mode of the coax is
not part of the NEC model: it is handled by the RF chain (bowsim.rf_chain).
"""

from __future__ import annotations

import itertools
from cmath import rect
from math import ceil, pi, radians
from typing import Self

import numpy as np

from bowsim.antenna.mechanics import sag, wire_points
from bowsim.core_em.geometry import edge_collides, segment_distance
from bowsim.core_em.loads import insulation_inductance, load_impedance
from bowsim.core_em.model import Line, Load, WireModel
from bowsim.core_em.roof import roof_grid
from bowsim.schema.catalogues import CONDUCTIVITY, PRESETS, dielectric
from bowsim.schema.footprint import balcony_outline
from bowsim.schema.models import Building, Feature, Obstacle, Project, Tap

C0 = 299_792_458.0
SHIELD_RADIUS = 0.0036  # m, typical outer conductor of an RG-213 / LMR-400 class cable
LEAD_RADIUS = 0.002  # m, ground down-lead and rod stub
FEED_SNAP_M = 0.3  # m, a cable ending this close to the feedpoint is meant to end on it
MIN_GRID_RADIUS = 0.01  # m, a grid wire is not thinned below this near the antenna
MAX_GRID_SPACING = 2.0  # m, keeps the equivalent radius small against building dimensions
METAL_GRID_WARNING = "metal surfaces are wire grids with equivalent radius spacing/(2 pi)"


def wavelength(f_mhz: float) -> float:
    return C0 / (f_mhz * 1e6)


def _segments(length: float, maximum: float) -> int:
    return max(1, ceil(length / maximum - 1e-9))


# --- antenna -----------------------------------------------------------------

def _antenna(model: WireModel, project: Project, seg: float, f_mhz: float, feed_len: float) -> np.ndarray:
    """Mesh the antenna and return the position of the cold feed terminal C."""
    antenna = project.antenna
    pos = {n.id: np.array(n.xyz, float) for n in antenna.nodes}
    feed_c = None
    for c in antenna.conductors:
        p0, p1 = pos[c.from_], pos[c.to]
        span = float(np.linalg.norm(p1 - p0))
        if span < 1e-3:
            raise ValueError(f"conductor '{c.id}' has zero length")
        pieces = 8 if sag(c, p0, p1) > 0.05 else 1
        curve = wire_points(c, p0, p1, pieces)
        cum = np.linspace(0.0, 1.0, pieces + 1)

        def at(t: float, curve=curve, cum=cum) -> np.ndarray:
            return np.array([np.interp(t, cum, curve[:, k]) for k in range(3)])

        cuts = set(cum.tolist())
        gap = None
        if antenna.feed.conductor_id == c.id:
            width = min(feed_len, span / 3) / span
            a = min(max(antenna.feed.position_norm - width / 2, 0.0), 1.0 - width)
            a = 0.0 if a < width / 2 else (1.0 - width if a > 1.0 - 1.5 * width else a)
            gap = (a, a + width)
            # Drop sag breakpoints near the gap: they would leave sliver segments beside the source.
            cuts = {t for t in cuts if t in (0.0, 1.0) or not a - width / 2 < t < a + 1.5 * width} | {a, a + width}
        acc = 0.0
        for s in c.sections:
            acc += s.fraction
            cuts.add(min(acc, 1.0))
        if c.sections:
            model.note(f"conductor '{c.id}': radius steps are modelled without the Leeson correction, "
                       "expect resonance errors on tapered elements")
        ts = sorted(cuts)
        loads = [(l, l.position_norm) for l in antenna.lumped_loads if l.conductor_id == c.id]
        placed: set[str] = set()
        for t0, t1 in itertools.pairwise(ts):
            if t1 - t0 < 1e-9:
                continue
            a, b = at(t0), at(t1)
            radius = c.diameter_mm / 2000.0
            mid, acc = (t0 + t1) / 2, 0.0
            for s in c.sections:
                acc += s.fraction
                if mid <= acc + 1e-9:
                    radius = s.diameter_mm / 2000.0
                    break
            is_gap = gap is not None and abs(t0 - gap[0]) < 1e-9
            n = _segments(float(np.linalg.norm(b - a)), seg)
            if is_gap:
                n += 1 - n % 2  # odd, so the source stays at the middle of the feed section
            index = model.add(a, b, radius, n, "feed" if is_gap else "antenna", c.id)
            model.loads.append(Load(5, index, 1, n, (CONDUCTIVITY[c.material], 0.0, 0.0), "conductor"))
            if c.insulation:
                l_per_m = insulation_inductance(radius, c.insulation.thickness_mm / 1000, c.insulation.eps_r)
                model.loads.append(Load(2, index, 1, n, (0.0, l_per_m, 0.0), "insulation"))
                model.note("wire insulation is an equivalent distributed inductance (King/Wu sheath model)", True)
            if is_gap:
                model.source = (index, (n + 1) // 2)
                feed_c = a
            for load, p in loads:
                if load.id not in placed and t0 - 1e-9 <= p <= t1 + 1e-9:
                    z = load_impedance(load, f_mhz)
                    k = min(n, int((p - t0) / (t1 - t0) * n) + 1)
                    model.loads.append(Load(4, index, k, k, (z.real, z.imag, 0.0), f"load:{load.id}"))
                    placed.add(load.id)
    if feed_c is None:
        raise ValueError("the antenna is empty: draw wires or use Antenna > Insert template"
                         if not antenna.conductors else "feed conductor not found")
    return feed_c


def _on_feed_section(model: WireModel, project: Project, point: np.ndarray) -> bool:
    """Whether a cable route ends on the feed section, and so must not get an extra piece lying along the antenna.

    The user clicks on the middle of the section, the shield leaves from one of its ends. The marker is drawn on the
    straight line between the wire ends, which is above the wire when it sags: both lines count.
    """
    source = model.wires[model.source[0]]
    feed = project.antenna.feed
    wire = next(c for c in project.antenna.conductors if c.id == feed.conductor_id)
    ends = {n.id: np.array(n.xyz, float) for n in project.antenna.nodes}
    along = ends[wire.to] - ends[wire.from_]
    marker = ends[wire.from_] + feed.position_norm * along
    half = np.subtract(source.end, source.start) / 2
    chord = along / np.linalg.norm(along) * np.linalg.norm(half)
    for a, b in ((marker - chord, marker + chord), (np.array(source.start), np.array(source.end))):
        t = np.clip((point - a) @ (b - a) / ((b - a) @ (b - a)), 0.0, 1.0)
        if np.linalg.norm(a + t * (b - a) - point) < 0.05:
            return True
    return False


def _to_segment(point: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    ab = b - a
    t = np.clip(np.dot(point - a, ab) / max(np.dot(ab, ab), 1e-12), 0.0, 1.0)
    return float(np.linalg.norm(a + t * ab - point))


def _shield(model: WireModel, project: Project, feed_c: np.ndarray, seg: float, f_mhz: float) -> None:
    station = project.rf_station
    coax = station.coax
    if coax is None:
        model.note("no coaxial cable defined: the source floats at the feedpoint and no common mode is modelled")
        return
    z_min = max(0.001 * wavelength(f_mhz), 0.05)
    path = [np.array(p, float) for p in coax.path_xyz]
    # a route drawn to about the feedpoint, or past it, ends there: extended, it would come back over itself
    reaches = len(path) > 1 and (np.linalg.norm(path[-1] - feed_c) < FEED_SNAP_M
                                 or _to_segment(feed_c, path[-2], path[-1]) < 0.05)
    if not reaches and not _on_feed_section(model, project, path[-1]):
        path.append(feed_c)
        model.note("the cable route was extended to reach the feedpoint")
    else:
        path[-1] = feed_c
    for p in path:
        p[2] = max(p[2], z_min)
    model.note("the coax shield is a bare wire of radius "
               f"{SHIELD_RADIUS * 1000:g} mm; its jacket is not modelled", True)

    transformer = project.antenna.feed.transformer
    # (distance from feed, impedance, label)
    lumped = [(c.position_from_feed_m, complex(*c.z_cm_ohm), f"choke:{i}") for i, c in enumerate(coax.chokes)]
    if transformer.z_cm_ohm:
        lumped.append((0.0, complex(*transformer.z_cm_ohm), "balun_cm"))
    elif transformer.type != "none":
        model.note("transformer without z_cm_ohm: no common-mode isolation is assumed", True)

    if station.ground_system.radials and not (coax.shield_ground_at_shack and station.ground_system.type == "rod"):
        model.note("ground radials are only modelled when the shield is grounded to a rod; they were ignored")

    travelled = 0.0
    for a, b in zip(path[::-1][:-1], path[::-1][1:]):  # from the feedpoint to the shack
        length = float(np.linalg.norm(b - a))
        if length < 1e-3:
            continue
        n = _segments(length, seg)
        index = model.add(a, b, SHIELD_RADIUS, n, "shield", "coax")
        model.loads.append(Load(5, index, 1, n, (CONDUCTIVITY["copper"], 0.0, 0.0), "conductor"))
        for d, z, label in lumped:
            if travelled - 1e-9 <= d < travelled + length:
                k = min(n, int((d - travelled) / length * n) + 1)
                model.loads.append(Load(4, index, k, k, (z.real, z.imag, 0.0), label))
        travelled += length
    for d, _, label in lumped:
        if d >= travelled:
            model.note(f"{label} lies beyond the end of the cable ({travelled:.1f} m) and was ignored")

    if coax.shield_ground_at_shack and station.ground_system.type == "rod":
        end = path[0]
        stub = max(0.5, 2 * z_min)
        bottom = np.array([end[0], end[1], z_min])
        if end[2] - z_min > 0.05:
            model.add(end, bottom, LEAD_RADIUS, _segments(end[2] - z_min, seg), "ground", "down_lead")
        radials = station.ground_system.radials
        # Point the rod stub into the widest gap between radials.
        used = sorted(r.azimuth_deg for r in radials) or [270.0]
        if end[2] - z_min <= 0.05 and len(path) > 1:  # the cable leaves along the ground: keep the stub away from it
            dx, dy = (path[1] - path[0])[:2]
            if np.hypot(dx, dy) > 1e-3:
                used = sorted([*used, float(np.degrees(np.arctan2(dx, dy))) % 360])
        gaps = np.diff(used + [used[0] + 360])
        free = np.radians(used[int(gaps.argmax())] + gaps.max() / 2)
        tip = bottom + stub * np.array([np.sin(free), np.cos(free), 0])
        index = model.add(bottom, tip, LEAD_RADIUS, 1, "ground", "rod")
        for i, r in enumerate(radials, 1):
            a = np.radians(r.azimuth_deg)
            model.add(bottom, bottom + r.length_m * np.array([np.sin(a), np.cos(a), 0]), LEAD_RADIUS,
                      _segments(r.length_m, seg), "ground", f"radial{i}")
        if radials:
            model.note(f"buried radials cannot be modelled by NEC-2: they are raised to {z_min:.2f} m, so "
                       "ground losses are uncertain")
        model.loads.append(Load(4, index, 1, 1, (station.ground_system.resistance_ohm, 0.0, 0.0), "ground_rod"))
        model.note("NEC-2 cannot connect wires to a Sommerfeld-Norton ground: the ground rod is a "
                   f"{station.ground_system.resistance_ohm:g} ohm resistor on a short raised stub. "
                   "Common-mode results near the ground connection are rough estimates")


def _locate(model: WireModel, tap: Tap) -> tuple[int, int]:
    """(wire index, segment) at a fraction of a conductor's length."""
    parts = [(i, w, float(np.linalg.norm(np.subtract(w.end, w.start))))
             for i, w in enumerate(model.wires) if w.source == tap.conductor_id and w.role in ("antenna", "feed")]
    target = tap.position_norm * sum(length for _, _, length in parts)
    for index, wire, length in parts:
        if target <= length + 1e-9:
            break
        target -= length
    return index, min(wire.segments, int(target / length * wire.segments) + 1)


def _networks(model: WireModel, project: Project, lam: float) -> None:
    for s in project.antenna.sources:
        model.sources.append((*_locate(model, s.at), rect(s.magnitude, radians(s.phase_deg))))
    if model.sources:
        model.note("the network that drives the extra sources is not modelled: impedance is the driving point "
                   "of the main source with the others active")
    for number, line in enumerate(project.antenna.lines):
        start = _locate(model, line.start)
        conductance = 0.0
        if line.end:
            end = _locate(model, line.end)
        else:  # stub: terminate on a tiny, remote, uncoupled wire
            far = np.array([20 * lam + number * lam, 20 * lam, 20 * lam])
            end = (model.add(far, far + np.array([lam / 500, 0, 0]), lam * 1e-5, 1, "remote", line.id), 1)
            conductance = 1e10 if line.termination == "short" else 0.0
        model.lines.append(Line(start, end, -line.z0_ohm if line.crossed else line.z0_ohm,
                                line.length_m / line.velocity_factor, conductance))
        model.note("phasing lines and stubs are ideal, lossless NEC TL elements", True)


# --- objects -----------------------------------------------------------------

def _distance_to_antenna(model: WireModel, points: np.ndarray) -> float:
    """Smallest horizontal-and-vertical distance from sample points to any antenna or shield wire."""
    best = np.inf
    for w in model.wires:
        if w.role in ("antenna", "feed", "shield"):
            a, d = np.array(w.start), np.array(w.end) - np.array(w.start)
            t = np.clip((points - a) @ d / (d @ d), 0, 1)
            best = min(best, float(np.linalg.norm(points - (a + t[:, None] * d), axis=1).min()))
    return best


class _Grid:
    """Collects unique grid edges so that wires only meet at nodes."""

    JOIN_M = 0.005  # walls and roof compute a shared corner separately, and may differ by a millimetre

    def __init__(self) -> None:
        self.edges: dict[tuple, tuple] = {}
        self._nodes: dict[tuple[int, ...], list[tuple]] = {}

    def node(self, p) -> tuple:
        """The grid node at p: the one already there if it is within ``JOIN_M``."""
        cell = np.floor(np.asarray(p, float) / self.JOIN_M).astype(int)
        for offset in np.ndindex(3, 3, 3):
            for found in self._nodes.get(tuple(cell + offset - 1), ()):
                if np.linalg.norm(np.subtract(found, p)) <= self.JOIN_M:
                    return found
        new = tuple(np.round(p, 3))
        self._nodes.setdefault(tuple(cell), []).append(new)
        return new

    def edge(self, a: np.ndarray, b: np.ndarray, radius: float, sigma: float | None,
             r_per_m: float | None = None) -> None:
        ka, kb = self.node(a), self.node(b)
        if ka != kb:
            self.edges[tuple(sorted((ka, kb)))] = (radius, sigma, r_per_m)

    def quad(self, p00, p10, p11, p01, nu: int, nv: int, radius: float, sigma, r_per_m=None) -> None:
        u, v = np.linspace(0, 1, nu + 1)[:, None, None], np.linspace(0, 1, nv + 1)[None, :, None]
        g = (1 - u) * (1 - v) * p00 + u * (1 - v) * p10 + u * v * p11 + (1 - u) * v * p01
        for i in range(nu + 1):
            for j in range(nv + 1):
                if i < nu:
                    self.edge(g[i, j], g[i + 1, j], radius, sigma, r_per_m)
                if j < nv:
                    self.edge(g[i, j], g[i, j + 1], radius, sigma, r_per_m)

    def emit(self, model: WireModel, role: str, seg: float, taken: _Edges, cable: _Edges) -> None:
        """Add the edges as wires, except those that collide with the cable or a previous building."""
        own = _Edges()
        antenna = [w for w in model.wires if w.role in ("antenna", "feed")]
        for (a, b), (radius, sigma, r_per_m) in self.edges.items():
            fitted = _fitted_radius(np.array(a), np.array(b), radius, antenna)
            if fitted is None:
                model.note(f"{role}: the wire grid is opened where the antenna touches or nearly touches it; "
                           "no bond to the structure is modelled (rough estimate)", True)
                continue
            if fitted < radius:
                model.note(f"{role}: the antenna is close, so the grid wires there are thinned; closer than about "
                           "0.5 m from a wall the impedance is uncertain (rough estimate)", True)
                radius = fitted
            if _collides(np.array(a), np.array(b), radius, cable):
                model.note(f"{role}: the wire grid is opened where the cable or ground lead passes closer than 3 "
                           "radii; no bond to the structure is modelled (rough estimate)", True)
                continue
            if _collides(np.array(a), np.array(b), radius, own, 1.0):  # NEC rejects this geometry
                model.note(f"{role}: grid wires closer than one radius to each other were dropped", True)
                continue
            if _collides(np.array(a), np.array(b), radius, taken):
                model.note("grid wires that would overlap another object (adjoining buildings, a pole beside a fence) "
                           "were modelled once; the pole or the first structure is kept", True)
                continue
            own.append((a, b, radius))
            n = _segments(float(np.linalg.norm(np.subtract(a, b))), seg)
            index = model.add(a, b, radius, n, role, role)
            if sigma is not None:
                model.loads.append(Load(5, index, 1, n, (sigma, 0.0, 0.0), f"object:{role}"))
            if r_per_m is not None:
                model.loads.append(Load(2, index, 1, n, (r_per_m, 0.0, 0.0), f"object:{role}"))
        taken += own


def _fitted_radius(a: np.ndarray, b: np.ndarray, radius: float, antenna: list) -> float | None:
    """The radius a grid wire may have beside the antenna (3 radii clear of it), None if it has no room."""
    for w in antenna:
        clearance = segment_distance(a, b, np.asarray(w.start, float), np.asarray(w.end, float)) / 3.0
        if clearance < max(MIN_GRID_RADIUS, w.radius):
            return None
        radius = min(radius, 0.999 * clearance)
    return radius


class _Edges:
    """Edges (start, end, radius) kept in arrays, so that the collision test runs in compiled code."""

    def __init__(self, edges=()) -> None:
        self.count = 0
        self.starts, self.ends, self.radii = np.empty((64, 3)), np.empty((64, 3)), np.empty(64)
        self.extend(edges)

    def append(self, edge) -> None:
        a, b, radius = edge
        if self.count == len(self.radii):
            self.starts, self.ends = np.concatenate([self.starts] * 2), np.concatenate([self.ends] * 2)
            self.radii = np.concatenate([self.radii] * 2)
        self.starts[self.count], self.ends[self.count], self.radii[self.count] = a, b, radius
        self.count += 1

    def extend(self, edges) -> None:
        for edge in edges:
            self.append(edge)

    def __iadd__(self, edges) -> Self:
        self.extend(edges)
        return self

    def __iter__(self):
        return iter(zip(self.starts[:self.count], self.ends[:self.count], self.radii[:self.count], strict=True))


def _collides(a: np.ndarray, b: np.ndarray, radius: float, taken: _Edges, factor: float = 3.0) -> bool:
    """True if edge a-b overlaps, or passes within ``factor`` radii of, an edge without meeting it at a node."""
    return edge_collides(a, b, radius, taken.starts, taken.ends, taken.radii, taken.count, factor)


def _merge_short_sides(fp: list[np.ndarray], shortest: float) -> list[np.ndarray]:
    """Drop corners that would put two grid posts inside each other."""
    fp = list(fp)
    while len(fp) > 3:
        lengths = [float(np.linalg.norm(fp[(i + 1) % len(fp)] - fp[i])) for i in range(len(fp))]
        i = int(np.argmin(lengths))
        if lengths[i] >= shortest:
            break
        del fp[(i + 1) % len(fp)]
    return fp


def _building(model: WireModel, b: Building, spacing: float, radius_limit: float, lam: float,
              reactive: bool, seg: float, f_mhz: float,
              taken: _Edges, cable: _Edges) -> None:
    fp = [np.array([x, y, 0.0]) for x, y in b.footprint_xy]
    spacing = min(spacing, MAX_GRID_SPACING)
    metal_radius = spacing / (2 * pi)
    corners = len(fp)
    fp = _merge_short_sides(fp, 3 * metal_radius)
    if len(fp) < corners:
        model.note(f"{b.id}: walls shorter than {3 * metal_radius:.2f} m were merged in the wire grid", True)
    z_min = max(0.001 * lam, 1.5 * metal_radius)  # the grid wires must clear the ground
    top = np.array([0.0, 0.0, b.eave_height_m])
    low = np.array([0.0, 0.0, z_min])
    samples = np.array([p + np.array([0, 0, z]) for p in fp for z in np.linspace(z_min, b.eave_height_m, 4)])
    distance = _distance_to_antenna(model, samples)
    conductive = b.wall_material in ("reinforced_concrete", "metal_frame")
    metal_parts = b.roof.material == "sheet_metal" or b.roof.pv_polygons_3d or b.metal_gutters or b.downpipes_xy
    if distance > radius_limit:
        model.excluded.append({"id": b.id, "reason": f"{distance:.0f} m away, outside the {radius_limit:.0f} m "
                               "wire-grid radius", "far": "yes"})
        return
    walls = conductive or (reactive and distance < lam / (2 * pi))
    if not walls and not metal_parts:
        why = ("ignored in the draft preset" if not reactive else
               f"beyond the reactive zone (lambda/2pi = {lam / (2 * pi):.1f} m)")
        model.excluded.append({"id": b.id, "reason": f"{b.wall_material} walls {why}; no metal parts"})
        return

    n = len(fp)
    counts = [_segments(float(np.linalg.norm(fp[(i + 1) % n] - fp[i])), spacing) for i in range(n)]
    if n == 4:  # opposite edges share the count so wall and roof nodes coincide
        counts = [max(counts[i], counts[(i + 2) % 4]) for i in range(4)]
    levels = _segments(b.eave_height_m - z_min, spacing)
    grid = _Grid()
    parts = []
    if walls:
        r_per_m = sigma = None
        if b.wall_material == "reinforced_concrete":
            _, s, src = dielectric("reinforced_concrete", f_mhz)
            r_per_m = 1.0 / (s * spacing * 0.2)
            model.note(f"reinforced concrete: rebar cage loaded with 1/(sigma*spacing*0.2 m) ohm/m, sigma={s} S/m "
                       f"({src}); eps_r cannot be represented by NEC-2 wires (rough estimate)", True)
        elif b.wall_material == "metal_frame":
            sigma = CONDUCTIVITY["steel"]
        else:
            _, s, src = dielectric(b.wall_material, f_mhz)
            r_per_m = 1.0 / (s * spacing * 0.2)
            model.note(f"{b.wall_material} walls: ROUGH ESTIMATE with a resistively loaded grid, assumed 0.2 m "
                       f"thickness, sigma from {src}. Compare with the draft preset, which omits them", True)
        for i in range(n):
            a, c = fp[i], fp[(i + 1) % n]
            grid.quad(a + low, c + low, c + top, a + top, counts[i], levels, metal_radius, sigma, r_per_m)
        parts.append(f"{b.wall_material} walls")
        model.note(f"building grids stop {z_min:.2f} m above ground and are not connected to it", True)

    roof_metal = b.roof.material == "sheet_metal"
    if roof_metal or (walls and b.wall_material == "reinforced_concrete" and b.roof.material == "concrete"):
        sigma = CONDUCTIVITY["aluminium" if roof_metal else "steel"]
        pitched = b.roof.type in ("gable", "shed")
        if pitched and b.roof.ridge_height_m is None:
            raise ValueError(f"building '{b.id}': a {b.roof.type} roof needs ridge_height_m")
        if b.roof.type == "hip" or (b.roof.type == "flat" and n != 4):
            model.excluded.append({"id": f"{b.id}/roof", "reason": f"{b.roof.type} roof on a {n}-sided footprint "
                                   "is not supported by the mesher (only gable and shed, or flat on four corners)"})
        elif b.roof.type == "shed" or (pitched and (n != 4 or b.roof.ridge_angle_deg or b.roof.ridge_offset_m)):
            for p, q in roof_grid(b, fp, counts, spacing, 2 * metal_radius):
                grid.edge(p, q, metal_radius, sigma)
            parts.append("roof")
        elif b.roof.type == "flat":
            grid.quad(*(p + top for p in fp), counts[0], counts[1], metal_radius, sigma)
            parts.append("roof")
        else:
            # Rotate the corners so that edge 0 is parallel to the ridge.
            edge = fp[1] - fp[0]
            along_x = abs(edge[0]) >= abs(edge[1])
            k = 0 if along_x == (b.roof.ridge_axis == "X") else 1
            q = [fp[(k + i) % 4] for i in range(4)]
            nu = counts[k]
            z = np.array([0.0, 0.0, b.roof.ridge_height_m])
            r0, r1 = (q[0] + q[3]) / 2 + z, (q[1] + q[2]) / 2 + z
            nv = _segments(float(np.linalg.norm(r0 - q[0] - top)), spacing)
            grid.quad(q[0] + top, q[1] + top, r1, r0, nu, nv, metal_radius, sigma)
            grid.quad(q[3] + top, q[2] + top, r1, r0, nu, nv, metal_radius, sigma)
            parts.append("roof")
        model.note(METAL_GRID_WARNING, True)
    elif b.roof.material != "sheet_metal":
        model.excluded.append({"id": f"{b.id}/roof", "reason": f"{b.roof.material} roof covering is not modelled"})

    if b.metal_gutters:
        for i in range(n):
            a, c = fp[i] + top, fp[(i + 1) % n] + top
            pts = np.linspace(a, c, counts[i] + 1)
            for p, q in itertools.pairwise(pts):
                grid.edge(p, q, 0.05, CONDUCTIVITY["aluminium"])
        parts.append("gutters")
    for x, y in b.downpipes_xy:
        pts = np.linspace([x, y, z_min], [x, y, b.eave_height_m], levels + 1)
        for p, q in itertools.pairwise(pts):
            grid.edge(p, q, 0.04, CONDUCTIVITY["aluminium"])
        parts.append("downpipe")
    for poly in b.roof.pv_polygons_3d:
        for i in range(len(poly)):
            grid.edge(np.array(poly[i]), np.array(poly[(i + 1) % len(poly)]), 0.015, CONDUCTIVITY["aluminium"])
        parts.append("PV frame")
    if grid.edges:
        grid.emit(model, b.id, 0.1 * lam, taken, cable)  # split only where NEC requires it
        model.included.append({"id": b.id, "method": "MoM wire grid", "parts": ", ".join(dict.fromkeys(parts))})
    else:
        model.excluded.append({"id": b.id, "reason": "nothing that the mesher can model"})
        return
    model.note(f"building wire grids use a spacing of at most {MAX_GRID_SPACING:g} m at every frequency", True)


def _obstacle(model: WireModel, o: Obstacle, radius_limit: float, lam: float, reactive: bool,
              spacing: float, seg: float, taken: _Edges) -> None:
    z_min = max(0.001 * lam, 0.1)
    if o.type == "overhead_line":
        pts = [np.array(p, float) for p in o.path_xyz]
    else:
        base = np.array(o.base_xyz, float)
        base[2] = max(base[2], z_min)
        pts = [base, base + np.array([0, 0, o.height_m])]
    samples = np.vstack([np.linspace(a, b, 8) for a, b in itertools.pairwise(pts)])
    distance = _distance_to_antenna(model, samples)
    limit, reason = radius_limit, "outside the wire-grid radius"
    loads: list[tuple[int, tuple]] = [(5, (CONDUCTIVITY["steel" if o.type == "pole" else "aluminium"], 0.0, 0.0))]
    radius = o.diameter_mm / 2000.0
    if o.type == "tree":
        if not reactive:
            model.excluded.append({"id": o.id, "reason": "trees are ignored in the draft preset"})
            return
        if o.trunk_sigma_s_m is None:
            model.excluded.append({"id": o.id, "reason": "tree without trunk_sigma_s_m: no sourced default exists"})
            return
        limit, reason = min(radius_limit, lam / (2 * pi)), "outside the reactive zone"
        loads = [(5, (o.trunk_sigma_s_m, 0.0, 0.0))]
        model.note("trees are a single lossy trunk conductor, without crown (ROUGH ESTIMATE)", True)
    if distance > limit:
        model.excluded.append({"id": o.id, "reason": f"{distance:.0f} m away, {reason} ({limit:.1f} m)"})
        return
    for a, b in itertools.pairwise(pts):
        n = _segments(float(np.linalg.norm(b - a)), min(seg, spacing))
        index = model.add(a, b, radius, n, o.id, o.id)
        taken.append((a, b, radius))  # grids of buildings and fences open where this wire is
        for kind, values in loads:
            model.loads.append(Load(kind, index, 1, n, values, f"object:{o.id}"))
    model.included.append({"id": o.id, "method": "MoM wire", "parts": o.type})


def _feature(model: WireModel, f: Feature, spacing: float, radius_limit: float, lam: float, taken: _Edges,
             cable: _Edges, f_mhz: float) -> None:
    """Metal parts and reinforced-concrete balcony floors as wire grids (project specification 3.3)."""
    metal = f.material == "metal" and f.height_m > 0
    slab = f.type == "balcony" and f.concrete_slab and f.depth_m > 0
    if not metal and not slab:
        why = ("NEC-2 wires cannot represent a water volume" if f.type == "pool"
               else f"{f.material} {f.type} without metal parts is not modelled")
        model.excluded.append({"id": f.id, "reason": why})
        return
    spacing = min(spacing, MAX_GRID_SPACING)
    z_min = max(0.001 * lam, 1.5 * spacing / (2 * pi))
    base = max(f.base_m, z_min)
    top = max(f.base_m + f.height_m, base + 0.2)
    if f.type == "balcony":
        a, b, c, d = (np.array([*q, base]) for q in balcony_outline(f))
        runs = [(b, c), (c, d), (d, a)]  # front and sides, not the wall
    else:
        points = [np.array([*q, base]) for q in f.points_xy]
        runs = list(itertools.pairwise(points + points[:1] if f.type == "pool" else points))
    samples = np.vstack([np.linspace(p, q, 5) for p, q in runs])
    distance = _distance_to_antenna(model, samples)
    if distance > radius_limit:
        model.excluded.append({"id": f.id, "reason": f"{distance:.0f} m away, outside the {radius_limit:.0f} m "
                               "wire-grid radius"})
        return
    grid = _Grid()
    up = np.array([0.0, 0.0, top - base])
    if metal:
        sigma = CONDUCTIVITY["steel"]
        for p, q in runs:
            length = float(np.linalg.norm(q - p))
            cell = min(spacing, length)
            grid.quad(p, q, q + up, p + up, _segments(length, spacing), _segments(top - base, spacing),
                      min(cell, top - base) / (2 * pi) / 2, sigma)
        model.note("metal railings, grilles and fences are steel wire frames: bars closer than the grid spacing "
                   "are not resolved (rough estimate)", True)
    if slab:
        _, s, src = dielectric("reinforced_concrete", f_mhz)
        nu = _segments(float(np.linalg.norm(b - a)), spacing)
        nv = _segments(f.depth_m, spacing)
        grid.quad(a, b, c, d, nu, nv, min(spacing, f.depth_m) / (2 * pi), None, 1.0 / (s * spacing * 0.2))
        model.note(f"concrete balcony floors: loaded grid, sigma={s} S/m ({src}); rough estimate", True)
    grid.emit(model, f.id, 0.1 * lam, taken, cable)
    if any(w.role == f.id for w in model.wires):
        model.included.append({"id": f.id, "method": "MoM wire grid", "parts": f.type})
    else:
        model.excluded.append({"id": f.id, "reason": "its wires would overlap the cable or other objects"})


def mesh(project: Project, f_mhz: float, preset: str | None = None, objects: bool = True,
         refine: float = 1.0, design_f_mhz: float | None = None) -> WireModel:
    """Build the wire model at ``f_mhz``.

    ``objects=False`` gives the reference scenario (antenna, cable, flat ground). ``refine`` divides
    all segment lengths (convergence test). ``design_f_mhz`` sets the frequency that fixes the mesh,
    so that a sweep over one band can reuse the same geometry.
    """
    spec = PRESETS[preset or project.project_meta.quality_preset]
    lam_min = wavelength(design_f_mhz or f_mhz)
    lam = wavelength(f_mhz)
    seg = lam_min / spec.segment_div / refine
    model = WireModel()
    # The feed section has a length that depends neither on preset nor on refinement: moving the
    # source along an end-fed wire changes the impedance strongly.
    feed_c = _antenna(model, project, seg, f_mhz, lam_min / 20)
    _shield(model, project, feed_c, seg, f_mhz)
    _networks(model, project, lam)
    if objects:
        spacing = lam_min / spec.grid_div / refine
        radius_limit = spec.grid_radius_wl * lam
        taken = _Edges()
        cable = _Edges((w.start, w.end, w.radius) for w in model.wires if w.role in ("shield", "ground"))
        for o in project.environment.obstacles:  # poles and trunks first: grids of other objects open around them
            _obstacle(model, o, radius_limit, lam, spec.reactive_dielectrics, spacing, seg, taken)
        for f in project.environment.features:  # before the walls: where they overlap, the metal is kept
            _feature(model, f, spacing, radius_limit, lam, taken, cable, f_mhz)
        for b in project.environment.buildings:
            _building(model, b, spacing, radius_limit, lam, spec.reactive_dielectrics, seg, f_mhz, taken, cable)
    else:
        for item in [*project.environment.buildings, *project.environment.obstacles, *project.environment.features]:
            model.excluded.append({"id": item.id, "reason": "reference scenario"})
    model.note("the NEC model uses flat ground around the antenna; elevation data only changes the far field", True)
    return model
