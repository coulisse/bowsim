"""A station: the house and surroundings, described once and shared by many antenna projects.

An antenna file names its station (``station_id``) and does not contain it: the station is a separate file in
the stations folder, drawn once and used by as many antennas as you like. When the antenna is opened the station
content is put into the project. Older antenna files, and the "standalone copy" export, do carry a copy of the
station (``environment``, ``constraints`` and part of ``rf_station``) so that they open on another computer;
the library entry replaces that copy whenever it exists.
"""

from __future__ import annotations

import itertools
import json
import re
import shutil
import uuid
from math import hypot
from pathlib import Path

from pydantic import Field

from bowsim import paths
from bowsim.schema.models import XYZ, Atu, Constraints, Environment, Model, Origin, Project
from bowsim.terrain_gis import enu

STATION_VERSION = "1"
SAME_SITE_M = 1000.0  # a smaller move of the origin keeps every object where it is on Earth


def shift(project: Project, dx: float, dy: float) -> None:
    """Move every object of the project in plan view (to keep places when the origin moves)."""
    def move(v):
        return (round(v[0] + dx, 3), round(v[1] + dy, 3), *v[2:])

    for b in project.environment.buildings:
        b.footprint_xy = [move(v) for v in b.footprint_xy]
        b.downpipes_xy = [move(v) for v in b.downpipes_xy]
        b.roof.pv_polygons_3d = [[move(v) for v in poly] for poly in b.roof.pv_polygons_3d]
    for f in project.environment.features:
        f.points_xy = [move(v) for v in f.points_xy]
    for e in project.environment.terrain_edits:
        e.centre_xy = move(e.centre_xy)
    for o in project.environment.obstacles:
        o.base_xyz = move(o.base_xyz) if o.base_xyz else None
        o.path_xyz = [move(v) for v in o.path_xyz]
    for a in project.constraints.anchors:
        a.xyz = move(a.xyz)
    for zone in project.constraints.zones:
        zone.points_xy = [move(v) for v in zone.points_xy]
    project.constraints.boundary_xy = [move(v) for v in project.constraints.boundary_xy]
    for box in project.constraints.forbidden_boxes_3d:
        box.min_xyz, box.max_xyz = move(box.min_xyz), move(box.max_xyz)
    project.rf_station.shack_xyz = move(project.rf_station.shack_xyz)
    if project.rf_station.coax:
        project.rf_station.coax.path_xyz = [move(v) for v in project.rf_station.coax.path_xyz]
    for node in project.antenna.nodes:
        node.xyz = move(node.xyz)


def origin_offset(old: Origin, new: Origin) -> tuple[float, float]:
    """(dx, dy) that keeps an object in place when the origin moves from ``old`` to ``new``."""
    x, y = enu.to_enu(new.lat, new.lon, old.lat, old.lon)
    return float(x), float(y)


class Station(Model):
    station_version: str = STATION_VERSION
    id: str = Field(default_factory=lambda: uuid.uuid4().hex, pattern=r"^[0-9a-f]{32}$")
    name: str = Field(min_length=1)
    origin_wgs84: Origin | None = None
    environment: Environment = Environment()
    constraints: Constraints = Constraints()
    shack_xyz: XYZ = (0.0, 0.0, 1.0)
    tx_power_w: float = Field(100.0, gt=0)
    atu: Atu = Atu()

    @classmethod
    def from_project(cls, project: Project, name: str, station_id: str | None = None) -> Station:
        rf = project.rf_station
        data = {"name": name, "origin_wgs84": project.project_meta.origin_wgs84, "environment": project.environment,
                    "constraints": project.constraints, "shack_xyz": rf.shack_xyz, "tx_power_w": rf.tx_power_w, "atu": rf.atu}
        if station_id:
            data["id"] = station_id
        return cls(**data).model_copy(deep=True)

    def content(self) -> dict:
        """Everything a project copies from the station (not its identity)."""
        return self.model_dump(exclude={"id", "name", "station_version"})

    def apply(self, project: Project) -> Project:
        """A copy of ``project`` using this station."""
        out = project.model_copy(deep=True)
        old_origin = project.project_meta.origin_wgs84
        if old_origin and self.origin_wgs84 and project.project_meta.station_id == self.id:
            offset = origin_offset(old_origin, self.origin_wgs84)
            if 0.01 < hypot(*offset) <= SAME_SITE_M:  # the station was re-centred: the antenna stays in place
                shift(out, *offset)
                project = out.model_copy(deep=True)
        source = self.model_copy(deep=True)
        out.project_meta.station_id, out.project_meta.station_name = self.id, self.name
        out.project_meta.origin_wgs84 = source.origin_wgs84
        out.environment, out.constraints = source.environment, source.constraints
        rf = out.rf_station
        if rf.coax and rf.coax.path_xyz[0] == rf.shack_xyz:
            rf.coax.path_xyz[0] = source.shack_xyz  # the cable still starts at the shack
        rf.shack_xyz, rf.tx_power_w, rf.atu = source.shack_xyz, source.tx_power_w, source.atu
        # Antenna ends follow their anchor point when it was moved, and are detached when it was removed.
        old = {a.id: a.xyz for a in project.constraints.anchors}
        new = {a.id: a.xyz for a in out.constraints.anchors}
        for node in out.antenna.nodes:
            if node.anchor_id is None:
                continue
            if node.anchor_id not in new:
                node.anchor_id = None
            elif node.anchor_id in old and old[node.anchor_id] != new[node.anchor_id]:
                node.xyz = tuple(p + b - a for p, a, b in zip(node.xyz, old[node.anchor_id], new[node.anchor_id],
                                                              strict=True))
        return out


class Library:
    """Stations saved as one ``.bws`` file each, named after the station; the identity is inside the file."""

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)

    def _files(self) -> list[tuple[Path, Station]]:
        found = ((p, read_station(p)) for p in sorted(self.directory.glob(f"*{paths.STATION_SUFFIX}")))
        return [(p, s) for p, s in found if s]

    def _free_path(self, name: str, own: Path | None) -> Path:
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "station"
        if re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", stem):  # reserved by Windows
            stem = f"_{stem}"
        for number in itertools.count(1):
            path = self.directory / f"{stem}{f' ({number})' if number > 1 else ''}{paths.STATION_SUFFIX}"
            if not path.exists() or (own is not None and path.samefile(own)):
                return path

    def save(self, station: Station) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        own = [p for p, s in self._files() if s.id == station.id]
        target = self._free_path(station.name, own[0] if own else None)
        target.write_text(station.model_dump_json(indent=2) + "\n", encoding="utf-8")
        for old in own:  # the station was renamed
            if old.exists() and not old.samefile(target):
                old.unlink()

    def get(self, station_id: str) -> Station | None:
        return next((s for _, s in self._files() if s.id == station_id), None)

    def all(self) -> list[Station]:
        return sorted((s for _, s in self._files()), key=lambda s: s.name.lower())

    def delete(self, station_id: str) -> None:
        for path, station in self._files():
            if station.id == station_id:
                path.unlink(missing_ok=True)


def read_station(path: str | Path) -> Station | None:
    """The station in a file, or None when it is not one."""
    try:
        return Station.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def adopt_old_files(old: Path, new: Path) -> None:
    """Copy stations and antennas saved by earlier versions (``.json``, in the data folder) to the documents folder.

    Only when the new folder does not exist yet, so that what the user deletes later does not come back. The old files
    are left where they are.
    """
    stations = paths.stations_directory(new)
    if (old / "stations").is_dir() and not stations.exists():
        library = Library(stations)
        for path in sorted((old / "stations").glob("*.json")):
            if station := read_station(path):
                library.save(station)
    antennas = paths.antennas_directory(new)
    if (old / "antennas").is_dir() and not antennas.exists():
        antennas.mkdir(parents=True)
        for path in sorted((old / "antennas").glob("*.json")):
            shutil.copy2(path, antennas / f"{path.stem}{paths.ANTENNA_SUFFIX}")


def for_saving(project: Project) -> Project:
    """The antenna file of a project linked to a station: the station itself is not written.

    The file keeps the link (id and name), the antenna, the cable and the anchor points the antenna is tied to;
    the buildings, terrain, areas and the rest come from the station file when the antenna is opened.
    """
    out = project.model_copy(deep=True)
    out.environment = Environment()
    out.constraints = Constraints(anchors=out.constraints.anchors)
    out.project_meta.origin_wgs84 = None
    return out


def load_antenna(path: str | Path, library: Library) -> tuple[Project, str | None]:
    """Load an antenna file and put its station in it; the second value is a problem to report, if any."""
    from bowsim.schema.models import load_project

    project = load_project(path)
    station_id = project.project_meta.station_id
    if not station_id:
        return project, None
    station = library.get(station_id)
    if station is None:
        return project, (f"station '{project.project_meta.station_name or station_id}' is not in {library.directory}: "
                         "the surroundings stored in the file (if any) are used")
    return station.apply(project), None
