"""Tool palette: drawing tools in titled groups; only the tools of the current workspace are shown."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPixmap
from PySide6.QtWidgets import QLabel, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget


class ToolPalette(QScrollArea):
    def __init__(self, groups: list[tuple[str, list[QAction]]], colours: dict[QAction, str] | None = None) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(1)
        self._groups: list[tuple[QLabel, list[tuple[QToolButton, QAction]]]] = []
        for title, actions in groups:
            heading = QLabel(title.upper())
            heading.setStyleSheet("color:palette(window-text); font-size:9px; font-weight:bold; padding-top:7px")
            layout.addWidget(heading)
            row = []
            for action in actions:
                button = QToolButton()
                button.setDefaultAction(action)
                if colours and action in colours:  # the colour the object takes on when selected
                    swatch = QPixmap(12, 12)
                    swatch.fill(QColor(colours[action]))
                    action.setIcon(QIcon(swatch))
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                button.setStyleSheet("QToolButton { text-align:left; padding:3px 6px; } "
                                     "QToolButton:checked { background:palette(highlight); color:palette(highlighted-text); "
                                     "font-weight:bold; }")
                layout.addWidget(button)
                row.append((button, action))
                action.changed.connect(self.refresh)
            self._groups.append((heading, row))
        layout.addStretch(1)
        self.setWidget(body)
        self.setMinimumWidth(185)
        self.setMaximumWidth(200)
        self.refresh()

    def refresh(self) -> None:
        """Hide the tools the workspace does not offer, and the titles left without tools."""
        for heading, row in self._groups:
            for button, action in row:
                button.setVisible(action.isVisible())
            heading.setVisible(any(action.isVisible() for _, action in row))
