"""RF chain checks against textbook line theory, and simulate/export plumbing with a stand-in engine."""

import numpy as np
import pytest

from bowsim.cli import main
from bowsim.core_em.export import export_all
from bowsim.core_em.parser import NecResult
from bowsim.core_em.simulate import FrequencyResult, difference, evaluate, sky_fraction
from bowsim.rf_chain.chain import atu_efficiency, line_input, matched_loss_db, solve, swr
from bowsim.schema.catalogues import CABLES
from bowsim.schema.models import Atu, RfStation, Transformer


@pytest.mark.parametrize("name", sorted(CABLES))
def test_matched_line_loss_equals_catalogue(name):
    cable = CABLES[name]
    loss = matched_loss_db(*cable.k1_k2(), 14.1, 100)
    z_in, eta = line_input(complex(cable.z0_ohm), 14.1, cable.z0_ohm, cable.velocity_factor, loss, 100)
    assert -10 * np.log10(eta) == pytest.approx(loss, abs=0.05)
    assert z_in == pytest.approx(cable.z0_ohm, rel=1e-6)


def test_lossless_quarter_wave():
    length = 299_792_458 * 0.66 / 14.1e6 / 4
    for load in (100 + 0j, 25 + 40j):
        z_in, eta = line_input(load, 14.1, 50, 0.66, 0.0, length)
        assert abs(z_in - 2500 / load) <= 0.005 * abs(2500 / load)
        assert eta == pytest.approx(1)


def test_mismatch_increases_loss():
    assert line_input(500 + 0j, 14.1, 50, 0.66, 1.0, 30)[1] < line_input(50 + 0j, 14.1, 50, 0.66, 1.0, 30)[1]


def test_swr_and_atu():
    assert swr(100 + 0j) == pytest.approx(2)
    assert atu_efficiency(50 + 0j, 100) == 1
    assert 0.9 < atu_efficiency(200 + 0j, 100) < 1


@pytest.mark.parametrize("location", ["none", "radio", "shack", "remote"])
def test_chain_shares_sum_to_one(location):
    result = solve(2000 + 500j, 14.1, RfStation(atu=Atu(location=location)),
                   Transformer(type="unun", ratio=49, loss_db_by_mhz=[(14.1, 0.5)]), 20)
    assert sum(result.fractions.values()) == pytest.approx(1)
    assert result.z_feed == pytest.approx((2000 + 500j) / 49)


def test_sky_fraction_of_isotropic_hemisphere():
    theta, phi = np.meshgrid(np.arange(0, 91, 5.0), np.arange(0, 360, 5.0))
    pattern = np.column_stack((theta.ravel(), phi.ravel(), *[np.zeros(theta.size)] * 3))
    assert sky_fraction(pattern, 5) == pytest.approx(0.5, rel=0.002)


class StandInEngine:
    """NOT a solver: fixed numbers of the right shape, to exercise the surrounding code."""

    def run(self, deck: str) -> NecResult:
        segments = sum(int(l.split()[2]) for l in deck.splitlines() if l.startswith("GW"))
        theta, phi = np.meshgrid(np.arange(0, 91, 5.0), np.arange(0, 360, 5.0))
        gain = np.full(theta.size, -3.0)
        pattern = np.column_stack((theta.ravel(), phi.ravel(), gain, gain, gain))
        return NecResult(2450 + 0j, 2e-4, 2e-5, np.full(segments, 1e-6 + 0j), pattern)


def test_plumbing_budget_and_export(project, tmp_path):
    full = evaluate(project, 14.1, StandInEngine(), "balanced")
    ref = evaluate(project, 14.1, StandInEngine(), "balanced", objects=False)
    assert sum(full.budget_w.values()) == pytest.approx(100, rel=0.01)
    assert full.included and ref.excluded
    result = FrequencyResult(14.1, full, ref, difference(full.pattern, ref.pattern))
    assert np.all(result.difference[:, 2:] == 0)
    export_all(tmp_path, [result])
    for name in ("results.json", "pattern.csv", "pattern_14.100MHz.png", "pattern_14.100MHz.html",
                 "full_14.100MHz.nec", "reference_14.100MHz.nec"):
        assert (tmp_path / name).stat().st_size > 100


def test_cli_template_validate_export(tmp_path, capsys):
    path, deck = str(tmp_path / "d.json"), tmp_path / "d.nec"
    assert main(["template", "dipole", "--out", path]) == 0
    assert main(["validate", path, "--freq", "7.1"]) == 0
    assert main(["export-nec", path, "--freq", "7.1", "--out", str(deck)]) == 0
    assert main(["import-nec", str(deck), "--out", str(tmp_path / "i.json")]) == 0
    assert main(["validate", path]) == 2
    assert "at least one" in capsys.readouterr().err
