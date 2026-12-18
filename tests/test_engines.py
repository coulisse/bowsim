"""PyNEC and the external nec2++ program must agree on the same deck."""

import shutil
import threading
import time

import numpy as np
import pytest

from bowsim.core_em.deck import PatternGrid, write_deck
from bowsim.core_em.engine import Cancelled, Nec2ppEngine, make_engine
from bowsim.core_em.mesher import mesh
from bowsim.core_em.pynec_engine import PyNecEngine, zint


def external():
    import os

    if not shutil.which(os.environ.get("BOWSIM_NEC2") or "nec2++"):
        pytest.skip("nec2++ is not installed: nothing to compare PyNEC with")
    return Nec2ppEngine()


@pytest.mark.parametrize("ground", ["free", "ground"])
def test_pynec_matches_nec2pp(project, ground):
    reference = external()
    ground = project.environment.ground_type if ground == "ground" else "free"
    deck = write_deck(mesh(project, 7.1, "balanced"), 7.1, ground, PatternGrid(5))
    a, b = reference.run(deck), PyNecEngine().run(deck)
    # nec2++ prints its listing with 5 significant digits, which sets the precision of the comparison.
    assert b.impedance == pytest.approx(a.impedance, rel=1e-4)
    assert b.input_power_w == pytest.approx(a.input_power_w, rel=1e-4)
    assert b.structure_loss_w == pytest.approx(a.structure_loss_w, rel=1e-4)
    assert np.abs(b.currents - a.currents).max() < 1e-4 * np.abs(a.currents).max()
    assert a.pattern.shape == b.pattern.shape
    assert np.abs(a.pattern - b.pattern).max() < 0.01  # nec2++ prints two decimals


def test_wire_loss_of_a_long_wire_matches_nec2pp():
    reference = external()
    deck = "CM t\nCE\nGW 1 21 0 0 10 20 0 10 0.001\nGE 0\nLD 5 1 0 0 5.8e7\nEX 0 1 11 0 1 0\nFR 0 1 0 0 7.1 0\nXQ\nEN\n"
    assert PyNecEngine().run(deck).structure_loss_w == pytest.approx(reference.run(deck).structure_loss_w, rel=1e-4)


def test_skin_effect_limits():
    # Thick wire: the impedance tends to Rs/(2 pi a) per unit length (times the wavelength).
    assert zint(5.8e7 * 40, 1e-4).real > zint(5.8e7 * 40, 1e-3).real > 0
    assert zint(1e-2 * 40, 1e-9).imag > 0  # almost no skin effect: inductive


def test_make_engine_choices(monkeypatch):
    monkeypatch.delenv("BOWSIM_NEC2", raising=False)
    assert isinstance(make_engine(), PyNecEngine) and isinstance(make_engine("pynec"), PyNecEngine)


def test_pynec_run_can_be_cancelled():
    engine = PyNecEngine()
    deck = "CM t\nCE\nGW 1 21 0 0 10 20 0 10 0.001\nGE 0\nEX 0 1 11 0 1 0\nFR 0 1 0 0 7.1 0\nXQ\nEN\n"
    threading.Timer(0.05, engine.cancel.set).start()
    with pytest.raises(Cancelled):
        for _ in range(200):
            engine.run(deck)
            time.sleep(0.01)
