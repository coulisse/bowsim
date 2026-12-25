# Changelog

## 0.1.0a3 (alpha) - 2026-12-25

### Changed (internal)
- The main window code is split into modules (actions, site data, drawing, files, results, panels); no change
  in behaviour.

## 0.1.0a2 (alpha) - 2026-12-25

### Added
- The window title and `Help > About BowSim` show the version, marked ALPHA (or BETA) for a pre-release.

## 0.1.0a1 (alpha) - 2026-12-25

First published version, for testing.

### Fixed (roof grid overlap)
- A simulation no longer fails with a building reported as overlapping itself: grid nodes of walls and roof
  a millimetre apart are joined.

### Changed (charts)
- SWR and R/X have one panel per amateur band, with a grid, finer ticks and the values written on the points;
  the report draws the SWR the same way. Losses and Currents have a grid too.

### Added (views aligned to the house)
- The 2D views turn with the walls of your house, so the plan, front and side views are square to it, with the
  map and the snap grid turned too (`View > Align 2D views to house walls`, on by default).

### Fixed (zones)
- Installation zones and the property boundary are shown again while the station is edited (layer `zones`).

### Changed (2D views)
- The station (buildings, roofs, obstacles, ground) is drawn with thinner lines than the antenna.

### Fixed (typed points)
- `Enter point` accepts `@dx,dy[,dz]` (east, north, up from the last point) besides `@length<azimuth[,dz]`,
  and an entry it cannot read is reported next to the field.

### Added (2D Drawing, roof orientation, full screen)
- A roof can be turned: `Turn roof left/right` and `Roof along walls` in the building editor (`ridge_angle_deg`);
  `Rotate left/right` turns it with the house. The turned shape is the one simulated.
- `Roof ridge` tool: two clicks in the plan view set the ridge of a roof, also beside the middle; the angle can
  be typed in the building editor.
- A cross through the whole 2D view follows the pointer.
- The `Light` theme stays light on a dark desktop.
- Anchor points are drawn in the Antenna workspace and saved with the antenna, no longer with the station.
- The status bar no longer lists altitude, elevation, imported buildings and map: only downloads and failures.
- The properties keep their scroll position while a value is changed.
- A pool on raised ground is shown above it in the 3D view.
- A turned roof no longer stops the simulation with "building and building overlap".
- The window can be made narrow: the view buttons wrap onto more lines.
- `View > Full screen` (F11), without menus and toolbar.
- `2D Drawing` (F4): top, front, right and isometric 3D views of the same size. The 2D views stay aligned, move and zoom together, show
  where the pointer is and share the wire or cable being drawn; a point placed in Plan takes its height from a
  click in Front or Side. A view's title shows it alone.
- A point added in Front or Side keeps the hidden coordinate of the previous point.
- The `Plan / map` button is back with the other view buttons.

### Changed
- Metal gable and shed roofs are simulated on any footprint, not only on four corners (flat ones still need
  four). `Plan` view shows pitched roofs with their ridge.
- An antenna may now run close to a building: the grid wires beside it are thinned instead of refusing the
  simulation ("axes closer than 3 radii", about 1 m on the lower bands), and opened where it touches.
- Elevation, buildings and the map background are fetched automatically for a positioned station
  (`Settings > Get terrain and map automatically`, on by default).
- The station name stays at the left end of the status bar.
- `Front` and `Side` views draw pitched roofs and the ground (elevation data and terrain edits) cut through
  the station.
- A cable route drawn to about the feedpoint, or past it, now ends there instead of being turned back over
  itself and refused ("coax and coax run along each other").

### Added (wire joints, 3D editing, file names)
- A node dragged onto another joins the two wires, which then move together; dragged onto the middle of a wire, it
  splits it, keeping feedpoint, loads and tapering in place. A wire drawn from a point of another is joined to it.
  `Edit > Detach wires at node` (or right click on the node) separates them.
- 3D view: antenna nodes can be dragged (Shift: height), with the same joining.
- Antennas are saved as `.bwa` and stations as `.bws` files, in `BowSim/Antennas` and `BowSim/Stations` in the
  documents folder; station files carry the station's name. `Station > Import station…` and `Export station…`.
  Files of earlier versions are copied there at the first start, and `.json` files still open.

### Fixed
- The first wire drawn in a new antenna was rejected ("unknown conductor ''"). It now gets the feedpoint in its
  middle; the last wire of an antenna can also be deleted.
- Drawing the cable route of an antenna linked to a station was rejected unless it started exactly on the shack.
  The cable now starts at the station's shack, whichever end it is drawn from.
- A cable ending on the feedpoint of a hand-drawn antenna was reported as overlapping the antenna.
- A cable or wire that goes back over its own line made the solver fail with a Python traceback. It is now reported
  before solving, and any other geometry PyNEC refuses gives a plain message.
- The name of the station being used or edited is shown in the status bar instead of the toolbar.

### Added (installers)
- A `v*` tag now also builds a Windows setup program (PyInstaller, Inno Setup) and a Linux AppImage, each checked
  with a self-test before the release is published. README: installation instructions.

### Added (comparison, report, icon)
- `Compare` view: kept simulation runs of one or more antennas side by side, with CSV export; `Keep results for
  comparison` keeps the whole run (formerly "Pin for comparison", one frequency) and overlays it on `Pattern` and
  `SWR`.
- `File > Export report`: PDF or HTML with drawings, cut list, materials and simulation results.
- Application icon; `bowsim-gui --install-launcher` adds it to the Linux applications menu.
- Documentation: updated screenshots, test count and Windows note.

### Changed (icons, terrain)
- Icons on the toolbar and on the drawing tools (QtAwesome, Material Design Icons); tool icons keep the colour of
  the object they create.
- Terrain view: relief map, section and skyline one below the other, with a scroll bar.

### Changed (menus and views)
- Menus say whether they act on the antenna or the station (`Open antenna…`, `Save antenna`, `Open station…`,
  `Save station`; Ctrl+S is labelled with what it saves). New `Station > Change station of this antenna…`.
- `Work on the antenna` moved to the Antenna menu, `NEC-2 solver…` to Settings; "Working on:" removed.
- The relief section and the skyline are in the Terrain view only; the Pattern view keeps the two polar cuts.
- Dark theme: readable 3D mouse help, tool group titles and selected tool.
- The window no longer closes and reopens the first time the 3D view is shown.

### Added (releases)
- GitHub Actions: tests on every push; a release with the Python package when a `v*` tag is pushed.

### Added (appearance, files, maps)
- Settings > Theme: follow the system, light or dark. The charts, the plan view and the 3D view follow it,
  from the next start.
- World map view (results): the gain of the antenna towards every place on Earth at one take-off angle, on a plain
  planisphere with Natural Earth coastlines (public domain, bundled). It shows where the antenna points, NOT where
  signals arrive: no ionosphere, path length or time is modelled (spherical-Earth great-circle bearing).
- Charts: the wheel (and the -, + and Fit buttons) zooms every chart, a left drag moves it in any direction.
- 3D view: the view turns about the station, not about the centre of the map.
- World map: black coastlines on light colour bands, one every 3 dB of gain.
- File > Open recent (last 10 files); the window title shows the file name; Help > About names the author and says
  the software was developed with AI, with a link to the GitHub page.
- Settings > Map tile URL: the tile server template, with the OpenStreetMap standard server as the default.
- 3D view: a line under the view explains the mouse (drag turns, Shift + drag or the other button pans, wheel zooms);
  the camera is kept when the scene is redrawn, and Fit frames the station, not the whole map.

### Removed
- "Load background image" and "Remove background image" (use the map background instead).

### Changed
- Two views: each pane has the same chooser (the buttons are for one view), either pane can show any view, both
  have a frame and the same width (a pane no longer takes the width of the widest view it ever showed); the 3D
  controls scroll sideways in a narrow pane. The SWR chart's log axis reads 1, 2, 3, 5, 10 instead of 2x10^0.
- Settings > Length unit: metres, feet or inches. Every length in the property panels, the dialogs, the status line,
  the build sheets and the current plot follows it; wire diameters show in inches when it is imperial. Files and
  the solver keep metres. The terrain relief plots (km and metres above sea level) stay metric.
- Help > Licence shows the GPL-3.0-or-later text and the third-party licences.
- Charts write numbers out ("12000") instead of "1.2 x 10^4" or an offset; scientific notation only below 1e-6 or from
  1e9.
- 3D view: buttons and arrow keys turn, tilt and zoom (+ / -), Fit shows everything again; the horizon stays level
  and the view cannot go under the ground or flip over the top.
- Find antennas: while a search runs the options are locked; Cancel is noticed within a few evaluations (also during
  the tuning of components) and keeps the designs found so far; the table is in alphabetical order.
- Find antennas: the designs with traps, coils, capacitors and hats are no longer listed one by one; the option
  "Also try every design with traps, coils, capacitors and hats" tries all of them.
- The cable leaves the wall nearest the shack and runs outdoors, round the buildings, to the antenna; an antenna
  on a roof is reached up the outside of the wall. The vertical's cable arrives from the last bend of that route.
- The pattern plots show the gain in dBi: labelled rings every 2 or 5 dB and the peak value written on the lobe.
- A new project starts without an antenna (insert a template or draw one); the Find antennas window fits small
  screens, with its settings scrolling.

- Find antennas: the Yagi is one entry; with one band it is the 2-3 element beam, with several bands chosen it
  has a driven element and a reflector per band (files that name the old "multi-band fan Yagi" still work).
- Find antennas: the status line scrolls instead of stretching the window when many designs are rejected.
- Going back to the antenna from a station uses that station without asking.
- Find antennas: the average gain test that accepts a design is run on the antenna and its cable alone; with the
  buildings and objects of a crowded station it gave 0.0 to 3 on plain dipoles (NEC-2 loses accuracy with hundreds of
  wires at 160 m), so there it is only a warning on the design.

### Added (settings)
- Average gain tolerance (default ±0.2) in the Simulate and Find antennas windows, saved with the project: the model is
  refused when the average gain test departs from 1 by more than that; a large value only warns.

### Fixed
- Simulate: the average gain test that refuses a model is run on the antenna and its cable alone; with the buildings,
  gutters and fences of the station it only puts a warning on the result (it gave 9 to 29 on an 80 m Windom beside a
  98 m closed fence, a loop near resonance that NEC-2 does not solve reliably). The warning names such a fence, and
  the result carries both values (`average_gain`, `average_gain_with_station`).
- Find antennas: a geometry that cannot be built (the butterfly with arms that are too short) no longer stops the
  whole search; that design is skipped.

### Added
- New wire families in the editor and the Advisor: multi-band fan dipole (3 to 6 elements), doublet on ladder line,
  folded dipole, T2FD and end-fed wire with counterpoise (W3EDP); the trap dipole starts as a W3DZZ.
- "Also try designs with traps, coils, capacitors and hats" now builds those designs on the antennas that were
  chosen: a V dipole is tried plain and with a coil, series capacitors, a trap, one trap per band, and hats with a
  coil (it was adding unrelated antenna types). Every variant with components is tuned after the search with a global search (differential evolution,
  run in parallel) over its values, the resonance of each trap included, until all the bands are inside the SWR limit
  or the budget is spent; it can end with some bands still outside.
- Values per band: a coil or capacitor can carry `per_band` values (the value of the band that holds the frequency is used in the simulation and listed band by band in the build sheet), and the `+tapped` variant is a telescopic arm in four sections with a coil and a capacitor, and for each target band (at most 6) the sections beyond the reach of that band are switched off and the coil and capacitor take their value for it. On 40/20/15/10 m a V dipole covered all four bands and an inverted V three.
- Chains of 2 to 4 coils or capacitors per arm as variants (`+multicoil`, `+multicap`); they are tuned for all the bands but, with no resonant part, do not cover them all.
- Linear loading as a variant of the same antennas (`+linear`): the end of each arm turns back along the arm.
- More families from the OfficinaHF catalogue: cage dipole (one wire of the equivalent diameter), Bobtail curtain
  (series capacitor and transformer stand for its tapped-coil match), inverted L, T vertical, end-fed vertical with
  unun, fan vertical (one wire per band), fan-driven multi-band Yagi, X-Beam and the two-wire stub vertical, linear-loaded vertical, terminated (broadband) vertical, Cobra
  and the broadband butterfly (with the published dimensions it is matched from 80 to 10 m in NEC-2).
- Multi-trap dipole and vertical: 2 to 4 traps in series on each arm (or on the radiator), each with its own section
  length and resonant frequency, searched for the chosen bands.
- "Save all antennas…" in Find antennas: a project file and a build sheet for every antenna of the table.
- The Advisor searches how the cable of a vertical arrives: straight up beneath the feedpoint, or rising up to 6 m away
  and arriving level between two radials. The build sheet says when the last stretch is level and needs a support.
- Select all / clear all for the bands and the antenna types in the Find antennas window.
- M1: project files, antenna templates, wire-grid model, NEC-2 front end, RF chain, command line.
- M2: graphical application.
- Station position by Maidenhead locator.
- M3: station on the map, OpenStreetMap map and buildings, Copernicus GLO-30 or GeoTIFF elevation,
  radiation pattern over terrain with reflection and diffraction.
- Saved stations shared by antenna projects, with separate Station and Antenna workspaces.
- Position picker with a full-size map and address search.
- Building editor with draggable 3D handles: corners, walls, height, ridge, extra rectangular bodies.
- M4: Antenna Advisor with antenna areas, property boundary, ranking and build sheets (project schema 1.3).
- Balconies, window grilles, fences or gates, and pools (project schema 1.2).
- The building under the station is marked as the user's house and highlighted.

- Station altitude above sea level from the elevation data, editable (`Station > Altitude above sea level…`).
- Pattern view with the relief section, the terrain skyline and the sector hidden by hills; Terrain view with a
  relief map; both state whether terrain was used.

- Terrain edits (hills and hollows) in the 3D ground, the relief views and the far field (project schema 1.4).
- Downpipes are placed by clicking on a wall; roofs are drawn on any footprint; the 3D view turns with the left button.
- PyNEC solver (default, in a worker process) beside the external nec2++; `run.bat` for Windows.
- Separate stations and antenna folders; antenna files name their station instead of copying it.
- Python pinned to 3.12.
- The Advisor table fills as designs pass the detailed check, family by family, without waiting for the whole search.
- Advisor designs with components: trap dipole, coil-loaded dipole, dipole with coils and hats, dipole with series
  capacitors, coil-loaded end-fed and vertical with top hat and coil, trap vertical and coil-loaded vertical; component Q is configurable, the build sheet
  lists the parts with their voltage, current and power. New `capacitor` load type and editor tool.
- The Advisor shows how many of the designs tried so far could work (fit the site and have a usable band).

- Antenna templates: V dipole, vertical dipole, sloper, G5RV, ground plane, quad loop, delta loop with 1-3 elements, Moxon
  (Cebik's equations), hex beam, cobweb and Beverage; the Advisor tries the simple ones.

### Fixed
- Building meshes with many objects are faster: the test that opens the wire grid where objects overlap runs in
  compiled code (a station with 58 buildings: a simulation with the convergence test went from 14.7 s to 9.5 s,
  results unchanged).
- The window no longer freezes while a simulation runs: the simulation works in its own process instead of a thread of the
  application (meshing and the terrain calculation are Python code that held the interpreter lock).
- When the average gain test fails, the message names the tightest junction in the model (wires meeting at a small
  angle, such as a cable hanging under sloping radials, lower NEC-2 accuracy).
- The Advisor let verticals (ground plane, vertical with radials, top hat) stand taller than the height allowed in the
  antenna area; the top of the radiator is now checked too.
- A pole standing at the end of a fence (or inside a wall grid) made NEC reject the model and the Advisor stop; the grid now
  opens around the pole and the results say so.
- Two objects of the station that overlap (e.g. a fence post and a pole on the same line) made NEC reject every design in the
  detailed check of the Advisor; the validator now reports it as an error naming both objects, and the Advisor stops at the start.
- The window title lost its asterisk only after the next edit; a pitched roof chosen in the property form had no ridge and
  was neither drawn nor modelled; a selected object looked the same as the others in 3D.
- Returning to the Antenna workspace with an unlinked file now offers the station just edited.
- Moving the station by less than 1 km no longer discards imported buildings and elevation.
- The antenna search keeps wires far enough from walls, and tries the next design when the best one fails the
  detailed check.
- A cable leaving a building no longer makes the simulation fail with a wire collision.
- Adjoining buildings no longer produce overlapping wires in the NEC model.

### Changed
- **Licence: GPL-3.0-or-later** (was MIT), because the solver is now PyNEC (GPL). `bowsim.md` is updated.
- `PV panel` is called `Solar panel (PV)`.
- Main window: one large working area with switchable views (plan/map, 3D, front, side, results), optional second
  view side by side, a grouped tool palette, a single toolbar and menus grouped by task. Results are views of the
  working area instead of a separate panel.
- Moving the station within the same site keeps its altitude.
- Project schema 1.1 (optional link to a saved station); 1.0 files are migrated on load.
- 3D view: map-like mouse controls and a sharp map around the point looked at.
