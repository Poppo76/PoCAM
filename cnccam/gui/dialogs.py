"""Dialoger: verktygsbibliotek samt material och maskin."""
from __future__ import annotations

import copy
import uuid

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QGroupBox, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                               QVBoxLayout, QWidget, QMessageBox, QLabel, QScrollArea,
                               QApplication)

from ..project import ORIGIN_XY_NAMES, ORIGIN_Z_NAMES, TOOLCHANGE_NAMES, machine_profiles
from ..materials import MATERIALS
from ..tools import Tool, ToolLibrary, TOOL_TYPE_NAMES, TOOL_MATERIAL_NAMES, VBIT
from .tooldraw import ToolDrawing
from .widgets import dspin, ispin, StepoverEdit
from .theme import col


class ToolLibraryDialog(QDialog):
    """Lägg till, ändra och ta bort fräsar. Ändringar sparas direkt."""

    def __init__(self, library: ToolLibrary, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Verktygsbibliotek")
        self.resize(980, 620)
        self.lib = library
        self._loading = False

        self.list = QListWidget()
        btn_new = QPushButton("Nytt")
        btn_copy = QPushButton("Kopiera")
        btn_del = QPushButton("Ta bort")
        btn_new.clicked.connect(self.new_tool)
        btn_copy.clicked.connect(self.copy_tool)
        btn_del.clicked.connect(self.delete_tool)
        left = QVBoxLayout()
        left.addWidget(self.list)
        row = QHBoxLayout()
        for b in (btn_new, btn_copy, btn_del):
            row.addWidget(b)
        left.addLayout(row)

        self.name = QLineEdit()
        self.type = QComboBox()
        for k, v in TOOL_TYPE_NAMES.items():
            self.type.addItem(v, k)
        self.diameter = dspin(3.175, 0.05, 50, 0.1, 3)
        self.flutes = ispin(2, 1, 8)
        self.rpm = ispin(10000, 0, 60000, 500, " varv/min")
        self.feed = dspin(400, 1, 10000, 10, 0, " mm/min")
        self.plunge = dspin(100, 1, 5000, 10, 0, " mm/min")
        self.stepdown = dspin(0.5, 0.01, 20, 0.05, 2)
        self.stepover = StepoverEdit(40)
        self.angle = dspin(30, 1, 180, 5, 1, " °")
        self.tip = dspin(0.1, 0, 10, 0.05, 2)
        self.shank = dspin(3.175, 0.5, 25, 0.1, 3, " mm")
        self.flute = dspin(12, 0.1, 100, 0.5, 2, " mm")
        self.stickout = dspin(20, 1, 150, 1, 1, " mm")
        self.holder_d = dspin(16, 3, 120, 0.5, 1, " mm")
        self.holder_len = dspin(14, 1, 200, 1, 1, " mm")
        self.tmat = QComboBox()
        for k, v in TOOL_MATERIAL_NAMES.items():
            self.tmat.addItem(v, k)
        self.number = ispin(0, 0, 99)
        self.number.setSpecialValueText("–")
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("t.ex. köpt hos …, för akryl")
        self.diameter.setSuffix(" mm")
        self.tip.setSuffix(" mm")
        self.stepdown.setSuffix(" mm")

        form = QFormLayout()
        form.addRow("Namn", self.name)
        form.addRow("Typ", self.type)
        form.addRow("Material", self.tmat)
        form.addRow("Verktygsnummer", self.number)
        form.addRow("Anteckning", self.notes)
        geo = QGroupBox("Mått")
        gf = QFormLayout(geo)
        gf.addRow("Skärdiameter", self.diameter)
        gf.addRow("Skaftdiameter", self.shank)
        gf.addRow("Skärlängd (höjd på skäret)", self.flute)
        gf.addRow("Utstick (under spännhylsan)", self.stickout)
        gf.addRow("Chuckens diameter", self.holder_d)
        gf.addRow("Chuckens längd", self.holder_len)
        gf.addRow("Antal skär", self.flutes)
        self.vbox = QGroupBox("V-fräs")
        vf = QFormLayout(self.vbox)
        vf.addRow("Spetsvinkel", self.angle)
        vf.addRow("Spetsdiameter", self.tip)
        cut = QGroupBox("Skärdata")
        cf = QFormLayout(cut)
        cf.addRow("Varvtal", self.rpm)
        cf.addRow("Matning", self.feed)
        cf.addRow("Matning nedåt", self.plunge)
        cf.addRow("Skärdjup per varv", self.stepdown)
        cf.addRow("Sidsteg", self.stepover)
        self.flute.setToolTip("Hur lång den skärande delen är. Fräser du djupare än så "
                              "gnider skaftet mot materialet.")
        self.stickout.setToolTip("Hur långt fräsen sticker ut under spännhylsan. Djupare än "
                                 "så kan du inte fräsa utan att hylsan tar i.")
        self.holder_d.setToolTip("Diametern på chucken / spännhylsans mutter (ER11 ca 16 mm, "
                                 "ER16 ca 22 mm). Banorna håller chucken borta från "
                                 "spännjärnen och simuleringen varnar om den tar i materialet.")
        self.holder_len.setToolTip("Hur lång chucken är från utsticket och uppåt. Syns i "
                                   "simuleringen och ritningen av verktyget. Ovanför chucken "
                                   "räknar programmet också med chuckens diameter.")
        right = QVBoxLayout()
        right.addLayout(form)
        right.addWidget(geo)
        right.addWidget(self.vbox)
        right.addWidget(cut)
        hint = QLabel("Tips för 3018 i trä/plast: 3.175 mm planfräs, 10 000 varv, "
                      "300–600 mm/min, 0.5–1 mm skärdjup. I aluminium: 100–200 mm/min, 0.1–0.2 mm.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {col('muted')}")
        right.addWidget(hint)
        right.addStretch()

        self.drawing = ToolDrawing()
        self.warn = QLabel()
        self.warn.setWordWrap(True)
        self.warn.setStyleSheet(f"color: {col('warn')}")
        mid = QVBoxLayout()
        mid.addWidget(self.drawing, 1)
        mid.addWidget(self.warn)
        top = QHBoxLayout()
        top.addLayout(left, 3)
        top.addLayout(mid, 3)
        top.addLayout(right, 4)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.accept)
        main = QVBoxLayout(self)
        main.addLayout(top)
        main.addWidget(buttons)

        for w in (self.diameter, self.rpm, self.feed, self.plunge, self.stepdown, self.stepover,
                  self.angle, self.tip, self.flutes, self.shank, self.flute, self.stickout,
                  self.holder_d, self.holder_len, self.number):
            w.valueChanged.connect(self.store)
        self.name.editingFinished.connect(self.store)
        self.notes.editingFinished.connect(self.store)
        self.tmat.currentIndexChanged.connect(self.store)
        self.type.currentIndexChanged.connect(self.store)
        self.list.currentRowChanged.connect(self.show_tool)
        self.refresh()

    def refresh(self, select: int = 0):
        self.list.blockSignals(True)
        self.list.clear()
        for t in self.lib.tools:
            self.list.addItem(QListWidgetItem(t.name))
        self.list.blockSignals(False)
        if self.lib.tools:
            self.list.setCurrentRow(min(select, len(self.lib.tools) - 1))
            self.show_tool(self.list.currentRow())

    def current(self) -> Tool | None:
        i = self.list.currentRow()
        return self.lib.tools[i] if 0 <= i < len(self.lib.tools) else None

    def show_tool(self, _row):
        t = self.current()
        if t is None:
            return
        self._loading = True
        self.name.setText(t.name)
        self.type.setCurrentIndex(self.type.findData(t.type))
        self.diameter.setValue(t.diameter)
        self.flutes.setValue(t.flutes)
        self.rpm.setValue(t.rpm)
        self.feed.setValue(t.feed)
        self.plunge.setValue(t.plunge)
        self.stepdown.setValue(t.stepdown)
        self.stepover.set_reference(t.cutting_diameter())
        self.stepover.set_value(t.stepover, t.stepover_mm)
        self.angle.setValue(t.angle)
        self.tip.setValue(t.tip)
        self.shank.setValue(t.shank_d())
        self.flute.setValue(t.flute_len())
        self.stickout.setValue(t.stickout_len())
        self.holder_d.setValue(t.holder_dia())
        self.holder_len.setValue(t.holder_len())
        self.tmat.setCurrentIndex(max(0, self.tmat.findData(t.material)))
        self.number.setValue(t.number)
        self.notes.setText(t.notes)
        self.vbox.setVisible(t.type == VBIT)
        self._loading = False
        self._update_drawing()

    def _update_drawing(self):
        t = self.current()
        self.drawing.set_tool(t)
        if t is None:
            return
        msgs = []
        if t.stickout_len() < t.flute_len():
            msgs.append("Utsticket är kortare än skärlängden – en del av skäret sitter i hylsan.")
        if t.holder_dia() < t.shank_d():
            msgs.append("Chucken är smalare än skaftet – stämmer måtten?")
        if t.shank_d() < t.diameter * 0.5:
            msgs.append("Skaftet är mycket smalare än skäret – stämmer måtten?")
        if t.type == VBIT and t.flute_len() + 0.01 < t.cone_height():
            msgs.append(f"Skärlängden är kortare än V-spetsens höjd ({t.cone_height():.1f} mm).")
        self.warn.setText("\n".join(msgs))

    def store(self, *_):
        t = self.current()
        if t is None or self._loading:
            return
        t.name = self.name.text().strip() or t.name
        t.type = self.type.currentData()
        t.diameter = self.diameter.value()
        t.flutes = self.flutes.value()
        t.rpm = self.rpm.value()
        t.feed = self.feed.value()
        t.plunge = self.plunge.value()
        t.stepdown = self.stepdown.value()
        self.stepover.set_reference(t.cutting_diameter())
        t.stepover_mm = self.stepover.mm()
        t.stepover = self.stepover.fraction()
        t.angle = self.angle.value()
        t.tip = self.tip.value()
        t.shank = self.shank.value()
        t.flute_length = self.flute.value()
        t.stickout = self.stickout.value()
        t.holder_d = self.holder_d.value()
        t.holder_length = self.holder_len.value()
        t.material = self.tmat.currentData()
        t.number = self.number.value()
        t.notes = self.notes.text()
        self.vbox.setVisible(t.type == VBIT)
        self._update_drawing()
        self.list.currentItem().setText(t.name)
        self.lib.save()

    def new_tool(self):
        self.lib.add(Tool("Ny fräs"))
        self.refresh(len(self.lib.tools) - 1)

    def copy_tool(self):
        t = self.current()
        if t:
            c = copy.deepcopy(t)
            c.id = uuid.uuid4().hex[:8]
            c.name += " (kopia)"
            self.lib.add(c)
            self.refresh(len(self.lib.tools) - 1)

    def delete_tool(self):
        t = self.current()
        if t and len(self.lib.tools) > 1:
            if QMessageBox.question(self, "Ta bort", f"Ta bort {t.name}?") == QMessageBox.Yes:
                row = self.list.currentRow()
                self.lib.remove(t.id)
                self.refresh(max(0, row - 1))


class OriginPicker(QWidget):
    """Välj nollpunkt X/Y genom att klicka på en av nio punkter på materialet
    (fyra hörn, mitt på de fyra kanterna och mitten). Övre raden = bakre kanten,
    som i 2D-vyn."""

    LAYOUT = (("tl", "t", "tr"), ("l", "c", "r"), ("bl", "b", "br"))

    def __init__(self, value: str = "bl", parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QButtonGroup, QGridLayout, QToolButton
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        box = QWidget()
        box.setObjectName("originBox")
        # Materialet som en ljus träfärgad platta; vald punkt röd som nollpunkten i 2D-vyn
        box.setStyleSheet(
            "#originBox { background: #d9b98a; border: 2px solid #8a6a3a; border-radius: 3px; }"
            "QToolButton { background: #f4ead9; border: 1px solid #8a6a3a; border-radius: 11px; }"
            "QToolButton:hover { background: #ffffff; border: 2px solid #e53935; }"
            "QToolButton:checked { background: #e53935; border: 2px solid #ffffff; }")
        grid = QGridLayout(box)
        grid.setContentsMargins(2, 2, 2, 2)
        grid.setSpacing(14)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for r, row in enumerate(self.LAYOUT):
            for c, key in enumerate(row):
                b = QToolButton()
                b.setCheckable(True)
                b.setFixedSize(22, 22)
                b.setToolTip(ORIGIN_XY_NAMES[key])
                self.group.addButton(b)
                self.buttons[key] = b
                grid.addWidget(b, r, c)
                b.toggled.connect(lambda on, k=key: self._toggled(k, on))
        outer.addWidget(box)
        self.label = QLabel()
        self.label.setWordWrap(True)
        outer.addWidget(self.label, 1)
        self.setValue(value)

    def _toggled(self, key, on):
        if on:
            self.label.setText(ORIGIN_XY_NAMES[key])

    def setValue(self, key: str):
        self.buttons.get(key, self.buttons["bl"]).setChecked(True)

    def currentData(self) -> str:
        for k, b in self.buttons.items():
            if b.isChecked():
                return k
        return "bl"


class StockDialog(QDialog):
    """Materialets storlek, ritningens placering och maskininställningar."""

    def showEvent(self, ev):
        # Rulla hellre än att trycka ihop raderna: med stilmallen kan fälten annars
        # krympa under sin naturliga höjd. Stilen är känd först när fönstret visas.
        c = getattr(self, "_content", None)
        if c is not None:
            c.ensurePolished()
            c.setMinimumHeight(c.sizeHint().height())
        super().showEvent(ev)

    def __init__(self, project, drawing_bounds=None, parent=None, section: str | None = None):
        super().__init__(parent)
        self.setWindowTitle({"material": "Material", "machine": "CNC-fräs"}.get(
            section, "Material och maskin"))
        self.p = project
        self.bounds = drawing_bounds
        s, m = project.stock, project.machine

        self.w = dspin(s.width, 1, 2000, 1, 1)
        self.h = dspin(s.height, 1, 2000, 1, 1)
        self.t = dspin(s.thickness, 0.1, 500, 0.5, 2)
        self.ox = dspin(project.drawing_offset[0], -2000, 2000, 1, 2)
        self.oy = dspin(project.drawing_offset[1], -2000, 2000, 1, 2)
        fit = QPushButton("Materialet efter ritningen")
        fit.setToolTip("Gör materialet lika stort som ritningen plus 5 mm marginal")
        fit.clicked.connect(self.fit_stock)
        center = QPushButton("Centrera ritningen")
        center.setToolTip("Lägg ritningen mitt på materialet")
        center.clicked.connect(self.center_drawing)
        for b in (fit, center):
            b.setEnabled(drawing_bounds is not None)
            b.setMinimumHeight(30)
            # Tydlig text även när knappen är avstängd (annars syns den inte i alla teman)
            b.setStyleSheet("QPushButton:disabled { color: #8a938a; }")
            if drawing_bounds is None:
                b.setToolTip("Öppna en ritning först")

        self.oxy = OriginPicker(s.origin_xy)
        self.odx = dspin(s.origin_dx, -2000, 2000, 1, 2)
        self.ody = dspin(s.origin_dy, -2000, 2000, 1, 2)
        for sp, ax in ((self.odx, "X"), (self.ody, "Y")):
            sp.setSuffix(" mm")
            sp.setToolTip(f"Flytta nollpunkten så här långt i {ax} från den valda punkten. "
                          "Bra om hörnet är skadat eller sitter under ett spännjärn. 0 = ingen.")
        self.oz = QComboBox()
        for k, v in ORIGIN_Z_NAMES.items():
            self.oz.addItem(v, k)
        self.oz.setCurrentIndex(self.oz.findData(s.origin_z))
        self.oxy.setToolTip("Klicka på den punkt på materialet där du nollställer X och Y på maskinen")
        self.oz.setToolTip("Ovansidan är vanligast. Undersidan är bra om materialets "
                           "tjocklek varierar och du nollar mot offerskivan.")

        self.mat = QComboBox()
        self._fill_materials(project.material)
        self.mat.setToolTip("Matning och skärdjup räknas ut automatiskt efter materialet")

        g1 = QGroupBox("Material")
        f1 = QFormLayout(g1)
        mat_row = QHBoxLayout()
        mat_row.addWidget(self.mat, 1)
        mat_lib = QPushButton("Bibliotek …")
        mat_lib.setToolTip("Lägg till, klona och ändra material")
        mat_lib.clicked.connect(self.edit_materials)
        mat_row.addWidget(mat_lib)
        f1.addRow("Material", mat_row)
        f1.addRow("Bredd (X)", self.w)
        f1.addRow("Djup (Y)", self.h)
        f1.addRow("Tjocklek (Z)", self.t)
        f1.addRow("Nollpunkt X/Y", self.oxy)
        odr = QHBoxLayout()
        odr.addWidget(QLabel("X"))
        odr.addWidget(self.odx, 1)
        odr.addWidget(QLabel("Y"))
        odr.addWidget(self.ody, 1)
        f1.addRow("Förskjut nollpunkten", odr)
        f1.addRow("Nollpunkt Z", self.oz)
        f1.addRow("Flytta ritningen X", self.ox)
        f1.addRow("Flytta ritningen Y", self.oy)
        brow = QHBoxLayout()
        brow.addWidget(center)
        brow.addWidget(fit)
        f1.addRow(brow)

        self.safe = dspin(m.safe_z, 0.5, 40, 0.5, 1)
        self.hop = dspin(getattr(m, "hop_z", 2.0), 0.5, 40, 0.5, 1)
        self.hop.setToolTip("Mellan former inom materialet lyfts fräsen bara så här högt. "
                            "Höj den om spännjärn eller skruvar sticker upp ovanför materialet.")
        tip = "Från GRBL ($$). Används för tidsberäkningen och för att begränsa nedmatningen."
        self.rapid = dspin(m.rapid_rate, 50, 20000, 50, 0, " mm/min")
        self.rapid_y = dspin(m.rapid_y, 50, 20000, 50, 0, " mm/min")
        self.rapid_z = dspin(m.rapid_z, 10, 20000, 50, 0, " mm/min")
        self.accel = dspin(m.accel, 5, 5000, 10, 0, " mm/s²")
        self.accel_y = dspin(m.accel_y, 5, 5000, 10, 0, " mm/s²")
        self.accel_z = dspin(m.accel_z, 5, 5000, 10, 0, " mm/s²")
        for wdg in (self.rapid, self.rapid_y, self.rapid_z, self.accel, self.accel_y, self.accel_z):
            wdg.setToolTip(tip)
        self.maxrpm = ispin(m.max_rpm, 100, 60000, 500, " varv/min")
        self.smax = ispin(m.s_max, 1, 100000, 100)
        self.smax.setToolTip("Måste stämma med GRBL $30 (skriv $$ i Candle/UGS för att se det).\n"
                             "Säkrast: samma som maxvarvet. Är $30 lägre begränsar GRBL\n"
                             "S-värdet till fullt varv ändå.")
        self.spin = dspin(m.spinup_seconds, 0, 30, 0.5, 1, " s")
        lash_tip = ("Glapp i skruven/muttern. Runda hål får platta sidor där axeln byter riktning.\n"
                    "Mät: jogga mot en kant med papper (0,01 mm) tills pappret kläms. Jogga sedan\n"
                    "tillbaka 0,01 mm i taget och räkna stegen tills pappret släpper = glappet.\n"
                    "0 = ingen kompensation. Typiskt 0,02–0,15 mm på en 3018.")
        self.lash_x = dspin(getattr(m, "backlash_x", 0.0), 0, 1, 0.01, 2, " mm")
        self.lash_y = dspin(getattr(m, "backlash_y", 0.0), 0, 1, 0.01, 2, " mm")
        self.lash_x.setToolTip(lash_tip)
        self.fa_on = QCheckBox("Anpassa matningen efter ingreppet")
        self.fa_on.setChecked(getattr(m, "feed_adapt", True))
        self.fa_on.setToolTip("Varje bit av banan får egen matning: högre där fräsen bara tar en\n"
                              "smal remsa (spånförtunning), lägre där den plötsligt går i fullt\n"
                              "spår. Programmet mäter ingreppet mot materialet som är kvar.")
        self.fa_boost = dspin(getattr(m, "feed_boost", 1.5), 1.0, 2.5, 0.1, 1, " ×")
        self.fa_boost.setToolTip("Högst så många gånger verktygets matning vid smalt ingrepp.\n"
                                 "1,0 = höj aldrig. 10 % sidsteg behöver 1,67× för rätt spåntjocklek.")
        self.fa_slot = ispin(int(round(getattr(m, "slot_feed", 0.8) * 100)), 50, 100, 5, " %")
        self.fa_slot.setToolTip("Matning i fullt spår mitt i en lättare bana (t.ex. första varvet\n"
                                "i en ficka eller ett inre hörn), i procent av verktygets matning.\n"
                                "100 % = sänk aldrig. Profiler som hela vägen går i fullt spår\n"
                                "sänks inte.")
        self.fa_on.toggled.connect(self.fa_boost.setEnabled)
        self.fa_on.toggled.connect(self.fa_slot.setEnabled)
        self.fa_boost.setEnabled(self.fa_on.isChecked())
        self.fa_slot.setEnabled(self.fa_on.isChecked())
        self.lash_y.setToolTip(lash_tip)
        self.wx = dspin(m.work_x, 10, 2000, 10, 0)
        self.wy = dspin(m.work_y, 10, 2000, 10, 0)
        self.wz = dspin(m.work_z, 5, 500, 5, 0)
        self.prof = QComboBox()
        self._fill_machines(m.profile)
        self.prof.currentIndexChanged.connect(self.load_profile)
        g2 = QGroupBox("Maskin (GRBL)")
        cols = QHBoxLayout(g2)
        f2 = QFormLayout()
        f3 = QFormLayout()          # andra kolumnen: GRBL-värden och arbetsområde
        cols.addLayout(f2, 1)
        cols.addSpacing(16)
        cols.addLayout(f3, 1)
        prof_row = QHBoxLayout()
        prof_row.addWidget(self.prof, 1)
        mach_lib = QPushButton("Bibliotek …")
        mach_lib.setToolTip("Lägg till, klona och ändra maskiner")
        mach_lib.clicked.connect(self.edit_machines)
        prof_row.addWidget(mach_lib)
        mach_save = QPushButton("Spara som ny …")
        mach_save.setToolTip("Spara inställningarna nedan som en egen maskin i biblioteket")
        mach_save.clicked.connect(self.save_machine_as)
        prof_row.addWidget(mach_save)
        f2.addRow("Maskin", prof_row)
        self.tc = QComboBox()
        for k, v in TOOLCHANGE_NAMES.items():
            self.tc.addItem(v, k)
        self.tc.setCurrentIndex(max(0, self.tc.findData(getattr(m, "toolchange", "files"))))
        self.tc.setToolTip("GRBL kan inte byta verktyg själv. En fil per verktyg: byt fräs och "
                           "nollställ Z mellan filerna. Z-probe: en fil som pausar, mäter den nya "
                           "fräsen med touch plate och fortsätter.")
        self.cx = dspin(getattr(m, "change_x", 0.0), -1000, 1000, 5, 1)
        self.cy = dspin(getattr(m, "change_y", 0.0), -1000, 1000, 5, 1)
        self.plate = dspin(getattr(m, "probe_plate", 15.0), 0, 100, 0.1, 2)
        self.plate.setToolTip("Mät din touch plate med skjutmått")
        f2.addRow("Verktygsbyte", self.tc)
        f2.addRow("Bytesplats X (i materialet)", self.cx)
        f2.addRow("Bytesplats Y (i materialet)", self.cy)
        f2.addRow("Touch plate tjocklek", self.plate)

        def tc_changed(*_):
            probe = self.tc.currentData() == "probe"
            for wdg in (self.cx, self.cy, self.plate):
                wdg.setEnabled(self.tc.currentData() != "files")
            self.plate.setEnabled(probe)
        self.tc.currentIndexChanged.connect(tc_changed)
        tc_changed()
        f2.addRow("Säker höjd", self.safe)
        f2.addRow("Lyfthöjd mellan former", self.hop)
        f2.addRow("Spindelns maxvarv", self.maxrpm)
        f2.addRow("GRBL $30 (S för fullt varv)", self.smax)
        f2.addRow("Väntetid efter spindelstart", self.spin)
        f2.addRow("Glapp X", self.lash_x)
        f2.addRow("Glapp Y", self.lash_y)
        f3.addRow("Maxfart X ($110)", self.rapid)
        f3.addRow("Maxfart Y ($111)", self.rapid_y)
        f3.addRow("Maxfart Z ($112)", self.rapid_z)
        f3.addRow("Acceleration X ($120)", self.accel)
        f3.addRow("Acceleration Y ($121)", self.accel_y)
        f3.addRow("Acceleration Z ($122)", self.accel_z)
        f3.addRow("Matning efter ingrepp", self.fa_on)
        f3.addRow("  Högst höjning", self.fa_boost)
        f3.addRow("  I fullt spår", self.fa_slot)
        f3.addRow("Arbetsområde X", self.wx)
        f3.addRow("Arbetsområde Y", self.wy)
        f3.addRow("Arbetsområde Z", self.wz)
        for f in (f1, f2, f3):
            # Normal radhöjd: raderna får aldrig tryckas ihop, hellre en rullist
            f.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            f.setRowWrapPolicy(QFormLayout.DontWrapRows)
            f.setVerticalSpacing(6)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.apply)
        buttons.rejected.connect(self.reject)
        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(0, 0, 6, 0)
        cl.addWidget(g1)
        cl.addWidget(g2)
        # Material och CNC-fräs har var sin knapp i verktygsfältet
        g1.setVisible(section != "machine")
        g2.setVisible(section != "material")
        cl.addStretch(1)
        # Rulla hellre än att trycka ihop raderna (fälten kan krympa under sin
        # naturliga höjd med stilmallen)
        self._content = content
        scroll = QScrollArea()
        scroll.setWidget(content)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        self.scroll = scroll
        lay = QVBoxLayout(self)
        lay.addWidget(scroll, 1)
        lay.addWidget(buttons)
        # Så stor som innehållet, men aldrig större än skärmen (då rullar den)
        content.adjustSize()
        hint = content.sizeHint()
        want_w, want_h = max(hint.width() + 40, 980), hint.height() + 70
        screen = (parent.screen() if parent is not None else None) or \
            QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            want_w = min(want_w, int(avail.width() * 0.95))
            want_h = min(want_h, int(avail.height() * 0.9))
        self.resize(want_w, want_h)

    def fit_stock(self):
        x0, y0, x1, y1 = self.bounds
        self.ox.setValue(5 - x0)
        self.oy.setValue(5 - y0)
        self.w.setValue(x1 - x0 + 10)
        self.h.setValue(y1 - y0 + 10)

    def _fill_materials(self, select):
        self.mat.blockSignals(True)
        self.mat.clear()
        for k, m_ in MATERIALS.items():
            self.mat.addItem(f"{m_.name} – {m_.description}" if m_.description else m_.name, k)
        if self.mat.findData(select) < 0 and select:
            self.mat.addItem(f"{select} (finns inte i biblioteket)", select)
        self.mat.setCurrentIndex(max(0, self.mat.findData(select)))
        self.mat.blockSignals(False)

    def _fill_machines(self, select):
        self.profiles = machine_profiles()
        cur = self.p.machine
        if cur.profile not in self.profiles:
            self.profiles[cur.profile] = copy.deepcopy(cur)   # från ett projekt
        self.prof.blockSignals(True)
        self.prof.clear()
        for k, mp in self.profiles.items():
            self.prof.addItem(mp.name, k)
        self.prof.setCurrentIndex(max(0, self.prof.findData(select)))
        self.prof.blockSignals(False)

    def edit_materials(self):
        from .librarydialogs import MaterialLibraryDialog
        dlg = MaterialLibraryDialog(self.mat.currentData(), self)
        if dlg.exec():
            self._fill_materials(dlg.current_key() or self.mat.currentData())

    def edit_machines(self):
        from .librarydialogs import MachineLibraryDialog
        dlg = MachineLibraryDialog(self.prof.currentData(), self, extra=self.p.machine)
        if dlg.exec():
            self._fill_machines(dlg.current_key() or self.prof.currentData())
            self.load_profile()      # visa den valda maskinens värden

    def load_profile(self):
        mp = self.profiles[self.prof.currentData()]
        self.safe.setValue(mp.safe_z)
        self.hop.setValue(getattr(mp, "hop_z", 2.0))
        self.spin.setValue(mp.spinup_seconds)
        self.lash_x.setValue(getattr(mp, "backlash_x", 0.0))
        self.lash_y.setValue(getattr(mp, "backlash_y", 0.0))
        self.rapid.setValue(mp.rapid_rate)
        self.rapid_y.setValue(mp.rapid_y)
        self.rapid_z.setValue(mp.rapid_z)
        self.accel.setValue(mp.accel)
        self.accel_y.setValue(mp.accel_y)
        self.accel_z.setValue(mp.accel_z)
        self.maxrpm.setValue(mp.max_rpm)
        self.smax.setValue(mp.s_max)
        self.wx.setValue(mp.work_x)
        self.wy.setValue(mp.work_y)
        self.wz.setValue(mp.work_z)
        self.tc.setCurrentIndex(max(0, self.tc.findData(mp.toolchange)))
        self.cx.setValue(mp.change_x)
        self.cy.setValue(mp.change_y)
        self.plate.setValue(mp.probe_plate)
        self.fa_on.setChecked(mp.feed_adapt)
        self.fa_boost.setValue(mp.feed_boost)
        self.fa_slot.setValue(int(round(mp.slot_feed * 100)))

    def center_drawing(self):
        x0, y0, x1, y1 = self.bounds
        self.ox.setValue((self.w.value() - (x1 - x0)) / 2 - x0)
        self.oy.setValue((self.h.value() - (y1 - y0)) / 2 - y0)

    def apply(self):
        s, m = self.p.stock, self.p.machine
        s.width, s.height, s.thickness = self.w.value(), self.h.value(), self.t.value()
        self.material_changed = self.mat.currentData() != self.p.material
        self.p.material = self.mat.currentData()
        s.origin_xy = self.oxy.currentData()
        s.origin_z = self.oz.currentData()
        s.origin_dx, s.origin_dy = self.odx.value(), self.ody.value()
        self.p.drawing_offset = (self.ox.value(), self.oy.value())
        mp = self.profiles[self.prof.currentData()]
        self.machine_changed = mp.profile != m.profile
        self._fields_to_machine(m)
        from PySide6.QtCore import QSettings
        qs = QSettings("CNCCAM", "CNCCAM")
        qs.setValue("backlash_x", m.backlash_x)
        qs.setValue("backlash_y", m.backlash_y)
        self.accept()

    def save_machine_as(self):
        from PySide6.QtWidgets import QInputDialog
        from .. import library as lib
        mp = self.profiles[self.prof.currentData()]
        name, ok = QInputDialog.getText(self, "Spara maskin", "Namn på maskinen:",
                                        text=f"{mp.name} (egen)")
        if not ok or not name.strip():
            return
        m = copy.deepcopy(self.p.machine)
        self._fields_to_machine(m)
        m.name = name.strip()
        m.profile = lib.new_key(m.name, self.profiles)
        user = lib.user_machines()
        user[m.profile] = m
        lib.save_machines(user)
        self._fill_machines(m.profile)

    def _fields_to_machine(self, m):
        """Fälten i dialogen till en maskin (profilens namn och faktorer följer med)."""
        mp = self.profiles[self.prof.currentData()]
        m.name, m.profile = mp.name, mp.profile
        m.feed_factor, m.depth_factor = mp.feed_factor, mp.depth_factor
        m.safe_z = self.safe.value()
        m.hop_z = min(self.hop.value(), m.safe_z)
        m.toolchange = self.tc.currentData()
        m.change_x, m.change_y = self.cx.value(), self.cy.value()
        m.probe_plate = self.plate.value()
        m.accel, m.accel_y, m.accel_z = (self.accel.value(), self.accel_y.value(),
                                         self.accel_z.value())
        m.rapid_rate, m.rapid_y, m.rapid_z = (self.rapid.value(), self.rapid_y.value(),
                                              self.rapid_z.value())
        m.max_rpm = self.maxrpm.value()
        m.s_max = self.smax.value()
        m.spinup_seconds = self.spin.value()
        m.backlash_x, m.backlash_y = self.lash_x.value(), self.lash_y.value()
        m.feed_adapt = self.fa_on.isChecked()
        m.feed_boost = self.fa_boost.value()
        m.slot_feed = self.fa_slot.value() / 100
        m.work_x, m.work_y, m.work_z = self.wx.value(), self.wy.value(), self.wz.value()


class ModelDialog(QDialog):
    """Storlek, djup och vridning för en 3D-modell."""

    def __init__(self, project, model_size, parent=None):
        super().__init__(parent)
        self.setWindowTitle("3D-modell")
        self.p = project
        self.size = model_size            # (x, y, z) i originalstorlek
        pl = project.model_placement
        self.scale = dspin(pl.scale * 100, 1, 10000, 5, 1, " %")
        self.depth = dspin(pl.depth, 0, 200, 0.5, 2)
        self.depth.setSpecialValueText("Modellens egen höjd")
        self.top = dspin(pl.top_offset, 0, max(100.0, project.stock.thickness), 0.1, 2)
        self.top.setToolTip("Hur långt under materialets ovansida modellens topp ligger. "
                            "0 = modellen ligger överst i materialet.")
        self.rx = QComboBox()
        self.rz = QComboBox()
        for d in (0, 90, 180, 270):
            self.rx.addItem(f"{d}°", d)
            self.rz.addItem(f"{d}°", d)
        self.rx.setCurrentIndex(self.rx.findData(pl.rot_x))
        if self.rz.findData(pl.rot_z) < 0:
            # Vriden med Vrid i ritningsfönstret: valfri vinkel
            self.rz.addItem(f"{pl.rot_z:g}°", pl.rot_z)
        self.rz.setCurrentIndex(self.rz.findData(pl.rot_z))
        from ..model3d import UNITS, UNIT_NAMES
        self.unit = QComboBox()
        for u in UNITS:
            self.unit.addItem(UNIT_NAMES[u].capitalize(), u)
        cur = pl.unit if pl.unit in UNITS else "mm"
        self.unit.setCurrentIndex(self.unit.findData(cur))
        self.unit.setToolTip("STL-filer säger inte vilken enhet de har. Är modellen alldeles "
                             "för liten eller stor, välj den enhet den är ritad i.")
        self._unit0 = cur
        self.info = QLabel()
        self.info.setWordWrap(True)
        one = QPushButton("1:1 (som i filen)")
        one.setToolTip("Storlek 100 % och modellens egen höjd: samma mått som i STL-filen")
        one.clicked.connect(self.true_scale)
        fit = QPushButton("Passa in i materialet")
        fit.setToolTip("Gör modellen mindre (lika mycket åt alla håll) så att den får plats "
                       "med 3 mm marginal")
        fit.clicked.connect(self.fit)
        bottom = QPushButton("Lägg på botten")
        bottom.setToolTip("Flytta ner modellen så att dess undersida ligger på materialets "
                          "undersida (Avstånd från ovansidan = tjocklek − modellens höjd)")
        bottom.clicked.connect(self.to_bottom)
        top = QPushButton("Lägg överst")
        top.setToolTip("Modellens topp i jämnhöjd med materialets ovansida (avstånd 0)")
        top.clicked.connect(lambda: self.top.setValue(0))
        if getattr(pl, "rotary", False):
            # Runt om: modellen ligger alltid på stångens mittlinje
            for b in (bottom, top):
                b.setEnabled(False)
                b.setToolTip("Gäller inte Runt om: där ligger modellen på stångens mitt.")
        f = QFormLayout()
        f.addRow("Filens enhet", self.unit)
        f.addRow("Storlek", self.scale)
        f.addRow("Djup (höjd på reliefen)", self.depth)
        f.addRow("Tippa (runt X)", self.rx)
        f.addRow("Vrid (runt Z)", self.rz)
        f.addRow("Avstånd från ovansidan", self.top)
        zrow = QHBoxLayout()
        zrow.addWidget(top)
        zrow.addWidget(bottom)
        f.addRow("Höjdläge", zrow)
        brow = QHBoxLayout()
        brow.addWidget(one)
        brow.addWidget(fit)
        f.addRow(brow)
        f.addRow(self.info)
        for w in (self.scale, self.depth, self.top):
            w.valueChanged.connect(self.update_info)
        for w in (self.rx, self.rz, self.unit):
            w.currentIndexChanged.connect(self.update_info)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.apply)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(f)
        lay.addWidget(buttons)
        self.update_info()

    def _rotated_size(self):
        import numpy as np
        from ..model3d import _rot
        x, y, z = self.size
        box = np.array([[sx, sy, sz] for sx in (0, x) for sy in (0, y) for sz in (0, z)], float)
        box = box @ _rot("x", self.rx.currentData()).T @ _rot("z", self.rz.currentData()).T
        d = box.max(axis=0) - box.min(axis=0)
        return d * self._unit_ratio()

    def _unit_ratio(self) -> float:
        from ..model3d import unit_factor
        return unit_factor(self.unit.currentData()) / unit_factor(self._unit0)

    def true_scale(self):
        self.scale.setValue(100)
        self.depth.setValue(0)

    def _model_height(self) -> float:
        """Modellens höjd (Z) så som den blir med valen i dialogen."""
        d = self._rotated_size() * self.scale.value() / 100
        return self.depth.value() or float(d[2])

    def to_bottom(self):
        """Modellens undersida på materialets undersida."""
        self.top.setValue(max(0.0, self.p.stock.thickness - self._model_height()))

    def update_info(self):
        d = self._rotated_size() * self.scale.value() / 100
        z = self.depth.value() or d[2]
        s = self.p.stock
        txt = f"Modellen blir {d[0]:.1f} × {d[1]:.1f} mm och {z:.1f} mm djup."
        if not getattr(self.p.model_placement, "rotary", False):
            under = s.thickness - self.top.value() - z
            if abs(under) < 0.01:
                txt += "\nModellen ligger på materialets botten."
            elif under > 0:
                txt += f"\n{under:.1f} mm material blir kvar under modellen."
        if abs(self.scale.value() - 100) < 1e-9 and not self.depth.value():
            txt += " ✓ 1:1"
        elif self.depth.value():
            txt += " (höjden är ändrad: modellen är inte i sina riktiga proportioner)"
        if d[0] > s.width or d[1] > s.height:
            txt += "\n⚠ Den är större än materialet."
        if z > s.thickness:
            txt += "\n⚠ Den är djupare än materialet är tjockt."
        elif self.top.value() + z > s.thickness + 0.01:
            txt += "\n⚠ Modellen går ner under materialets botten (minska avståndet)."
        self.info.setText(txt)

    def fit(self):
        d = self._rotated_size()
        s = self.p.stock
        k = min((s.width - 6) / max(d[0], 1e-6), (s.height - 6) / max(d[1], 1e-6))
        # Lika mycket åt alla håll: höjden plattas inte till (varningen visar
        # om den är högre än materialet är tjockt)
        self.scale.setValue(max(1.0, k * 100))
        self.depth.setValue(0)

    def chosen_unit(self) -> str:
        return self.unit.currentData()

    def apply(self):
        pl = self.p.model_placement
        pl.scale = self.scale.value() / 100
        pl.depth = self.depth.value()
        pl.top_offset = self.top.value()
        pl.rot_x = self.rx.currentData()
        pl.rot_z = self.rz.currentData()
        self.accept()
