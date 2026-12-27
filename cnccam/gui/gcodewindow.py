"""Öppna färdig G-kod (från POcam eller ett annat CAM-program): visa den,
simulera den och skicka den till maskinen."""
from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QMessageBox, QPushButton, QSplitter,
                               QVBoxLayout, QWidget, QScrollArea)

from ..gcodeimport import grbl_parts, parse
from ..i18n import tr
from ..project import PROFILE, Operation, Stock
from ..toolpath import RAPID, Move, Toolpath
from ..tools import Tool
from .simview import SimulationView
from .widgets import dspin

MARGIN = 2.0          # mm material runt banorna i simuleringen


def _fmt_time(sec: float) -> str:
    sec = int(round(sec))
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    return f"{h} h {m} min" if h else f"{m} min {s} s"


def guess_stock(parsed, z_bottom: bool | None = None):
    """Material och förskjutning för simuleringen: (Stock, dx, dy, dz, z_bottom).

    Programmets koordinater: materialets nedre vänstra hörn = (0, 0), ovansidan
    Z = 0. Filens nollpunkt är okänd, så materialet läggs runt banorna."""
    b = parsed.bounds() or parsed.bounds(feed_only=False) or (0, 0, -1, 10, 10, 0)
    x0, y0, z0, x1, y1, z1 = b
    if z_bottom is None:
        # Nollan på undersidan om inget skär under Z 0 och något skär över
        z_bottom = z0 >= -0.05 and z1 > 0.5
    if z_bottom:
        thick = max(1.0, math.ceil(z1 * 2) / 2)
        dz = -thick
    else:
        thick = max(1.0, math.ceil(-z0 * 2) / 2 + 1.0)
        dz = 0.0
    st = Stock(width=round(x1 - x0 + 2 * MARGIN, 2), height=round(y1 - y0 + 2 * MARGIN, 2),
               thickness=thick)
    return st, MARGIN - x0, MARGIN - y0, dz, z_bottom


class GcodeWindow(QDialog):
    def __init__(self, main, path: str, text: str | None = None):
        super().__init__(main)
        self.main = main
        self.path = Path(path)
        self.text = text if text is not None else self.path.read_text(encoding="utf-8",
                                                                      errors="replace")
        self.parsed = parse(self.text)
        self.parts, self.notes = grbl_parts(self.text)
        self.setWindowTitle(f"G-kod: {self.path.name}")
        self.resize(1150, 720)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)

        root = QHBoxLayout(self)
        split = QSplitter()
        root.addWidget(split)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 6, 0)
        scroll = QScrollArea()
        scroll.setWidget(left)
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(320)
        split.addWidget(scroll)
        self.sim = SimulationView()
        split.addWidget(self.sim)
        split.setStretchFactor(1, 1)

        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lv.addWidget(self.info)

        # Verktyg: filen säger bara T-nummer, simuleringen behöver formen
        g = QGroupBox("Verktyg i filen")
        f = QFormLayout(g)
        self.tool_combos: dict[int, QComboBox] = {}
        lib = main.library.tools
        for n in self.parsed.tool_numbers():
            cb = QComboBox()
            for t in lib:
                cb.addItem(t.name, t.id)
            cb.setCurrentIndex(self._guess_tool(n))
            cb.currentIndexChanged.connect(self._resimulate)
            f.addRow(f"T{n}" if n else "Fräs", cb)
            self.tool_combos[n] = cb
        lv.addWidget(g)

        # Material: var filens nollpunkt ligger
        g = QGroupBox("Material i simuleringen")
        f = QFormLayout(g)
        self.z0 = QComboBox()
        self.z0.addItem("Ovansidan", False)
        self.z0.addItem("Undersidan (offerskivan)", True)
        st, *_rest, zb = guess_stock(self.parsed)
        self.z0.setCurrentIndex(1 if zb else 0)
        self.thick = dspin(st.thickness, 0.5, 200, 0.5, 1)
        self.z0.currentIndexChanged.connect(self._z0_changed)
        self.thick.valueChanged.connect(self._resimulate)
        f.addRow("Z0 i filen är", self.z0)
        f.addRow("Tjocklek", self.thick)
        hint = QLabel("Materialet läggs runt banorna med 2 mm kant. X0 Y0 är där "
                      "filen har sin nollpunkt.")
        hint.setWordWrap(True)
        f.addRow(hint)
        lv.addWidget(g)

        self.warn = QLabel()
        self.warn.setWordWrap(True)
        lv.addWidget(self.warn)
        lv.addStretch(1)

        self.b_send = QPushButton("Skicka till maskinen …")
        self.b_send.setObjectName("exportbtn")
        self.b_send.setMinimumHeight(36)
        self.b_send.setToolTip("Öppna Skicka med den här filen som jobb")
        self.b_send.clicked.connect(self.send)
        b_save = QPushButton("Spara för GRBL …")
        b_save.setToolTip("Spara filen omgjord för GRBL (borrcykler som rörelser, "
                          "en fil per verktyg)")
        b_save.clicked.connect(self.save_grbl)
        b_close = QPushButton("Stäng")
        b_close.clicked.connect(self.close)
        lv.addWidget(self.b_send)
        lv.addWidget(b_save)
        lv.addWidget(b_close)

        self._resimulate()

    # ------------------------------------------------------------ verktyg
    def _guess_tool(self, n: int) -> int:
        lib = self.main.library.tools
        if not lib:
            return -1
        d = self.parsed.tool_dia.get(n)
        if d:
            best = min(range(len(lib)), key=lambda i: (abs(lib[i].diameter - d),
                                                        lib[i].type != "flat"))
            return best
        for i, t in enumerate(lib):
            if t.type == "flat":
                return i
        return 0

    def tool_for(self, n: int) -> Tool:
        cb = self.tool_combos.get(n)
        lib = self.main.library.tools
        if cb is not None and 0 <= cb.currentIndex() < len(lib):
            return lib[cb.currentIndex()]
        return lib[0] if lib else Tool("3,175 mm planfräs")

    # ------------------------------------------------------------ simulering
    def _z0_changed(self, *_):
        st, *_r = guess_stock(self.parsed, self.z0.currentData())
        self.thick.blockSignals(True)
        self.thick.setValue(st.thickness)
        self.thick.blockSignals(False)
        self._resimulate()

    def toolpaths(self):
        """Banorna i programmets koordinater, ett per verktyg, och materialet."""
        zb = bool(self.z0.currentData())
        st, dx, dy, _dz, _ = guess_stock(self.parsed, zb)
        st.thickness = self.thick.value()
        dz = -st.thickness if zb else 0.0
        tps = []
        for k, run in enumerate(self.parsed.runs, 1):
            if not run.moves:
                continue
            tool = self.tool_for(run.tool_no)
            op = Operation(kind=PROFILE, tool_id=tool.id,
                           name=(f"T{run.tool_no}" if run.tool_no else self.path.name))
            moves = [Move(m.kind, m.x + dx, m.y + dy, m.z + dz, m.f) for m in run.moves]
            # Från säker höjd ovanför första punkten
            first = moves[0]
            moves.insert(0, Move(RAPID, first.x, first.y, max(first.z, 5.0)))
            tps.append(Toolpath(op, tool, int(run.rpm or tool.rpm), moves))
        return st, tps

    def _resimulate(self, *_):
        st, tps = self.toolpaths()
        m = self.main.project.machine
        secs = sum(tp.estimate_seconds(m.rapid_rate, m.accel, m.limits()) for tp in tps)
        b = self.parsed.bounds()
        lines = [f"<b>{self.path.name}</b>", f"{self.parsed.lines} rader G-kod"]
        # (Varje rad översätts för sig: tr() nedan)
        if b:
            lines.append(f"Banorna: X {b[0]:.1f} till {b[3]:.1f}, Y {b[1]:.1f} till {b[4]:.1f}, "
                         f"djupast Z {b[2]:.2f} mm")
            lines.append(f"Storlek {b[3] - b[0]:.1f} × {b[4] - b[1]:.1f} mm")
        if self.parsed.inch:
            lines.append("Filen är i tum (G20). Allt visas i mm.")
        lines.append(tr("Beräknad körtid: cirka {0}").replace("{0}", tr(_fmt_time(secs))))
        if len(self.parts) > 1:
            lines.append(f"{len(self.parts)} verktyg: skickas som {len(self.parts)} jobb, "
                         "med verktygsbyte och Z-mätning emellan.")
        mx, my = m.work_x, m.work_y
        if b and (b[3] - b[0] > mx or b[4] - b[1] > my):
            lines.append(f"<span style='color:#c62828'>Banorna är större än maskinens "
                         f"arbetsområde ({mx:g} × {my:g} mm).</span>")
        self.info.setText("<br>".join(tr(x) for x in lines))
        w = list(self.parsed.warnings) + [n for n in self.notes
                                          if "borrcykler skrevs" not in n]
        self.warn.setText("<br>".join("⚠ " + tr(x) for x in w))
        self.warn.setVisible(bool(w))
        self.stock = st
        self.tps = tps
        self.sim.set_data(st, tps, m.rapid_rate, reset_camera=True, accel=m.accel,
                          limits=m.limits(), material=self.main.project.material,
                          wait=False)

    # ------------------------------------------------------------ skicka/spara
    def jobs(self):
        """Jobben för Skicka: [(sökväg, text, [Toolpath])], ett per verktyg."""
        out = []
        many = len(self.parts) > 1
        for i, part in enumerate(self.parts):
            name = self.path.stem + (f"_{i + 1}_T{part.tool_no}" if many else "") + ".nc"
            if not many:
                tps = list(self.tps)
            elif len(self.tps) == len(self.parts):
                tps = [self.tps[i]]
            else:
                tps = []
            if not tps:
                t = self.tool_for(part.tool_no)
                tps = [Toolpath(Operation(kind=PROFILE, tool_id=t.id, name=f"T{part.tool_no}"),
                                t, 0, [])]
            out.append((self.path.with_name(name), part.text, tps))
        return out

    def send(self):
        self.main.send_external_jobs(self.jobs(), self.path.name)

    def save_grbl(self):
        jobs = self.jobs()
        start = str(self.path.with_name(self.path.stem + "_grbl.nc"))
        fn, _ = QFileDialog.getSaveFileName(self, "Spara för GRBL", start,
                                            "G-kod (*.nc *.gcode *.ngc)")
        if not fn:
            return
        fn = Path(fn)
        if len(jobs) == 1:
            fn.write_text(jobs[0][1], encoding="utf-8")
            names = [fn.name]
        else:
            names = []
            for i, (p, text, _tps) in enumerate(jobs, 1):
                out = fn.with_name(f"{fn.stem}_{i}_T{self.parts[i - 1].tool_no}{fn.suffix or '.nc'}")
                out.write_text(text, encoding="utf-8")
                names.append(out.name)
        QMessageBox.information(self, "Sparat", "Sparade " + ", ".join(names))
