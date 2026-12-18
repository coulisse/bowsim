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
        self.split_box.setToolTip("Show a second view next to the first one")
        self.second_box = QComboBox()
        self.second_box.setToolTip("The view shown in the second pane")
        self.bar.addWidget(self.split_box)
        self.bar.addWidget(self.second_box)
        layout.addLayout(self.bar)
        self.header = QVBoxLayout()  # notices placed above the views (stale results, ...)
        self.header.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.header)

        self.stacks = (QStackedWidget(), QStackedWidget())
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        for stack in self.stacks:
            self.splitter.addWidget(stack)
        self.splitter.setChildrenCollapsible(False)
        layout.addWidget(self.splitter, 1)
        self.stacks[1].hide()
        self.split_box.toggled.connect(self._split_toggled)
        self.second_box.activated.connect(lambda _: self.set_secondary(self.second_box.currentData()))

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
        self.stacks[0].addWidget(widget)
        self.second_box.addItem(title, name)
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
        self.second_box.setItemText(self.second_box.findData(name), text)

    # --- availability -----------------------------------------------------
    def set_enabled(self, name: str, enabled: bool) -> None:
        self._buttons[name].setEnabled(enabled)

    def set_group_visible(self, group: str, visible: bool) -> None:
        if visible:
            self._hidden_groups.discard(group)
        else:
            self._hidden_groups.add(group)
        for name in self.names(group):
            self._buttons[name].setVisible(visible)
            model = self.second_box.model()
            row = self.second_box.findData(name)
            item = model.item(row)
            if item is not None:  # a hidden group cannot be chosen for the second pane
                item.setEnabled(visible)
        if group in self._separators:
            self._separators[group].setVisible(visible)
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
        self.stacks[1].setVisible(on)
        self.second_box.setEnabled(on)
        if on:
            self.splitter.setSizes([1, 1])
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
        self.second_box.blockSignals(True)
        self.second_box.setCurrentIndex(self.second_box.findData(self.secondary))
        self.second_box.blockSignals(False)
        self.changed.emit()

