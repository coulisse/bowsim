"""The open project: validated edits with undo/redo, selection, layers and staleness."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from bowsim.schema.models import Antenna, Feed, Project, ProjectMeta, load_project
from bowsim.schema.station import Station

Ref = tuple[str, object]  # (kind, id or index)

LAYERS = ("buildings", "obstacles", "anchors", "zones", "forbidden", "antenna", "cable", "station")


def new_project() -> Project:
    return Project(project_meta=ProjectMeta(name="Untitled"),
                   antenna=Antenna(nodes=[], conductors=[], feed=Feed(conductor_id="")))


def _confirm_edited_estimates(before: Project, after: Project) -> None:
    """A height or material changed by the user is no longer an estimate."""
    old = {b.id: b for b in before.environment.buildings}
    for b in after.environment.buildings:
        previous = old.get(b.id)
        if previous and b.eave_height_m != previous.eave_height_m:
            b.estimated = [e for e in b.estimated if e != "height"]
        if previous and b.wall_material != previous.wall_material:
            b.estimated = [e for e in b.estimated if e != "material"]


def _changes_linked_station(before: Project, after: Project) -> bool:
    if not before.project_meta.station_id or before.project_meta.station_id != after.project_meta.station_id:
        return False
    return Station.from_project(before, "-").content() != Station.from_project(after, "-").content()


class Document(QObject):
    changed = Signal()
    selection_changed = Signal()
    layers_changed = Signal()
    message = Signal(str)
    saved = Signal()  # the saved state changed: the title may lose its asterisk

    def __init__(self, project: Project | None = None) -> None:
        super().__init__()
        self.project = project or new_project()
        self.path: str | None = None
        self.selection: list[Ref] = []
        self.hidden: set[str] = set()
        self.locked: set[str] = set()
        self.revision = 0
        self.saved_revision = 0
        self._undo: list[Project] = []
        self._redo: list[Project] = []

    @property
    def dirty(self) -> bool:
        return self.revision != self.saved_revision

    def edit(self, mutate: Callable[[Project], None]) -> bool:
        """Apply ``mutate`` to a copy; keep it only if the result is a valid project."""
        candidate = self.project.model_copy(deep=True)
        try:
            mutate(candidate)
            _confirm_edited_estimates(self.project, candidate)
            candidate = Project.model_validate(candidate.model_dump(by_alias=True))
            if _changes_linked_station(self.project, candidate):
                raise ValueError("this belongs to the station: edit it in the Station workspace")
        except (ValueError, KeyError, IndexError, StopIteration) as error:
            self.message.emit(f"Change rejected: {error}")
            self.changed.emit()  # make the views redraw the unchanged state
            return False
        if candidate == self.project:
            return True
        self._undo.append(self.project)
        del self._undo[:-200]
        self._redo.clear()
        self._replace(candidate)
        return True

    def _replace(self, project: Project) -> None:
        self.project = project
        self.revision += 1
        self.changed.emit()

    def undo(self) -> None:
        if self._undo:
            self._redo.append(self.project)
            self._replace(self._undo.pop())

    def redo(self) -> None:
        if self._redo:
            self._undo.append(self.project)
            self._replace(self._redo.pop())

    def select(self, *refs: Ref) -> None:
        refs = [r for r in refs if r]
        if refs != self.selection:
            self.selection = refs
            self.selection_changed.emit()

    def set_layer(self, layer: str, visible: bool | None = None, locked: bool | None = None) -> None:
        for value, target, invert in ((visible, self.hidden, True), (locked, self.locked, False)):
            if value is not None:
                (target.add if value != invert else target.discard)(layer)
        self.layers_changed.emit()

    def reset(self, project: Project, path: str | None = None) -> None:
        self.project, self.path, self.selection = project, path, []
        self._undo.clear()
        self._redo.clear()
        self.revision += 1
        self.saved_revision = self.revision
        self.changed.emit()
        self.selection_changed.emit()

    def stash(self) -> tuple:
        """The whole editing state, to put another project in front for a while."""
        return (self.project, self.path, self._undo, self._redo, self.saved_revision != self.revision)

    def restore(self, state: tuple) -> None:
        self.project, self.path, undo, redo, dirty = state
        self.selection = []
        self.revision += 1
        self.saved_revision = -1 if dirty else self.revision
        self._undo, self._redo = undo, redo
        self.changed.emit()
        self.selection_changed.emit()

    def adopt_station(self, project: Project) -> None:
        """Replace the project with one carrying newer station data; old undo steps would revert it."""
        self._undo, self._redo = [], []
        self._replace(project)

    def open(self, path: str) -> None:
        self.reset(load_project(path), path)

    def mark_saved(self) -> None:
        self.saved_revision = self.revision
        self.saved.emit()

    def save(self, path: str, project: Project | None = None) -> None:
        """Write the project (or the given variant of it, e.g. without its station) and mark it saved."""
        (project or self.project).save(path)
        self.path = path
        self.mark_saved()
        self.changed.emit()
