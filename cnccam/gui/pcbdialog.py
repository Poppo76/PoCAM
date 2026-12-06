"""Kretskortsguiden: Gerber- och borrfiler blir ett färdigt projekt.

Visar vilka lager som hittades i mappen, en förhandsbild av kortet och de
viktigaste valen: vilken sida, isoleringsfräs, djup, antal varv, utskärning.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout)

from .. import pcb
from ..gerber import polygons
from ..tools import FLAT, VBIT
from ..toolpath import isolation_width
from .widgets import dspin, ispin
from .theme import col

NONE = "—"


def _path(geom, tf) -> QPainterPath:
    path = QPainterPath()
    path.setFillRule(Qt.OddEvenFill)
    for pg in polygons(geom):
        for ring in [pg.exterior, *pg.interiors]:
            pts = [tf(x, y) for x, y in ring.coords]
            if len(pts) < 3:
                continue
            path.moveTo(pts[0])
            for p in pts[1:]:
                path.lineTo(p)
            path.closeSubpath()
    return path


def board_pixmap(board: pcb.Board, side: str, w: int = 440, h: int = 320) -> QPixmap:
    """Förhandsbild: kortet sett ovanifrån, med den valda sidans koppar."""
    pm = QPixmap(w, h)
    pm.fill(QColor("#eceff1"))
    x0, y0, x1, y1 = board.bounds()
    if x1 <= x0 or y1 <= y0:
        return pm
    k = min((w - 20) / (x1 - x0), (h - 20) / (y1 - y0))
    ox = (w - (x1 - x0) * k) / 2
    oy = (h - (y1 - y0) * k) / 2

    def tf(x, y):
        return QPointF(ox + (x - x0) * k, h - oy - (y - y0) * k)

    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    if board.outline is not None:
        p.setPen(QPen(QColor("#33691e"), 1.2))
        p.setBrush(QColor("#7cb342"))
        p.drawPath(_path(board.outline, tf))
    layers = []
    if side in ("bottom", "both") and board.bottom is not None:
        layers.append((board.bottom, QColor(120, 144, 255, 170 if side == "both" else 230)))
    if side in ("top", "both") and board.top is not None:
        layers.append((board.top, QColor(205, 127, 50, 230)))
    for geom, col in layers:
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawPath(_path(geom, tf))
    p.setBrush(QColor("#263238"))
    for x, y, d in board.drill.holes:
        r = max(d * k / 2, 0.8)
        p.drawEllipse(tf(x, y), r, r)
    p.setPen(QPen(QColor("#263238"), max(1.0, 0.8 * k), Qt.SolidLine, Qt.RoundCap))
    for xa, ya, xb, yb, d in board.drill.slots:
        p.setPen(QPen(QColor("#263238"), max(1.0, d * k), Qt.SolidLine, Qt.RoundCap))
        p.drawLine(tf(xa, ya), tf(xb, yb))
    p.end()
    return pm


class PcbDialog(QDialog):
    """``board`` och ``options`` är klara när dialogen stängs med OK."""

    def __init__(self, path: str, library, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Kretskort från Gerber")
        self.library = library
        self.board: pcb.Board | None = None
        # Förra gångens val (djup, fräs, varv ...) så att man slipper ställa om dem
        from PySide6.QtCore import QSettings
        self.options = pcb.options_from_json(QSettings("CNCCAM", "CNCCAM").value("pcb_options", ""))
        self._loaded_key = None

        lay = QHBoxLayout(self)
        left = QVBoxLayout()
        self.preview = QLabel()
        self.preview.setMinimumSize(440, 320)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet(f"background: {col('panel')}; border: 1px solid {col('border')}")
        left.addWidget(self.preview)
        self.info = QLabel()
        self.info.setWordWrap(True)
        left.addWidget(self.info)
        self.warn = QLabel()
        self.warn.setWordWrap(True)
        self.warn.setStyleSheet(f"color: {col('warn')}")
        left.addWidget(self.warn)
        left.addStretch(1)
        lay.addLayout(left)

        right = QVBoxLayout()
        files_box = QGroupBox("Filer")
        ff = QFormLayout(files_box)
        folder_row = QHBoxLayout()
        self.folder_label = QLabel()
        self.folder_label.setWordWrap(True)
        btn = QPushButton("Annan mapp …")
        btn.clicked.connect(self._pick_folder)
        folder_row.addWidget(self.folder_label, 1)
        folder_row.addWidget(btn)
        ff.addRow(folder_row)
        self.combos = {}
        for role in (pcb.TOP, pcb.BOTTOM, pcb.OUTLINE, pcb.DRILL):
            c = QComboBox()
            c.currentIndexChanged.connect(self._files_changed)
            self.combos[role] = c
            ff.addRow(pcb.ROLE_NAMES[role], c)
        right.addWidget(files_box)

        box = QGroupBox("Fräsning")
        f = QFormLayout(box)
        self.sides = QComboBox()
        self.sides.addItem("Ovansidan", "top")
        self.sides.addItem("Undersidan (speglas)", "bottom")
        self.sides.addItem("Båda sidor (vänds över styrstift)", "both")
        self.sides.setToolTip("Undersidan: kortet fräses med kopparen uppåt, så allt speglas.\n"
                              "Båda sidor: ovansidan och hålen först, sedan vänds kortet\n"
                              "över två styrstift och undersidan och utskärningen fräses.")
        self.sides.currentIndexChanged.connect(self._update_preview)
        f.addRow("Sida", self.sides)
        self.iso_tool = QComboBox()
        for t in library.tools:
            if t.type == VBIT or (t.type == FLAT and t.diameter <= 1.0):
                self.iso_tool.addItem(t.name, t.id)
        i = self.iso_tool.findData(self.options.iso_tool)
        self.iso_tool.setCurrentIndex(max(i, 0))
        f.addRow("Isoleringsfräs", self.iso_tool)
        self.iso_depth = dspin(self.options.iso_depth, 0.02, 1.0, 0.01, 2)
        self.iso_depth.setToolTip("Hur djupt fräsen går under ytan (där Z = 0). Djupet ska vara\n"
                                  "lite mer än kopparen: 35 µm koppar (1 oz) -> 0,06-0,08 mm,\n"
                                  "70 µm (2 oz) -> 0,1 mm. Mät ytan med Sond (höjdkarta) så\n"
                                  "följer fräsen den. V-fräs: djupare ger bredare spår.")
        f.addRow("Djup", self.iso_depth)
        self.iso_passes = ispin(self.options.iso_passes, 1, 10)
        self.iso_passes.setToolTip("Varv runt varje kopparyta. Fler varv: bredare spår,\n"
                                   "lättare att löda utan kortslutning.")
        f.addRow("Antal varv", self.iso_passes)
        self.iso_overlap = ispin(int(self.options.iso_overlap * 100), 10, 100, 5, " %")
        self.iso_overlap.setToolTip("Avstånd mellan varven i procent av spårets bredd")
        f.addRow("Sidsteg", self.iso_overlap)
        self.width_label = QLabel()
        f.addRow("Spårets bredd", self.width_label)
        for w in (self.iso_tool,):
            w.currentIndexChanged.connect(self._update_width)
        for w in (self.iso_depth, self.iso_passes, self.iso_overlap):
            w.valueChanged.connect(self._update_width)
        self.clear = QCheckBox("Rensa bort all oanvänd koppar")
        self.clear.setToolTip("En planfräs fräser bort kopparen mellan ledarna, så att bara\n"
                              "ledare och pads blir kvar. Isoleringen tar sedan kanten runt\n"
                              "ledarna. Tar längre tid men ger ett kort som är lätt att löda.")
        f.addRow(self.clear)
        self.clear_tool = QComboBox()
        for t in library.tools:
            if t.type == FLAT:
                self.clear_tool.addItem(t.name, t.id)
        i = self.clear_tool.findData(self.options.clear_tool)
        self.clear_tool.setCurrentIndex(max(i, 0))
        self.clear.setChecked(self.options.clear_copper)
        self.clear_tool.setEnabled(self.options.clear_copper)
        self.clear.toggled.connect(self.clear_tool.setEnabled)
        f.addRow("Fräs för rensning", self.clear_tool)
        self.drill = QCheckBox("Borra hålen (en bearbetning per storlek)")
        self.drill.setChecked(self.options.drill)
        f.addRow(self.drill)
        self.cut_out = QCheckBox("Skär ut kortet")
        self.cut_out.setChecked(self.options.cut_out)
        f.addRow(self.cut_out)
        self.outline_tool = QComboBox()
        for t in library.tools:
            if t.type == FLAT:
                self.outline_tool.addItem(t.name, t.id)
        i = self.outline_tool.findData(self.options.outline_tool)
        self.outline_tool.setCurrentIndex(max(i, 0))
        f.addRow("Fräs för utskärning", self.outline_tool)
        self.thickness = dspin(self.options.thickness, 0.2, 5, 0.1, 2)
        f.addRow("Kortets tjocklek", self.thickness)
        self.tabs = ispin(self.options.tabs, 0, 12)
        f.addRow("Hållflikar", self.tabs)
        self.cut_out.toggled.connect(self.outline_tool.setEnabled)
        self.cut_out.toggled.connect(self.tabs.setEnabled)
        self.outline_tool.setEnabled(self.options.cut_out)
        self.tabs.setEnabled(self.options.cut_out)
        right.addWidget(box)
        hint = QLabel("Tips: mät kortets yta med <b>Sond</b> innan isoleringen. "
                      "Kopparen är bara 0,035-0,07 mm tjock, så en skev eller böjd skiva "
                      "ger annars för grunda eller för djupa spår.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {col('muted')}")
        right.addWidget(hint)
        right.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Skapa projekt")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        self.ok_button = bb.button(QDialogButtonBox.Ok)
        right.addWidget(bb)
        lay.addLayout(right)

        self.set_folder(path)
        self._update_width()

    # ----------------------------------------------------------------- filer
    def _pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Mapp med Gerber-filer", str(self.folder))
        if d:
            self.set_folder(d)

    def set_folder(self, path):
        p = Path(path)
        self.folder = p if p.is_dir() else p.parent
        self.folder_label.setText(str(self.folder))
        found = pcb.find_files(self.folder)
        all_files = sorted(f for f in self.folder.iterdir()
                           if f.is_file() and f.suffix.lower() in pcb.GERBER_EXT + pcb.DRILL_EXT)
        for role, c in self.combos.items():
            c.blockSignals(True)
            c.clear()
            c.addItem(NONE, None)
            for fn in all_files:
                c.addItem(fn.name, str(fn))
            hits = found.get(role, [])
            if hits:
                c.setCurrentIndex(max(0, c.findData(str(hits[0]))))
            c.blockSignals(False)
        # Den öppnade filen ska vara med, även om namnet inte avslöjade lagret
        if p.is_file() and not any(c.currentData() == str(p) for c in self.combos.values()):
            role = pcb.classify(p) or pcb.TOP
            self.combos[role].setCurrentIndex(max(0, self.combos[role].findData(str(p))))
        self._files_changed()

    def files(self) -> dict[str, list[Path]]:
        out = {}
        for role, c in self.combos.items():
            if c.currentData():
                out[role] = [Path(c.currentData())]
        return out

    def _files_changed(self, *_):
        files = self.files()
        key = tuple(sorted((r, str(v[0])) for r, v in files.items()))
        if key == self._loaded_key:
            return
        self._loaded_key = key
        try:
            self.board = pcb.load_board(files) if files else None
            err = ""
        except Exception as e:
            self.board, err = None, f"Kunde inte läsa filerna: {e}"
        has_top = self.board is not None and self.board.top is not None
        has_bot = self.board is not None and self.board.bottom is not None
        want = "both" if has_top and has_bot else ("bottom" if has_bot and not has_top else "top")
        self.sides.blockSignals(True)
        self.sides.setCurrentIndex(self.sides.findData(want))
        self.sides.blockSignals(False)
        self.ok_button.setEnabled(self.board is not None and (has_top or has_bot))
        warns = (self.board.warnings + self.board.drill.warnings)[:6] if self.board else []
        self.warn.setText(err or "\n".join("⚠ " + w for w in warns))
        self._update_preview()

    # ---------------------------------------------------------------- visning
    def _update_preview(self, *_):
        if self.board is None:
            self.preview.setPixmap(QPixmap())
            self.preview.setText("Inga kopparlager hittades")
            self.info.setText("")
            return
        side = self.sides.currentData()
        self.preview.setPixmap(board_pixmap(self.board, side))
        x0, y0, x1, y1 = self.board.bounds()
        sizes: dict[float, int] = {}
        for *_, d in self.board.drill.holes:
            sizes[round(d, 2)] = sizes.get(round(d, 2), 0) + 1
        holes = ", ".join(f"{n} × {d:g}" for d, n in sorted(sizes.items())) or "inga"
        self.info.setText(f"Kortet är <b>{x1 - x0:.1f} × {y1 - y0:.1f} mm</b>. "
                          f"Hål (mm): {holes}."
                          + (f" {len(self.board.drill.slots)} avlånga hål."
                             if self.board.drill.slots else ""))

    def _update_width(self, *_):
        t = self.library.get(self.iso_tool.currentData())
        if t is None:
            self.width_label.setText("")
            return
        w = isolation_width(t, self.iso_depth.value())
        n = self.iso_passes.value()
        total = w + (n - 1) * w * self.iso_overlap.value() / 100
        self.width_label.setText(f"{w:.2f} mm per varv, {total:.2f} mm totalt")

    # ---------------------------------------------------------------- resultat
    def accept(self):
        o = self.options
        o.sides = self.sides.currentData()
        o.iso_tool = self.iso_tool.currentData()
        o.iso_depth = self.iso_depth.value()
        o.iso_passes = self.iso_passes.value()
        o.iso_overlap = self.iso_overlap.value() / 100
        o.drill = self.drill.isChecked()
        o.clear_copper = self.clear.isChecked()
        o.clear_tool = self.clear_tool.currentData()
        o.cut_out = self.cut_out.isChecked()
        o.outline_tool = self.outline_tool.currentData()
        o.thickness = self.thickness.value()
        o.tabs = self.tabs.value()
        from PySide6.QtCore import QSettings
        QSettings("CNCCAM", "CNCCAM").setValue("pcb_options", pcb.options_to_json(o))
        super().accept()
