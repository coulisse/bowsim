# BowSim: Development Specification

## 0. Role and working rules
You are a Senior Software Engineer specialised in high-performance scientific Python, computational electromagnetics (CEM) and CAD/GIS development on Linux. You must build **BowSim**, an HF (1.8 – 30 MHz) antenna simulator and optimiser: a native Linux desktop application that runs entirely on a multi-core CPU, with no dedicated GPU.

Binding rules:
1. **Language: everything is in English.** Source code, identifiers, comments, docstrings, commit messages, GUI text, CLI help, error and warning messages, reports, file formats, examples, tests, documentation and README. No localisation is required. Your replies and progress reports are in English too.
2. Work milestone by milestone. A milestone is closed only when its tests pass.
3. Do not invent electromagnetic equations. For every physical model, state the source (NEC-2 manual, paper, book) and the validity assumptions in the code.
4. If a requirement is physically impossible or a library does not allow it, stop and report it. Do not silently replace it with fake data, stubs or constants.
5. Every approximation must be visible to the user in the results (`warnings` and `assumptions` lists).
6. Never claim that a test passed if you did not run it.
7. **Graphical first.** Every task the user performs (drawing, modelling, configuring, simulating, reading results) must be possible in the GUI with mouse and forms, without editing JSON or `.nec` files or using the command line. CLI and files are for automation and tests only.

---

## 1. Functional requirements

### FR-01: Project and accuracy
* **FR-01.1:** `draft`, `balanced` and `high_accuracy` presets, selectable per project or per run (see 3.8).
* **FR-01.2:** save and reopen projects as JSON, with a schema version and migrations.

### FR-02: GIS and terrain
* **FR-02.1:** WGS84 station coordinates and orientation relative to true North.
* **FR-02.2:** download and local caching of a DEM (SRTM / Copernicus / OpenTopography, or a local GeoTIFF) up to 15 km, and of building footprints and heights from OpenStreetMap (Overpass) within a configurable radius (e.g. 200 m). The software must work offline with cached data. Missing heights are estimated and flagged as such.
* **FR-02.3:** ground catalogue (rocky, sandy, average agricultural, urban, marsh, fresh water, salt water) or manual entry of ε_r and σ.

### FR-03: 3D CAD for buildings and constraints
* **FR-03.1:** draw and edit buildings (including those imported from OSM): base polygon, eave height, floors, wall material (reinforced concrete, brick, wood, metal frame).
* **FR-03.2:** parametric roof (flat, shed, gable, hip; ridge and orientation), covering (tiles, sheet metal, wood), PV panels, gutters, downpipes, railings.
* **FR-03.3:** trees (height, crown), metal poles, overhead lines.
* **FR-03.4:** anchor points (maximum added mast, maximum load in kg, feedpoint allowed) and 3D forbidden volumes.

### FR-04: Station, feed line and components
* **FR-04.1:** shack position and real 3D cable route to the feedpoint.
* **FR-04.2:** line catalogue (RG-58, RG-213, H-155, LMR-400, Cellflex, 300/450 Ω ladder line) or custom parameters (Z0, VF, k1, k2). Every catalogue entry records the source of its data.
* **FR-04.3:** loading coils and traps (L, C, Q); baluns and ununs (1:1, 4:1, 9:1, 49:1, 64:1) with frequency-dependent loss and common-mode impedance Z_cm; chokes at specific cable positions; ATU (none, inside the radio, remote at the feedpoint) with L/Pi network loss estimate; ground system, ground rod, counterpoises and radials.

### FR-05: Simulation
* **FR-05.1:** pre-simulation validation (collisions, segmentation rules, forbidden zones) with a readable report.
* **FR-05.2:** single frequency or sweep over the 160, 80, 60, 40, 30, 20, 17, 15, 12 and 10 m bands. Band limits are configurable to match national band plans.
* **FR-05.3:** for each frequency:
  * R + jX and SWR at the feedpoint and at the radio connector;
  * power budget: TX power, losses in the antenna and traps, in the cable (matched + mismatch), in the balun and ATU, in ground and buildings, total efficiency (% and dB). The budget must close within 1 %;
  * maximum common-mode current and current at the shack, in amperes at the configured TX power;
  * 3D pattern with realised gain in dBi, corrected for terrain over 360°, and take-off angle.
* **FR-05.4 (Pattern including surrounding objects, mandatory output):** every simulation produces the radiation pattern **computed with buildings, roof, metal parts, trees, poles, overhead lines, cable shield and ground** (and terrain from M3).
  * Two results side by side: **reference antenna** (antenna, cable and flat ground only) and **full scenario**, plus the **difference in dB** by azimuth and elevation, showing where objects attenuate or reinforce.
  * For each frequency: 3D pattern, azimuth cuts at selected elevations, elevation cuts at selected azimuths, maximum gain, take-off angle.
  * Export to PNG, interactive 3D HTML and CSV/JSON (azimuth, elevation, gain in both polarisations).
  * List of objects **included and excluded** from the computation, with the method used (MoM, diffraction) and the reason for exclusion. The result must never suggest that an ignored object was simulated.
  * Shown graphically in the GUI in both 3D and 2D (see FR-09); also available from the CLI for automation.

### FR-06: Antenna Advisor
* **FR-06.1:** priority and exclusion of families (dipole/inverted V, EFHW, Windom/OCF, random wire with unun, horizontal/delta loop, vertical with radials, compact directional).
* **FR-06.2:** priority bands; DX weight (5°–20°, selected azimuths or omnidirectional) and NVIS weight (60°–90°); tolerances for SWR and common-mode current.
* **FR-06.3:** generate candidates tied to valid anchor points, respecting forbidden zones and loads; multi-core optimisation of lengths, angles, heights, coils/traps and balun ratio.
* **FR-06.4:** ranking with per-band score, build sheet (cut lengths, heights, components), loading into the scene and `high_accuracy` verification.

### FR-07: Interface and plots
* **FR-07.1:** 3D viewport (orbit, pan, zoom, orthographic views) with terrain, buildings coloured by material, cable, antenna, colour-coded currents and semi-transparent radiation lobe.
* **FR-07.2:** SWR vs frequency, R and X, azimuth polar plot, elevation cut (flat ground vs real DEM), loss histogram.
* **FR-07.3:** background simulations with progress and cancel; the GUI never freezes.

### FR-09: Graphical modelling and visualisation
* **FR-09.1 (One workspace):** a single main window with project tree, 3D viewport, 2D plan and elevation views, property panel and results area. All views stay in sync: selecting or editing an object in one updates the others.
* **FR-09.2 (Drawing the scene):** draw with the mouse buildings (polygon, then extrude), roofs, PV panels, gutters, trees, poles, overhead lines, anchors, forbidden volumes, shack and cable route. Imported OSM buildings and DEM are editable or overridable in the same way. An optional user-supplied, scaled background image helps tracing.
* **FR-09.3 (Drawing the antenna):** place and drag nodes, connect wires and tubes, set the feedpoint, drop coils, traps, chokes, balun and radials onto the model. Templates are inserted from a graphical library and reshaped with handles.
* **FR-09.4 (Precision tools):** snapping (grid, vertex, edge, anchor), numeric entry of coordinates, lengths and angles, measure tool, move/rotate/copy, layers with show/hide and lock, undo/redo.
* **FR-09.5 (Live feedback):** collisions, forbidden-zone violations and segmentation errors are highlighted on the objects themselves, with wire lengths and anchor loads shown while editing.
* **FR-09.6 (3D pattern):** lobe overlaid on the scene, centred on the antenna, colour-mapped in dBi with legend, adjustable scale and transparency, cut planes, and reference / full scenario / difference modes.
* **FR-09.7 (2D patterns):** azimuth and elevation polar plots with selectable elevation and azimuth (slider or by dragging the cut plane in 3D), overlay of several frequencies or antennas, markers, maximum gain, take-off angle and beamwidth, export to PNG/SVG/CSV.
* **FR-09.8 (Currents and charts):** current distribution on wires and cable shield, SWR, R/X, loss budget. Stale results are clearly marked after any model change.
* **FR-09.9 (Performance):** the viewport stays fluid on integrated graphics; long computations run in the background with progress and cancel.

### FR-08: Antenna modelling
* **FR-08.1 (Primitives):** 3D nodes (free or attached to anchors) and conductors between nodes: wire or tube, diameter, material, insulation (thickness, ε_r), telescopic sections.
* **FR-08.2 (Feeding):** explicit feedpoint (conductor and position), one or more sources, stubs, matching lines, phasing, counterpoises, cable shield connection point.
* **FR-08.3 (Templates):** dipole, inverted V, fan dipole, EFHW, OCF, random wire, delta loop, horizontal loop, vertical with radials, 2–3 element directional antenna. Each template has parameters, limits and constraints. Editor and Advisor use **the same** templates.
* **FR-08.4 (Mechanics):** catenary sag, weight of wires, coils and baluns, tension, anchor loads, cut length distinct from the distance between points.
* **FR-08.5 (Editor):** manual creation and editing in 3D and in table form, undo/redo, `.nec` import/export, quick recomputation after each change. The user must be able to simulate an antenna without using the Advisor.
* **FR-08.6 (NEC validation):** segment length and radius, length/radius ratio, junctions, acute angles, segments next to the source, height above ground, convergence test and average gain test.

---

## 2. Technology stack
* **Python:** 3.12 minimum. Use 3.15 only if all dependencies install and pass the tests; otherwise pin the newest compatible version and document why. Environment managed with **uv**, lockfile committed.
* **Data:** static typing, **Pydantic v2**.
* **Computation:** **NumPy** + **Numba**. Heavy geometric loops (meshing, segment distances, ray casting, diffraction) use `@njit` and `prange` on contiguous arrays. Use `parallel=True` only in the main process, or limit threads in workers, to avoid core oversubscription. Use `fastmath=True` only where a test shows that it does not change the results.
* **MoM engine:** NEC-2 through **PyNEC** (the nec2++ library, run in a worker process) by default, or the **nec2++ external executable**, both fed the same `.nec` deck behind a replaceable `NecEngine` interface. Output parsing and the agreement of the two engines are covered by tests. (Changed from the original specification, which allowed only the external executable, when the licence moved to GPL-3.0.)
* **RF chain:** **scikit-rf** (ABCD / S-parameters), cable matched loss k1·√f + k2·f.
* **GIS:** pyproj (WGS84 ↔ local ENU), rasterio, requests, shapely.
* **GUI and 3D:** PySide6, PyVista / pyvistaqt, trimesh, pyqtgraph or matplotlib.
* **Optimisation:** pymoo (NSGA-II, Differential Evolution) with `ProcessPoolExecutor`, one NEC process per evaluation, result caching to avoid recomputation.

---

## 3. Physical modelling rules

### 3.1 Reference frame
ENU coordinates in metres (X East, Y North, Z height above station ground). Origin at the ground reference point.

### 3.2 NEC-2 limitations to respect
* No wire may lie below ground or touch a real ground. **Buried radials cannot be modelled directly.** Approximate them with radials slightly raised (at least 0.001 λ) and warn about the uncertainty in ground losses.
* The ground rod is an equivalent lumped model, declared as an approximation, with configurable resistance.
* Radius steps (telescopic tubes) and wire insulation need known corrections: apply them citing the source, or report the limitation.
* Use Sommerfeld-Norton ground.

### 3.3 Buildings, materials, obstacles
The pre-processor converts volumes into `[N × 7]` segments with no intersections away from nodes and axis spacing > 3 × radius.
1. **Metals** (sheet roofing, PV frames, gutters, railings): grid or wires, σ = 3.5e7 S/m (aluminium), 1.0e7 S/m (steel), equivalent radius a = Δg / (2π).
2. **Reinforced concrete:** cage representing the rebar, with resistive loading (`LD`) for losses (ε_r ≈ 7, σ ≈ 0.02 S/m).
3. **Brick, wood, trees:** ignored in `draft`; in the other presets, loaded elements only within the reactive zone (d < λ/2π). This is a **rough estimate**: results must report the difference with and without these elements.

**Effect on the pattern:**
* Nearby objects are part of the MoM model: the currents induced on them **must** contribute to the radiated field, including in the integral of 3.6.
* Buildings outside the wire-grid radius but tall enough to obstruct are treated from M3 as diffraction obstacles, flagged as estimates.
* Each object is handled by one method only, so it is never counted twice.
* In `draft` the pattern includes only nearby metals and reinforced concrete: use `balanced` or `high_accuracy` for the final pattern.

### 3.4 Coils and traps
Compute the impedance at each frequency and insert it as a complex load (`LD 4`).
* Coil: Z = ωL/Q + jωL.
* Trap: (ωL/Q + jωL) in parallel with 1/(jωC).

Report current, voltage and dissipated power for each component.

### 3.5 Cable, balun, common mode
* **Shield:** a conductor in NEC along the 3D route, connected at the feedpoint, with the balun Z_cm and the chokes as R + jX loads on the corresponding segments. Its ground connection at the shack is configurable.
* **Differential mode:** Z_feed is taken from NEC **with the shield present**, then scikit-rf applies balun, line and ATU to obtain Z_shack, SWR and losses.
* Document the feedpoint model topology with a diagram and a test in which an ideal choke cancels the common-mode current.

### 3.6 Far field over terrain
NEC with ground already includes the flat-ground reflection: do **not** apply diffraction on top of the NEC pattern, or the ground is counted twice.
1. Compute segment currents with NEC over real ground.
2. From these, compute the direct free-space field (radiation integral, Numba).
3. For each azimuth, apply reflection (Fresnel coefficients, both polarisations) and diffraction (UTD, Kouyoumjian-Pathak) on the DEM profile.
4. **Mandatory test:** over flat ground the result matches the NEC `RP` pattern within 0.5 dB, away from nulls and above 3° elevation.

### 3.7 Numerical constraints
Check convergence by doubling the segmentation: warn if R or X change by more than 5 % (with an absolute threshold near resonance). Check the average gain. Discard non-physical candidates.

### 3.8 Presets

| Parameter | `draft` | `balanced` (default) | `high_accuracy` |
| :--- | :--- | :--- | :--- |
| Antenna segment | λmin/10 | λmin/16 | λmin/25 |
| Wire-grid spacing | λmin/6, metals and RC within 0.5 λ | λmin/10, within 1.5 λ | λmin/15, within 3 λ |
| Coax shield | enabled, simplified | enabled | enabled + full radial network |
| DEM | flat ground | azimuth every 15°, 5 km | azimuth every 5°, 15 km |
| Frequencies per band | 3 | 3 | 11 |

### 3.9 Advisor
* Explicit, documented objective function: realised gain averaged over the DX/NVIS angles and weighted per band, with penalties for SWR, common mode, losses and size.
* Two stages: exploration in `draft`, then the best N are re-evaluated in `balanced` **with the DEM** and re-ranked.
* Robustness test on finalists: lengths ± 1 %, a different ground type. Penalise fragile solutions.
* Saved seed for reproducible results; optimisation can be interrupted and resumed.

---

## 4. Data schema (JSON / Pydantic)
Values are illustrative and the example antenna is not tuned.

```json
{
  "schema_version": "1.0",
  "project_meta": {
    "name": "HF_Station_01",
    "quality_preset": "balanced",
    "origin_wgs84": {"lat": 45.0, "lon": 9.0, "alt_m": 250.0}
  },
  "environment": {
    "ground_type": {"name": "average_agricultural", "eps_r": 13.0, "sigma_s_m": 0.005},
    "dem_geotiff_path": "data/terrain_local.tif",
    "buildings": [{
      "id": "home_main", "is_host": true,
      "footprint_xy": [[0,0], [12,0], [12,10], [0,10]],
      "eave_height_m": 6.5,
      "roof": {"type": "gable", "ridge_height_m": 9.0, "ridge_axis": "X", "material": "clay_tiles", "pv_polygons_3d": []},
      "wall_material": "reinforced_concrete",
      "metal_gutters": true
    }],
    "obstacles": [{"id": "tree_1", "type": "tree", "base_xyz": [22,8,0], "height_m": 14.0, "crown_radius_m": 3.5}]
  },
  "constraints": {
    "anchors": [
      {"id": "anc_roof_mast", "xyz": [6,5,9], "max_mast_add_m": 4.0, "max_load_kg": 25.0, "allow_feedpoint": true},
      {"id": "anc_tree_1", "xyz": [22,8,11], "max_mast_add_m": 0.0, "max_load_kg": 10.0, "allow_feedpoint": false},
      {"id": "anc_fence", "xyz": [24,14,6], "max_mast_add_m": 0.0, "max_load_kg": 5.0, "allow_feedpoint": false}
    ],
    "forbidden_boxes_3d": []
  },
  "rf_station": {
    "shack_xyz": [3,2,3.5],
    "tx_power_w": 100.0,
    "atu": {"location": "shack"},
    "coax": {
      "type": "LMR-400",
      "path_xyz": [[3,2,3.5], [3,5,6.5], [6,5,11]],
      "chokes": [{"position_from_feed_m": 7.5, "z_cm_ohm": [3000, 500]}],
      "shield_ground_at_shack": true
    },
    "ground_system": {"type": "rod", "resistance_ohm": 15.0, "radials": []}
  },
  "antenna": {
    "family": "efhw",
    "nodes": [
      {"id": "n_feed", "xyz": [6,5,11], "anchor_id": "anc_roof_mast", "mast_add_m": 2.0},
      {"id": "n_tree", "xyz": [22,8,11], "anchor_id": "anc_tree_1"},
      {"id": "n_end", "xyz": [24,14,6], "anchor_id": "anc_fence"}
    ],
    "conductors": [
      {"id": "w1", "from": "n_feed", "to": "n_tree", "diameter_mm": 1.5, "material": "copper", "insulation": {"thickness_mm": 0.5, "eps_r": 3.0}, "cut_length_m": null, "tension_n": 40.0},
      {"id": "w2", "from": "n_tree", "to": "n_end", "diameter_mm": 1.5, "material": "copper", "insulation": {"thickness_mm": 0.5, "eps_r": 3.0}, "cut_length_m": null, "tension_n": 40.0}
    ],
    "feed": {
      "conductor_id": "w1", "position_norm": 0.0,
      "transformer": {"type": "unun", "ratio": 49.0, "loss_db_by_mhz": [[3.6,0.6], [14.1,0.4], [28.5,0.8]], "z_cm_ohm": [1200, 800]},
      "counterpoise": {"type": "coax_shield"}
    },
    "lumped_loads": [{"id": "coil_80m", "type": "coil", "conductor_id": "w2", "position_norm": 0.5, "l_uh": 34.0, "q_factor": 180.0}]
  },
  "advisor_config": {
    "target_bands_m": [80,40,20,15,10],
    "family_priorities": ["efhw", "dipole_inv_v", "ocf_windom", "delta_loop", "vertical_radials"],
    "mode_weights": {"dx_low_angle": 0.7, "nvis_high_angle": 0.3},
    "dx_azimuths_deg": [],
    "max_swr": 3.0,
    "cmc_penalty_weight": 0.5,
    "seed": 42
  }
}
```

---

## 5. Repository structure

```text
bowsim/
├── pyproject.toml
├── uv.lock
├── README.md
├── LICENSE
├── THIRD_PARTY_LICENSES.md
├── src/bowsim/
│   ├── schema/        # Pydantic models, material/cable/balun catalogues
│   ├── antenna/       # nodes, conductors, templates, mechanics (FR-08)
│   ├── core_em/       # Numba mesher and validator, NecEngine, parser
│   ├── rf_chain/      # line, balun, ATU, common mode
│   ├── terrain_gis/   # DEM/OSM, ENU, diffraction
│   ├── advisor/       # pymoo optimiser
│   ├── gui/           # PySide6, 3D editor, plots
│   └── cli.py         # simulation, benchmark, batch
├── examples/          # example projects with fictitious locations
└── tests/
```

---

## 6. License and README

### License
* BowSim code is released under the **GNU General Public License v3.0 or later** (`LICENSE` file). It was MIT until the engine moved to PyNEC, which is GPL.
* nec2++ and PyNEC are GPL, so BowSim is GPL too; check that every dependency is compatible with the GPL-3.0 and list them in `THIRD_PARTY_LICENSES.md`. Do not copy nec2++ sources into the repository.
* Check the license of every dependency and every included data set, list them in `THIRD_PARTY_LICENSES.md` and report conflicts.
* Honour OpenStreetMap (ODbL) and DEM attribution requirements, including in the GUI.
* Do not put real station coordinates, buildings or data in the repository.

### README.md for GitHub
Written in English only. It must contain:
1. name, short description, project status (which milestones are actually complete);
2. an **AI disclosure**, clearly visible at the top:
   > **AI disclosure:** this project was developed with the assistance of generative AI. Code, tests and documentation were largely AI-generated. Results have not been independently validated unless explicitly stated below.
3. features (implemented and planned listed separately);
4. requirements, installation of nec2++ and of BowSim with uv, running the CLI and GUI, a complete example;
5. validation table: only tests actually run, with reference, expected value, obtained value, tolerance;
6. model limitations (NEC-2, radials, dielectrics, terrain);
7. disclaimer: simulations do not replace measurements or electrical, mechanical, lightning and RF exposure safety checks, and do not guarantee regulatory compliance;
8. GPL-3.0 license, third-party licenses, attributions, how to contribute.

Include screenshots only if produced by the real program.

---

## 7. Acceptance criteria

| Case | Expected |
| :--- | :--- |
| Thin-wire dipole of length λ/2, free space | Z ≈ 73 + j42 Ω (± 8 Ω), gain 2.15 dBi (± 0.1) |
| Dipole trimmed to resonance | X ≈ 0 at length 0.47–0.49 λ, R 65–75 Ω |
| λ/4 monopole over perfect ground | Z ≈ 36.5 + j21 Ω (± 5 Ω), gain 5.15 dBi (± 0.2) |
| Matched line | loss equal to catalogue value (± 0.05 dB) |
| Lossless λ/4 line | Zin = Z0² / ZL (± 0.5 %) |
| Ideal choke | common-mode current beyond it ≈ 0 |
| Flat terrain | agreement with NEC as in 3.6 |
| Power budget | closes within 1 % |
| Metal reflector λ/4 from a dipole | pattern becomes directional, away from the reflector |
| Scenario with no objects | difference from reference = 0 dB |
| `.nec` export | re-run outside BowSim gives the same results |

If a test fails, fix the model. Do not widen tolerances without explaining why and asking for confirmation.

Also set a benchmark: time per `draft` evaluation and evaluations per minute, stating the CPU used.

---

## 8. Milestones
* **M0:** repository, dependency and license checks, `LICENSE`, initial README.
* **M1 (engine):** schema (antenna included), catalogues, templates (FR-08.1-08.4, 08.6), mesher and validator, `NecEngine`, coils/traps, shield, RF chain, pattern including surrounding objects (FR-05.4, flat ground), CLI, `.nec` import/export, tests.
* **M2 (graphical application):** PySide6 main window, graphical scene and antenna modelling (FR-03, FR-08.5, FR-09.1-09.5), 3D and 2D patterns, currents and charts (FR-07, FR-09.6-09.9).
* **M3:** DEM, OSM, ENU, far field over terrain, shown and editable in the GUI.
* **M4:** Advisor, configured and reviewed entirely in the GUI.
* **M5:** polish, usability, packaging, complete example project.

GUI tests use pytest-qt. For M2 onwards, include screenshots from the running application and state which interactions were tested automatically and which still need manual testing.

Each milestone ends with: tests run and their outcome, `FR-xx` requirements covered, known limitations, updated README.

## Action required now
Carry out **M0, M1 and M2**, in order, starting the next one only when the previous one passes its tests. Before writing code, briefly present your plan and any incompatibilities or ambiguities you find. After M2, report the results and stop.
