import importlib.util
import os
import shutil
import tempfile
from pathlib import Path

import pytest

# Never open windows on the real desktop; xvfb-run or QT_QPA_PLATFORM can still override this.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# The tests must not read or change the settings of the person running them (solver, length unit).
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="bowsim-test-config-")

from bowsim.schema.models import load_project

EXAMPLE = Path(__file__).parents[1] / "examples" / "efhw_station.json"
HAS_NEC = shutil.which(os.environ.get("BOWSIM_NEC2") or "nec2++") is not None or importlib.util.find_spec("PyNEC")


@pytest.fixture(autouse=True)
def metric_units():
    from bowsim import units

    units.set_unit("m")
    yield
    units.set_unit("m")


@pytest.fixture
def project():
    return load_project(EXAMPLE)


def pytest_collection_modifyitems(items):
    for item in items:
        if "nec" in item.keywords and not HAS_NEC:
            item.add_marker(pytest.mark.skip(reason="nec2++ is not installed"))
