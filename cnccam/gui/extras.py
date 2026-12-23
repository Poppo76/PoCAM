"""Dialoger för tvåsidig fräsning och höjdkarta med sond."""
from __future__ import annotations

import math
import copy
from pathlib import Path

import numpy as np

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QVBoxLayout)

from .. import probe as pr
from ..model3d import model_size
from .widgets import dspin
from .theme import col


def _info(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setStyleSheet(f"color: {col('muted')}")
    return lab


class TwoSidedDialog(QDialog):
    """Slå på tvåsidig fräsning och ställ in styrhålen."""

    def __init__(self, project, bounds=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Tvåsidig fräsning")
        self.setMinimumWidth(520)
        self.p = project
        self.bounds = bounds          # det som ligger på materialet (x0, y0, x1, y1) eller None
        self.fitted = False           # Anpassa trycktes: lägg allt mitt på materialet
        lay = QVBoxLayout(self)
        lay.addWidget(_info(
            "<b>Så gör du</b><ol>"
            "<li>Ge materialet en kant runt delen (minst styrhålets avstånd + halva "
            "diametern) och skruva fast det på en offerskiva.</li>"
            "<li>Välj <b>Sida 2</b> på de bearbetningar som ska fräsas från undersidan. "
            "Rita formerna som de syns ovanifrån, programmet speglar dem.</li>"
            "<li>Kör filen för <b>sida 1</b>. Den börjar med två styrhål rakt igenom "
            "materialet och ner i offerskivan.</li>"
            "<li>Lossa materialet, stick stift (t.ex. borrar eller pinnar med samma "
            "diameter) i hålen i offerskivan och vänd materialet över stiften enligt "
            "vändaxeln nedan.</li>"
            "<li>Nollställ <b>bara Z</b> på den nya ovansidan (X och Y ska vara kvar) och "
            "kör filen för <b>sida 2</b>.</li></ol>"))
        self.on = QCheckBox("Tvåsidig fräsning")
        self.on.setChecked(project.two_sided)
        lay.addWidget(self.on)
        if getattr(project.model_placement, "rotary", False):
            lay.addWidget(_info("Runt om är påslaget. Det stängs av när du slår på tvåsidig "
                                "fräsning (bara det ena går åt gången)."))
        gs = QGroupBox("Materialet")
        fs = QFormLayout(gs)
        s = project.stock
        self.length = dspin(s.width, 1, 2000, 1, 1)
        self.width = dspin(s.height, 1, 2000, 1, 1)
        self.thick = dspin(s.thickness, 0.1, 200, 0.5, 2)
        fs.addRow("Längd (X)", self.length)
        fs.addRow("Bredd (Y)", self.width)
        fs.addRow("Tjocklek (Z)", self.thick)
        self.fit = QPushButton("Anpassa materialet efter ritningen")
        self.fit.setToolTip("Längd och bredd = det som ska fräsas + plats för styrhålen på två "
                            "kanter och 5 mm på de andra. Allt läggs sedan mitt på materialet.")
        self.fit.setEnabled(bounds is not None)
        if bounds is None:
            self.fit.setToolTip("Öppna en ritning eller lägg till en text först.")
        self.fit.clicked.connect(self._fit)
        fs.addRow(self.fit)
        self.size_info = _info("")
        fs.addRow(self.size_info)
        lay.addWidget(gs)
        g = QGroupBox("Styrhål")
        f = QFormLayout(g)
        self.axis = QComboBox()
        self.axis.addItem("Höger-vänster (vänd runt Y-axeln)", "y")
        self.axis.addItem("Upp-ner (vänd runt X-axeln)", "x")
        self.axis.setCurrentIndex(max(0, self.axis.findData(project.flip_axis)))
        self.d = dspin(project.dowel_d, 1, 20, 0.5, 2)
        self.margin = dspin(project.dowel_margin, 1, 100, 0.5, 1)
        self.extra = dspin(project.dowel_extra, 0, 20, 0.5, 1)
        f.addRow("Vänd materialet", self.axis)
        f.addRow("Stiftens diameter", self.d)
        f.addRow("Avstånd från kanten", self.margin)
        f.addRow("Djup i offerskivan", self.extra)
        f.addRow(_info("Höger-vänster: hålen sitter vid vänster och höger kant, på mitten. "
                       "Upp-ner: vid nedre och övre kant. Vänd alltid runt samma axel, "
                       "annars blir sida 2 spegelvänd. Hålen borras med den minsta "
                       "planfräsen som används, med spiral om hålet är större än fräsen."))
        lay.addWidget(g)
        for w in (self.axis,):
            w.currentIndexChanged.connect(self._update_info)
        for w in (self.d, self.margin, self.length, self.width):
            w.valueChanged.connect(self._update_info)
        self._update_info()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.apply)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _settings(self):
        """Projektets inställningar med dialogens värden (för beräkningarna)."""
        from dataclasses import replace
        p = self.p
        q = copy.copy(p)
        q.flip_axis = self.axis.currentData()
        q.dowel_d, q.dowel_margin = self.d.value(), self.margin.value()
        q.stock = replace(p.stock, width=self.length.value(), height=self.width.value(),
                          thickness=self.thick.value())
        return q

    def _update_info(self, *_):
        if self.bounds is None:
            self.size_info.setText("")
            return
        x0, y0, x1, y1 = self.bounds
        from ..toolpath import two_sided_fit
        q = self._settings()
        need = two_sided_fit(self.bounds, q)
        text = f"Det som ska fräsas är {x1 - x0:.1f} × {y1 - y0:.1f} mm."
        if q.stock.width < need[0] - 1e-6 or q.stock.height < need[1] - 1e-6:
            text += (f" ⚠ Materialet behöver vara minst {need[0]:.0f} × {need[1]:.0f} mm "
                     "för att styrhålen ska få plats. Tryck Anpassa.")
        self.size_info.setText(text)

    def _fit(self):
        from ..toolpath import two_sided_fit
        w, h = two_sided_fit(self.bounds, self._settings())
        self.length.setValue(w)
        self.width.setValue(h)
        self.fitted = True

    def apply(self):
        p = self.p
        p.two_sided = self.on.isChecked()
        p.flip_axis = self.axis.currentData()
        p.dowel_d = self.d.value()
        p.dowel_margin = self.margin.value()
        p.dowel_extra = self.extra.value()
        p.stock.width, p.stock.height = self.length.value(), self.width.value()
        p.stock.thickness = self.thick.value()
        pl = p.model_placement
        if p.two_sided and getattr(pl, "rotary", False):
            # Bara det ena åt gången: tvåsidig stänger av Runt om
            pl.rotary = False
            pl.side = 0
        self.accept()


class RotaryDialog(QDialog):
    """Runt om (3+1): stången vrids för hand ett kvarts varv mellan sidorna."""

    def __init__(self, project, size, parent=None, model=None):
        super().__init__(parent)
        self.setWindowTitle("Runt om")
        self.setMinimumWidth(560)
        self.p = project
        pl = project.model_placement
        lay = QVBoxLayout(self)
        lay.addWidget(_info(
            "Fräs en 3D-modell från alla fyra sidor av en <b>stång</b> (fyrkantig eller "
            "rektangulär). Det är inte "
            "en äkta 4:e axel: du vrider stången för hand mellan sidorna.<ol>"
            "<li>Stången ligger längs X. Modellen läggs på stångens mittlinje, med lite "
            "kvar i båda ändarna som håller fast delen.</li>"
            "<li>Spänn fast stången med ändarna (t.ex. i ett skruvstycke eller mellan två "
            "klossar) och ha ett <b>anslag</b> mot ena änden, så att den hamnar på samma "
            "ställe varje gång.</li>"
            "<li>Varje sida fräser ner till strax under stångens mitt. Mellan sidorna pausar "
            "Skicka: vrid stången ett kvarts varv <b>mot dig</b> och nolla X mot änden, Y mot "
            "framkanten och Z med plattan.</li>"
            "<li>Till sist sitter delen kvar i ändarna; såga loss den och putsa.</li></ol>"))
        self.on = QCheckBox("Fräs runt om")
        self.on.setChecked(pl.rotary)
        lay.addWidget(self.on)
        if project.two_sided:
            lay.addWidget(_info("Tvåsidig fräsning är påslagen. Den stängs av när du slår på "
                                "Runt om (bara det ena går åt gången)."))
        g = QGroupBox("Inställningar")
        f = QFormLayout(g)
        self.sides = QComboBox()
        self.sides.addItem("4 sidor (runt om)", 4)
        self.sides.addItem("2 sidor (ovan och under)", 2)
        self.sides.setCurrentIndex(max(0, self.sides.findData(pl.sides)))
        self.overlap = dspin(pl.overlap, 0, 5, 0.1, 2)
        self.overlap.setToolTip("Hur långt under stångens mitt varje sida fräser, så att "
                                "sidorna möts utan en kant.")
        s = project.stock
        sx, sy, sz = size
        self.bar_y = dspin(s.height, 1, 200, 0.5, 1)
        self.bar_y.setToolTip("Stångens bredd från framkant till bakkant (Y) när vy 1 ligger "
                              "uppåt. I vy 2 och 4 byter bredd och höjd plats.")
        self.bar_z = dspin(s.thickness, 1, 200, 0.5, 1)
        self.bar_z.setToolTip("Stångens höjd (Z) när vy 1 ligger uppåt.")
        self.length = dspin(s.width, 1, 1000, 1, 1)
        self.tab = dspin(pl.tab, 0, 20, 0.5, 1)
        self.tab.setToolTip("Fyrkantiga pinnar (sidans mått) som håller delen kvar i "
                            "ändarna tills alla sidor är frästa. Sågas av och putsas efteråt.")
        self.view = QComboBox()
        for n in range(4):
            self.view.addItem(f"Vy {n + 1}", n)
        self.view.setCurrentIndex(pl.side % 4)
        # Modellens vridning (X, Y, Z i grader). Hållarna sitter i stångens ändar,
        # så modellens längsta sida ska normalt gå längs stången (X): annars
        # hamnar hållarna på en hög figurs sidor i stället för i topp och botten.
        from ..model3d import angles_xyz, orientation
        self.model = None if model is None else np.asarray(model, float).reshape(-1, 3)
        self.size0 = (sx, sy, sz)
        self.angles0 = angles_xyz(orientation(pl))
        self.rx, self.ry, self.rz = (dspin(v, -360, 360, 90, 1) for v in self.angles0)
        for w, ax in ((self.rx, "X"), (self.ry, "Y"), (self.rz, "Z")):
            w.setSuffix(" °")
            w.setToolTip(f"Vrid modellen runt {ax}-axeln (stången ligger längs X). "
                         "Pilarna tar 90° åt gången, men du kan skriva vilken vinkel som helst.")
        rot = QHBoxLayout()
        for lbl, w in (("X", self.rx), ("Y", self.ry), ("Z", self.rz)):
            rot.addWidget(QLabel(lbl))
            rot.addWidget(w, 1)
        self.longest = QPushButton("Längsta sidan längs stången")
        self.longest.setToolTip("Vrid modellen så att dess längsta sida går längs stången. "
                                "För en hög figur: hållarna hamnar i dess topp och botten.")
        self.longest.clicked.connect(self._longest_along_bar)
        self.rot_info = _info("")
        f.addRow("Sidor", self.sides)
        f.addRow("Vrid modellen", rot)
        f.addRow(self.longest)
        f.addRow(self.rot_info)
        f.addRow("Stångens längd (X)", self.length)
        f.addRow("Stångens bredd (Y)", self.bar_y)
        f.addRow("Stångens höjd (Z)", self.bar_z)
        f.addRow("Överlapp förbi mitten", self.overlap)
        f.addRow("Hållpinne i ändarna", self.tab)
        self.tab_at = QComboBox()
        self.tab_at.addItem("Längs stångens mittlinje", "center")
        self.tab_at.addItem("Från modellens högsta och lägsta punkt", "ends")
        self.tab_at.setCurrentIndex(max(0, self.tab_at.findData(getattr(pl, "tab_at", "center"))))
        self.tab_at.setToolTip("Mittlinjen: en pinne genom stångens mitt.\nHögsta och lägsta "
                               "punkt: en pinne i varje ände, från där modellen sticker ut "
                               "längst (t.ex. öronen) rakt ut till stångens ände. Då blir det "
                               "minst att putsa.")
        f.addRow("Pinnarna sitter", self.tab_at)
        f.addRow("Visa i 2D/3D/Simulera", self.view)
        self.size_info = _info("")
        f.addRow(self.size_info)
        fit = QPushButton("Anpassa stången efter modellen")
        fit.setToolTip("Bredd och höjd = modellen + 2 mm, längd = modellen + 20 mm.")
        fit.clicked.connect(self._fit)
        f.addRow(fit)
        lay.addWidget(g)
        for w in (self.rx, self.ry, self.rz):
            w.valueChanged.connect(self._update_size_info)
        if not pl.rotary and self.model is not None:
            # Slås Runt om på: lägg längsta sidan längs stången från början
            self._longest_along_bar()
        self._update_size_info()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.apply)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _R(self):
        from ..model3d import rotation_xyz
        return rotation_xyz(self.rx.value(), self.ry.value(), self.rz.value())

    def _rotated(self) -> bool:
        return any(abs(w.value() - v) > 1e-6
                   for w, v in zip((self.rx, self.ry, self.rz), self.angles0))

    def _model_mm(self):
        """Modellens mått (X längs stången, Y, Z) med dialogens vridning och skala."""
        k = self.p.model_placement.scale
        if self.model is not None:
            size = model_size(self.model @ self._R().T)
        else:
            size = self.size0
        return tuple(v * k for v in size)

    def _update_size_info(self, *_):
        mx, my, mz = self._model_mm()
        self.size_info.setText(
            f"Modellen blir {mx:.1f} mm lång (X) och {my:.1f} × {mz:.1f} mm i tvärsnitt "
            "(Y × Z). Ta en stång som är några mm grövre och minst 2 × fräsdiametern + "
            "10 mm längre.")
        if mx + 1e-6 >= max(my, mz):
            self.rot_info.setText("Hållarna sitter i modellens två ändar längs X.")
        else:
            self.rot_info.setText("⚠ Modellen är längre på tvären än längs stången: hållarna "
                                  "hamnar på dess sidor. Tryck <b>Längsta sidan längs "
                                  "stången</b> eller vrid den.")

    def _longest_along_bar(self):
        from ..model3d import BAR_AXIS, angles_xyz, longest_axis, rotation_xyz
        if self.model is None:
            return
        R = self._R()
        axis = longest_axis(model_size(self.model @ R.T))
        if axis == "x":
            return
        for w, v in zip((self.rx, self.ry, self.rz), angles_xyz(BAR_AXIS[axis] @ R)):
            w.blockSignals(True)
            w.setValue(v)
            w.blockSignals(False)
        self._update_size_info()
        self._fit()

    def _fit(self):
        mx, my, mz = self._model_mm()
        self.length.setValue(math.ceil(mx + 20))
        self.bar_y.setValue(math.ceil(my + 2))
        self.bar_z.setValue(math.ceil(mz + 2))

    def apply(self):
        p = self.p
        pl = p.model_placement
        pl.rotary = self.on.isChecked()
        if self._rotated():
            from ..model3d import set_rotation
            set_rotation(pl, self.rx.value(), self.ry.value(), self.rz.value())
        pl.sides = self.sides.currentData()
        pl.overlap = self.overlap.value()
        pl.tab = self.tab.value()
        pl.tab_at = self.tab_at.currentData()
        if pl.rotary:
            p.two_sided = False           # bara det ena åt gången
            from ..model3d import rotary_sides
            sides = rotary_sides(pl)
            k = self.view.currentData()
            pl.side = k if k in sides else sides[0]
            pl.depth = 0.0                 # modellen ska ha sina riktiga proportioner
            pl.x = pl.y = None
            p.stock.height, p.stock.thickness = self.bar_y.value(), self.bar_z.value()
            p.stock.width = self.length.value()
            p.stock.origin_xy, p.stock.origin_z = "bl", "top"
        else:
            pl.side = 0
        self.accept()


class ProbeDialog(QDialog):
    """Höjdkarta: skriv mätfilen, läs in resultatet och slå på kompensationen."""

    def __init__(self, project, toolpaths, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Höjdkarta med sond")
        self.resize(640, 640)
        self.p = project
        self.toolpaths = toolpaths
        lay = QVBoxLayout(self)
        lay.addWidget(_info(
            "För kretskort och fin gravyr: maskinen känner på ytan i ett rutnät och "
            "G-koden följer sedan ytan, så att djupet blir lika överallt.<ol>"
            "<li>Sätt klämman på fräsen. Lägg den andra kabeln (eller touch plate-"
            "kabeln) på kopparytan, eller på en aluminiumfolie på materialet.</li>"
            "<li>Kör fräsen till nollpunkten i X och Y, och ungefär 5–10 mm över ytan.</li>"
            "<li>Spara och kör <b>mätfilen</b>. Den nollställer Z vid första punkten.</li>"
            "<li>Kopiera loggen från Candle/UGS (raderna med <b>PRB</b>) och klistra in "
            "nedan. Tryck <b>Läs in</b>.</li>"
            "<li>Spara G-koden och kör den <b>utan att nollställa Z igen</b>.</li></ol>"))
        g = QGroupBox("1. Mätfil")
        f = QFormLayout(g)
        self.spacing = dspin(10, 2, 100, 1, 1)
        self.plate = dspin(0, 0, 50, 0.1, 2)
        self.plate.setToolTip("0 när klämman sitter direkt på kopparytan eller folien. "
                              "Mäter du ovanpå touch plate: plattans tjocklek.")
        self.search = dspin(2, 0.5, 10, 0.5, 1)
        self.search.setToolTip("Hur långt under förväntad yta sonden letar innan den ger upp.")
        self.area_label = QLabel()
        f.addRow("Område", self.area_label)
        f.addRow("Avstånd mellan punkter", self.spacing)
        f.addRow("Kontakt ovanpå platta", self.plate)
        f.addRow("Sök så här långt ner", self.search)
        btn_save = QPushButton("Spara mätfil …")
        btn_save.clicked.connect(self.save_probe)
        f.addRow(btn_save)
        self.spacing.valueChanged.connect(self._update_area)
        lay.addWidget(g)

        g2 = QGroupBox("2. Mätresultat")
        v = QVBoxLayout(g2)
        self.log = QPlainTextEdit()
        self.log.setPlaceholderText("Klistra in loggen här, t.ex.\n[PRB:-120.000,-80.000,-31.234:1]\n…")
        v.addWidget(self.log)
        row = QHBoxLayout()
        b_file = QPushButton("Öppna loggfil …")
        b_file.clicked.connect(self.open_log)
        b_read = QPushButton("Läs in")
        b_read.clicked.connect(self.read_log)
        b_clear = QPushButton("Ta bort mätningen")
        b_clear.clicked.connect(self.clear_map)
        row.addWidget(b_file)
        row.addWidget(b_read)
        row.addStretch(1)
        row.addWidget(b_clear)
        v.addLayout(row)
        self.status = QLabel()
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.use = QCheckBox("Kompensera Z i G-koden med höjdkartan")
        self.use.setChecked(project.probe_apply)
        v.addWidget(self.use)
        lay.addWidget(g2)
        bb = QDialogButtonBox(QDialogButtonBox.Ok)
        bb.accepted.connect(self.done_ok)
        lay.addWidget(bb)
        self.grid = dict(project.probe_map) if project.probe_map else None
        self._update_area()
        self._show_status()

    def _area(self):
        return pr.probe_area(self.toolpaths, self.p.stock)

    def _update_area(self, *_):
        x0, y0, x1, y1 = self._area()
        g = pr.make_grid(x0, y0, x1, y1, self.spacing.value())
        self.area_label.setText(f"X {x0:.1f}–{x1:.1f}, Y {y0:.1f}–{y1:.1f} mm  "
                                f"({g['nx']} × {g['ny']} = {g['nx'] * g['ny']} punkter)")

    def _show_status(self):
        if self.grid and self.grid.get("z") is not None:
            self.status.setText("✔ Höjdkarta inläst: " + pr.summary(self.grid))
            self.status.setStyleSheet(f"color: {col('ok')}")
        elif self.grid:
            self.status.setText("Mätfilen är sparad. Kör den och klistra in loggen.")
            self.status.setStyleSheet(f"color: {col('muted')}")
        else:
            self.status.setText("Ingen mätning ännu.")
            self.status.setStyleSheet(f"color: {col('muted')}")

    def save_probe(self):
        x0, y0, x1, y1 = self._area()
        grid = pr.make_grid(x0, y0, x1, y1, self.spacing.value())
        fn, _ = QFileDialog.getSaveFileName(self, "Spara mätfil", str(Path.home() / "hojdkarta.nc"),
                                            "G-kod (*.nc *.gcode);;Alla filer (*)")
        if not fn:
            return
        Path(fn).write_text(pr.probe_gcode(grid, self.p, self.plate.value(), self.search.value()),
                            encoding="utf-8")
        self.grid = grid
        self.p.probe_map = grid
        self._show_status()

    def open_log(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Öppna logg", str(Path.home()),
                                            "Text (*.txt *.log);;Alla filer (*)")
        if fn:
            self.log.setPlainText(Path(fn).read_text(encoding="utf-8", errors="replace"))
            self.read_log()

    def read_log(self):
        if not self.grid:
            QMessageBox.information(self, "Ingen mätfil", "Spara och kör mätfilen först.")
            return
        try:
            self.grid = pr.apply_log({**self.grid, "z": None}, self.log.toPlainText())
        except ValueError as e:
            QMessageBox.warning(self, "Kunde inte läsa loggen", str(e))
            return
        self.p.probe_map = self.grid
        self._show_status()

    def clear_map(self):
        self.grid = None
        self.p.probe_map = None
        self._show_status()

    def done_ok(self):
        self.p.probe_apply = self.use.isChecked()
        self.accept()
