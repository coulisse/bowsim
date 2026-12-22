"""The single large working area: one view at a time, or two side by side, chosen from a view bar."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


class _Pane(QFrame):
    """One of the two panes: a view chooser on top and the view below. Both panes are built the same way."""

    def __init__(self) -> None:
        super().__init__()
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(3)
        self.combo = QComboBox()
        self.combo.setToolTip("The view shown in this pane")
        self.stack = QStackedWidget()
        layout.addWidget(self.combo)
        layout.addWidget(self.stack, 1)
        self.setMinimumWidth(0)


class ViewArea(QWidget):
    """Holds every view once; the bar chooses which one is shown in the main pane and in the second pane."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._views: dict[str, tuple[str, QWidget, str]] = {}  # name -> (title, widget, group)
        self._buttons: dict[str, QToolButton] = {}
        self._separators: dict[str, QFrame] = {}
        self._group_names: list[str] = []
        self._hidden_groups: set[str] = set()
        self.primary = self.secondary = ""
        self._buttons_group = QButtonGroup(self)
        self._buttons_group.setExclusive(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.bar = QHBoxLayout()
        self.bar.setContentsMargins(4, 2, 4, 0)
        self.bar.setSpacing(2)
        self.bar.addStretch(1)
        self.split_box = QCheckBox("Two views")
        self.split_box.setToolTip("Show a second view next to the first one; each pane then has its own chooser")
        self.bar.addWidget(self.split_box)
        layout.addLayout(self.bar)
        self.header = QVBoxLayout()  # notices placed above the views (stale results, ...)
        self.header.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.header)

        self.panes = (_Pane(), _Pane())
        self.stacks = (self.panes[0].stack, self.panes[1].stack)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        for pane in self.panes:
            self.splitter.addWidget(pane)
            self.splitter.setStretchFactor(self.splitter.count() - 1, 1)
        self.splitter.setChildrenCollapsible(False)
        layout.addWidget(self.splitter, 1)
        self.panes[1].hide()
        self.panes[0].combo.hide()
        self.panes[0].setFrameShape(QFrame.Shape.NoFrame)
        self._usable: dict[str, bool] = {}  # name -> button enabled and group shown
        self.split_box.toggled.connect(self._split_toggled)
        self.panes[0].combo.activated.connect(lambda _: self.show_view(self.panes[0].combo.currentData()))
        self.panes[1].combo.activated.connect(lambda _: self.set_secondary(self.panes[1].combo.currentData()))

    # --- building ---------------------------------------------------------
    def add(self, name: str, title: str, widget: QWidget, group: str) -> None:
        """Register a view; ``group`` places it on the bar (a thin line separates groups)."""
        if group not in self._group_names:
            if self._group_names:
                line = QFrame()
                line.setFrameShape(QFrame.Shape.VLine)
                line.setFrameShadow(QFrame.Shadow.Sunken)
                self._separators[group] = line
                self.bar.insertWidget(self.bar.count() - 3, line)
            self._group_names.append(group)
        button = QToolButton()
        button.setText(title)
        button.setCheckable(True)
        button.setAutoRaise(True)
        button.setStyleSheet("QToolButton { padding: 3px 9px; } QToolButton:checked { font-weight: bold; "
                             "border-bottom: 2px solid #1565c0; }")
        button.clicked.connect(lambda _=False, n=name: self.show_view(n))
        self._buttons_group.addButton(button)
        self._buttons[name] = button
        self.bar.insertWidget(self.bar.count() - 3, button)
        self._views[name] = (title, widget, group)
        # Part of the window from the start: adding the OpenGL view later makes Qt close and recreate the window.
        widget.setParent(self)
        widget.hide()
        for pane in self.panes:
            pane.combo.addItem(title, name)
        self._usable[name] = True
        if not self.primary:
            self.primary = name
            button.setChecked(True)
        elif not self.secondary:
            self.secondary = name
        self._place()

    def names(self, group: str | None = None) -> list[str]:
        return [n for n, (_, _, g) in self._views.items() if group is None or g == group]

    def widget(self, name: str) -> QWidget:
        return self._views[name][1]

    def title(self, name: str) -> str:
        return self._buttons[name].text()

    def set_title(self, name: str, text: str) -> None:
        self._buttons[name].setText(text)
        for pane in self.panes:
            pane.combo.setItemText(pane.combo.findData(name), text)

    # --- availability -----------------------------------------------------
    def set_enabled(self, name: str, enabled: bool) -> None:
        self._buttons[name].setEnabled(enabled)
        self._usable[name] = enabled and self._views[name][2] not in self._hidden_groups
        self._sync_choosers()

    def _sync_choosers(self) -> None:
        """The buttons (one view) and the pane choosers (two views) offer the same views."""
        for pane in self.panes:
            model = pane.combo.model()
            for name, usable in self._usable.items():
                item = model.item(pane.combo.findData(name))
                if item is not None:
                    item.setEnabled(usable or name in (self.primary, self.secondary))
        two = self.two_views()
        for name, button in self._buttons.items():
            button.setVisible(not two and self._views[name][2] not in self._hidden_groups)
        for group, line in self._separators.items():
            line.setVisible(not two and group not in self._hidden_groups)

    def set_group_visible(self, group: str, visible: bool) -> None:
        if visible:
            self._hidden_groups.discard(group)
        else:
            self._hidden_groups.add(group)
        for name in self.names(group):
            self._usable[name] = visible and self._buttons[name].isEnabled()
        self._sync_choosers()
        if self.primary in self.names(group) and not visible:
            self.show_view(next(n for n in self._views if self._views[n][2] not in self._hidden_groups))
        if self.secondary in self.names(group) and not visible:
            self.set_secondary(next(n for n in self._views
                                    if n != self.primary and self._views[n][2] not in self._hidden_groups))

    # --- choosing ---------------------------------------------------------
    def show_view(self, name: str) -> None:
        if name not in self._views or name == self.primary:
            self._buttons[name].setChecked(True)
            return
        if name == self.secondary:  # the two panes trade places
            self.secondary = self.primary
        self.primary = name
        self._buttons[name].setChecked(True)
        self._place()

    def set_secondary(self, name: str) -> None:
        if name not in self._views or name == self.secondary:
            return
        if name == self.primary:
            self.primary = self.secondary
            self._buttons[self.primary].setChecked(True)
        self.secondary = name
        self._place()

    def _split_toggled(self, on: bool) -> None:
        self.panes[1].setVisible(on)
        self.panes[0].combo.setVisible(on)
        self.panes[0].setFrameShape(QFrame.Shape.StyledPanel if on else QFrame.Shape.NoFrame)
        self._place()

    def two_views(self) -> bool:
        return self.split_box.isChecked()

    def set_two_views(self, on: bool) -> None:
        self.split_box.setChecked(on)

    def shown(self) -> list[str]:
        return [self.primary, self.secondary] if self.two_views() else [self.primary]

    def _place(self) -> None:
        if not self.primary:
            return
        for stack, name in ((self.stacks[0], self.primary),
                            (self.stacks[1], self.secondary if self.two_views() else "")):
            if not name:
                continue
            widget = self._views[name][1]
            if stack.indexOf(widget) < 0:
                stack.addWidget(widget)
            stack.setCurrentWidget(widget)
        for stack in self.stacks:  # a pane holds only its own view: every page adds to the width it needs
            for index in reversed(range(stack.count())):
                other = stack.widget(index)
                if other is not stack.currentWidget():
                    stack.removeWidget(other)
                    other.setParent(self)
                    other.hide()
        for pane, name in zip(self.panes, (self.primary, self.secondary), strict=True):
            pane.combo.blockSignals(True)
            pane.combo.setCurrentIndex(pane.combo.findData(name))
            pane.combo.blockSignals(False)
        self._sync_choosers()
        if self.two_views():
            self.splitter.setSizes([1000, 1000])  # both panes the same size
        self.changed.emit()

