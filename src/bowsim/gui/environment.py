"""Station position, terrain and building import: dialogs and the background download."""

from __future__ import annotations

from math import hypot
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QCheckBox, QLabel

from bowsim import paths, units
from bowsim.gui.dialogs import Form, length_spin, spin
from bowsim.schema.footprint import mark_house
from bowsim.schema.models import Origin, Project
from bowsim.schema.station import SAME_SITE_M, origin_offset, shift
from bowsim.terrain_gis import dem, osm


def data_directory() -> Path:
    return paths.data_directory()


def documents_directory() -> Path:
    return paths.documents_directory()


def set_origin(project: Project, lat: float, lon: float, alt_m: float = 0.0) -> None:
    """Move the station, and mark the building under it as the user's house.

    A small move keeps everything where it is on Earth. A large one drops imported buildings and
    elevation, which belong to the old place.
    """
    old = project.project_meta.origin_wgs84
    new = Origin(lat=lat, lon=lon, alt_m=alt_m)
    if alt_m == 0.0 and old and hypot(*origin_offset(old, new)) <= SAME_SITE_M:
        new.alt_m = old.alt_m  # the same site keeps its altitude
    if old and (abs(old.lat - lat) > 1e-7 or abs(old.lon - lon) > 1e-7):
        offset = origin_offset(old, new)
        if hypot(*offset) <= SAME_SITE_M:
            shift(project, *offset)
        else:
            project.environment.buildings = [b for b in project.environment.buildings
                                             if b.source != "openstreetmap"]
            project.environment.dem_geotiff_path = None
    project.project_meta.origin_wgs84 = new
    mark_house(project.environment.buildings)


class AltitudeDialog(Form):
    """Altitude of the station above sea level: taken from the elevation data, or typed."""

    def __init__(self, parent, altitude: float, from_data: float | None) -> None:
        super().__init__(parent, "Altitude above sea level")
        self.altitude = length_spin(altitude, -500.0, 9000.0, 1.0)
        self.form.addRow("Altitude", self.altitude)
        self.use_data = QCheckBox("Take it from the elevation data")
        self.use_data.setEnabled(from_data is not None)
        if from_data is not None:
            self.use_data.setText(f"Take it from the elevation data ({units.fmt(from_data, 5)})")
            self.use_data.toggled.connect(lambda on: on and self.altitude.setValue(from_data))
        self.form.addRow(self.use_data)
        note = QLabel("OpenStreetMap does not hold ground elevation. The elevation data is Copernicus GLO-30: a "
                      "surface model with 30 m spacing, so a few metres of error are normal.\nThe altitude is "
                      "reported with the results; the simulation measures heights above the local ground.")
        note.setWordWrap(True)
        note.setMaximumWidth(420)
        self.form.addRow(note)


AUTO_DATA_DEFAULT = True
TERRAIN_KM = 5.0
BUILDINGS_M = 200.0


class DownloadDialog(Form):
    def __init__(self, parent) -> None:
        super().__init__(parent, "Download terrain and buildings")
        self.terrain = QCheckBox("Elevation (Copernicus GLO-30)")
        self.terrain.setChecked(True)
        self.terrain_km = spin(TERRAIN_KM, 0.5, 15.0, 1.0)
        self.buildings = QCheckBox("Buildings (OpenStreetMap)")
        self.buildings.setChecked(True)
        self.radius = length_spin(BUILDINGS_M, 20.0, 1000.0, 50.0)
        self.form.addRow(self.terrain)
        self.form.addRow("Terrain radius (km)", self.terrain_km)
        self.form.addRow(self.buildings)
        self.form.addRow("Building radius", self.radius)


class Download(QThread):
    succeeded = Signal(object, object)  # DEM path or None, list of buildings or None
    failed = Signal(str)

    def __init__(self, lat: float, lon: float, terrain_km: float | None, radius_m: float | None) -> None:
        super().__init__()
        self.lat, self.lon, self.terrain_km, self.radius_m = lat, lon, terrain_km, radius_m

    def run(self) -> None:
        path = buildings = None
        errors = []
        tag = f"{self.lat:.4f}_{self.lon:.4f}"
        # The two downloads are independent: one failing must not discard the other.
        if self.terrain_km:
            try:
                target = data_directory() / "dem" / f"glo30_{tag}_{self.terrain_km:g}km.tif"
                path = target if target.exists() else dem.download(self.lat, self.lon,
                                                                    self.terrain_km * 1000 + 200, target)
            except Exception as error:  # network and raster errors of many types
                errors.append(f"Elevation: {error}")
        if self.radius_m:
            try:
                response = osm.fetch(self.lat, self.lon, self.radius_m,
                                     data_directory() / "osm" / f"{tag}_{self.radius_m:g}m.json")
                buildings = osm.parse(response, self.lat, self.lon)
            except Exception as error:
                errors.append(f"Buildings: {error}")
        if errors:
            self.failed.emit("\n".join(errors))
        self.succeeded.emit(None if path is None else str(path), buildings)
