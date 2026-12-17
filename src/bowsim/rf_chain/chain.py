"""Differential-mode chain: antenna terminals -> transformer -> (remote ATU) -> line -> (ATU) -> radio.

Line: matched loss k1*sqrt(f) + k2*f, two-port from scikit-rf, so mismatch loss is included.
Transformer: ideal impedance ratio plus a flat insertion loss interpolated over frequency
(its leakage inductance and self-capacitance are not modelled).
ATU: lossless L network with an estimated loss fraction Q/(Q + Qu), where Q is the loaded Q of
the match and Qu the component unloaded Q (approximation given in the ARRL Handbook,
"matching network efficiency").
"""

from __future__ import annotations

from dataclasses import dataclass
from math import log, pi, sqrt

import numpy as np
import skrf
from skrf.media import DefinedGammaZ0

from bowsim.schema.catalogues import CABLES, Cable
from bowsim.schema.models import Coax, MatchingLine, RfStation, Transformer

C0 = 299_792_458.0


def resolve_cable(coax: Coax) -> Cable:
    if coax.type == "custom":
        if None in (coax.z0_ohm, coax.velocity_factor, coax.k1, coax.k2):
            raise ValueError("a custom cable needs z0_ohm, velocity_factor, k1 and k2")
        points = tuple((float(f), coax.k1 * sqrt(f) + coax.k2 * f) for f in (1.0, 10.0, 30.0))
        return Cable("custom", coax.z0_ohm, coax.velocity_factor, points, "user input")
    if coax.type not in CABLES:
        raise ValueError(f"unknown cable '{coax.type}'; choose one of {sorted(CABLES)} or 'custom'")
    return CABLES[coax.type]


def matched_loss_db(k1: float, k2: float, f_mhz: float, length_m: float) -> float:
    return (k1 * sqrt(f_mhz) + k2 * f_mhz) * length_m / 100.0


def line_input(z_load: complex, f_mhz: float, z0: float, vf: float, loss_db: float,
               length_m: float) -> tuple[complex, float]:
    """(input impedance, fraction of the input power delivered to the load)."""
    if length_m <= 0:
        return z_load, 1.0
    frequency = skrf.Frequency(f_mhz, f_mhz, 1, "MHz")
    alpha = loss_db / length_m * log(10) / 20
    beta = 2 * pi * f_mhz * 1e6 / (C0 * vf)
    media = DefinedGammaZ0(frequency, gamma=np.array([alpha + 1j * beta]), z0_port=z0, z0=z0)
    (a, b), (c, d) = media.line(length_m, unit="m").a[0]
    ratio = c * z_load + d
    z_in = (a * z_load + b) / ratio
    return complex(z_in), float(z_load.real / (z_in.real * abs(ratio) ** 2))


def swr(z: complex, z0: float = 50.0) -> float:
    g = abs((z - z0) / (z + z0))
    return float("inf") if g >= 1 - 1e-12 else (1 + g) / (1 - g)


def atu_efficiency(z: complex, q_unloaded: float, z0: float = 50.0) -> float:
    """Estimated power efficiency of an L network matching z to z0."""
    if z.real <= 0:
        return 0.0
    if z.real > z0:  # parallel form of the load is matched from the high side
        r_parallel = abs(z) ** 2 / z.real
        q = sqrt(max(r_parallel / z0 - 1, 0.0))
    else:  # series form: transform r up to z0, plus tuning out the reactance
        q = sqrt(z0 / z.real - 1) + abs(z.imag) / z.real
    return q_unloaded / (q_unloaded + q)


@dataclass
class ChainResult:
    z_feed: complex
    z_shack: complex
    swr_feed: float
    swr_shack: float
    z_ref_ohm: float
    fractions: dict[str, float]  # share of TX power lost per stage, plus "to_antenna"
    cable_matched_db: float
    warnings: list[str]


def solve(z_antenna: complex, f_mhz: float, station: RfStation, transformer: Transformer,
          cable_length_m: float, matching: MatchingLine | None = None) -> ChainResult:
    warnings: list[str] = []
    if matching:  # lossless series section at the antenna terminals
        z_antenna, _ = line_input(z_antenna, f_mhz, matching.z0_ohm, matching.velocity_factor, 0.0,
                                  matching.length_m)
    loss_db = 0.0
    if transformer.type != "none":
        if transformer.loss_db_by_mhz:
            f, v = np.array(sorted(transformer.loss_db_by_mhz)).T
            loss_db = float(np.interp(f_mhz, f, v))
        else:
            warnings.append("transformer without loss data: modelled as lossless")
    eta_t = 10 ** (-loss_db / 10)
    z_feed = z_antenna / (transformer.ratio if transformer.type != "none" else 1.0)
    atu = station.atu
    z_line_load, eta_remote = z_feed, 1.0
    if atu.location == "remote":
        eta_remote = atu_efficiency(z_feed, atu.q_unloaded)
        z_line_load = 50 + 0j

    z_in, eta_line, _z0, matched = z_line_load, 1.0, 50.0, 0.0
    if station.coax is not None:
        cable = resolve_cable(station.coax)
        k1, k2 = cable.k1_k2()
        matched = matched_loss_db(k1, k2, f_mhz, cable_length_m)
        z_in, eta_line = line_input(z_line_load, f_mhz, cable.z0_ohm, cable.velocity_factor, matched, cable_length_m)
        warnings += cable.fit_warnings(f_mhz)

    eta_radio, accepted = 1.0, 1.0
    if atu.location in ("radio", "shack"):
        eta_radio = atu_efficiency(z_in, atu.q_unloaded)
    elif swr(z_in) > 1:
        g = abs((z_in - 50) / (z_in + 50))
        accepted = 1 - g * g
        warnings.append("mismatch at the radio connector reduces the accepted power (no ATU on the radio side)")
    if atu.location != "none":
        warnings.append("ATU loss is an L-network estimate and ignores the tuner's matching range")

    remaining = 1.0
    fractions = {}
    for name, eta in (("mismatch_at_radio", accepted), ("atu_radio_side", eta_radio), ("cable", eta_line),
                      ("atu_remote", eta_remote), ("transformer", eta_t)):
        fractions[name] = remaining * (1 - eta)
        if name == "cable":
            del fractions[name]
            fractions["cable_matched"] = remaining * (1 - 10 ** (-matched / 10))
            fractions["cable_mismatch"] = remaining * (1 - eta) - fractions["cable_matched"]
        remaining *= eta
    fractions["to_antenna"] = remaining
    return ChainResult(z_feed, z_in, swr(z_feed), swr(z_in), 50.0, fractions, matched, warnings)
