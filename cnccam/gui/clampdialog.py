"""Spännjärn: lista med mått och höjd, och avståndet banorna ska hålla."""
from __future__ import annotations

from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QPushButton, QTableWidget, QVBoxLayout, QHeaderView)

from ..clamps import DEFAULT_HEIGHT
from .widgets import dspin

COLUMNS = (("x", "X (vänster)"), ("y", "Y (nederkant)"), ("w", "Bredd (X)"),
           ("h", "Djup (Y)"), ("z", "Höjd över materialet"))


class ClampDialog(QDialog):
    """Ändra spännjärnen. ``result_clamps()`` och marginalerna läses efter OK."""

    def __init__(self, clamps: list[dict], margin: float, z_margin: float, select: int = -1,
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle("Spännjärn")
        self.resize(640, 360)
        lay = QVBoxLayout(self)
        info = QLabel("Rita ut spännjärnen med knappen Spännjärn i ritningen (dra från hörn "
                      "till hörn), eller lägg till dem här. Fickor håller avståndet till "
                      "dem, förflyttningar lyfts över dem och programmet varnar om en bana "
                      "går in i dem.")
        info.setWordWrap(True)
        lay.addWidget(info)
        self.table = QTableWidget(0, len(COLUMNS))
        from ..i18n import tr
        self.table.setHorizontalHeaderLabels([tr(t) for _, t in COLUMNS])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(True)
        lay.addWidget(self.table)
        for c in clamps:
            self._add_row(c)
        if 0 <= select < self.table.rowCount():
            self.table.selectRow(select)
        row = QHBoxLayout()
        self.btn_add = QPushButton("Lägg till")
        self.btn_add.clicked.connect(lambda: self._add_row(
            {"x": 0, "y": 0, "w": 20, "h": 15, "z": DEFAULT_HEIGHT}))
        self.btn_del = QPushButton("Ta bort markerat")
        self.btn_del.clicked.connect(self._delete_selected)
        self.btn_clear = QPushButton("Ta bort alla")
        self.btn_clear.clicked.connect(lambda: self.table.setRowCount(0))
        for b in (self.btn_add, self.btn_del, self.btn_clear):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        form = QFormLayout()
        self.margin = dspin(margin, 0, 50, 0.5, 1, " mm")
        self.margin.setToolTip("Så här långt från spännjärnet håller sig fräsens kant i sidled")
        self.z_margin = dspin(z_margin, 0, 50, 0.5, 1, " mm")
        self.z_margin.setToolTip("Förflyttningar över ett spännjärn går så här högt över det")
        form.addRow("Avstånd i sidled (XY)", self.margin)
        form.addRow("Avstånd ovanför (Z)", self.z_margin)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _add_row(self, c: dict):
        r = self.table.rowCount()
        self.table.insertRow(r)
        for col, (key, _) in enumerate(COLUMNS):
            lo = 0.1 if key in ("w", "h") else (0.0 if key == "z" else -1000.0)
            default = DEFAULT_HEIGHT if key == "z" else 0.0
            sp = dspin(float(c.get(key, default)), lo, 1000.0, 0.5, 1, " mm")
            self.table.setCellWidget(r, col, sp)

    def _delete_selected(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        if not rows and self.table.currentRow() >= 0:
            rows = [self.table.currentRow()]
        for r in rows:
            self.table.removeRow(r)

    def result_clamps(self) -> list[dict]:
        out = []
        for r in range(self.table.rowCount()):
            out.append({key: round(self.table.cellWidget(r, col).value(), 3)
                        for col, (key, _) in enumerate(COLUMNS)})
        return out
