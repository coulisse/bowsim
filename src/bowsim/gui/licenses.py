"""The licence texts shown in Help > Licence."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QPlainTextEdit, QVBoxLayout

TEXTS = {"BowSim: GNU General Public License 3.0 or later": "LICENSE",
         "Third-party software and data": "THIRD_PARTY_LICENSES.md"}
NOTICE = ("BowSim is free software: you can redistribute it and/or modify it under the terms of the GNU General "
          "Public License as published by the Free Software Foundation, either version 3 of the License, or (at "
          "your option) any later version. It is distributed WITHOUT ANY WARRANTY. It uses PyNEC (GPL).\n\n")


def read_text(name: str) -> str:
    """The file from the installed package, or from the source tree when run from a checkout."""
    here = Path(__file__).resolve()
    for folder in (here.parents[1] / "licenses", here.parents[3]):
        path = folder / name
        if path.is_file():
            return path.read_text(encoding="utf-8")
    return f"{name} is not installed with this copy. See https://www.gnu.org/licenses/gpl-3.0.html"


class LicenseDialog(QDialog):
    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.setWindowTitle("Licence")
        self.resize(760, 560)
        layout = QVBoxLayout(self)
        self.which = QComboBox()
        self.which.addItems(list(TEXTS))
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setStyleSheet("font-family: monospace")
        layout.addWidget(self.which)
        layout.addWidget(self.text, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.which.currentTextChanged.connect(self._show)
        self._show(self.which.currentText())

    def _show(self, title: str) -> None:
        body = read_text(TEXTS[title])
        self.text.setPlainText((NOTICE if TEXTS[title] == "LICENSE" else "") + body)
