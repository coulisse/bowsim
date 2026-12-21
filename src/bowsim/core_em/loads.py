"""Load impedances."""

from __future__ import annotations

from math import log, pi

from bowsim.schema.catalogues import BANDS
from bowsim.schema.models import LumpedLoad

MU0 = 4e-7 * pi


def value_at(load: LumpedLoad, f_mhz: float) -> tuple[float | None, float | None]:
    """The inductance (uH) and capacitance (pF) of a load at a frequency: the value of the band that holds it, if the load
    has one per band, else its own."""
    l_uh, c_pf = load.l_uh, load.c_pf
    for band, value in (load.per_band or {}).items():
        low, high = BANDS[band]
        if low <= f_mhz <= high:
            l_uh, c_pf = (value, c_pf) if load.type == "coil" else (l_uh, value)
    return l_uh, c_pf


def load_impedance(load: LumpedLoad, f_mhz: float) -> complex:
    """Specification 3.4. Coil: wL/Q + jwL. Trap: that impedance in parallel with 1/(jwC).
    Capacitor: 1/(jwC) plus a series resistance X/Q."""
    w = 2 * pi * f_mhz * 1e6
    l_uh, c_pf = value_at(load, f_mhz)
    if load.type == "resistor":
        return complex(load.r_ohm)
    if load.type == "capacitor":  # series ESR from Q = X / R
        xc = 1 / (w * c_pf * 1e-12)
        return complex(xc / load.q_factor, -xc)
    xl = w * l_uh * 1e-6
    z = complex(xl / load.q_factor, xl)
    if load.type == "coil":
        return z
    zc = 1 / complex(0, w * c_pf * 1e-12)
    return z * zc / (z + zc)


def insulation_inductance(radius_m: float, thickness_m: float, eps_r: float) -> float:
    """Series inductance per metre equivalent to a thin dielectric sheath on a wire.

    L' = mu0/(2 pi) * (1 - 1/eps_r) * ln(b/a). Quasi-static sheath model (R. W. P. King and
    T. T. Wu; also used by L. B. Cebik and 4nec2 for NEC-2, which has no insulation card).
    Valid for b << wavelength. The accompanying small change of effective radius is neglected.
    """
    return MU0 / (2 * pi) * (1 - 1 / eps_r) * log((radius_m + thickness_m) / radius_m)
