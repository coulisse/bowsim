# <img src="src/bowsim/gui/data/bowsim.svg" alt="" width="48" align="top"> BowSim

> **AI disclosure:** this project was developed with the assistance of generative AI. Code, tests and
> documentation were largely AI-generated. Results have not been independently validated unless
> explicitly stated below.

HF (1.8 to 30 MHz) antenna simulator for Linux, built on an external NEC-2 solver.

## Status

**Alpha (`0.1.0a3`), for testing:** expect bugs, and check the results before you cut wire or climb.

| Milestone | State |
| :-- | :-- |
| M0: repository, licences | Complete |
| M1: engine and CLI | Complete: all tests pass with PyNEC 2.4.1 and with nec2++ 2.3.5 |
| M2: graphical application | Implemented; automated tests pass; **manual testing still to be done** |
| M3: terrain and buildings | Implemented; automated tests pass; **manual testing still to be done**; not compared with measurements |
| M4: Antenna Advisor | Implemented; automated tests pass; **manual testing still to be done** |
| M5 | Started: CI, tagged releases with Windows setup and AppImage, icon, report |

![Plan view and radiation pattern side by side](docs/screenshots/workspace.png)
![Radiation pattern](docs/screenshots/patterns.png)
![Relief around the station and section towards one azimuth](docs/screenshots/terrain.png)
![Current distribution](docs/screenshots/currents.png)

(Screenshots of the running program, rendered on a virtual X display. The ground in these screenshots is a
SYNTHETIC hill and the antenna is fictitious; no real place or measurement is shown.)

## Features

Implemented (M1, subject to the status above):

- Antenna (`.bwa`) and station (`.bws`) files in JSON, with schema version and migration.
- Station position as latitude and longitude, or as a Maidenhead locator (4, 6 or 8 characters).
- Cable, ground, material, band and preset catalogues with sources.
- Twenty-eight antenna templates (`Antenna > Insert template`); wire sag, cut length and anchor loads:
  dipole, V (`dipole_v`), inverted V, vertical dipole, sloper, fan dipole, G5RV, end-fed half wave, off-centre fed,
  random wire, delta loop and quad loop (1 to 3 elements), horizontal loop, vertical with radials, ground plane,
  2-3 element beam, Moxon, hex beam, cobweb, Beverage; and eight with components (see below).
  - The Moxon dimensions come from L. B. Cebik's regression equations (`templates.moxon_dimensions`, valid for wires
    of 1e-5 to 1e-2 wavelengths), checked against his modelled table and with NEC (R 40-70 ohm, F/B above 10 dB).
  - The G5RV carries its ladder line as the feed's matching line (lossless in the model).
  - **Simplified**: the hex beam is a single-band, two-element shape of my own with starting dimensions, not a published
    design; the cobweb joins the feed points of its nested square dipoles with short stubs instead of the parallel
    feed lines of the real one (about 10 ohm, as the sources say, so it needs a 4:1 balun); the Beverage is
    terminated by a resistor to a stake 0.15 m above the ground, not into the earth, and it is a receiving antenna:
    its low efficiency is meant. Spiderweb is not included: I found no construction details to build it from.
  - Multi-band wire antennas (an idea from the OfficinaHF catalogue): `multiband_fan` (3 to 6 dipoles on one feedpoint, one
    per band), `doublet` (centre-fed, open-wire line, for a tuner), `folded_dipole`, `t2fd` (folded dipole with a
    resistor in the top wire, 6:1 transformer, broadband) and `end_fed_counterpoise` (W3EDP arrangement). The
    `trap_dipole` defaults are a W3DZZ (20.4 uH traps at 7.05 MHz); with ideal traps in NEC-2 the lengths of a page
    that gives 9.57 m + 6.71 m per side resonate 8 % high, so the defaults (10.3 m + 8.0 m) were tuned on this model.
    The Advisor starts the fan from one half-wave element per band.
  - Loaded variants: for `dipole`, `dipole_inv_v`, `dipole_v`, `sloper`, `ocf_windom`, `efhw`, `vertical_radials` and
    `ground_plane` the Advisor option for components tries the same shape with `+coil`, `+cap`, `+trap`, `+multitrap`
    (a trap at the end of each section, one per band), `+hat`, `+linear` (the end of each arm folded back on itself), `+multicoil` and `+multicap` (2 to 4 coils or
    capacitors in series on each arm, their values and positions tuned like the traps) and `+tapped` (a telescopic arm in four sections: for
    each band the sections beyond the shortest reach that is about a quarter wave there are switched off, and a coil and
    a capacitor have a value for every band, as a Buddipole or a tapped coil gives; the build sheet lists the settings
    band by band). A load can carry `per_band` values in the project file (uH of a coil, pF of a capacitor, keyed by band). The components are lumped loads on the arms. The
    multi-trap variant is seeded with one section per band. A variant with components is then tuned with a
    global search (differential evolution) on the excess SWR of all the bands, which also moves the resonance of
    each trap, until every band is inside the limit or the budget (1500 / 2500 / 4000 evaluations for quick / normal /
    thorough) is spent. Traps in series get the whole budget, chains of coils or capacitors half, and a single coil,
    capacitor, trap, hat or linear load a quarter, and only when there are two bands at most (with more it cannot
    cover them). A transformer ratio (Windom, EFHW) is tried one value at a time. Measured with traps on 40/20/15/10 m,
    SWR limit 3, flat site: dipole, inverted V, V, EFHW, Windom, ground plane and vertical all got every band under
    the limit; the sloper needed the 4000-evaluation budget. The best chain of coils or capacitors got two bands of four, the tapped design all four on a V dipole and three on an inverted V (the 40 m arm does not fit under the height limit),
    and linear loading none. The search of a vertical with all its variants took 10 minutes in the quick preset on 4
    cores. The tuning runs in the process of each worker with the segmentation of the final check: a trap is so narrow
    that the coarse "draft" segmentation moved its band out of place.
  - More families (same source): `cage_dipole` (a cage of wires as one wire of the equivalent diameter,
    r_eq = (n r a^(n-1))^(1/n), Balanis), `bobtail` (three verticals half a wave apart joined at the top; the published
    tapped coil and capacitor at the foot are replaced by a series capacitor and a transformer, an approximation that
    gives SWR 1.2 at 14.2 MHz in NEC-2), `inverted_l`, `t_vertical`, `ef_vertical` (wire or rod with a 49:1 unun and short
    radials), `fan_vertical` (one quarter-wave wire per band), `multiband_yagi` (fan of driven dipoles with a reflector
    per band on one boom; in the Advisor it is the Yagi when several bands are chosen), `x_beam` (two bent elements) and `stub_vertical` (two parallel wires joined at the top, an
    optional capacitor for the second band), `linear_vertical` (a shorted two-wire stub as a loading coil),
    `terminated_vertical` (folded vertical closed through a resistor, 3.4:1 unun), `cobra` (doublet with ribbon legs, modelled
    as one wire of the equivalent diameter of three wires) and `butterfly` (the broadband terminated bow-tie; with the page's
    13.7 m arms, 1 kohm and 16:1 it gives SWR 1.3 to 2.7 from 3.6 to 28.5 MHz). 
    Not modelled from that catalogue: the Spiderbeam (its drivers are joined by phasing lines and the project has one
    feedpoint; `multiband_yagi` is the nearest), slinky and helical antennas, bazooka/double bazooka, Sterba curtain,
    T3FD, Cliff Dweller, G5GI, the EH Star, CFA and the "variable permeability" nano antenna (no published geometry
    that NEC-2 can model), the commercial products whose internal values are unknown and every antenna that needs a
    different coil or stub setting per band (tapped coils, Buddipole): the Advisor gives one design a single set of values.
  - The Antenna Advisor tries dipole, V dipole, inverted V, sloper, fan dipole, G5RV, EFHW, off-centre fed, random
    wire, delta loop, horizontal loop, vertical with radials, ground plane and the 2-3 element beam; the other
    templates are for the editor.
  - The cable leaves the wall of the building nearest the shack (at right angles to it), runs outdoors round the
    buildings and climbs outside the wall to a roof antenna; the plan view is a shortest path between the building
    corners, 0.3 m off the walls. Without buildings it runs straight.
  - For verticals the cable route is one of the searched variables (`cable_side_m`, 0 to 6 m): a cable hanging
    beneath sloping radials lowers NEC-2 accuracy (the average gain test rose from 1.00 to 1.21 with radials sloping 59°).
    A level stretch needs a support or messenger wire, which the Advisor does not check.
  - **Designs with components** (`trap_dipole`, `loaded_dipole`, `hat_dipole`, `cap_dipole`, `loaded_efhw`,
    `hat_vertical`, `trap_vertical`, `loaded_vertical`, `multitrap_dipole`, `multitrap_vertical` with 2 to 4 traps in series):
    traps, loading coils, series capacitors and capacitive hats, modelled as NEC lumped loads
    (coil `R + jwL` with R = wL/Q; capacitor `1/(jwC)` with a series R = X/Q; trap = coil in parallel with C,
    specification 3.4). A trap is given by its L and resonant frequency, and C follows from f = 1/(2 pi sqrt(LC)).
    The Advisor searches positions, inductances, capacitances and lengths freely (the values are not rounded to
    standard series). The Q is not searched: it is set in the Advisor window (defaults 150 for coils and traps and
    200 for capacitors, typical figures for air-core coils and mica or ceramic capacitors, not measurements) and is
    printed in the build sheet with the voltage, current and dissipated power of each component at the TX power.
    The loss of a trap or coil in a high-voltage place, such as the end of a wire, is large and shows up in the
    radiated percentage. **Simplified**: the parasitic capacitance and the size of a real coil are not modelled, and
    a component is placed in one wire segment. The option "Also try traps, loading coils, capacitors and hats"
    switches these designs off to shorten the search. The `Capacitor` tool in the editor adds one to a wire.
- Wire-grid meshing of buildings, poles, overhead lines and trees; included/excluded object lists.
- Coax shield, chokes, balun common-mode impedance, ground rod and raised radials.
- Pre-simulation validation; NEC deck export and import.
- Line, transformer and ATU chain; power budget; reference versus full-scenario comparison.
- Matching lines, stubs, phasing lines and multiple sources.
- Convergence and average gain tests.
- Export to CSV, JSON, PNG, interactive 3D HTML and `.nec`.
- Comparison of simulation runs, of the same antenna or of different ones: `Keep results for comparison`
  (`Simulate` menu), then the `Compare` view (table, CSV export), with the kept runs overlaid on `Pattern` (at the
  frequency shown) and on the `SWR` chart. Kept runs are not saved: they last until the program is closed.
- Printable report (`File > Export report`), PDF or a single HTML file: drawings, points, cut list, components,
  materials, simulation results, warnings and the comparison. It carries no coordinates and no map; point
  positions are relative to the station.

Graphical application (M2):

- One window with project tree, 3D view, plan and elevation views, property forms and results.
- Mouse drawing of buildings, PV panels, downpipes, trees, poles, overhead lines, anchors, forbidden
  volumes, shack, cable, wires, loads, stubs, sources, chokes and radials; template insertion.
- Wires are joined by dragging a node onto another node or wire; nodes can be dragged in 3D too.
- Snapping, numeric entry, measure, move/rotate/copy, layers, undo/redo.
- Live checks, wire lengths and anchor loads; background simulation with progress and cancel.
- 3D lobe (full, reference, difference), polar cuts, SWR, R/X, losses, currents; export.

Terrain and surroundings (M3):

- Station position by locator, coordinates or a click on the map.
- OpenStreetMap map behind the plan view and draped on the 3D ground (off by default).
- Elevation download (Copernicus GLO-30, up to 15 km) or any local GeoTIFF in geographic coordinates.
- Building import from OpenStreetMap, editable; guessed heights and materials are marked "est." and listed
  in the warnings until you change them.
- Radiation pattern over the terrain profiles (reflection and wedge diffraction), with the flat-ground curve
  for comparison. The `Pattern` view is large and says whether the relief was used (and why not); with terrain
  it greys out the sector hidden by hills on the elevation cut. The `Terrain` view shows the relief around the
  station as the simulation sees it, the section along the chosen azimuth and the skyline seen from the antenna
  all round.
- Terrain edits: `Hill or hollow` adds a smooth hill (or a hollow, with a negative height) to the elevation data or
  to flat ground; an "island" radius keeps the ground around your house as it was (a house raised above, or sunk
  into, its surroundings). They appear in the 3D ground and in the relief views and **they change the far field
  only**: the NEC currents assume flat ground under the antenna, and the results say so. The draft preset
  ignores them (flat ground).
- Station altitude above sea level: taken from the elevation data (OpenStreetMap does not hold ground
  elevation) and editable in `Station > Altitude above sea level…`. It labels the relief views and the status
  bar; it does not change the simulation, which measures heights above the local ground.

Planned or missing:

- Railings; dragging the cut planes in 3D (use the sliders); a pictorial template library (templates
  are chosen from a list); a single table view of the whole antenna (one object at a time).
- Signed Windows installer; packages for macOS and ARM (M5).
- Editing single points of the elevation data (replace the file instead); soil type from land cover.
- 450 ohm ladder line: no published loss data was found, so use a `custom` cable.
- Stubs and lines are ideal and lossless; the network feeding extra sources is not modelled.
- Traps and coils on the coax shield. All presets use the same shield model.
- Hip metal roofs, flat metal roofs on footprints without four corners, railings, tree crowns.

## Requirements and installation

Saving: the **station** (house, terrain, obstacles) is kept in your station list (`Station > Save station`, no file to
choose); the **antenna** is a `.bwa` file (`File > Save antenna`) that points to its station. To give a station to
someone, or receive one, use `Station > Export station…` and `Import station…` (`.bws` files).

Every release on the [releases page](https://github.com/coulisse/bowsim/releases) has a package that needs neither
Python nor uv (they are large, about 400 MB on Linux, because Qt, VTK and the scientific libraries are inside).

**Windows (64-bit).** Download `BowSim-<version>-setup.exe` and run it. It installs for your user (no administrator
needed), adds BowSim with its icon to the Start menu, optionally a desktop shortcut, and can be removed from the
Windows settings. The file is not signed: Windows SmartScreen says the publisher is unknown (`More info` >
`Run anyway`).

**Linux (x86-64).** Download `BowSim-<version>-x86_64.AppImage`, then:

```sh
chmod +x BowSim-*-x86_64.AppImage
./BowSim-*-x86_64.AppImage                      # start
./BowSim-*-x86_64.AppImage --install-launcher   # add it, with its icon, to the applications menu
```

Keep the AppImage where it is after `--install-launcher` (or run the command again after moving it). On systems
without FUSE (`libfuse2`), start it with `APPIMAGE_EXTRACT_AND_RUN=1`.

**As a Python package.** Download the `.whl` and run `uv tool install --python 3.12 ./bowsim-<version>-py3-none-any.whl`,
then `bowsim-gui` (and `bowsim-gui --install-launcher` for the menu entry on Linux).

**From the sources** (needs [git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/)):

```sh
git clone https://github.com/coulisse/bowsim.git
cd bowsim
uv sync
uv run bowsim-gui                       # or ./run.sh (run.bat on Windows)
uv run bowsim-gui --install-launcher    # Linux: menu entry and icon
```

A release is made by setting `version` in `pyproject.toml` and pushing the matching `v<version>` tag: GitHub Actions
runs the tests, builds and checks both packages and publishes them. Run by hand (`Actions > Release > Run workflow`)
it builds them without publishing. Versions with an `a`, `b` or `rc` suffix are published as
pre-releases. Local build: `uv run --group packaging python packaging/build.py` (needs
`appimagetool` on Linux or Inno Setup 6 on Windows).

- Linux or Windows, [uv](https://docs.astral.sh/uv/), Python 3.12 (pinned in `.python-version`; uv downloads it if missing; the tests also passed with 3.15).
- The NEC-2 solver is **PyNEC**, installed by `uv sync`: no external program is needed, on Linux and Windows.
  To use the external **nec2++** program instead (<https://github.com/tmolteno/necpp>, installed by you), set
  `BOWSIM_NEC2` to its full path or choose it in `Settings > NEC-2 solver…`. If you install it under your home
  directory, BowSim adds the sibling `lib` directory to the loader path by itself.

**Windows:** `run.bat` starts the program (`uv sync` first). Everything BowSim needs, solver included, comes from
PyPI as binary wheels for Windows (PyNEC 2.4.1 has one for 64-bit Windows). The author has run it on Windows; the
automated tests run on Linux only. Folders are chosen with `platformdirs` (documents for antennas
  and stations, the user data folder for downloads).

**Menu entry and icon (Linux):** `bowsim-gui --install-launcher` (or `uv run bowsim-gui --install-launcher` from
the sources) adds BowSim to the applications menu of your user. GNOME on Wayland takes the icon of the window from
this entry. Run it again if you move the program. On Windows, make a shortcut to `bowsim-gui.exe` or `run.bat`.

```sh
uv sync
uv run pytest                     # on a headless machine: xvfb-run -a uv run pytest
uv run bowsim-gui examples/efhw_station.json
```

In the GUI: draw or edit the scene, press F5 to choose bands or frequencies and simulate. The station
position is under `Station > Position on the map…`. `Settings > NEC-2 solver…` switches between PyNEC and an external `nec2++`.

## The window

- **One large working area.** The bar above it chooses the view: `Plan / map`, `3D`, `Front`, `Side`, and, once
  there are results, `Pattern`, `Terrain`, `SWR`, `R/X`, `Losses`, `Currents`, `Summary`, `Assumptions` and
  `Checks` (Ctrl+1 to Ctrl+9 also work). On the result charts the wheel zooms around the pointer and a left drag
  moves the drawing (`Fit` restores it); the `Terrain` view stacks its charts with a scroll bar. `Two views` (Ctrl+\) shows a second view next to the first, for
  example the plan and the pattern; a view that is already shown in the other pane swaps places.
- **3D view**: the left button turns the view, the right one moves it, the wheel zooms (`Left button turns` swaps
  the two); the view turns about the station and the horizon stays level. The `◀ ▶ ▲ ▼` buttons (or the arrow keys) turn and tilt in steps, `+` and `-`
  zoom, `Fit` shows everything. Roofs are drawn for gable and shed types on any footprint (the simulation models only metal gable roofs
  on four-corner footprints). A selected object takes the colour of its tool button.
- **Tools** on the left, in titled groups; `Downpipe` snaps to the nearest wall. Only the tools of the current workspace are shown.
- **Properties**, and **Project** with **Layers** as a tab, on the right. All panels can be closed and
  reopened from `View > Panels`.
- **One toolbar**: the switch between the Station and the Antenna workspace, open/save, undo/redo,
  `Find antennas`, `Simulate`, `Fit all`. Snap, grid, working height and typed coordinates are in the bar
  under the drawing views.
- **Menus by task**: `File` (files), `Edit`, `Station` (workspace, my stations, position, altitude,
  download, buildings, map), `Antenna` (templates, finding antennas), `Simulate`, `Draw` (the same tools as the
  palette), `View`, `Settings` (length unit: metres, feet or inches; files and the solver keep metres), `Help`
  (attribution, licence).

## Stations and antennas

![Station workspace](docs/screenshots/station.png)
![Choosing the position](docs/screenshots/position.png)

A **station** is your house and surroundings, described once, in its own file. An **antenna** file only names the
station it uses, so you draw the station once and any number of antennas can be linked to it.

- Stations: `BowSim/Stations/` in your documents folder, one `.bws` file per station, named after it.
- Antennas: `BowSim/Antennas/` in your documents folder is the one `Save as…` proposes (`.bwa` files). A linked
  antenna file holds the
  antenna, the cable and the anchor points it is tied to, and the link; the station is read from its own file when
  the antenna is opened. If the station file is missing you are told so and nothing is invented.
- `File > Save a standalone copy (with the station inside)…` writes a file that opens on another computer
  (older antenna files are like that too).

1. `Station > Open station…` > `New…`: the Station workspace opens.
2. `Station > Position on the map…`: search an address (or type a locator or coordinates), drag and zoom the map, click
   on your house, `Use this position`. The map background is switched on and the elevation (5 km) and buildings
   (200 m) are downloaded; a station without elevation data gets it when it is opened in the Station workspace.
   With `Settings > Get terrain and map automatically` off, you are asked what to download instead.
3. Draw or correct your house, trees, poles and the shack. `Save station`.
4. `New` > choose the station > `New antenna here`. The station is shown but cannot be moved by mistake. Anchor
   points are part of the antenna: draw them here.

Antennas opened after the station was edited use the newer station; simulate again. An older project file can
become a station with `Station > Create station from this antenna file…`.

When you go back to the Antenna workspace with a file that has its own surroundings, you are asked whether it
should use the station you were working on.

### Your house and the other buildings

![Building editor](docs/screenshots/building_editor.png)

The building under the station position is **your house** and is drawn in blue (right-click a building >
`This is my house` to change it). Double-click a building in the plan view, or select it and use
`Edit building`, to open the editor; `New building` creates one from scratch.

- Drag the handles: yellow = corner, white = whole wall, green = wall height, red = roof ridge, blue = move.
- Click a white handle and use `Add corner` or `Add body` (a second rectangular part with its own height and
  roof); click a yellow handle and use `Remove corner`.
- `Make rectangular` replaces an irregular OpenStreetMap outline: hip roofs need 4 corners.
- `Roof along walls` lays the ridge along the longest wall (press again to lay it across); `Turn roof left/right`
  adjusts it by 5°, and `Ridge` takes any angle.
- To draw the ridge yourself, use the `Roof ridge` tool of the Station workspace: in the plan view click its two
  ends over the building. A gable ridge may be off centre (one straight ridge for each building); on a shed roof
  the line marks the high side.
- Wall and roof materials, floors, gutters and exact coordinates are in the panel on the right.

**Balconies and window grilles:** click a white handle, then `Add balcony` or `Add grille`; choose the item in
the list at the top right to set its size, height and material. **Fences, gates and pools:** draw them in the
plan view with `Fence / gate` and `Pool`, then select one to edit it. Metal parts and concrete balcony floors
enter the simulation as wire grids. Pools and non-metal fences are drawn but not simulated (a metal above-ground
pool wall is, if its material is `metal` and its height above zero). Balconies and grilles move with their building
when it is moved, not when single walls are reshaped.

Moving the station by less than 1 km keeps every object where it is on Earth. A longer move removes the
imported buildings and elevation.

Simulate with the `balanced` or `high_accuracy` preset; `draft` ignores the terrain.

**2D Drawing** (`F4`, or the box on the view bar) shows four views of the same size, as drawing programs do:
top (`Plan`), `Front`, right (`Side`) and isometric 3D. The 2D views move and zoom as one and mark where the pointer
is, and a wire or cable started in one continues in the others. To set a height while drawing: click the point in the
top view, then click the front or right view on its dotted vertical line. Click a view's title to show it alone.
`F11` switches full screen on and off, hiding the menus and the toolbar.
In every 2D view a light cross follows the pointer.

The 2D views stand square to the walls of your house (`View > Align 2D views to house walls`, on by default; off
keeps north up). In a turned plan an arrow shows north, and the snap grid follows the walls. `U` runs along the
screen of the turned views, `V` across it; typed points and the `Plan` position in the status bar stay east (`X`)
and north (`Y`).

The `Plan` view tints pitched roofs and picks out their ridge in yellow; `Front` and `Side` show the roofs and
the ground cut through the station.

In the 3D view drag an antenna node to move it (Shift: height); elsewhere the left button turns the view and the
right one moves it. Turn the wheel to zoom and double-click to centre (with
`Set station on map` active, double-click sets the station). The map gets sharper around the centre of the
view as you zoom in.

The status bar shows, on the left, the station in use and, on the right, the pointer position; downloads in progress
or failed appear there too. At high zoom open countryside is a nearly blank tile: zoom out with the wheel.

Downloads are kept under the user data directory (`~/.local/share/bowsim`) and reused without network.
**Privacy:** these downloads, the map and the address search tell the servers (OpenStreetMap, Nominatim,
Overpass, AWS) which area you
are looking at. A saved project contains your coordinates.

| Preset | Terrain | Time per frequency (example station, 15 km mountain DEM, i5-4460) |
| :-- | :-- | :-- |
| draft | none | 0.5 s |
| balanced | every 15° of azimuth, 5 km | 2 s |
| high_accuracy | every 5° of azimuth, 15 km | 48 s |

(Times measured with the Numba kernels already compiled; the first run is slower.)

How it works: NEC solves the antenna currents over flat ground; the far field is then recomputed from those
currents over the elevation profile of each azimuth, adding one reflection (Fresnel) and one edge
diffraction (UTD, Kouyoumjian-Pathak, with Luebbers' coefficients for lossy ground) per ray.

## Finding antennas

1. In the Station workspace draw one or more **antenna areas** (`Antenna area`: a garden or a roof, with the
   highest point allowed above ground) and, if you like, the **property boundary**. Anchor points are used too.
   `Save station`.
2. In the Antenna workspace choose `Find antennas`: bands (and which have priority), DX against NVIS, DX
   directions, acceptable SWR, lowest wire height, antenna types and search effort.
3. The result is a ranking with a build sheet for each antenna (positions of supports, cut lengths,
   transformer, coax). `Load and verify` puts it in the scene and opens the simulation settings.

Antennas with more usable bands (SWR within the limit, or any band when the station has a tuner; priority bands
count double) come first, then the higher score.

The search uses differential evolution (SciPy, fixed seed, all cores). Each design must keep its supports in an
area or on an anchor, stay inside the boundary and outside buildings and forbidden volumes. Designs are compared
with the `draft` preset at each band centre; the best of each type is then recomputed with `balanced`. The
**score** is a ranking aid, not a physical quantity: the weighted mean realised gain at 5-20 degrees (DX) and
60-90 degrees (NVIS) elevation, minus 6 dB per doubling of SWR above the accepted value (without an ATU) and up
to 6 dB times the cable-current weight for current on the coax shield.

![Antenna search](docs/screenshots/advisor.png)

**Read the build sheet before building:** a low SWR can come from current on the outside of the coax, which
makes the cable part of the antenna. The sheet shows it per band and warns.

Not optimised: chokes and matching lines (coils, traps, capacitors and hats are, in their own designs). Transformer losses are taken as zero. Mechanical loads
are not checked. A support is assumed to be a mast anywhere in an area.

## Command line

```sh
uv run bowsim validate examples/efhw_station.json --freq 14.1
uv run bowsim export-nec examples/efhw_station.json --freq 14.1 --out model.nec
uv run bowsim simulate examples/efhw_station.json --band 20 --out results   
uv run bowsim benchmark examples/efhw_station.json --freq 14.1
uv run bowsim template dipole --out dipole.bwa --set length_m=10
uv run bowsim import-nec model.nec --out imported.bwa
```

`examples/efhw_station.json` is a fictitious station at latitude 0, longitude 0. Its antenna is not tuned.

## Validation

Run on Python 3.12 with PyNEC 2.4.1: 663 tests passed, 3 skipped (the PyNEC-against-nec2++ comparisons, which need nec2++); the three skipped need nec2++ 2.3.5 and were not re-run with it this time (GUI tests run on a virtual X display). Tests use synthetic
elevation and building data and need no network.

| Check | Expected | Obtained | Tolerance |
| :-- | :-- | :-- | :-- |
| λ/2 thin dipole, free space | 73 + j42 Ω, 2.15 dBi | 77.9 + j44.5 Ω, 2.16 dBi | 8 Ω, 0.1 dB |
| Resonant dipole | length 0.47–0.49 λ, R 65–75 Ω | 0.488 λ, 72.2 Ω | range |
| λ/4 monopole, perfect ground | 36.5 + j21 Ω, 5.15 dBi | 38.9 + j22.3 Ω, 5.17 dBi | 5 Ω, 0.2 dB |
| Reflector λ/4 from a dipole | directional, away from it | front/back 9.4 dB | more than 3 dB |
| Ideal choke (cable at right angles to a dipole) | common mode cancelled | below 5 % of bare | 5 % |
| Matched line, 100 m, each cable | the catalogue k1/k2 law | passed | 0.05 dB |
| Lossless quarter-wave line | Zin = Z0²/ZL | passed | 0.5 % |
| Power budget | closes | passed | 1 % |
| Scenario with no objects | difference 0 dB | passed | exact |
| Re-running an exported deck | same impedance | passed | exact |
| Quarter-wave stubs across a feed | short: no effect; open: short circuit | passed | 1 %, 5 % |
| Terrain code over flat ground versus NEC pattern (dipole 14.1 and 28.5 MHz, vertical, delta loop) | same pattern | passed | 0.5 dB, above 3°, within 15 dB of the peak |
| UTD on the shadow boundary of a half-plane | half the incident field | passed | 10 % |
| Pattern behind a 40 m hill | continuous; shadow below free space | passed | 1 dB per 0.05° step, within 10 dB of the peak |
| Simulation with a slope to the East | East weaker than West at 5° | passed | more than 3 dB |

The terrain results have **not** been compared with field measurements or with another terrain program.

An ideal choke stops the conducted current where it is inserted. Current induced further along the cable
by the antenna field remains, which is expected.

**Convergence** (14.1 MHz, segmentation ×1, ×2, ×4): centre-fed dipole 71.5, 71.1, 71.3 Ω. The end-fed
example does **not** converge as well: R = 1684, 2062, 2271 Ω. Treat end-fed impedances as uncertain;
the program warns when doubling the segmentation changes R or X by more than 5 %.

**Cable fit:** the k1/k2 law differs from its source data by at most 0.1 % (Cellflex), 0.3 % (RG-58),
1.7 % (RG-213), 2.9 % (LMR-400), 13 % (H155, at 5 MHz) and 36 % (300 ohm ladder line, at 1 MHz).
A warning is shown when the nearest data point differs by more than 5 %.

**Benchmark:** example station, `draft`, 219 segments, Intel Core i5-4460: 0.25 s per evaluation,
about 239 evaluations per minute on one process.

### GUI testing

Tested automatically (`tests/test_gui.py`, synthetic mouse and keyboard): drawing and extruding a
building, placing tree, pole, anchor and forbidden volume, dragging a node with anchor snap, error
highlighting, wire, coil, feedpoint and choke placement, cable drawing with numeric entry, selection
sync, property edits, delete, move, rotate, copy, undo/redo, layer lock, template insert, save and
reopen, simulation, chart data, 3D modes, stale mark, cancel.

**Still to be tested by hand:** real mouse use of orbit, pan and zoom; picking in the 3D view; PV,
downpipe, overhead line, shack, radial, trap, stub and source tools; measure; file
dialogs, .nec import/export and result export from the menus; fluidity on integrated graphics; the
position and download dialogs, `Load elevation GeoTIFF`, clicking the real map, and 3D with many buildings.

## Model limitations

- NEC-2 thin-wire method: no buried wires, and no wire may touch a Sommerfeld-Norton ground.
- The ground rod is a resistor on a raised stub; radials are raised. Ground losses are uncertain.
- Wire insulation is an equivalent inductance. Radius steps in tubes are not corrected.
- Metal gable and shed roofs enter the simulation on any footprint, flat ones on 4 corners; hip roofs are drawn
  but listed as excluded. The ridge runs along X or Y, turned by the roof's angle (an unturned gable on 4 corners
  is simulated with its ridge along the walls).
- Metal grilles and railings are coarse wire frames: single bars are not resolved. Water cannot be modelled.
- Where the wire grids of adjoining buildings, or of a fence or wall beside a pole, would overlap, only one is kept (poles and trunks first, then fences, then buildings in order); the results say so.
- Building dielectrics cannot be represented; walls are resistively loaded grids (rough estimate).
- Trees are included only if `trunk_sigma_s_m` is given: no sourced default exists.
- Building grids use at most 2 m spacing, finer than the preset table, and stop above ground.
- Beside the antenna the grid wires are thinned so that it may run close to a wall (down to about 3 cm; where it
  touches, the grid is opened). Closer than about 0.5 m the impedance depends on the grid and is uncertain.
- Ground loss in the power budget is a remainder, so budget closure does not validate it.
- Terrain is 2.5-D: each azimuth profile is treated as uniform sideways. One diffraction per ray, so gains in
  deep shadow behind successive ridges are unreliable. No Earth curvature, surface wave or sky wave.
- Antenna impedance, currents, efficiency and power budget assume flat ground around the antenna.
- GLO-30 has 30 m spacing and includes roofs and trees; the ground within 60 m of the station is taken as
  flat, fading in up to 120 m.
- Buildings far from the antenna count as diffracting blocks only with a bare-ground elevation file or no
  file; with GLO-30 they are already (coarsely) in the surface. OpenStreetMap multipolygon buildings are
  not imported. Most OpenStreetMap buildings have no height: it is estimated.
- Ground constants are the same everywhere.

## Disclaimer

Simulations do not replace measurements or electrical, mechanical, lightning and RF exposure safety
checks, and do not guarantee regulatory compliance.

## Appearance, maps and help

Settings > Theme chooses light, dark or the system look (charts and views included); it is applied at the next
start, because restyling open windows may have taken down GNOME Shell. Settings > Map tile
URL changes the tile server (default: the OpenStreetMap standard server; follow the policy of the server you use).
The World map result view shows the antenna gain towards each place at one take-off angle: it shows where the antenna
points, not where signals arrive. File > Open recent lists the last ten files. Help > About names the author,
Corrado Gerbaldo (IU1BOW), and states that the software was developed with the assistance of AI. Project page:
<https://github.com/coulisse/bowsim>.

## Licence and contributing

GPL-3.0-or-later, see `LICENSE` (BowSim uses PyNEC, which is GPL). Third-party licences and data attributions: `THIRD_PARTY_LICENSES.md`.
To contribute, open an issue or pull request with tests, in English, citing the source of any
physical model.
