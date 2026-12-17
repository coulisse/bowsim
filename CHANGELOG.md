# Changelog

## Unreleased

### Added
- M1: project files, antenna templates, wire-grid model, NEC-2 front end, RF chain, command line.
- M2: graphical application.
- Station position by Maidenhead locator.
- M3: station on the map, OpenStreetMap map and buildings, Copernicus GLO-30 or GeoTIFF elevation,
  radiation pattern over terrain with reflection and diffraction.
- Saved stations shared by antenna projects, with separate Station and Antenna workspaces.
- Position picker with a full-size map and address search.
- Building editor with draggable 3D handles: corners, walls, height, ridge, extra rectangular bodies.
- The building under the station is marked as the user's house and highlighted.

### Fixed
- Returning to the Antenna workspace with an unlinked file now offers the station just edited.
- Moving the station by less than 1 km no longer discards imported buildings and elevation.
- A cable leaving a building no longer makes the simulation fail with a wire collision.
- Adjoining buildings no longer produce overlapping wires in the NEC model.

### Changed
- Project schema 1.1 (optional link to a saved station); 1.0 files are migrated on load.
- 3D view: map-like mouse controls and a sharp map around the point looked at.
