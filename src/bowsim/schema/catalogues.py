"""Ground, material, cable, band and preset catalogues. Every entry records its source."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

FT100_TO_M100 = 100.0 / 30.48  # dB/100 ft -> dB/100 m


@dataclass(frozen=True)
class Cable:
    name: str
    z0_ohm: float
    velocity_factor: float
    points: tuple[tuple[float, float], ...]  # (MHz, matched loss in dB/100 m)
    source: str

    def k1_k2(self) -> tuple[float, float]:
        """Least-squares fit of loss = k1*sqrt(f) + k2*f on relative error, k1, k2 >= 0."""
        f, a = np.array(self.points).T
        basis = np.column_stack((np.sqrt(f), f)) / a[:, None]
        k, *_ = np.linalg.lstsq(basis, np.ones_like(a), rcond=None)
        if k.min() < 0:
            keep = int(np.argmax(k))
            k = np.zeros(2)
            k[keep] = np.dot(basis[:, keep], np.ones_like(a)) / np.dot(basis[:, keep], basis[:, keep])
        return float(k[0]), float(k[1])

    def fit_warnings(self, f_mhz: float) -> list[str]:
        out = []
        lowest = min(p[0] for p in self.points)
        if f_mhz < lowest:
            out.append(f"{self.name}: loss at {f_mhz:g} MHz is extrapolated below the lowest datasheet "
                       f"point ({lowest:g} MHz)")
        k1, k2 = self.k1_k2()
        nearest, loss = min(self.points, key=lambda p: abs(np.log(p[0] / f_mhz)))
        error = (k1 * nearest**0.5 + k2 * nearest) / loss - 1
        if abs(error) > 0.05:
            out.append(f"{self.name}: the k1/k2 loss model differs from the source data by {error:+.0%} "
                       f"at {nearest:g} MHz")
        return out


def _ft(*points: tuple[float, float]) -> tuple[tuple[float, float], ...]:
    return tuple((f, a * FT100_TO_M100) for f, a in points)


CABLES: dict[str, Cable] = {
    c.name: c
    for c in (
        Cable("RG-58", 50, 0.659, ((10, 4.59), (100, 16.08), (1000, 65.62)),
              "Pasternack RG58C/U-BULK datasheet rev. 1.0, typical attenuation"),
        Cable("RG-213", 50, 0.66, _ft((1, 0.17), (10, 0.55), (50, 1.3), (100, 1.9), (200, 2.7)),
              "Belden 8267 technical data, nominal attenuation"),
        Cable("H155", 50, 0.80, ((5, 2.5), (10, 3.2), (20, 4.4), (50, 6.9), (100, 9.1), (200, 12.4)),
              "SSB-Electronic H155 datasheet, typical attenuation at 20 C (5 MHz: Belden H155A00)"),
        Cable("LMR-400", 50, 0.85, _ft((50, 0.9), (150, 1.5), (220, 1.9), (450, 2.7)),
              "Times Microwave LMR-400 data sheet (Fairview Microwave), typical attenuation"),
        Cable("Cellflex-LCF12-50J", 50, 0.88, ((75, 1.86), (100, 2.16), (150, 2.66), (200, 3.08), (450, 4.71)),
              "RFS LCF12-50J product datasheet, rev. A"),
        Cable("Ladder-300", 272, 0.88,
              _ft((1, 0.24), (2, 0.32), (4, 0.415), (6, 0.437), (10, 0.485), (14, 0.515), (22, 0.568), (30, 0.668)),
              "DX Engineering article on its 300 ohm ladder line, dry loss measured on 100 ft"),
    )
}

# (eps_r, sigma S/m). Source: L. B. Cebik W4RNL, "A Ground Is Just a Ground" (antenna2.github.io/cebik),
# adapted from The ARRL Antenna Book. "urban" uses the "cities, industrial areas" row.
GROUNDS: dict[str, tuple[float, float]] = {
    "rocky": (13.0, 0.002),
    "sandy": (10.0, 0.002),
    "average_agricultural": (13.0, 0.005),
    "urban": (5.0, 0.001),
    "marsh": (12.0, 0.0075),
    "fresh_water": (80.0, 0.001),
    "salt_water": (81.0, 5.0),
}

# Conductivity (S/m) and density (kg/m3). Aluminium and steel conductivity as fixed by the
# specification (3.3). Copper-clad steel is treated as copper (HF skin effect in the cladding).
CONDUCTIVITY = {"copper": 5.8e7, "aluminium": 3.5e7, "steel": 1.0e7, "copper_clad_steel": 5.8e7}
DENSITY = {"copper": 8960.0, "aluminium": 2700.0, "steel": 7850.0, "copper_clad_steel": 8150.0}
INSULATION_DENSITY = 1400.0  # kg/m3, typical PVC; used for weight only


def dielectric(material: str, f_mhz: float) -> tuple[float, float, str]:
    """(eps_r, sigma S/m, source) of a lossy building material."""
    if material == "reinforced_concrete":
        return 7.0, 0.02, "project specification 3.3"
    # ITU-R P.2040, sigma = c*f_GHz**d. Stated range starts at 1 GHz, so this is extrapolated at HF.
    a, c, d = {"brick": (3.91, 0.0238, 0.16), "wood": (1.99, 0.0047, 1.0718)}[material]
    return a, c * (f_mhz / 1000.0) ** d, "ITU-R P.2040 extrapolated below its 1 GHz lower limit"


# Default band limits in MHz (IARU Region 1). Override per run for national band plans.
BANDS: dict[int, tuple[float, float]] = {
    160: (1.810, 2.000), 80: (3.500, 3.800), 60: (5.3515, 5.3665), 40: (7.000, 7.200),
    30: (10.100, 10.150), 20: (14.000, 14.350), 17: (18.068, 18.168), 15: (21.000, 21.450),
    12: (24.890, 24.990), 10: (28.000, 29.700),
}


@dataclass(frozen=True)
class PresetSpec:
    segment_div: int  # antenna segment = lambda_min / segment_div
    grid_div: int  # wire-grid spacing = lambda_min / grid_div
    grid_radius_wl: float  # objects modelled within this many wavelengths
    reactive_dielectrics: bool  # brick, wood, trees within lambda/(2 pi)
    frequencies_per_band: int
    pattern_step_deg: float
    terrain_azimuth_step_deg: float | None = None  # None: flat ground
    terrain_radius_m: float = 0.0


PRESETS = {
    "draft": PresetSpec(10, 6, 0.5, False, 3, 5.0),
    "balanced": PresetSpec(16, 10, 1.5, True, 3, 5.0, 15.0, 5000.0),
    "high_accuracy": PresetSpec(25, 15, 3.0, True, 11, 2.0, 5.0, 15000.0),
    # internal, for tuning loops: the segmentation of "balanced" without the objects (a trap is so narrow that the
    # coarse segmentation of "draft" moves its band by more than the band is wide)
    "tuning": PresetSpec(16, 6, 0.5, False, 3, 5.0),
}
INTERNAL_PRESETS = ("tuning",)


def band_frequencies(band: int, preset: str, limits: dict[int, tuple[float, float]] | None = None) -> list[float]:
    low, high = (limits or BANDS)[band]
    return [round(float(f), 4) for f in np.linspace(low, high, PRESETS[preset].frequencies_per_band)]
