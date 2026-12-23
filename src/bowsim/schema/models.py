"""Project data model (Pydantic v2). Lengths in metres, ENU frame (X East, Y North, Z up)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from bowsim.schema.locator import to_latlon

SCHEMA_VERSION = "1.4"

XYZ = tuple[float, float, float]
XY = tuple[float, float]
Preset = Literal["draft", "balanced", "high_accuracy"]
WallMaterial = Literal["reinforced_concrete", "brick", "wood", "metal_frame"]
WireMaterial = Literal["copper", "aluminium", "steel", "copper_clad_steel"]


class Model(BaseModel):
    """Base model: unknown keys are errors, so typos are never silently ignored."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)


class Origin(Model):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    alt_m: float = 0.0

    @model_validator(mode="before")
    @classmethod
    def _from_locator(cls, data):
        """Input may give a Maidenhead ``locator`` instead of lat/lon; it wins over them."""
        if isinstance(data, dict) and "locator" in data:
            data = dict(data)
            data["lat"], data["lon"] = to_latlon(data.pop("locator"))
        return data


class ProjectMeta(Model):
    name: str
    quality_preset: Preset = "balanced"
    gain_tolerance: float = Field(0.2, ge=0.01, le=100, description="The model is refused when the average gain "
                                  "test departs from 1 by more than this (NEC-2 guidance: 0.2); a large value "
                                  "only warns")
    origin_wgs84: Origin | None = None
    station_id: str | None = None  # entry of the station library this project uses
    station_name: str = ""


class Ground(Model):
    name: str = "average_agricultural"
    eps_r: float = Field(13.0, ge=1)
    sigma_s_m: float = Field(0.005, ge=0)


class Roof(Model):
    type: Literal["flat", "shed", "gable", "hip"] = "flat"
    ridge_height_m: float | None = None
    ridge_axis: Literal["X", "Y"] = "X"
    ridge_angle_deg: float = Field(0.0, ge=-180, le=180, description="Turns the ridge from ridge_axis, "
                                   "counter-clockwise seen from above")
    ridge_offset_m: float = Field(0.0, description="Moves the ridge of a gable roof from the middle, to the left "
                                  "of its direction")
    material: Literal["clay_tiles", "tiles", "sheet_metal", "wood", "concrete"] = "tiles"
    pv_polygons_3d: list[list[XYZ]] = []


class Building(Model):
    id: str
    is_host: bool = False
    footprint_xy: list[XY] = Field(min_length=3)
    eave_height_m: float = Field(gt=0)
    floors: int = Field(1, ge=1)
    roof: Roof = Roof()
    wall_material: WallMaterial = "brick"
    metal_gutters: bool = False
    downpipes_xy: list[XY] = []
    source: str = ""
    estimated: list[str] = Field([], description="Values guessed at import")


class Obstacle(Model):
    id: str
    type: Literal["tree", "pole", "overhead_line"]
    base_xyz: XYZ | None = None
    height_m: float = Field(0.0, ge=0)
    crown_radius_m: float = 0.0
    diameter_mm: float = Field(100.0, gt=0)
    path_xyz: list[XYZ] = []
    trunk_sigma_s_m: float | None = Field(None, gt=0, description="Tree trunk conductivity")

    @model_validator(mode="after")
    def _shape(self) -> Obstacle:
        if self.type == "overhead_line" and len(self.path_xyz) < 2:
            raise ValueError(f"overhead line '{self.id}' needs path_xyz with at least 2 points")
        if self.type != "overhead_line" and (self.base_xyz is None or self.height_m <= 0):
            raise ValueError(f"{self.type} '{self.id}' needs base_xyz and a positive height_m")
        return self


class Feature(Model):
    """Balcony, window grille, fence or gate, pool."""

    id: str
    type: Literal["balcony", "grille", "fence", "pool"]
    points_xy: list[XY] = Field(min_length=2, description="Balcony and grille: the two ends on the wall, "
                                "outside on the right going from the first to the second")
    base_m: float = Field(0.0, ge=0, description="Height of the balcony floor or window sill")
    height_m: float = Field(1.0, ge=0, description="Railing, grille, fence or above-ground pool wall")
    depth_m: float = Field(0.0, ge=0, description="Balcony projection, or water depth")
    material: Literal["metal", "reinforced_concrete", "wood", "masonry"] = "metal"
    concrete_slab: bool = Field(False, description="Reinforced-concrete balcony floor")
    building_id: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> Feature:
        if self.type == "pool" and len(self.points_xy) < 3:
            raise ValueError(f"pool '{self.id}' needs at least 3 points")
        if self.type in ("balcony", "grille") and len(self.points_xy) != 2:
            raise ValueError(f"{self.type} '{self.id}' needs exactly 2 points")
        return self


class Earthwork(Model):
    """A smooth change of the ground height relative to the elevation data, around a centre.

    The height is ``height_m`` between the island of radius ``inner_m`` (which stays as it was) and the outer
    radius ``radius_m``, with a smooth (3t^2 - 2t^3) slope of width ``edge_m`` on both sides. A hill or a hollow
    has no island; a house raised above its surroundings is a hollow with an island around the house.
    """

    id: str
    centre_xy: XY
    height_m: float = Field(description="positive: hill; negative: hollow")
    radius_m: float = Field(gt=0)
    inner_m: float = Field(0.0, ge=0)
    edge_m: float = Field(5.0, gt=0)

    @model_validator(mode="after")
    def _check(self):
        if self.inner_m >= self.radius_m:
            raise ValueError("inner_m must be smaller than radius_m")
        return self


class Environment(Model):
    ground_type: Ground = Ground()
    dem_geotiff_path: str | None = None
    buildings: list[Building] = []
    obstacles: list[Obstacle] = []
    features: list[Feature] = []
    terrain_edits: list[Earthwork] = []


class Anchor(Model):
    id: str
    xyz: XYZ
    max_mast_add_m: float = Field(0.0, ge=0)
    max_load_kg: float = Field(gt=0)
    allow_feedpoint: bool = False


class Box(Model):
    id: str
    min_xyz: XYZ
    max_xyz: XYZ


class Zone(Model):
    """Ground or roof area where antenna supports may stand."""

    id: str
    points_xy: list[XY] = Field(min_length=3)
    max_height_m: float = Field(10.0, gt=0, description="Highest antenna point above ground")


class Constraints(Model):
    anchors: list[Anchor] = []
    forbidden_boxes_3d: list[Box] = []
    zones: list[Zone] = []
    boundary_xy: list[XY] = Field([], description="Property boundary; empty means no limit")


class Choke(Model):
    position_from_feed_m: float = Field(ge=0)
    z_cm_ohm: tuple[float, float]


class Coax(Model):
    type: str = "RG-213"
    path_xyz: list[XYZ] = Field(min_length=2, description="From the shack to the feedpoint")
    chokes: list[Choke] = []
    shield_ground_at_shack: bool = True
    # Custom line parameters, used when type == "custom".
    z0_ohm: float | None = Field(None, gt=0)
    velocity_factor: float | None = Field(None, gt=0, le=1)
    k1: float | None = Field(None, ge=0, description="dB/100 m per sqrt(MHz)")
    k2: float | None = Field(None, ge=0, description="dB/100 m per MHz")


class Radial(Model):
    length_m: float = Field(gt=0)
    azimuth_deg: float = Field(ge=0, lt=360)


class GroundSystem(Model):
    type: Literal["none", "rod"] = "rod"
    resistance_ohm: float = Field(15.0, ge=0)
    radials: list[Radial] = []


class Atu(Model):
    location: Literal["none", "radio", "shack", "remote"] = "none"
    q_unloaded: float = Field(100.0, gt=0)


class RfStation(Model):
    shack_xyz: XYZ = (0.0, 0.0, 1.0)
    tx_power_w: float = Field(100.0, gt=0)
    atu: Atu = Atu()
    coax: Coax | None = None
    ground_system: GroundSystem = GroundSystem()


class Node(Model):
    id: str
    xyz: XYZ
    anchor_id: str | None = None
    mast_add_m: float = 0.0


class Insulation(Model):
    thickness_mm: float = Field(gt=0)
    eps_r: float = Field(ge=1)


class Section(Model):
    """One telescopic section: fraction of the conductor length and its diameter."""

    fraction: float = Field(gt=0, le=1)
    diameter_mm: float = Field(gt=0)


class Conductor(Model):
    id: str
    from_: str = Field(alias="from")
    to: str
    diameter_mm: float = Field(1.5, gt=0)
    material: WireMaterial = "copper"
    insulation: Insulation | None = None
    sections: list[Section] = []
    cut_length_m: float | None = None
    tension_n: float | None = Field(None, gt=0, description="None for rigid elements")


class Transformer(Model):
    type: Literal["none", "balun", "unun"] = "none"
    ratio: float = Field(1.0, gt=0, description="Antenna-side to line-side impedance ratio")
    loss_db_by_mhz: list[tuple[float, float]] = []
    z_cm_ohm: tuple[float, float] | None = None


class Counterpoise(Model):
    type: Literal["coax_shield", "wires", "none"] = "coax_shield"


class Tap(Model):
    conductor_id: str
    position_norm: float = Field(ge=0, le=1)


class MatchingLine(Model):
    """Series line section between the feedpoint and the transformer."""

    z0_ohm: float = Field(gt=0)
    length_m: float = Field(gt=0)
    velocity_factor: float = Field(1.0, gt=0, le=1)


class AntennaLine(Model):
    """Ideal lossless line: phasing line between two taps, or a stub when ``end`` is empty."""

    id: str
    z0_ohm: float = Field(gt=0)
    length_m: float = Field(gt=0)
    velocity_factor: float = Field(1.0, gt=0, le=1)
    start: Tap
    end: Tap | None = None
    termination: Literal["open", "short"] = "open"
    crossed: bool = False


class Source(Model):
    """Additional voltage source; the main feed is 1 V at 0 degrees."""

    at: Tap
    magnitude: float = Field(1.0, gt=0)
    phase_deg: float = 0.0


class Feed(Model):
    conductor_id: str
    position_norm: float = Field(0.0, ge=0, le=1)
    transformer: Transformer = Transformer()
    counterpoise: Counterpoise = Counterpoise()
    matching_line: MatchingLine | None = None


class LumpedLoad(Model):
    id: str
    type: Literal["coil", "trap", "capacitor", "resistor"]
    conductor_id: str
    position_norm: float = Field(ge=0, le=1)
    l_uh: float | None = Field(None, gt=0)
    q_factor: float | None = Field(None, gt=0)
    c_pf: float | None = Field(None, gt=0)
    r_ohm: float | None = Field(None, ge=0)
    # a value for each band (uH of a coil, pF of a capacitor), as a tapped coil or a switched capacitor gives: the value of
    # the band that contains the frequency is used, and l_uh / c_pf elsewhere
    per_band: dict[int, float] | None = None

    @model_validator(mode="after")
    def _values(self) -> LumpedLoad:
        if self.per_band is not None and (self.type not in ("coil", "capacitor") or any(v <= 0 for v in self.per_band.values())):
            raise ValueError(f"'{self.id}': per_band needs a coil or a capacitor and positive values")
        needed = {"coil": ("l_uh", "q_factor"), "trap": ("l_uh", "q_factor", "c_pf"),
                  "capacitor": ("c_pf", "q_factor"), "resistor": ("r_ohm",)}
        missing = [k for k in needed[self.type] if getattr(self, k) is None]
        if missing:
            raise ValueError(f"{self.type} '{self.id}' is missing {', '.join(missing)}")
        return self


class Antenna(Model):
    family: str = "custom"
    nodes: list[Node]
    conductors: list[Conductor]
    feed: Feed
    lumped_loads: list[LumpedLoad] = []
    lines: list[AntennaLine] = []
    sources: list[Source] = []

    @model_validator(mode="after")
    def _references(self) -> Antenna:
        nodes = {n.id: n for n in self.nodes}
        wires = {c.id for c in self.conductors}
        if len(nodes) != len(self.nodes) or len(wires) != len(self.conductors):
            raise ValueError("node and conductor ids must be unique")
        for c in self.conductors:
            for end in (c.from_, c.to):
                if end not in nodes:
                    raise ValueError(f"conductor '{c.id}' references unknown node '{end}'")
        if not self.conductors and not self.feed.conductor_id:
            return self  # a new project has no antenna yet
        taps = [s.at for s in self.sources] + [t for l in self.lines for t in (l.start, l.end) if t]
        for ref in [self.feed.conductor_id, *(l.conductor_id for l in self.lumped_loads),
                    *(t.conductor_id for t in taps)]:
            if ref not in wires:
                raise ValueError(f"unknown conductor '{ref}'")
        return self


class AdvisorConfig(Model):
    """What the Antenna Advisor is asked to find."""

    target_bands_m: list[int] = [80, 40, 20, 15, 10]
    priority_bands: list[int] = []
    min_wire_height_m: float = Field(2.5, ge=0.5)
    effort: Literal["quick", "normal", "thorough"] = "normal"
    family_priorities: list[str] = []
    mode_weights: dict[str, float] = {}
    dx_azimuths_deg: list[float] = []
    max_swr: float = 3.0
    cmc_penalty_weight: float = 0.5
    seed: int = 42
    components: bool = True  # also try designs with traps, loading coils, capacitors and capacitive hats
    coil_q: float = Field(150.0, gt=0)  # unloaded Q assumed for loading coils
    trap_q: float = Field(150.0, gt=0)
    capacitor_q: float = Field(200.0, gt=0)


class Project(Model):
    schema_version: str = SCHEMA_VERSION
    project_meta: ProjectMeta
    environment: Environment = Environment()
    constraints: Constraints = Constraints()
    rf_station: RfStation = RfStation()
    antenna: Antenna
    advisor_config: AdvisorConfig = AdvisorConfig()

    def save(self, path: str | Path) -> None:
        Path(path).write_text(self.model_dump_json(indent=2, by_alias=True) + "\n", encoding="utf-8")


# Migrations: {from_version: function(dict) -> dict of the next version}.
def _from_0_9(data: dict) -> dict:
    """0.9 (pre-release) stored the preset as 'preset'."""
    meta = data["project_meta"]
    if "preset" in meta:
        meta["quality_preset"] = meta.pop("preset")
    data["schema_version"] = "1.0"
    return data


def _from_1_0(data: dict) -> dict:
    """1.1 adds the optional link to a saved station."""
    data["schema_version"] = "1.1"
    return data


def _from_1_1(data: dict) -> dict:
    """1.2 adds balconies, grilles, fences and pools."""
    data["schema_version"] = "1.2"
    return data


def _from_1_2(data: dict) -> dict:
    """1.3 adds antenna areas, the property boundary and advisor settings."""
    data["schema_version"] = "1.3"
    return data


def _from_1_3(data: dict) -> dict:
    """1.4 adds terrain edits (hills and hollows)."""
    data["schema_version"] = "1.4"
    return data


MIGRATIONS = {"0.9": _from_0_9, "1.0": _from_1_0, "1.1": _from_1_1, "1.2": _from_1_2, "1.3": _from_1_3}


def migrate(data: dict) -> dict:
    while data.get("schema_version") != SCHEMA_VERSION:
        version = data.get("schema_version")
        if version not in MIGRATIONS:
            raise ValueError(f"unsupported schema_version {version!r}; this program reads {SCHEMA_VERSION}")
        data = MIGRATIONS[version](data)
    return data


def load_project(path: str | Path) -> Project:
    project = Project.model_validate(migrate(json.loads(Path(path).read_text(encoding="utf-8"))))
    dem = project.environment.dem_geotiff_path
    if dem and not Path(dem).is_absolute():  # relative paths are relative to the project file
        project.environment.dem_geotiff_path = str((Path(path).parent / dem).resolve())
    return project
