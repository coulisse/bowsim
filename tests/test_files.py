from bowsim import paths
from bowsim.gui.document import Document
from bowsim.gui.files import with_suffix
from bowsim.gui.main import MainWindow
from bowsim.schema.station import Library, Station, adopt_old_files


def station(name="Home"):
    return Station(name=name)


def names(folder):
    return sorted(p.name for p in folder.iterdir())


def test_stations_are_files_named_after_them(tmp_path):
    library = Library(tmp_path)
    first, second, odd = station(), station(), station('a/b: "c"')
    for s in (first, second, odd):
        library.save(s)

    assert names(tmp_path) == ["Home (2).bws", "Home.bws", "a_b_ _c_.bws"]
    assert library.get(second.id) == second

    library.save(first.model_copy(update={"name": "Field"}))
    assert names(tmp_path) == ["Field.bws", "Home (2).bws", "a_b_ _c_.bws"]
    library.delete(second.id)
    assert names(tmp_path) == ["Field.bws", "a_b_ _c_.bws"]


def test_files_of_an_earlier_version_are_copied_once(tmp_path, project):
    old, new = tmp_path / "old", tmp_path / "new"
    saved = station()
    (old / "stations").mkdir(parents=True)
    (old / "antennas").mkdir()
    (old / "stations" / f"{saved.id}.json").write_text(saved.model_dump_json())
    project.save(old / "antennas" / "dipole.json")

    adopt_old_files(old, new)

    library = Library(paths.stations_directory(new))
    assert library.all() == [saved]
    assert names(paths.antennas_directory(new)) == ["dipole.bwa"]
    assert (old / "antennas" / "dipole.json").exists()

    library.delete(saved.id)
    adopt_old_files(old, new)
    assert library.all() == []


def test_a_station_is_exported_and_imported(qtbot, tmp_path, documents):
    window = MainWindow(Document())
    qtbot.addWidget(window)
    saved = station()
    window.library().save(saved)
    window.doc.project.project_meta.station_id = saved.id

    window.export_station(str(tmp_path / "copy.bws"))
    window.library().delete(saved.id)
    window.import_station(str(tmp_path / "copy.bws"))

    assert window.library().all() == [saved]
    assert window.library().directory == documents / "Stations"


def test_an_extension_is_added_only_when_missing():
    assert with_suffix("/x/dipole", ".bwa") == "/x/dipole.bwa"
    assert with_suffix("/x/old.json", ".bwa") == "/x/old.json"
    assert with_suffix("", ".bwa") == ""
