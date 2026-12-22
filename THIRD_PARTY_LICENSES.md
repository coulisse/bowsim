# Third-party licences

Checked against the installed package metadata of `uv.lock`. BowSim is released under the GPL-3.0-or-later (it uses PyNEC, which is GPL); none of the licences below conflicts with that.

## Python packages (installed by uv, not redistributed in this repository)

| Package | Version | Licence |
| :-- | :-- | :-- |
| numpy | 2.5.5 | BSD-3-Clause (with 0BSD, MIT, Zlib, CC0 parts) |
| numba | 0.68.1 | BSD-2-Clause |
| llvmlite | 0.50.0 | BSD-2-Clause; LLVM: Apache-2.0 with LLVM exception |
| pydantic / pydantic-core | 2.14.4 / 2.50.5 | MIT |
| annotated-types | 0.8.0 | MIT |
| typing-inspection / typing-extensions | 0.4.5 / 4.16.0 | MIT / PSF-2.0 |
| scikit-rf | 2.3.0 | BSD-3-Clause |
| scipy | 1.18.1 | BSD-3-Clause |
| pandas | 3.1.2 | BSD-3-Clause |
| python-dateutil | 4.0.0 | BSD-3-Clause |
| tzdata | 2026.6 | Apache-2.0 |
| matplotlib | 3.11.2 | Matplotlib licence (PSF-style, BSD compatible) |
| contourpy, cycler, kiwisolver | 1.4.0, 0.12.1, 1.5.1 | BSD-3-Clause |
| fonttools, pyparsing | 4.69.1, 3.3.4 | MIT |
| pillow | 13.0.0 | MIT-CMU |
| packaging | 26.4 | Apache-2.0 or BSD-2-Clause |
| plotly (exported HTML files embed plotly.js, MIT) | 7.2.0 | MIT |
| narwhals | 2.31.0 | MIT |
| PySide6-Essentials, shiboken6 (Qt for Python) | 6.12.1 | LGPL-3.0-only (also offered as GPL); see below |
| vtk | 9.7.2 | BSD-3-Clause |
| QtAwesome (bundles Material Design Icons, Apache-2.0) | 1.4.2 | MIT |
| pyvista, pyvista-validation, pyvistaqt | 0.49.3, 0.2.2, 0.14.2 | MIT |
| qtpy, scooby, platformdirs | 2.4.3, 0.12.1, 4.15.1 | MIT |
| pooch, idna | 1.9.0, 3.22 | BSD-3-Clause |
| requests | 2.34.2 | Apache-2.0 |
| urllib3, charset-normalizer | 2.8.1, 3.5.3 | MIT |
| certifi | 2026.11.20 | MPL-2.0 |
| pyproj (bundles PROJ, MIT) | 3.8.0 | MIT |
| rasterio (wheel bundles GDAL, MIT, and its libraries) | 1.5.2 | BSD-3-Clause |
| affine, click | 3.0.1, 8.5.1 | BSD-3-Clause |
| cyclopts | 5.7.6 | Apache-2.0 |
| attrs, docstring-parser, markdown-it-py, mdurl, rich, rich-rst | 26.1.0, 0.18.0, 4.4.0, 0.1.2, 15.0.0, 2.2.0 | MIT |
| platformdirs | 4.15.1 | MIT |
| PyNEC (wrapper of nec2++, solver engine) | 2.4.1 | GPL; see below |
| pytest-qt (development only) | 4.5.0 | MIT |
| pytest, pluggy, iniconfig (development only) | 9.2.0, 1.7.0, 2.3.1 | MIT |
| pygments (development only) | 2.21.0 | BSD-2-Clause |

**Qt / PySide6 (LGPL-3.0).** BowSim imports it as a separately installed library, which is compatible
with releasing BowSim under the GPL. Any future package that bundles Qt (milestone M5) must ship the LGPL
text and let users replace the Qt libraries.

## NEC-2 solver

**PyNEC** (Python wrapper of nec2++) is the default solver, installed by uv as a dependency and run in a
worker process. nec2++ itself is GPL-2.0-or-later. The PyNEC repository carries the GPL-2.0 text as its licence
file without a per-file "or later" notice, so its wrapper code may be GPL-2.0-only, which cannot be combined with
a GPL-3.0 program in one distribution. BowSim does not copy or bundle PyNEC (users install it from PyPI), but
**check this again, or ask its maintainer, before distributing a package that contains both**.

**nec2++** can still be used as an external program (installed by the user, run through files).

BowSim re-implements, with attribution, the structure-loss bookkeeping of nec2++ (`compute_structure_power_loss`
and the wire impedance `zint` after Burke and Poggio, NEC-2 documentation) in `core_em/pynec_engine.py`, because
PyNEC does not expose it; the tests compare it with the external program.

## Data included in the source code

A few numeric values are quoted, with attribution, from:

- Cable attenuation: manufacturer data sheets and one vendor article, named per entry in
  `src/bowsim/schema/catalogues.py`.
- Ground constants: L. B. Cebik (W4RNL), "A Ground Is Just a Ground", adapted from The ARRL Antenna Book.
- Brick and wood parameters: Recommendation ITU-R P.2040.

One map dataset is included, in the public domain: **Natural Earth** 1:110m coastlines
(<https://www.naturalearthdata.com>), simplified to two decimals, in `src/bowsim/gui/data/coastline_110m.json`.
It is used only to draw the world map of antenna gain. No elevation data is included.

## Data downloaded at run time (at the user's request)

- **OpenStreetMap** buildings (Overpass API) and map tiles: © OpenStreetMap contributors, Open Database
  License, <https://www.openstreetmap.org/copyright>. Tiles follow the OSMF tile usage policy: only the
  visible ones are requested, cached, with an identifying User-Agent.
- **Address search**: OpenStreetMap Nominatim (same licence), one request per explicit search, following its
  usage policy.
- **Copernicus DEM GLO-30** (AWS Open Data): © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH
  2014-2018, provided under COPERNICUS by the European Union and ESA; all rights reserved.

The screenshots in `docs/screenshots/` contain material from both sources.
