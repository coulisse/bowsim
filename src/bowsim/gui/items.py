"""Editable scene items of a project: geometry for drawing, and the operations on them."""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from math import cos, dist, radians, sin

import numpy as np

from bowsim import units
from bowsim.schema.footprint import mark_house, nearest_on_outline
from bowsim.schema.models import (
    Anchor,
    Box,
    Building,
    Choke,
    Coax,
    Conductor,
    Earthwork,
    Feature,
    LumpedLoad,
    Node,
    Obstacle,
    Project,
    Radial,
    Zone,
)

LAYER_OF = {"building": "buildings", "pv": "buildings", "downpipe": "buildings", "zone": "anchors", "boundary": "anchors", "feature": "buildings", "obstacle": "obstacles", "earthwork": "obstacles",
            "anchor": "anchors", "box": "forbidden", "node": "antenna", "conductor": "antenna", "load": "antenna",
            "feed": "antenna", "source": "antenna", "cable": "cable", "choke": "cable", "radial": "cable",
            "shack": "station"}


@dataclass
class Item:
    ref: tuple[str, object]
    points: list[np.ndarray]  # draggable vertices, or the single position
    closed: bool = False
    draggable: bool = True
    label: str = ""
    height: float = 0.0  # extrusion for buildings, obstacles and boxes
    radius: float = 0.0  # circle drawn around the position (terrain edits)


def _p(*v) -> np.ndarray:
    return np.array(v, float)


def along(points: list[np.ndarray], distance: float) -> np.ndarray:
    for a, b in itertools.pairwise(points):
        length = float(np.linalg.norm(b - a))
        if distance <= length and length:
            return a + (b - a) * distance / length
        distance -= length
    return points[-1]


def conductor_ends(project: Project, conductor_id: str) -> tuple[np.ndarray, np.ndarray]:
    nodes = {n.id: n for n in project.antenna.nodes}
    c = next(c for c in project.antenna.conductors if c.id == conductor_id)
    return _p(*nodes[c.from_].xyz), _p(*nodes[c.to].xyz)


def _on(project: Project, conductor_id: str, position: float) -> np.ndarray:
    a, b = conductor_ends(project, conductor_id)
    return a + position * (b - a)


def items(project: Project) -> list[Item]:
    env, station, antenna = project.environment, project.rf_station, project.antenna
    out: list[Item] = []
    for b in env.buildings:
        out.append(Item(("building", b.id), [_p(x, y, 0) for x, y in b.footprint_xy], True,
                        label=f"{b.id} (est.)" if b.estimated else b.id, height=b.eave_height_m))
        for i, poly in enumerate(b.roof.pv_polygons_3d):
            out.append(Item(("pv", (b.id, i)), [_p(*q) for q in poly], True, label="PV"))
        for i, (x, y) in enumerate(b.downpipes_xy):
            out.append(Item(("downpipe", (b.id, i)), [_p(x, y, 0)], height=b.eave_height_m))
    for f in env.features:
        out.append(Item(("feature", f.id), [_p(x, y, f.base_m) for x, y in f.points_xy], f.type == "pool",
                        label=f.id, height=f.height_m))
    for zone in project.constraints.zones:
        out.append(Item(("zone", zone.id), [_p(x, y, 0) for x, y in zone.points_xy], True,
                        label=f"{zone.id} (max {units.fmt(zone.max_height_m)})", height=zone.max_height_m))
    if project.constraints.boundary_xy:
        out.append(Item(("boundary", 0), [_p(x, y, 0) for x, y in project.constraints.boundary_xy], True,
                        label="boundary"))
    for o in env.obstacles:
        points = [_p(*q) for q in o.path_xyz] if o.type == "overhead_line" else [_p(*o.base_xyz)]
        out.append(Item(("obstacle", o.id), points, label=o.id, height=o.height_m))
    for e in env.terrain_edits:
        out.append(Item(("earthwork", e.id), [_p(*e.centre_xy, 0)], label=f"{e.id} {'+' if e.height_m >= 0 else '-'}{units.fmt(abs(e.height_m))}", radius=e.radius_m))
    for a in project.constraints.anchors:
        out.append(Item(("anchor", a.id), [_p(*a.xyz)], label=a.id))
    for box in project.constraints.forbidden_boxes_3d:
        out.append(Item(("box", box.id), [_p(*box.min_xyz), _p(*box.max_xyz)], label=box.id,
                        height=box.max_xyz[2] - box.min_xyz[2]))
    out.append(Item(("shack", 0), [_p(*station.shack_xyz)], label="shack"))
    if station.coax:
        path = [_p(*q) for q in station.coax.path_xyz]
        out.append(Item(("cable", 0), path, label=station.coax.type))
        length = sum(float(np.linalg.norm(b - a)) for a, b in itertools.pairwise(path))
        for i, choke in enumerate(station.coax.chokes):
            at = along(path[::-1], min(choke.position_from_feed_m, length))
            out.append(Item(("choke", i), [at], label="choke"))
        for i, r in enumerate(station.ground_system.radials):
            start = _p(path[0][0], path[0][1], 0.1)
            end = start + r.length_m * _p(sin(radians(r.azimuth_deg)), cos(radians(r.azimuth_deg)), 0)
            out.append(Item(("radial", i), [start, end], draggable=False, label=f"radial {i + 1}"))
    for c in antenna.conductors:
        a, b = conductor_ends(project, c.id)
        out.append(Item(("conductor", c.id), [a, b], draggable=False, label=c.id))
    for load in antenna.lumped_loads:
        out.append(Item(("load", load.id), [_on(project, load.conductor_id, load.position_norm)], label=load.id))
    for i, s in enumerate(antenna.sources):
        out.append(Item(("source", i), [_on(project, s.at.conductor_id, s.at.position_norm)], label="source"))
    if antenna.conductors:
        out.append(Item(("feed", 0), [_on(project, antenna.feed.conductor_id, antenna.feed.position_norm)],
                        label="feed"))
    for n in antenna.nodes:
        out.append(Item(("node", n.id), [_p(*n.xyz)], label=n.id))
    return out


def next_id(prefix: str, existing) -> str:
    used = set(existing)
    number = 1
    while f"{prefix}{number}" in used:
        number += 1
    return f"{prefix}{number}"


def model_of(project: Project, ref):
    """The Pydantic object behind a reference (edited in place by the property panel)."""
    kind, key = ref
    env, antenna, station = project.environment, project.antenna, project.rf_station
    collections = {"building": env.buildings, "obstacle": env.obstacles, "anchor": project.constraints.anchors,
                   "box": project.constraints.forbidden_boxes_3d, "node": antenna.nodes, "feature": env.features,
                   "zone": project.constraints.zones, "earthwork": env.terrain_edits,
                   "conductor": antenna.conductors, "load": antenna.lumped_loads}
    if kind in collections:
        return next(o for o in collections[kind] if o.id == key)
    if kind == "choke":
        return station.coax.chokes[key]
    if kind == "radial":
        return station.ground_system.radials[key]
    if kind == "source":
        return antenna.sources[key]
    if kind == "line":
        return antenna.lines[key]
    return {"feed": antenna.feed, "cable": station.coax, "shack": station, "station": station,
            "meta": project.project_meta, "ground": env.ground_type,
            "ground_system": station.ground_system, "antenna": antenna}[kind]


def set_vertex(project: Project, ref, index: int, xyz: np.ndarray, anchor_id: str | None = None) -> None:
    """Move one draggable vertex."""
    kind, key = ref
    value = tuple(round(float(v), 3) for v in xyz)
    if kind == "building":
        model_of(project, ref).footprint_xy[index] = value[:2]
    elif kind == "pv":
        next(b for b in project.environment.buildings if b.id == key[0]).roof.pv_polygons_3d[key[1]][index] = value
    elif kind == "downpipe":
        b = next(b for b in project.environment.buildings if b.id == key[0])
        b.downpipes_xy[key[1]] = nearest_on_outline(b.footprint_xy, value[:2])[0]  # a downpipe stays on its wall
    elif kind == "earthwork":
        model_of(project, ref).centre_xy = value[:2]
    elif kind == "zone":
        model_of(project, ref).points_xy[index] = value[:2]
    elif kind == "boundary":
        project.constraints.boundary_xy[index] = value[:2]
    elif kind == "feature":
        model_of(project, ref).points_xy[index] = value[:2]
    elif kind == "obstacle":
        o = model_of(project, ref)
        if o.type == "overhead_line":
            o.path_xyz[index] = value
        else:
            o.base_xyz = value
    elif kind == "anchor":
        model_of(project, ref).xyz = value
    elif kind == "box":
        box = model_of(project, ref)
        corners = [list(box.min_xyz), list(box.max_xyz)]
        corners[index] = list(value)
        box.min_xyz = tuple(map(min, *corners))
        box.max_xyz = tuple(map(max, *corners))
    elif kind == "node":
        node = model_of(project, ref)
        node.xyz, node.anchor_id = value, anchor_id
    elif kind == "shack":
        project.rf_station.shack_xyz = value
    elif kind == "cable":
        project.rf_station.coax.path_xyz[index] = value
    elif kind in ("load", "feed", "source"):
        target = model_of(project, ref)
        where = target.at if kind == "source" else target
        a, b = conductor_ends(project, where.conductor_id)
        where.position_norm = round(float(np.clip((xyz - a) @ (b - a) / ((b - a) @ (b - a)), 0, 1)), 3)
    elif kind == "choke":
        path = [_p(*q) for q in project.rf_station.coax.path_xyz][::-1]
        best, travelled = (np.inf, 0.0), 0.0
        for a, b in itertools.pairwise(path):
            d = b - a
            t = float(np.clip((xyz - a) @ d / (d @ d), 0, 1))
            best = min(best, (float(np.linalg.norm(a + t * d - xyz)), travelled + t * float(np.linalg.norm(d))))
            travelled += float(np.linalg.norm(d))
        project.rf_station.coax.chokes[key].position_from_feed_m = round(best[1], 2)


def delete(project: Project, ref) -> None:
    kind, key = ref
    env, antenna, station = project.environment, project.antenna, project.rf_station
    if kind in ("building", "obstacle", "anchor", "box", "load", "feature", "zone", "earthwork"):
        collection = {"building": env.buildings, "obstacle": env.obstacles, "anchor": project.constraints.anchors,
                      "box": project.constraints.forbidden_boxes_3d, "load": antenna.lumped_loads,
                      "feature": env.features, "zone": project.constraints.zones,
                      "earthwork": env.terrain_edits}[kind]
        collection.remove(model_of(project, ref))
        if kind == "building":
            env.features = [f for f in env.features if f.building_id != key]
        if kind == "anchor":
            for n in antenna.nodes:
                if n.anchor_id == key:
                    n.anchor_id = None
    elif kind in ("pv", "downpipe"):
        b = next(b for b in env.buildings if b.id == key[0])
        del (b.roof.pv_polygons_3d if kind == "pv" else b.downpipes_xy)[key[1]]
    elif kind == "boundary":
        project.constraints.boundary_xy = []
    elif kind == "choke":
        del station.coax.chokes[key]
    elif kind == "radial":
        del station.ground_system.radials[key]
    elif kind == "source":
        del antenna.sources[key]
    elif kind == "line":
        del antenna.lines[key]
    elif kind == "cable":
        station.coax = None
    elif kind in ("conductor", "node"):
        gone = {key} if kind == "conductor" else {c.id for c in antenna.conductors if key in (c.from_, c.to)}
        if antenna.feed.conductor_id in gone:
            if any(c.id not in gone for c in antenna.conductors):
                raise ValueError("this would remove the fed conductor; move the feedpoint first")
            antenna.feed.conductor_id = ""  # nothing is left: the antenna is empty again
        antenna.conductors = [c for c in antenna.conductors if c.id not in gone]
        antenna.lumped_loads = [l for l in antenna.lumped_loads if l.conductor_id not in gone]
        antenna.sources = [s for s in antenna.sources if s.at.conductor_id not in gone]
        antenna.lines = [l for l in antenna.lines
                         if not {t.conductor_id for t in (l.start, l.end) if t} & gone]
        used = {n for c in antenna.conductors for n in (c.from_, c.to)}
        antenna.nodes = [n for n in antenna.nodes if n.id in used]
    else:
        raise ValueError(f"the {kind} cannot be deleted")


def transform(project: Project, refs, offset, angle_deg: float = 0.0, copy: bool = False) -> None:
    """Move and rotate (counter-clockwise seen from above, about the selection centre), or copy."""
    scene = {i.ref: i for i in items(project)}
    refs = [r for r in refs if r in scene]
    expanded = []
    for r in refs:  # a conductor moves with its two nodes
        if r[0] == "conductor":
            c = model_of(project, r)
            expanded += [("node", c.from_), ("node", c.to)]
        else:
            expanded.append(r)
    if not expanded:
        raise ValueError("nothing movable is selected")
    if not copy:  # balconies and grilles follow their building
        buildings = {r[1] for r in expanded if r[0] == "building"}
        expanded += [("feature", f.id) for f in project.environment.features if f.building_id in buildings]
    centre = np.mean([p for r in expanded for p in scene[r].points], axis=0)
    a = radians(angle_deg)
    rotation = np.array([[cos(a), -sin(a), 0], [sin(a), cos(a), 0], [0, 0, 1]])

    def move(p: np.ndarray) -> np.ndarray:
        return rotation @ (p - centre) + centre + np.asarray(offset, float)

    if copy:
        _copy(project, refs, move)
        return
    for r in dict.fromkeys(expanded):
        if scene[r].draggable and r[0] not in ("load", "feed", "choke", "source"):
            old = model_of(project, r).anchor_id if r[0] == "node" else None
            for i, p in enumerate(scene[r].points):
                set_vertex(project, r, i, move(p), old if np.allclose(move(p), p) else None)


def _copy(project: Project, refs, move) -> None:
    env, antenna = project.environment, project.antenna
    node_map: dict[str, str] = {}
    for ref in refs:
        kind, _ = ref
        if kind not in ("building", "obstacle", "anchor", "box", "conductor", "feature"):
            raise ValueError(f"a {kind} cannot be copied")
        source = model_of(project, ref)
        clone = source.model_copy(deep=True)

        def point(p) -> tuple:
            q = move(np.array([*p, 0][:3], float))
            return tuple(round(float(v), 3) for v in q[: len(p)])

        if kind == "conductor":
            for end in ("from_", "to"):
                old = getattr(source, end)
                if old not in node_map:
                    node = next(n for n in antenna.nodes if n.id == old)
                    node_map[old] = next_id("n", [n.id for n in antenna.nodes])
                    antenna.nodes.append(Node(id=node_map[old], xyz=point(node.xyz)))
                setattr(clone, end, node_map[old])
            clone.id = next_id("w", [c.id for c in antenna.conductors])
            antenna.conductors.append(clone)
        elif kind == "building":
            clone.id = next_id("building_", [b.id for b in env.buildings])
            clone.footprint_xy = [point(p) for p in source.footprint_xy]
            clone.downpipes_xy = [point(p) for p in source.downpipes_xy]
            clone.roof.pv_polygons_3d = [[point(p) for p in poly] for poly in source.roof.pv_polygons_3d]
            clone.is_host = False
            env.buildings.append(clone)
        elif kind == "feature":
            clone.id = next_id(f"{source.type}_", [f.id for f in env.features])
            clone.points_xy = [point(p) for p in source.points_xy]
            clone.building_id = None
            env.features.append(clone)
        elif kind == "obstacle":
            clone.id = next_id(f"{source.type}_", [o.id for o in env.obstacles])
            clone.base_xyz = point(source.base_xyz) if source.base_xyz else None
            clone.path_xyz = [point(p) for p in source.path_xyz]
            env.obstacles.append(clone)
        elif kind == "anchor":
            clone.id = next_id("anchor_", [a.id for a in project.constraints.anchors])
            clone.xyz = point(source.xyz)
            project.constraints.anchors.append(clone)
        else:
            clone.id = next_id("box_", [b.id for b in project.constraints.forbidden_boxes_3d])
            low, high = point(source.min_xyz), point(source.max_xyz)
            clone.min_xyz, clone.max_xyz = tuple(map(min, low, high)), tuple(map(max, low, high))
            project.constraints.forbidden_boxes_3d.append(clone)


# --- creation -----------------------------------------------------------------

def add_feature(project: Project, kind: str, points) -> tuple:
    """A fence (also a gate) or a pool drawn in plan view."""
    name = next_id(f"{kind}_", [f.id for f in project.environment.features])
    sizes = {"fence": {"height_m": 1.8}, "pool": {"height_m": 0.0, "depth_m": 1.5, "material": "masonry"}}[kind]
    project.environment.features.append(Feature(id=name, type=kind, points_xy=[tuple(p) for p in points], **sizes))
    return ("feature", name)


def add_zone(project: Project, points, max_height: float) -> tuple:
    name = next_id("area_", [z.id for z in project.constraints.zones])
    project.constraints.zones.append(Zone(id=name, points_xy=[tuple(p) for p in points], max_height_m=max_height))
    return ("zone", name)


def set_boundary(project: Project, points) -> tuple:
    project.constraints.boundary_xy = [tuple(p) for p in points]
    return ("boundary", 0)


def add_building(project: Project, footprint, eave: float) -> tuple:
    name = next_id("building_", [b.id for b in project.environment.buildings])
    project.environment.buildings.append(Building(id=name, footprint_xy=[tuple(p) for p in footprint],
                                                  eave_height_m=eave))
    if not any(b.is_host for b in project.environment.buildings):
        mark_house(project.environment.buildings)
    return ("building", name)


def add_obstacle(project: Project, kind: str, points) -> tuple:
    name = next_id(f"{kind}_", [o.id for o in project.environment.obstacles])
    if kind == "overhead_line":
        o = Obstacle(id=name, type=kind, path_xyz=[tuple(p) for p in points], diameter_mm=10)
    else:
        o = Obstacle(id=name, type=kind, base_xyz=tuple(points[0]), height_m=10.0,
                     crown_radius_m=3.0 if kind == "tree" else 0.0, diameter_mm=300 if kind == "tree" else 100)
    project.environment.obstacles.append(o)
    return ("obstacle", name)


def add_earthwork(project: Project, centre, height_m: float, radius_m: float) -> tuple:
    """A hill (positive height) or hollow (negative) with a slope of half its radius."""
    name = next_id("hill_" if height_m >= 0 else "hollow_", [e.id for e in project.environment.terrain_edits])
    project.environment.terrain_edits.append(
        Earthwork(id=name, centre_xy=tuple(centre[:2]), height_m=height_m, radius_m=radius_m, edge_m=radius_m / 2))
    return ("earthwork", name)


def add_anchor(project: Project, xyz) -> tuple:
    name = next_id("anchor_", [a.id for a in project.constraints.anchors])
    project.constraints.anchors.append(Anchor(id=name, xyz=tuple(xyz), max_load_kg=20.0, allow_feedpoint=True))
    return ("anchor", name)


def add_box(project: Project, corner_a, corner_b, z_low: float, z_high: float) -> tuple:
    name = next_id("box_", [b.id for b in project.constraints.forbidden_boxes_3d])
    low = (min(corner_a[0], corner_b[0]), min(corner_a[1], corner_b[1]), min(z_low, z_high))
    high = (max(corner_a[0], corner_b[0]), max(corner_a[1], corner_b[1]), max(z_low, z_high))
    project.constraints.forbidden_boxes_3d.append(Box(id=name, min_xyz=low, max_xyz=high))
    return ("box", name)


JOIN_TOL_M = 0.01


def _nearest_along(point: np.ndarray, a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    """(fraction along a-b, distance) of the point of the segment nearest to ``point``."""
    d = b - a
    t = float(np.clip((point - a) @ d / max(d @ d, 1e-12), 0.0, 1.0))
    return t, float(np.linalg.norm(a + t * d - point))


def _split_sections(sections, t: float) -> tuple[list, list]:
    first, second, start = [], [], 0.0
    for s in sections:
        end = start + s.fraction
        if min(end, t) - start > 1e-9:
            first.append(s.model_copy(update={"fraction": min((min(end, t) - start) / t, 1.0)}))
        if end - max(start, t) > 1e-9:
            second.append(s.model_copy(update={"fraction": min((end - max(start, t)) / (1 - t), 1.0)}))
        start = end
    return first, second


def split_conductor(project: Project, conductor_id: str, t: float, node_id: str) -> str:
    """Make ``node_id`` a junction at fraction ``t`` of a wire: the wire becomes two, what sits on it stays in place."""
    antenna = project.antenna
    wire = model_of(project, ("conductor", conductor_id))
    name = next_id("w", [c.id for c in antenna.conductors])
    first, second = _split_sections(wire.sections, t)
    rest = wire.model_copy(deep=True, update={"id": name, "from_": node_id, "sections": second, "cut_length_m": None})
    antenna.conductors.insert(antenna.conductors.index(wire) + 1, rest)
    wire.to, wire.sections, wire.cut_length_m = node_id, first, None
    taps = [antenna.feed, *antenna.lumped_loads, *(s.at for s in antenna.sources),
            *(tap for line in antenna.lines for tap in (line.start, line.end) if tap)]
    for tap in taps:
        if tap.conductor_id != conductor_id:
            continue
        if tap.position_norm <= t:
            tap.position_norm = round(min(tap.position_norm / t, 1.0), 4)
        else:
            tap.conductor_id, tap.position_norm = name, round(min((tap.position_norm - t) / (1 - t), 1.0), 4)
    return name


def join_nodes(project: Project, node_id: str, target_id: str) -> None:
    """Attach the wires of ``node_id`` to ``target_id``: from then on they move together."""
    antenna = project.antenna
    if any({c.from_, c.to} == {node_id, target_id} for c in antenna.conductors):
        raise ValueError("the two ends of a wire cannot be joined")
    for c in antenna.conductors:
        if c.from_ == node_id:
            c.from_ = target_id
        if c.to == node_id:
            c.to = target_id
    antenna.nodes = [n for n in antenna.nodes if n.id != node_id]


def detach(project: Project, node_id: str) -> None:
    """Give every wire of a junction an end of its own, moved a little along the wire so that they stay apart."""
    antenna = project.antenna
    wires = [c for c in antenna.conductors if node_id in (c.from_, c.to)]
    if len(wires) < 2:
        raise ValueError("only one wire ends here: there is nothing to detach")
    wires.sort(key=lambda c: c.id != antenna.feed.conductor_id)  # the fed wire keeps the node
    nodes = {n.id: n for n in antenna.nodes}
    here = _p(*nodes[node_id].xyz)
    for c in wires[1:]:
        end = "from_" if c.from_ == node_id else "to"
        away = _p(*nodes[c.to if end == "from_" else c.from_].xyz) - here
        length = float(np.linalg.norm(away))
        spot = here + away / length * min(0.5, length / 4)
        node = Node(id=next_id("n", [n.id for n in antenna.nodes]), xyz=tuple(round(float(v), 3) for v in spot))
        antenna.nodes.append(node)
        setattr(c, end, node.id)


def drop_target(project: Project, node_id: str, to_screen, cursor, pixels: float) -> tuple:
    """What a node dropped at ``cursor`` (screen) joins: (node id, None), (None, (wire id, fraction)) or neither."""
    antenna = project.antenna
    attached = [c for c in antenna.conductors if node_id in (c.from_, c.to)]
    own = {node_id, *(c.from_ for c in attached), *(c.to for c in attached)}
    cursor = np.asarray(cursor, float)
    nodes = {n.id: _p(*n.xyz) for n in antenna.nodes}
    close = []
    for other, xyz in nodes.items():
        d = float(np.linalg.norm(to_screen(xyz) - cursor))
        if other not in own and d < pixels:
            close.append((round(d), float(np.linalg.norm(xyz - nodes[node_id])), other))
    if close:
        return min(close)[2], None
    edges = []
    for c in antenna.conductors:
        if c in attached:
            continue
        a, b = to_screen(nodes[c.from_]), to_screen(nodes[c.to])
        if np.linalg.norm(b - a) < pixels:  # seen end on: no point of it can be told apart
            continue
        t, d = _nearest_along(cursor, a, b)
        if d < pixels / 2 and 0.02 < t < 0.98:
            edges.append((d, c.id, t))
    if edges:
        _, wire, t = min(edges)
        return None, (wire, t)
    return None, None


def drop_node(project: Project, node_id: str, xyz, anchor_id: str | None = None, node: str | None = None,
              wire: tuple[str, float] | None = None) -> None:
    """Move a node, or join it to the node or wire it was dropped on."""
    if node:
        join_nodes(project, node_id, node)
    elif wire:
        a, b = conductor_ends(project, wire[0])
        set_vertex(project, ("node", node_id), 0, a + wire[1] * (b - a))
        split_conductor(project, wire[0], wire[1], node_id)
    else:
        set_vertex(project, ("node", node_id), 0, np.asarray(xyz, float), anchor_id)


def add_wire(project: Project, ends) -> tuple:
    """``ends``: two (xyz, anchor id or None). Existing nodes at the same place are reused, and an end on the middle
    of a wire is joined to it."""
    antenna = project.antenna
    ids = []
    for xyz, anchor in ends:
        node = next((n for n in antenna.nodes if np.linalg.norm(np.subtract(n.xyz, xyz)) < 0.01), None)
        if node is None:
            node = Node(id=next_id("n", [n.id for n in antenna.nodes]), xyz=tuple(xyz), anchor_id=anchor)
            for c in antenna.conductors:
                t, d = _nearest_along(np.asarray(xyz, float), *conductor_ends(project, c.id))
                if d < JOIN_TOL_M and 0.001 < t < 0.999:
                    antenna.nodes.append(node)
                    split_conductor(project, c.id, t, node.id)
                    break
            else:
                antenna.nodes.append(node)
        ids.append(node.id)
    name = next_id("w", [c.id for c in antenna.conductors])
    antenna.conductors.append(Conductor(id=name, **{"from": ids[0]}, to=ids[1], tension_n=40.0))
    if antenna.feed.conductor_id not in {c.id for c in antenna.conductors}:  # the first wire of a new antenna
        antenna.feed.conductor_id, antenna.feed.position_norm = name, 0.5
    return ("conductor", name)


def add_load(project: Project, kind: str, conductor_id: str, position: float) -> tuple:
    name = next_id(f"{kind}_", [l.id for l in project.antenna.lumped_loads])
    values = {"coil": {"l_uh": 30.0, "q_factor": 200.0}, "trap": {"l_uh": 8.0, "q_factor": 200.0, "c_pf": 60.0},
              "capacitor": {"c_pf": 100.0, "q_factor": 200.0}, "resistor": {"r_ohm": 450.0}}[kind]
    project.antenna.lumped_loads.append(LumpedLoad(id=name, type=kind, conductor_id=conductor_id,
                                                   position_norm=round(position, 3), **values))
    return ("load", name)


def add_choke(project: Project, xyz) -> tuple:
    if project.rf_station.coax is None:
        raise ValueError("draw the cable first")
    project.rf_station.coax.chokes.append(Choke(position_from_feed_m=0, z_cm_ohm=(3000, 500)))
    ref = ("choke", len(project.rf_station.coax.chokes) - 1)
    set_vertex(project, ref, 0, np.asarray(xyz, float))
    return ref


def add_radial(project: Project, xyz) -> tuple:
    coax = project.rf_station.coax
    if coax is None:
        raise ValueError("draw the cable first: radials start at its shack end")
    d = np.asarray(xyz, float)[:2] - np.array(coax.path_xyz[0][:2])
    project.rf_station.ground_system.type = "rod"
    project.rf_station.ground_system.radials.append(
        Radial(length_m=round(max(float(np.linalg.norm(d)), 0.5), 2),
               azimuth_deg=round(float(np.degrees(np.arctan2(d[0], d[1]))) % 360, 1) % 360))
    return ("radial", len(project.rf_station.ground_system.radials) - 1)


SHACK_SNAP_M = 1.0


def set_cable(project: Project, points) -> tuple:
    points = [tuple(p) for p in points]
    if project.project_meta.station_id:
        # The shack belongs to the station, so the cable has to start where it already is.
        shack = project.rf_station.shack_xyz
        first, last = (dist(p[:2], shack[:2]) for p in (points[0], points[-1]))
        if first > SHACK_SNAP_M >= last:  # drawn from the antenna towards the shack
            points.reverse()
            first = last
        points = [shack, *points[1 if first <= SHACK_SNAP_M else 0:]]
    old = project.rf_station.coax
    if old:
        old.path_xyz = [tuple(p) for p in points]
    else:
        project.rf_station.coax = Coax(path_xyz=[tuple(p) for p in points])
    project.rf_station.shack_xyz = tuple(points[0])
    return ("cable", 0)
