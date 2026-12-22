"""Icon and Linux menu entry."""

import sys

from bowsim.gui.launcher import desktop_entry, icon_path, install_launcher


def test_icon_is_part_of_the_package():
    assert icon_path().read_text(encoding="utf-8").startswith("<svg")


def test_launcher_is_written_for_this_interpreter(tmp_path):
    entry = install_launcher(tmp_path)
    text = entry.read_text(encoding="utf-8")
    assert entry == tmp_path / "applications/bowsim.desktop"
    assert f'Exec="{sys.executable}" -m bowsim.gui.main %f' in text and "Icon=bowsim" in text
    assert (tmp_path / "icons/hicolor/scalable/apps/bowsim.svg").read_bytes() == icon_path().read_bytes()


def test_paths_with_spaces_and_percent_are_quoted():
    assert 'Exec="/a b/50%%/python" -m' in desktop_entry("/a b/50%/python")
