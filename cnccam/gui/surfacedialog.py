"""Dialog: planfräsa offerskivan med ett klick (2.5). Se surfacing.py."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout)

from .. import surfacing as sf
from .widgets import dspin, ispin

HELP = ("Så gör du:\n"
        "1. Sätt en planfräs eller ytfräs i spindeln (ju bredare, desto fortare).\n"
        "2. Jogga fräsen till ytans främre vänstra hörn och nolla X och Y där.\n"
        "3. Nolla Z på offerskivans ovansida (gärna på den högsta punkten).\n"
        "4. Kör filen. Dammsug efteråt, och planfräs igen om några fläckar blev kvar.")


def _fmt_time(sec: float) -> str:
    m = int(round(sec / 60))
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{max(m, 1)} min"


class SurfaceDialog(QDialog):
    def __init__(self, machine, tools=(), parent=None):
        super().__init__(parent)
        self.setWindowTitle("Planfräsa offerskivan")
        self.machine = machine
        self.main = parent
        job = sf.default_job(machine, tools)
        lay = QVBoxLayout(self)
        intro = QLabel("Fräser offerskivan (spoilboard) plan, så att den ligger exakt i "
                       "maskinens plan. Då blir djupet lika överallt och genomskärningar "
                       "går igenom på hela skivan.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        f = QFormLayout()
        self.w = dspin(job.width, 5, 3000, 5, 1)
        self.h = dspin(job.height, 5, 3000, 5, 1)
        self.btn_full = QPushButton("Hela arbetsområdet")
        self.btn_full.setToolTip("Så stor yta som går med den här fräsen")
        self.btn_full.clicked.connect(self._full_area)
        size = QHBoxLayout()
        size.addWidget(self.w, 1)
        size.addWidget(QLabel("×"))
        size.addWidget(self.h, 1)
        size.addWidget(self.btn_full)
        f.addRow("Yta (X × Y)", size)
        self.tool_combo = QComboBox()
        self.tool_combo.addItem("Egen diameter", None)
        for t in tools:
            if t.type == "flat":
                self.tool_combo.addItem(t.name, t.diameter)
        self.tool_combo.activated.connect(self._tool_chosen)
        k = self.tool_combo.findData(job.tool_d)
        self.tool_combo.setCurrentIndex(max(k, 0))
        self.d = dspin(job.tool_d, 1, 80, 0.5, 2)
        trow = QHBoxLayout()
        trow.addWidget(self.tool_combo, 1)
        trow.addWidget(self.d)
        f.addRow("Fräs", trow)
        self.depth = dspin(job.depth, 0.05, 5, 0.05, 2)
        self.depth.setToolTip("Hur mycket som fräses bort totalt. 0,2–0,5 mm brukar räcka.")
        f.addRow("Djup totalt", self.depth)
        self.stepdown = dspin(job.stepdown, 0.05, 5, 0.05, 2)
        f.addRow("Djup per varv", self.stepdown)
        self.stepover = dspin(job.stepover * 100, 10, 95, 5, 0, " %")
        self.stepover.setToolTip("Sidsteg i procent av fräsens diameter")
        f.addRow("Sidsteg", self.stepover)
        self.feed = dspin(job.feed, 50, 10000, 50, 0, " mm/min")
        f.addRow("Matning", self.feed)
        self.plunge = dspin(job.plunge, 10, 2000, 10, 0, " mm/min")
        f.addRow("Matning nedåt", self.plunge)
        self.rpm = ispin(job.rpm, 1000, 60000, 500, " varv/min")
        f.addRow("Varvtal", self.rpm)
        self.direction = QComboBox()
        self.direction.addItem("Rader längs X", "x")
        self.direction.addItem("Rader längs Y", "y")
        f.addRow("Riktning", self.direction)
        self.finish = QCheckBox("Ett varv runt kanten sist")
        self.finish.setChecked(True)
        f.addRow("", self.finish)
        lay.addLayout(f)
        self.info = QLabel()
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        how = QLabel(HELP)
        how.setWordWrap(True)
        how.setObjectName("dim")
        lay.addWidget(how)
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_save = QPushButton("Spara G-kod …")
        self.btn_save.clicked.connect(self.save)
        self.btn_send = QPushButton("Skicka till maskinen")
        self.btn_send.clicked.connect(self.send)
        close = QPushButton("Stäng")
        close.clicked.connect(self.reject)
        for b in (self.btn_save, self.btn_send, close):
            btns.addWidget(b)
        lay.addLayout(btns)
        for w in (self.w, self.h, self.d, self.depth, self.stepdown, self.stepover, self.feed,
                  self.plunge, self.rpm):
            w.valueChanged.connect(self._update)
        self.direction.currentIndexChanged.connect(self._update)
        self.finish.toggled.connect(self._update)
        self._update()

    def job(self) -> sf.SurfaceJob:
        return sf.SurfaceJob(width=self.w.value(), height=self.h.value(), depth=self.depth.value(),
                             stepdown=self.stepdown.value(), tool_d=self.d.value(),
                             stepover=self.stepover.value() / 100, feed=self.feed.value(),
                             plunge=self.plunge.value(), rpm=self.rpm.value(),
                             direction=self.direction.currentData() or "x",
                             finish_pass=self.finish.isChecked(),
                             safe_z=float(getattr(self.machine, "safe_z", 5.0)))

    def _tool_chosen(self, i):
        d = self.tool_combo.itemData(i)
        if d:
            self.d.setValue(float(d))

    def _full_area(self):
        d = self.d.value()
        self.w.setValue(max(5.0, int(self.machine.work_x - d - 4)))
        self.h.setValue(max(5.0, int(self.machine.work_y - d - 4)))

    def _update(self, *_):
        job = self.job()
        lines = [f"Beräknad tid: {_fmt_time(sf.surface_seconds(job, self.machine))}"]
        probs = sf.surface_problems(job, self.machine)
        lines += ["⚠ " + p for p in probs]
        if job.tool_d < 10:
            lines.append("Tips: en ytfräs (till exempel 22 mm) gör samma jobb på några minuter.")
        self.info.setText("\n".join(lines))

    def save(self) -> Path | None:
        st = QSettings("CNCCAM", "CNCCAM")
        start = str(Path(st.value("last_dir", str(Path.home()))) / "planfrasning.nc")
        fn, _ = QFileDialog.getSaveFileName(self, "Spara planfräsningen", start,
                                            "G-kod (*.nc *.gcode *.ngc);;Alla filer (*)")
        if not fn:
            return None
        p = Path(fn)
        if not p.suffix:
            p = p.with_suffix(".nc")
        p.write_text(sf.surface_gcode(self.job(), self.machine), encoding="utf-8")
        QMessageBox.information(self, "G-kod sparad", f"Sparad: {p}\n\n{HELP}")
        return p

    def send(self) -> bool:
        if self.main is None or not hasattr(self.main, "send_external_jobs"):
            return False
        ok = self.main.send_external_jobs(sf.surface_job_files(self.job(), self.machine),
                                          "planfrasning")
        if ok:
            self.accept()
        return bool(ok)
