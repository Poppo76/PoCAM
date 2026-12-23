"""Spännjärnlistan: typ, läge, mått och höjd för varje spännjärn, och avståndet
banorna ska hålla. Typerna kommer från klampbiblioteket (clamps.CLAMP_TYPES)."""
from __future__ import annotations

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QPushButton, QTableWidget, QVBoxLayout, QHeaderView)

from .. import clamps as cl
from ..clamps import DEFAULT_HEIGHT
from .widgets import dspin

COLUMNS = (("type", "Klamptyp"), ("x", "X (vänster)"), ("y", "Y (nederkant)"),
           ("w", "Bredd (X)"), ("h", "Djup (Y)"), ("z", "Höjd över materialet"))
NUM = [k for k, _ in COLUMNS if k != "type"]
CUSTOM = "Eget mått"


class ClampDialog(QDialog):
    """Ändra spännjärnen. ``result_clamps()`` och marginalerna läses efter OK."""

    def __init__(self, clamps: list[dict], margin: float, z_margin: float, select: int = -1,
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle("Spännjärn")
        self.resize(820, 380)
        self.types = dict(cl.CLAMP_TYPES)
        self._names: list[str] = []          # namnet för egna mått i varje rad
        lay = QVBoxLayout(self)
        info = QLabel("Välj klamptyp i knappen Spännjärn i ritningen och klicka där den sitter, "
                      "dra sedan spännjärnet dit du vill. Här kan du ändra typ, läge och mått "
                      "exakt. Byter du typ får spännjärnet typens mått. Fickor håller avståndet "
                      "till spännjärnen, förflyttningar lyfts över dem och programmet varnar "
                      "om en bana går in i dem.")
        info.setWordWrap(True)
        lay.addWidget(info)
        self.table = QTableWidget(0, len(COLUMNS))
        from ..i18n import tr
        self.table.setHorizontalHeaderLabels([tr(t) for _, t in COLUMNS])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.verticalHeader().setVisible(True)
        lay.addWidget(self.table)
        for c in clamps:
            self._add_row(c)
        if 0 <= select < self.table.rowCount():
            self.table.selectRow(select)
        row = QHBoxLayout()
        self.new_type = QComboBox()
        for k, t in self.types.items():
            self.new_type.addItem(cl.type_label(t), k)
        self.btn_add = QPushButton("Lägg till")
        self.btn_add.setToolTip("Lägg till ett spännjärn av typen till vänster (mitt på "
                                "materialets vänsterkant; dra det sedan dit du vill)")
        self.btn_add.clicked.connect(self.add_of_type)
        self.btn_rot = QPushButton("Vrid 90°")
        self.btn_rot.setToolTip("Vrid det markerade spännjärnet 90° runt sin mitt")
        self.btn_rot.clicked.connect(self._rotate_selected)
        self.btn_dup = QPushButton("Duplicera")
        self.btn_dup.setToolTip("En kopia av det markerade, 10 mm åt höger")
        self.btn_dup.clicked.connect(self._duplicate_selected)
        self.btn_del = QPushButton("Ta bort markerat")
        self.btn_del.clicked.connect(self._delete_selected)
        self.btn_clear = QPushButton("Ta bort alla")
        self.btn_clear.clicked.connect(lambda: (self.table.setRowCount(0), self._names.clear()))
        row.addWidget(self.new_type)
        for b in (self.btn_add, self.btn_rot, self.btn_dup, self.btn_del, self.btn_clear):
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

    # ------------------------------------------------------------- rader
    def _spin(self, r: int, key: str):
        return self.table.cellWidget(r, [k for k, _ in COLUMNS].index(key))

    def _combo(self, r: int) -> QComboBox:
        return self.table.cellWidget(r, 0)

    def _add_row(self, c: dict):
        r = self.table.rowCount()
        self.table.insertRow(r)
        self._names.append(str(c.get("name", "")))
        combo = QComboBox()
        for k, t in self.types.items():
            combo.addItem(t.name, k)
        combo.addItem(CUSTOM, "")
        self.table.setCellWidget(r, 0, combo)
        for col, (key, _) in enumerate(COLUMNS):
            if key == "type":
                continue
            lo = 0.1 if key in ("w", "h") else (0.0 if key == "z" else -1000.0)
            default = DEFAULT_HEIGHT if key == "z" else 0.0
            sp = dspin(float(c.get(key, default)), lo, 1000.0, 0.5, 1, " mm")
            if key in ("w", "h", "z"):
                sp.valueChanged.connect(lambda _v, sp=sp: self._dims_edited(sp))
            self.table.setCellWidget(r, col, sp)
        k = c.get("type") or ""
        if k not in self.types or not cl.matches_type(c, self.types[k]):
            k = ""
        combo.blockSignals(True)
        combo.setCurrentIndex(combo.findData(k))
        combo.blockSignals(False)
        combo.currentIndexChanged.connect(lambda _i, combo=combo: self._type_changed(combo))

    def _row_of(self, widget) -> int:
        for r in range(self.table.rowCount()):
            for col in range(self.table.columnCount()):
                if self.table.cellWidget(r, col) is widget:
                    return r
        return -1

    def _type_changed(self, combo: QComboBox):
        """Ny typ: spännjärnet får typens mått, med samma mitt."""
        r = self._row_of(combo)
        t = self.types.get(combo.currentData() or "")
        if r < 0 or t is None:
            return
        c = self.row_clamp(r)
        cx, cy = c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
        n = cl.place_clamp(t, cx, cy)
        self._set_values(r, n)

    def _dims_edited(self, sp):
        """Ändras ett mått för hand blir spännjärnet Eget mått (om det inte
        stämmer med typen längre)."""
        r = self._row_of(sp)
        if r < 0:
            return
        combo = self._combo(r)
        t = self.types.get(combo.currentData() or "")
        if t is not None and not cl.matches_type(self.row_clamp(r), t):
            self._names[r] = t.name
            combo.blockSignals(True)
            combo.setCurrentIndex(combo.findData(""))
            combo.blockSignals(False)

    def _set_values(self, r: int, c: dict):
        for key in NUM:
            sp = self._spin(r, key)
            sp.blockSignals(True)
            sp.setValue(float(c[key]))
            sp.blockSignals(False)

    def row_clamp(self, r: int) -> dict:
        c = {key: round(self._spin(r, key).value(), 3) for key in NUM}
        k = self._combo(r).currentData() or ""
        t = self.types.get(k)
        if t is not None:
            c["type"], c["name"] = k, t.name
        elif self._names[r]:
            c["name"] = self._names[r]
        return c

    def _selected_rows(self) -> list[int]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows and self.table.currentRow() >= 0:
            rows = [self.table.currentRow()]
        return rows

    # ------------------------------------------------------------- knappar
    def add_of_type(self, key: str | None = None):
        k = key if isinstance(key, str) else self.new_type.currentData()
        t = self.types.get(k)
        if t is None:
            self._add_row({"x": 0, "y": 0, "w": 20, "h": 15, "z": DEFAULT_HEIGHT})
        else:
            self._add_row(cl.place_clamp(t, 0.0, 20.0 + 10.0 * self.table.rowCount()))
        self.table.selectRow(self.table.rowCount() - 1)

    def _rotate_selected(self):
        for r in self._selected_rows():
            self._set_values(r, cl.rotate_clamp(self.row_clamp(r)))

    def _duplicate_selected(self):
        for r in self._selected_rows():
            self._add_row(cl.move_clamp(self.row_clamp(r), 10.0, 0.0))

    def _delete_selected(self):
        for r in reversed(self._selected_rows()):
            self.table.removeRow(r)
            del self._names[r]

    def result_clamps(self) -> list[dict]:
        return [self.row_clamp(r) for r in range(self.table.rowCount())]
