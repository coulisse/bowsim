"""Far field of the NEC segment currents over a terrain profile (specification 3.6).

For each azimuth the terrain is a polyline in the vertical plane through the station, assumed
uniform across that plane (2.5-D). Each observation direction sums the direct ray, one specular
reflection per facet (Fresnel coefficients, C. A. Balanis, Antenna Theory, ch. 4) and one
diffraction per vertex, of the direct or of a once-reflected ray (see diffraction.py). Segment radiation uses a constant current on each
segment. NEC's currents already include the ground's effect on the antenna; NEC's far field is
not used, so the ground is counted once.

Limits: no multiple diffraction, no reflection after diffraction (deep shadows behind
successive ridges are unreliable), no surface or ground wave, no Earth curvature, and ground
constants are the same everywhere.
"""

from __future__ import annotations

import numpy as np
from numba import njit

from bowsim.paths import FROZEN
from bowsim.terrain_gis.diffraction import coefficient, fresnel_coefficients

C0 = 299_792_458.0
ETA = 376.730313668
EPS0 = 8.8541878128e-12
FAR = 1e7


@njit(cache=not FROZEN)  # the cache needs the source files
def clear_to_sky(points: np.ndarray, tan_el: np.ndarray, xs: np.ndarray, hs: np.ndarray) -> np.ndarray:
    """(n_el, n_points) True if the ray leaving each point upwards-forward passes over the profile."""
    out = np.ones((tan_el.size, points.shape[0]), np.bool_)
    for j in range(points.shape[0]):
        px, pz = points[j, 0], points[j, 1]
        steepest = -np.inf
        for v in range(xs.size):
            if xs[v] > px + 1e-6:
                slope = (hs[v] - pz) / (xs[v] - px)
                steepest = max(steepest, slope)
        for i in range(tan_el.size):
            out[i, j] = tan_el[i] >= steepest - 1e-12
    return out


@njit(cache=not FROZEN)  # the cache needs the source files
def visible(sources: np.ndarray, targets: np.ndarray, xs: np.ndarray, hs: np.ndarray) -> np.ndarray:
    """True where the straight path from each source to its target is not below the profile."""
    n = sources.shape[0]
    out = np.ones(n, np.bool_)
    for i in range(n):
        ax, az, bx, bz = sources[i, 0], sources[i, 1], targets[i, 0], targets[i, 1]
        low, high = min(ax, bx), max(ax, bx)
        if high - low < 1e-9:
            continue
        for v in range(xs.size):
            if low + 1e-6 < xs[v] < high - 1e-6:
                line = az + (bz - az) * (xs[v] - ax) / (bx - ax)
                if hs[v] > line + 1e-6:
                    out[i] = False
                    break
    return out


@njit(cache=not FROZEN)  # the cache needs the source files
def illumination(vertex: np.ndarray, v: int, s: np.ndarray, xs: np.ndarray, hs: np.ndarray, pu: np.ndarray,
                 pz: np.ndarray, pp: np.ndarray, eps_c: complex):
    """Sources lighting the edge at vertex ``v``: the segments themselves and their facet images.

    Returns (origins, moment along forward, moment along up, moment across) of the rays that reach it.
    """
    n_seg = s.shape[0]
    capacity = n_seg * xs.size
    origins = np.empty((capacity, 2))
    qu = np.empty(capacity, np.complex128)
    qz = np.empty(capacity, np.complex128)
    qp = np.empty(capacity, np.complex128)
    count = 0
    target = np.empty((n_seg, 2))
    target[:] = vertex
    direct = visible(s, target, xs, hs)
    for j in range(n_seg):
        if direct[j]:
            origins[count], qu[count], qz[count], qp[count] = s[j], pu[j], pz[j], pp[j]
            count += 1
    one_from, one_to = np.empty((1, 2)), np.empty((1, 2))
    for i in range(xs.size - 1):
        if i == v - 1 or i == v:
            continue  # the faces of this edge are already in the wedge coefficients
        slope = np.arctan2(hs[i + 1] - hs[i], xs[i + 1] - xs[i])
        nu, nz = -np.sin(slope), np.cos(slope)
        toward = (vertex[0] - xs[i]) * nu + (vertex[1] - hs[i]) * nz
        if toward <= 0:
            continue
        for j in range(n_seg):
            height = (s[j, 0] - xs[i]) * nu + (s[j, 1] - hs[i]) * nz
            if height <= 0:
                continue
            ou, oz = s[j, 0] - 2 * height * nu, s[j, 1] - 2 * height * nz
            share = height / max(height + toward, 1e-12)
            hit_u = ou + share * (vertex[0] - ou)
            hit_z = oz + share * (vertex[1] - oz)
            if hit_u < xs[i] or hit_u >= xs[i + 1]:
                continue
            one_from[0] = s[j]
            one_to[0, 0], one_to[0, 1] = hit_u, hit_z
            if not visible(one_from, one_to, xs, hs)[0]:
                continue
            one_from[0, 0], one_from[0, 1] = hit_u, hit_z + 1e-4
            one_to[0] = vertex
            if not visible(one_from, one_to, xs, hs)[0]:
                continue
            sine = (height + toward) / max(np.hypot(vertex[0] - ou, vertex[1] - oz), 1e-9)
            root = np.sqrt(eps_c - (1 - sine * sine))
            gamma_v = (eps_c * sine - root) / (eps_c * sine + root)
            gamma_h = (sine - root) / (sine + root)
            pn = pu[j] * nu + pz[j] * nz
            origins[count, 0], origins[count, 1] = ou, oz
            qu[count] = gamma_v * (-pu[j] + 2 * pn * nu)
            qz[count] = gamma_v * (-pz[j] + 2 * pn * nz)
            qp[count] = gamma_h * pp[j]
            count += 1
    return origins[:count], qu[:count], qz[:count], qp[:count]


def simplify(d: np.ndarray, h: np.ndarray, tolerance: float) -> tuple[np.ndarray, np.ndarray]:
    """Douglas-Peucker on a height profile (vertical distance)."""
    keep = np.zeros(d.size, bool)
    keep[[0, -1]] = True
    stack = [(0, d.size - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        line = h[a] + (h[b] - h[a]) * (d[a + 1:b] - d[a]) / (d[b] - d[a])
        error = np.abs(h[a + 1:b] - line)
        i = int(error.argmax())
        if error[i] > tolerance:
            keep[a + 1 + i] = True
            stack += [(a, a + 1 + i), (a + 1 + i, b)]
    return d[keep], h[keep]


def _extended(d: np.ndarray, h: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Continue the profile horizontally to very large distances on both sides."""
    return np.concatenate(([-FAR], d, [FAR])), np.concatenate(([h[0]], h, [h[-1]]))


def azimuth_fields(centres: np.ndarray, moments: np.ndarray, azimuth_deg: float, elevations: np.ndarray,
                   profile: tuple[np.ndarray, np.ndarray], k: float, eps_c: complex) -> tuple[np.ndarray, np.ndarray]:
    """(sum_theta, sum_phi) of current moments times path factors, for each elevation (radians)."""
    a = np.radians(azimuth_deg)
    forward = np.array([np.sin(a), np.cos(a), 0.0])
    side = np.array([-np.cos(a), np.sin(a), 0.0])  # phi unit vector (phi = 90 - azimuth)
    s = np.column_stack((centres @ forward, centres[:, 2]))  # in-plane source positions
    pu, pz, pp = moments @ forward, moments[:, 2].astype(complex), moments @ side
    xs, hs = _extended(*profile)
    sin_el, cos_el = np.sin(elevations), np.cos(elevations)
    tan_el = np.tan(np.minimum(elevations, np.radians(89.9)))
    ray = np.column_stack((cos_el, sin_el))  # (n_el, 2)

    theta_comp = np.outer(sin_el, pu) - np.outer(cos_el, pz)  # p . theta_hat
    phase = np.exp(1j * k * (ray @ s.T))
    direct = clear_to_sky(s, tan_el, xs, hs)
    e_theta = (theta_comp * phase * direct).sum(axis=1)
    e_phi = (pp[None, :] * phase * direct).sum(axis=1)

    # Specular reflections.
    for i in range(xs.size - 1):
        q0, q1 = np.array([xs[i], hs[i]]), np.array([xs[i + 1], hs[i + 1]])
        slope = np.arctan2(q1[1] - q0[1], q1[0] - q0[0])
        normal = np.array([-np.sin(slope), np.cos(slope)])
        height = (s - q0) @ normal
        above = height > 0
        grazing = elevations - slope
        usable = (grazing > 0) & (grazing < np.pi - 1e-6)
        if not above.any() or not usable.any():
            continue
        image = s - 2 * np.outer(height, normal)
        sel = np.flatnonzero(usable)
        # Reflection point: where the ray from the image in the observation direction meets the facet line.
        t = height[None, :] / np.sin(grazing[sel])[:, None]
        hit_x = image[None, :, 0] + t * cos_el[sel][:, None]
        hit_z = image[None, :, 1] + t * sin_el[sel][:, None]
        on_facet = above[None, :] & (hit_x >= q0[0] - 1e-9) & (hit_x < q1[0] - 1e-9 if i < xs.size - 2
                                                               else hit_x <= q1[0])
        if not on_facet.any():
            continue
        row, col = np.nonzero(on_facet)
        hits = np.column_stack((hit_x[row, col], hit_z[row, col]))
        ok = visible(s[col], hits, xs, hs)
        # The reflected ray must also leave the terrain: test it from the reflection point.
        for r in np.unique(row):
            mask = row == r
            ok[mask] &= clear_to_sky(hits[mask] + [0, 1e-4], tan_el[sel[r]:sel[r] + 1], xs, hs)[0]
        row, col = row[ok], col[ok]
        if not row.size:
            continue
        el = sel[row]
        pn = pu[col] * normal[0] + pz[col] * normal[1]
        image_u, image_z = -pu[col] + 2 * pn * normal[0], -pz[col] + 2 * pn * normal[1]
        gamma_v, gamma_h = fresnel_coefficients(np.abs(np.sin(grazing[el])), eps_c)
        factor = np.exp(1j * k * (cos_el[el] * image[col, 0] + sin_el[el] * image[col, 1]))
        theta = gamma_v * (image_u * sin_el[el] - image_z * cos_el[el]) * factor
        phi = gamma_h * pp[col] * factor
        np.add.at(e_theta, el, theta)
        np.add.at(e_phi, el, phi)

    # Edge diffraction: of the direct ray and of the ray reflected once before reaching the edge.
    for v in range(1, xs.size - 1):
        vertex = np.array([xs[v], hs[v]])
        a0 = np.arctan2(hs[v + 1] - hs[v], xs[v + 1] - xs[v])
        an = np.arctan2(hs[v - 1] - hs[v], xs[v - 1] - xs[v])
        n = ((an - a0) % (2 * np.pi)) / np.pi
        if abs(n - 1) < 1e-3:
            continue
        out_angle = (elevations - a0) % (2 * np.pi)
        seen = (out_angle < n * np.pi) & clear_to_sky(vertex[None, :] + [0, 1e-4], tan_el, xs, hs)[:, 0]
        sel = np.flatnonzero(seen)
        if not sel.size:
            continue
        origins, qu, qz, qp = illumination(vertex, v, s, xs, hs, pu, pz, pp.astype(complex), eps_c)
        delta = origins - vertex
        distance = np.hypot(delta[:, 0], delta[:, 1])
        phi_in = (np.arctan2(delta[:, 1], delta[:, 0]) - a0) % (2 * np.pi)
        j = np.flatnonzero((phi_in < n * np.pi) & (distance > 0))
        if not j.size:
            continue
        arrive = np.exp(1j * k * (ray[sel] @ vertex))
        hard, soft = coefficient(out_angle[sel][:, None], phi_in[j][None, :], n, k, distance[j][None, :], eps_c)
        spread = np.exp(-1j * k * distance[j]) / np.sqrt(distance[j])
        # theta_hat of the incident ray (travelling from the source towards the vertex).
        ux, uz = -delta[j].T / distance[j]
        e_theta[sel] += arrive * (hard @ ((qu[j] * uz - qz[j] * ux) * spread))
        e_phi[sel] += arrive * (soft @ (qp[j] * spread))
    return e_theta, e_phi


def complex_permittivity(eps_r: float, sigma: float, f_mhz: float) -> complex:
    return complex(eps_r, -sigma / (2 * np.pi * f_mhz * 1e6 * EPS0))


def pattern(segment_ends: np.ndarray, currents: np.ndarray, input_power_w: float, f_mhz: float,
            eps_r: float, sigma: float, azimuths: np.ndarray, elevations_deg: np.ndarray, profile_at) -> np.ndarray:
    """Rows of (azimuth, elevation, gain_v, gain_h, gain_total) in dBi relative to the NEC input power.

    ``currents`` are NEC peak currents; ``profile_at(azimuth)`` returns (distance, height).
    """
    centres = np.ascontiguousarray(segment_ends.mean(axis=1))
    moments = currents[:, None] * (segment_ends[:, 1] - segment_ends[:, 0])
    k = 2 * np.pi * f_mhz * 1e6 / C0
    eps_c = complex_permittivity(eps_r, sigma, f_mhz)
    elevations = np.radians(elevations_deg)
    rows = []
    for azimuth in azimuths:
        e_theta, e_phi = azimuth_fields(centres, moments, float(azimuth), elevations, profile_at(float(azimuth)),
                                        k, eps_c)
        # |r E| = k eta / (4 pi) |sum|;  G = 4 pi U / P with U = |rE|^2 / (2 eta).
        scale = 4 * np.pi / (2 * ETA) * (k * ETA / (4 * np.pi)) ** 2 / input_power_w
        gv, gh = scale * np.abs(e_theta) ** 2, scale * np.abs(e_phi) ** 2
        for el, v, h in zip(elevations_deg, gv, gh):
            db = [10 * np.log10(x) if x > 1e-30 else -999.0 for x in (v, h, v + h)]
            rows.append((azimuth, el, *db))
    return np.array(rows)
