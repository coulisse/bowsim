"""Wedge diffraction: Kouyoumjian-Pathak UTD with Luebbers' heuristic coefficients for lossy faces.

R. G. Kouyoumjian and P. H. Pathak, "A uniform geometrical theory of diffraction for an edge in a
perfectly conducting surface", Proc. IEEE 62, 1974. R. J. Luebbers, "Finite conductivity uniform
GTD versus knife edge diffraction in prediction of propagation path loss", IEEE Trans. AP 32, 1984.
Assumes edges far (in wavelengths) from source and each other; one diffraction per ray.
"""

from __future__ import annotations

import numpy as np
from scipy.special import fresnel


def fresnel_coefficients(sin_grazing: np.ndarray, eps_c: complex) -> tuple[np.ndarray, np.ndarray]:
    """(vertical/TM, horizontal/TE) reflection coefficients; both -> (+1, -1) for a perfect conductor."""
    s = np.asarray(sin_grazing, float)
    root = np.sqrt(eps_c - (1 - s**2))
    return (eps_c * s - root) / (eps_c * s + root), (s - root) / (s + root)


def transition(x: np.ndarray) -> np.ndarray:
    """UTD transition function F(x) = 2j sqrt(x) e^{jx} int_sqrt(x)^inf e^{-jt^2} dt."""
    root = np.sqrt(np.maximum(x, 0.0))
    s, c = fresnel(root * np.sqrt(2 / np.pi))
    integral = np.sqrt(np.pi / 2) * ((0.5 - c) - 1j * (0.5 - s))
    return 2j * root * np.exp(1j * x) * integral


def _term(beta: np.ndarray, sign: int, n: float, kl: float) -> np.ndarray:
    """cot((pi + sign*beta)/(2n)) * F(kL a^sign(beta))."""
    turns = np.round((sign * np.pi + beta) / (2 * np.pi * n))
    a = 2 * np.cos((2 * n * np.pi * turns - beta) / 2) ** 2
    argument = (np.pi + sign * beta) / (2 * n)
    return np.cos(argument) / np.sin(argument) * transition(kl * a)


def coefficient(phi: np.ndarray, phi_in: float | np.ndarray, n: float, k: float, length: float | np.ndarray,
                eps_c: complex | None) -> tuple[np.ndarray, np.ndarray]:
    """Diffraction coefficients (theta/hard, phi/soft) for observation angles ``phi``.

    Angles are measured from face 0 through the exterior region; the exterior angle is n*pi.
    ``eps_c=None`` gives a perfectly conducting wedge.
    """
    phi = np.asarray(phi, float) + 1e-9  # keep off the exact shadow boundaries (0 * infinity)
    kl = k * length
    common = -np.exp(-1j * np.pi / 4) / (2 * n * np.sqrt(2 * np.pi * k))
    # At a concave vertex (n < 1) the incident-field terms only balance doubly reflected rays, which
    # are not traced, so keeping them would create jumps: keep the reflection-boundary terms alone.
    d1 = _term(phi - phi_in, 1, n, kl) + _term(phi - phi_in, -1, n, kl) if n > 1 else 0.0
    face0, facen = _term(phi + phi_in, -1, n, kl), _term(phi + phi_in, 1, n, kl)
    if eps_c is None:
        r0_hard = rn_hard = 1.0
        r0_soft = rn_soft = -1.0
    else:
        r0_hard, r0_soft = fresnel_coefficients(abs(np.sin(phi_in)), eps_c)
        rn_hard, rn_soft = fresnel_coefficients(np.abs(np.sin(n * np.pi - phi)), eps_c)
    return (common * (d1 + r0_hard * face0 + rn_hard * facen),
            common * (d1 + r0_soft * face0 + rn_soft * facen))
