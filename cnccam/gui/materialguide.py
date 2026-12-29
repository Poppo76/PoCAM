"""Materialguiden (2.5): färdiga skärdata för alla fräsar i ett material.

Välj material, så visas varvtal, matning, nedmatning, skärdjup och spåna för
varje fräs i verktygsbiblioteket, med råd för materialet (t.ex. ett skär och
lägre varv i akryl). "Använd" byter projektets material och räknar om alla
bearbetningar.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView,
                               QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..i18n import tr
from ..materials import MATERIALS, get_material, material_guide

COLUMNS = ("Fräs", "Varvtal", "Matning", "Nedmatning", "Skärdjup", "Spåna", "Råd")


def _num(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


class MaterialGuideDialog(QDialog):
    def __init__(self, project, tools, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Materialguide: skärdata för din maskin")
        self.resize(1100, 480)
        self.project = project
        self.tools = list(tools)
        self.chosen = None
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Material:"))
        self.combo = QComboBox()
        for k, m in MATERIALS.items():
            self.combo.addItem(m.name, k)
        i = self.combo.findData(project.material)
        self.combo.setCurrentIndex(max(i, 0))
        self.combo.currentIndexChanged.connect(self._fill)
        top.addWidget(self.combo, 1)
        lay.addLayout(top)
        self.desc = QLabel()
        self.desc.setWordWrap(True)
        lay.addWidget(self.desc)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in COLUMNS])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.Stretch)
        self.table.setWordWrap(True)
        lay.addWidget(self.table, 1)
        note = QLabel("Värdena räknas fram ur materialets spånbelastning, fräsens diameter "
                      "och antal skär, och begränsas av vad maskinen klarar (maxfart och "
                      "Z-axelns fart). Börja med ett provspår i spillmaterial.")
        note.setWordWrap(True)
        lay.addWidget(note)
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_use = QPushButton("Använd materialet i projektet")
        self.btn_use.setToolTip("Byter projektets material och räknar om matning och skärdjup "
                                "i alla bearbetningar")
        self.btn_use.clicked.connect(self._use)
        close = QPushButton("Stäng")
        close.clicked.connect(self.reject)
        btns.addWidget(self.btn_use)
        btns.addWidget(close)
        lay.addLayout(btns)
        self._fill()

    def current_key(self) -> str:
        return self.combo.currentData() or self.project.material

    def rows(self) -> list[dict]:
        return material_guide(self.tools, get_material(self.current_key()), self.project.machine)

    def _fill(self, *_):
        mat = get_material(self.current_key())
        text = tr(mat.description)
        if mat.tips:
            text += "\n" + tr(mat.tips)
        self.desc.setText(text)
        rows = self.rows()
        self.table.setRowCount(len(rows))
        for r, d in enumerate(rows):
            vals = (d["tool"].name, f"{d['rpm']} {tr('varv/min')}",
                    f"{d['feed']:g} mm/min", f"{d['plunge']:g} mm/min",
                    f"{_num(d['stepdown'])} mm", f"{d['chipload']:.3f} mm",
                    " ".join(tr(n) for n in d["notes"]))
            for c, v in enumerate(vals):
                it = QTableWidgetItem(tr(v) if c == 0 else v)
                if 0 < c < 6:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(r, c, it)
        self.table.resizeRowsToContents()

    def _use(self):
        self.chosen = self.current_key()
        self.accept()
