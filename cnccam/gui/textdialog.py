"""Dialog för att skriva en text som ska fräsas."""
from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFontComboBox, QFormLayout,
                               QLabel, QLineEdit, QVBoxLayout, QPushButton)

from .widgets import dspin
from .theme import col


class TextDialog(QDialog):
    def __init__(self, stock, parent=None, text: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Skriv text")
        self.edit = QLineEdit(text)
        self.edit.setPlaceholderText("T.ex. ditt namn")
        f = self.edit.font()
        f.setPointSize(14)
        self.edit.setFont(f)
        self.font_box = QFontComboBox()
        self.font_box.setCurrentFont(QFont("DejaVu Sans"))
        self.height = dspin(min(15.0, stock.height * 0.5), 2, 500, 1, 1)
        self.bold = QCheckBox("Fet stil (tjockare bokstäver)")
        self.bold.setChecked(True)
        self.preview = QLabel()
        self.preview.setMinimumHeight(70)
        self.preview.setStyleSheet("background: white; border: 1px solid #ccc; padding: 6px;"
                                   " color: #1d2327")
        hint = QLabel("Tips: tjocka typsnitt och fet stil blir tydligast. Till V-carve passar "
                      "de flesta typsnitt. Texten läggs mitt på materialet.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {col('muted')}")
        form = QFormLayout()
        form.addRow("Text", self.edit)
        form.addRow("Typsnitt", self.font_box)
        form.addRow("Höjd på stora bokstäver", self.height)
        form.addRow(self.bold)
        form.addRow(self.preview)
        form.addRow(hint)
        self.clear_btn = QPushButton("Ta bort alla texter")
        self.clear_btn.setVisible(bool(getattr(parent, "project", None) and parent.project.texts))
        self.clear_btn.clicked.connect(self._clear)
        form.addRow(self.clear_btn)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(buttons)
        for sig in (self.edit.textChanged, self.font_box.currentFontChanged, self.bold.toggled):
            sig.connect(self._update)
        self._update()
        self.resize(480, 0)

    def _update(self, *_):
        f = QFont(self.font_box.currentFont())
        f.setPointSize(26)
        f.setBold(self.bold.isChecked())
        self.preview.setFont(f)
        self.preview.setText(self.edit.text() or "Abc 123")

    def _clear(self):
        p = self.parent()
        n = len(p.drawing.shapes) - len(p._text_shapes()) if p.drawing else 0
        p.project.texts.clear()
        # Ta bort former som hörde till texterna ur bearbetningarna
        for op in p.project.operations:
            op.shape_ids = [i for i in op.shape_ids if i < n]
        p._apply_offset()
        p.panel.refresh_list()
        p.refresh_all(fit=True)
        self.reject()

    def spec(self) -> dict:
        return {"text": self.edit.text(), "font": self.font_box.currentFont().family(),
                "height": self.height.value(), "bold": self.bold.isChecked(), "x": 5.0, "y": 5.0}
