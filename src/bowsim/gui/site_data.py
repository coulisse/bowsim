"""Map tiles, station position and altitude, terrain and building downloads."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QMessageBox,
)

from bowsim import units
from bowsim.gui import environment, tiles
from bowsim.gui.mappicker import PositionPicker
from bowsim.gui.tiles import TileSource
from bowsim.schema.footprint import mark_house
from bowsim.terrain_gis import enu
from bowsim.terrain_gis.dem import Dem
from bowsim.terrain_gis.osm import ATTRIBUTION as OSM_CREDIT
from bowsim.terrain_gis.osm import merge


class SiteDataMixin:
    """Part of MainWindow."""

    # --- environment ------------------------------------------------------
    def _tile_source(self) -> TileSource:
        if self.tiles is None:
            self.tiles = TileSource(self.tile_url())
            self.tiles.arrived.connect(self._tile_arrived)
            self.tiles.requested.connect(self.update_environment_status, Qt.ConnectionType.QueuedConnection)
        return self.tiles

    def tile_url(self) -> str:
        url = str(self.settings.value("tile_url", tiles.URL))
        return url if tiles.valid_url(url) else tiles.URL

    def choose_tile_url(self) -> None:
        text, ok = QInputDialog.getText(
            self, "Map tile URL", "Template with {z}, {x} and {y} (empty: OpenStreetMap standard).\n"
            "Follow the usage policy of the server you choose.", text=self.tile_url())
        if not ok:
            return
        text = text.strip() or tiles.URL
        if not tiles.valid_url(text):
            QMessageBox.warning(self, "Map tile URL", "The URL must start with http:// or https:// and contain "
                                "{z}, {x} and {y}.")
            return
        self.settings.setValue("tile_url", text)
        if self.tiles:
            self.tiles.set_url(text)
        self.doc.message.emit(f"Map tiles from {text}")

    def map_source(self) -> TileSource | None:
        return self.tiles if self.map_action.isChecked() else None

    def toggle_map(self) -> None:
        if self.map_action.isChecked():
            if self.doc.project.project_meta.origin_wgs84 is None and not self.position_dialog():
                self.map_action.setChecked(False)
            else:
                self._tile_source()
            if self.tiles:
                self.tiles.failed.clear()
        for canvas in self.views.values():
            canvas.update()
        self.view3d.refresh()
        self.update_environment_status()

    def update_environment_status(self) -> None:
        if self.download and self.download.isRunning():
            self.env_label.setText("Downloading elevation/buildings…")
            self.download_bar.show()
            return
        self.download_bar.hide()
        source = self.map_source()  # only what is happening or went wrong, not what is already there
        self.env_label.setText(source.status() if source and (source.pending or source.failed) else "")

    def _tile_arrived(self) -> None:
        self.update_environment_status()
        self.views["plan"].update()
        if not self.tiles.pending:
            self.view3d.refresh()

    def dem(self) -> Dem | None:
        path = self.doc.project.environment.dem_geotiff_path
        origin = self.doc.project.project_meta.origin_wgs84
        if not path or origin is None:
            return None
        key = (path, origin.lat, origin.lon)
        if not self._dem or self._dem[0] != key:
            try:
                self._dem = (key, Dem(path, origin.lat, origin.lon))
            except Exception as error:  # unreadable or foreign raster
                self._dem = (key, None)
                self.doc.message.emit(f"Elevation data: {error}")
        return self._dem[1]

    def altitude_from_data(self) -> float | None:
        dem = self.dem()
        return None if dem is None else round(dem.ground_alt, 1)

    def altitude_dialog(self) -> None:
        origin = self.doc.project.project_meta.origin_wgs84
        if origin is None and not self.position_dialog():
            return
        origin = self.doc.project.project_meta.origin_wgs84
        dialog = environment.AltitudeDialog(self, origin.alt_m, self.altitude_from_data())
        if dialog.exec():
            value = round(dialog.altitude.value(), 1)
            self.doc.edit(lambda p: setattr(p.project_meta.origin_wgs84, "alt_m", value))

    def sync_altitude(self) -> None:
        """A station without an altitude takes it from its elevation data (the user may overwrite it)."""
        origin = self.doc.project.project_meta.origin_wgs84
        if self.station is None or origin is None or origin.alt_m != 0.0:
            return
        value = self.altitude_from_data()
        if value:
            self.doc.edit(lambda p: setattr(p.project_meta.origin_wgs84, "alt_m", value))
            self.doc.message.emit(f"Station altitude {units.fmt(value, 5)} from the elevation data; "
                                  "change it in Station > Altitude above sea level")

    def position_dialog(self) -> bool:
        origin = self.doc.project.project_meta.origin_wgs84
        dialog = PositionPicker(self, self._tile_source(), (origin.lat, origin.lon) if origin else None)
        if not dialog.exec():
            return False
        lat, lon = dialog.position()
        if not self.doc.edit(lambda p: environment.set_origin(p, lat, lon)):
            return False
        if (not self.auto_data_action.isChecked() and self.station is not None
                and not self.doc.project.environment.dem_geotiff_path):
            self.map_action.setChecked(True)
            self.toggle_map()
            QTimer.singleShot(0, self.download_dialog)
        return True

    def set_auto_data(self) -> None:
        on = self.auto_data_action.isChecked()
        self.settings.setValue("auto_station_data", on)
        if on:
            self._auto_mapped.clear()
            self._auto_fetched.clear()
            self.auto_station_data()

    def auto_station_data(self) -> None:
        """Show the map and fetch the missing terrain of a positioned station, once for each place."""
        origin = self.doc.project.project_meta.origin_wgs84
        # a linked antenna cannot change its station's data
        if not self.auto_data_action.isChecked() or origin is None or self.linked():
            return
        place = (origin.lat, origin.lon)
        if place not in self._auto_mapped:
            self._auto_mapped.add(place)
            if not self.map_action.isChecked():
                self.map_action.setChecked(True)
                self.toggle_map()
        if self.download and self.download.isRunning():
            return
        env = self.doc.project.environment
        if env.dem_geotiff_path:
            self._auto_fetched.add(place)  # removing it afterwards must not bring it back
        elif place not in self._auto_fetched:
            self._auto_fetched.add(place)
            imported = any(b.source == "openstreetmap" for b in env.buildings)
            self.start_download(environment.TERRAIN_KM,
                                None if imported else environment.BUILDINGS_M, automatic=True)

    def download_dialog(self) -> None:
        if self.doc.project.project_meta.origin_wgs84 is None and not self.position_dialog():
            return
        dialog = environment.DownloadDialog(self)
        if dialog.exec():
            self.start_download(dialog.terrain_km.value() if dialog.terrain.isChecked() else None,
                                dialog.radius.value() if dialog.buildings.isChecked() else None)

    def start_download(self, terrain_km: float | None, radius_m: float | None, automatic: bool = False) -> None:
        if self.download and self.download.isRunning():
            self.doc.message.emit("A download is already running")
            return
        origin = self.doc.project.project_meta.origin_wgs84
        self.download = environment.Download(origin.lat, origin.lon, terrain_km, radius_m)
        place = (origin.lat, origin.lon)
        self.download.succeeded.connect(lambda path, buildings: self._downloaded(place, path, buildings))
        self._auto_download = automatic
        self.download.failed.connect(self._download_failed)
        self.download.finished.connect(self.update_environment_status)
        self.download.finished.connect(self.auto_station_data)  # the station may have moved meanwhile
        self.download.start()
        self.update_environment_status()

    def _download_failed(self, message: str) -> None:
        if self._auto_download:  # nobody asked: no dialog in the way, e.g. when offline
            self.doc.message.emit(f"Download failed, use Station > Download terrain and buildings: {message}")
        else:
            QMessageBox.warning(self, "Download", message)

    def _downloaded(self, place, path, buildings) -> None:
        origin = self.doc.project.project_meta.origin_wgs84
        if origin is None or (origin.lat, origin.lon) != place:
            self.doc.message.emit("The station moved during the download: the data was discarded")
            return

        def apply(project):
            if path:
                project.environment.dem_geotiff_path = path
            if buildings is not None:
                project.environment.buildings = merge(project.environment.buildings, buildings)
                mark_house(project.environment.buildings)

        self.doc.edit(apply)
        guessed = sum("height" in b.estimated for b in buildings or [])
        self.statusBar().showMessage(
            f"Terrain {'loaded' if path else 'not loaded'}; {len(buildings or [])} buildings from "
            f"OpenStreetMap, {guessed} with ESTIMATED height. {OSM_CREDIT}", 15000)

    def load_geotiff(self) -> None:
        if self.doc.project.project_meta.origin_wgs84 is None and not self.position_dialog():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Elevation data", "", "GeoTIFF (*.tif *.tiff)")
        if path:
            self.set_elevation_file(path)

    def set_elevation_file(self, path: str) -> None:
        origin = self.doc.project.project_meta.origin_wgs84
        try:
            Dem(path, origin.lat, origin.lon)
        except Exception as error:
            QMessageBox.warning(self, "Elevation data", str(error))
            return
        self.doc.edit(lambda p: setattr(p.environment, "dem_geotiff_path", path))

    def set_origin_from_map(self, x: float, y: float) -> None:
        origin = self.doc.project.project_meta.origin_wgs84
        if origin is None:
            self.position_dialog()
            return
        lat, lon = enu.to_latlon(origin.lat, origin.lon, x, y)
        if self.doc.edit(lambda p: environment.set_origin(p, round(float(lat), 6), round(float(lon), 6))):
            self.views["plan"].centre = np.array([0.0, 0.0])  # the clicked place is the new origin
            self.set_tool("select")
            house = any(b.is_host for b in self.doc.project.environment.buildings)
            self.doc.message.emit("Station moved" + (" onto your house" if house else
                                  ": no building under this point, draw it with New building"))
