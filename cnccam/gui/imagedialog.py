"""Bildimport: relief, litofan eller vektorisering av en logga."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QRadioButton, QSlider, QVBoxLayout, QWidget)

from .. import image as ci
from .widgets import dspin
from .theme import col

HELP = {
    ci.RELIEF: "Ljusa delar blir höga, mörka blir djupa. Fräses med <b>3D grov</b> och "
               "<b>3D finish</b> (kulfräs). Passar foton, ansikten och mönster.",
    ci.LITHOPHANE: "Tunn skiva som visar bilden när ljus lyser igenom. Mörkt blir tjockt, "
                   "ljust blir tunt. Använd ljust plastmaterial (t.ex. vit akryl eller "
                   "Corian), 3–4 mm tjockt, och en liten kulfräs.",
    ci.VECTOR: "Mörka delar blir slutna konturer (som en DXF). Sedan väljer du "
               "<b>V-carve</b>, <b>Ficka</b> eller <b>Profil</b> som vanligt. Passar loggor, "
               "text och svartvita bilder.",
}


def _pixmap(gray: np.ndarray, w: int = 420, h: int = 300) -> QPixmap:
    a = np.ascontiguousarray((np.clip(gray, 0, 1) * 255).astype(np.uint8))
    img = QImage(a.data, a.shape[1], a.shape[0], a.shape[1], QImage.Format_Grayscale8).copy()
    return QPixmap.fromImage(img).scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)


class ImageDialog(QDialog):
    """Välj vad bilden ska bli. ``result_mode`` och ``out_path`` sätts när man trycker OK."""

    def __init__(self, path: str, stock, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Bild: {Path(path).name}")
        self.path = path
        self.stock = stock
        self.result_mode = None
        self.out_path = None
        self.gray, _ = ci.load_gray(path, max_px=600)
        ny, nx = self.gray.shape
        self.aspect = ny / max(nx, 1)

        lay = QHBoxLayout(self)
        left = QVBoxLayout()
        self.preview = QLabel()
        self.preview.setMinimumSize(420, 300)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet(f"background: {col('panel')}; border: 1px solid {col('border')}")
        left.addWidget(self.preview)
        self.size_label = QLabel()
        left.addWidget(self.size_label)
        left.addStretch(1)
        lay.addLayout(left)

        right = QVBoxLayout()
        self.group = QButtonGroup(self)
        for i, (mode, text) in enumerate(((ci.RELIEF, "Relief (3D)"),
                                          (ci.LITHOPHANE, "Litofan (ljus genom bilden)"),
                                          (ci.VECTOR, "Konturer för V-carve, ficka eller profil"))):
            rb = QRadioButton(text)
            rb.setProperty("mode", mode)
            self.group.addButton(rb, i)
            right.addWidget(rb)
        self.help = QLabel()
        self.help.setWordWrap(True)
        self.help.setStyleSheet(f"color: {col('muted')}")
        self.help.setMinimumWidth(320)
        right.addWidget(self.help)

        form = QFormLayout()
        margin = 5.0
        w0 = max(10.0, min(stock.width - 2 * margin, (stock.height - 2 * margin) / max(self.aspect, 1e-6)))
        self.width = dspin(round(w0, 1), 2, 2000, 1, 1)
        self.depth = dspin(min(3.0, max(stock.thickness - 0.5, 0.5)), 0.2, 100, 0.5, 2)
        self.min_t = dspin(0.8, 0.2, 10, 0.1, 2)
        self.detail = dspin(0.25, 0.05, 2, 0.05, 2)
        self.detail.setToolTip("Minsta avstånd mellan punkterna i modellen. Ungefär "
                               "finishens sidsteg räcker.")
        self.smooth = dspin(0.7, 0, 10, 0.1, 1, " px")
        self.smooth.setToolTip("Mjukar upp bilden lite så att brus och pixelkanter inte syns.")
        self.invert = QCheckBox("Vänd (mörkt högt)")
        self.thr = QSlider(Qt.Horizontal)
        self.thr.setRange(1, 99)
        self.thr.setValue(int(round(ci.auto_threshold(self.gray) * 100)))
        self.thr_label = QLabel()
        self.simplify = dspin(0.05, 0.0, 1.0, 0.01, 2)
        self.simplify.setToolTip("Hur mycket konturerna får förenklas. Mindre = noggrannare, "
                                 "men fler punkter.")
        self.min_area = dspin(0.5, 0.0, 100, 0.5, 1, " mm²")
        self.min_area.setToolTip("Mindre fläckar än så här tas bort (damm och brus i bilden).")
        thr_row = QWidget()
        tr = QHBoxLayout(thr_row)
        tr.setContentsMargins(0, 0, 0, 0)
        tr.addWidget(self.thr, 1)
        tr.addWidget(self.thr_label)
        self.rows = {}

        def row(key, text, w):
            form.addRow(text, w)
            self.rows[key] = (form.labelForField(w), w)

        row("width", "Bredd", self.width)
        row("depth", "Djup", self.depth)
        row("min_t", "Tunnast (litofan)", self.min_t)
        row("detail", "Detalj", self.detail)
        row("smooth", "Utjämning", self.smooth)
        row("invert", "", self.invert)
        row("thr", "Tröskel", thr_row)
        row("simplify", "Förenkla", self.simplify)
        row("min_area", "Minsta fläck", self.min_area)
        right.addLayout(form)
        right.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Skapa")
        bb.button(QDialogButtonBox.Cancel).setText("Avbryt")
        bb.accepted.connect(self.create)
        bb.rejected.connect(self.reject)
        right.addWidget(bb)
        self.error = QLabel()
        self.error.setStyleSheet(f"color: {col('error')}")
        self.error.setWordWrap(True)
        right.addWidget(self.error)
        lay.addLayout(right)

        self._t = QTimer(self)
        self._t.setSingleShot(True)
        self._t.setInterval(120)
        self._t.timeout.connect(self._update_preview)
        for w in (self.width, self.depth, self.min_t, self.smooth, self.simplify, self.min_area):
            w.valueChanged.connect(self._changed)
        self.invert.toggled.connect(self._changed)
        self.thr.valueChanged.connect(self._changed)
        self.group.idToggled.connect(lambda *_: self._mode_changed())
        # Svartvit bild (nästan bara svart och vitt) → troligen en logga
        bw = float(np.mean((self.gray < 0.15) | (self.gray > 0.85)))
        self.group.button(2 if bw > 0.9 else 0).setChecked(True)
        self._mode_changed()

    def mode(self) -> str:
        return self.group.checkedButton().property("mode")

    def _mode_changed(self):
        m = self.mode()
        self.help.setText(HELP[m])
        show = {"width": True, "depth": m != ci.VECTOR, "min_t": m == ci.LITHOPHANE,
                "detail": m != ci.VECTOR, "smooth": True, "invert": True,
                "thr": m == ci.VECTOR, "simplify": m == ci.VECTOR, "min_area": m == ci.VECTOR}
        for k, (lab, w) in self.rows.items():
            w.setVisible(show[k])
            if lab is not None:
                lab.setVisible(show[k])
        self.invert.setText({ci.RELIEF: "Vänd (mörkt blir högt)",
                             ci.LITHOPHANE: "Vänd (ljust blir tjockt)",
                             ci.VECTOR: "Ta de ljusa delarna i stället för de mörka"}[m])
        self.smooth.setValue(1.0 if m == ci.VECTOR else 0.7)
        if m == ci.LITHOPHANE and self.depth.value() > 4:
            self.depth.setValue(3.0)
        self.rows["depth"][0].setText("Tjocklek (= materialet)" if m == ci.LITHOPHANE
                                      else "Djup")
        self._changed()

    def _changed(self, *_):
        self._t.start()

    def _update_preview(self):
        m = self.mode()
        w = self.width.value()
        h = w * self.aspect
        self.size_label.setText(f"Storlek {w:.1f} × {h:.1f} mm")
        warn = ""
        if w > self.stock.width or h > self.stock.height:
            warn = "Bilden är större än materialet. Materialet görs större."
        if m == ci.RELIEF and self.depth.value() > self.stock.thickness:
            warn = "Djupet är större än materialets tjocklek. Materialet görs tjockare."
        if m == ci.LITHOPHANE:
            warn = (f"Materialet ställs in på {self.depth.value():.2f} mm tjockt. "
                    "Använd en skiva med den tjockleken.")
        self.error.setText(warn)
        if m == ci.VECTOR:
            ink = ci.blur(self.gray, self.smooth.value() * 0.5)
            t = self.thr.value() / 100
            self.thr_label.setText(f"{self.thr.value()} %")
            sel = ink >= t if self.invert.isChecked() else ink <= t
            img = np.where(sel, 0.1, 1.0)
        else:
            hm = ci.heightmap(self.gray, m, 1.0, self.invert.isChecked(),
                              self.min_t.value() / max(self.depth.value(), 1e-6),
                              self.smooth.value() * 0.5)
            img = hm / max(hm.max(), 1e-9)
            if m == ci.LITHOPHANE:
                img = 1.0 - img           # visa som det ser ut i motljus
        self.preview.setPixmap(_pixmap(img))

    def create(self):
        m = self.mode()
        src = Path(self.path)
        try:
            if m == ci.VECTOR:
                out = src.with_name(src.stem + "_konturer.dxf")
                ci.make_vector(src, out, self.width.value(), self.thr.value() / 100,
                               self.invert.isChecked(), self.smooth.value(),
                               self.simplify.value(), self.min_area.value())
            else:
                out = src.with_name(src.stem + ("_litofan.stl" if m == ci.LITHOPHANE else "_relief.stl"))
                ci.make_relief(src, out, self.width.value(), self.depth.value(), m,
                               self.invert.isChecked(), self.min_t.value(), self.smooth.value(),
                               self.detail.value())
        except (OSError, ValueError) as e:
            self.error.setText(str(e))
            return
        self.result_mode = m
        self.out_path = str(out)
        self.accept()
