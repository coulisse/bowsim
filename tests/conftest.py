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


@pytest.fixture(autouse=True)
def documents(tmp_path, monkeypatch):
    """No test may write in the documents folder of the person running it."""
    from bowsim import paths

    folder = tmp_path / "documents"
    monkeypatch.setattr(paths, "documents_directory", lambda: folder)
    return folder


@pytest.fixture(autouse=True)
def no_automatic_download(monkeypatch):
    """Tests stay offline; those of the automatic download turn it on with fake sources."""
    monkeypatch.setattr("bowsim.gui.environment.AUTO_DATA_DEFAULT", False)


@pytest.fixture
def project():
    return load_project(EXAMPLE)


def pytest_collection_modifyitems(items):
    for item in items:
        if "nec" in item.keywords and not HAS_NEC:
            item.add_marker(pytest.mark.skip(reason="nec2++ is not installed"))
