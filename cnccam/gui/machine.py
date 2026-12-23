"""Maskinfönstret: skicka G-koden direkt till GRBL via USB.

Ett tillval bredvid "Spara G-kod". Här ansluter man, joggar, nollställer
(även Z med touch plate), startar, pausar och stoppar jobbet och ser var
maskinen är. Jobben är desamma som filerna vid export: ett per verktyg (och
per sida vid tvåsidig fräsning). Mellan jobben pausar programmet för fräsbyte.
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, QSettings, Signal
from .. import crashlog
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QComboBox, QDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                               QInputDialog,
                               QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QVBoxLayout, QSizePolicy)

from ..clamps import clear_height
from ..gcode import build_jobs
from ..sender import (GrblSender, Program, touch_plate_commands, zero_commands, resume_text,
                      edge_zero_command, center_zero_command, move_description, homing_info,
                      ZeroGuard)
from ..project import ORIGIN_XY_NAMES
from .. import probe as pr
from .widgets import dspin
from .theme import col

SIM_PORT = "socket://localhost:23000"

STATE_NAMES = {"Idle": ("Redo", "#2e7d32"), "Run": ("Kör", "#1565c0"), "Hold": ("Paus", "#ef6c00"),
               "Jog": ("Joggar", "#6a1b9a"), "Alarm": ("LARM", "#c62828"), "Door": ("Lucka", "#c62828"),
               "Check": ("Test", "#455a64"), "Home": ("Hemkör", "#6a1b9a"), "Sleep": ("Vilar", "#455a64"),
               "Frånkopplad": ("Inte ansluten", "#757575"), "Ansluter": ("Ansluter …", "#757575")}


class MachineWindow(QDialog):
    """Ej modalt fönster. Lever så länge huvudfönstret lever."""
    position = Signal(float, float, float)     # arbetskoordinater
    probe_map_ready = Signal()

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Skicka till maskinen")
        self.setWindowFlag(Qt.WindowMinMaxButtonsHint, True)
        self.resize(980, 720)
        self.sender = GrblSender()
        self.settings = QSettings("cnccam", "cnccam")
        self.jobs = []
        self.external = None        # namnet på en öppnad G-kodsfil (annars projektets banor)
        self.job_index = 0
        self.mode = None            # None, "job", "probe"
        self.started = 0.0
        self.probe_grid = None
        self.run_text = ""          # G-koden som körs (för Starta från rad)
        self.run_offset = 0         # programrad -> filens rad (när jobbet startats mitt i)
        self.stopped_at = None      # filens rad där förra körningen avbröts

        lay = QVBoxLayout(self)
        lay.addLayout(self._build_connection())
        mid = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(self._build_dro())
        left.addWidget(self._build_jog())
        left.addWidget(self._build_zero())
        left.addStretch(1)
        right = QVBoxLayout()
        right.addWidget(self._build_job())
        right.addWidget(self._build_override())
        right.addWidget(self._build_probe())
        right.addWidget(self._build_console(), 1)
        mid.addLayout(left, 0)
        mid.addLayout(right, 1)
        lay.addLayout(mid, 1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(50)
        self._set_connected(False)

    # ------------------------------------------------------------ bygg
    def _build_connection(self):
        row = QHBoxLayout()
        self.port = QComboBox()
        self.port.setEditable(True)
        self.port.setMinimumWidth(320)
        self.port.setToolTip("USB-porten (Windows: COM3 …, Linux: /dev/ttyUSB0 eller /dev/ttyACM0).\n"
                             f"{SIM_PORT} är låtsas-CNC:n (python -m cnccam.grblsim).")
        btn_ref = QPushButton("Sök portar")
        btn_ref.clicked.connect(self.refresh_ports)
        self.btn_conn = QPushButton("Anslut")
        self.btn_conn.setObjectName("exportbtn")
        self.btn_conn.clicked.connect(self.toggle_connect)
        self.estop = QPushButton("NÖDSTOPP")
        self.estop.setToolTip("Stoppar rörelse och spindel direkt (mjuk återställning, Ctrl-X).\n"
                              "Använd maskinens strömbrytare om något verkligen går fel.")
        self.estop.setMinimumHeight(48)
        self.estop.setMinimumWidth(180)
        self.estop.setStyleSheet("QPushButton{background:#d32f2f;color:white;font-size:18px;"
                                 "font-weight:bold;border-radius:8px;border:2px solid #8e0000}"
                                 "QPushButton:pressed{background:#8e0000}")
        self.estop.clicked.connect(self.emergency)
        row.addWidget(QLabel("Port"))
        row.addWidget(self.port)
        row.addWidget(btn_ref)
        row.addWidget(self.btn_conn)
        row.addStretch(1)
        row.addWidget(self.estop)
        self.refresh_ports()
        return row

    def _build_dro(self):
        g = QGroupBox("Position (arbetskoordinater)")
        grid = QGridLayout(g)
        big = QFont()
        big.setPointSize(20)
        big.setBold(True)
        self.state = QLabel("Inte ansluten")
        f2 = QFont()
        f2.setPointSize(14)
        f2.setBold(True)
        self.state.setFont(f2)
        grid.addWidget(self.state, 0, 0, 1, 3)
        self.dro = {}
        self.dro_buttons = []
        for i, a in enumerate("XYZ"):
            lab = QLabel(a)
            lab.setFont(big)
            val = QLabel("0.000")
            val.setFont(big)
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            val.setMinimumWidth(150)
            b = QPushButton(f"{a}=0")
            b.setToolTip(f"Nollställ {a} här")
            b.clicked.connect(lambda _=False, ax=a: self.zero(ax))
            grid.addWidget(lab, i + 1, 0)
            grid.addWidget(val, i + 1, 1)
            grid.addWidget(b, i + 1, 2)
            self.dro[a] = val
            self.dro_buttons.append(b)
        self.mpos = QLabel()
        self.mpos.setStyleSheet(f"color:{col('muted')}")
        self.fs = QLabel()
        self.probe_lamp = QLabel("Sond: ingen kontakt")
        grid.addWidget(self.mpos, 4, 0, 1, 3)
        grid.addWidget(self.fs, 5, 0, 1, 3)
        grid.addWidget(self.probe_lamp, 6, 0, 1, 3)
        return g

    def _build_jog(self):
        g = QGroupBox("Jogga")
        grid = QGridLayout(g)
        self.jog_buttons = []

        def jb(text, dx, dy, dz, r, c):
            b = QPushButton(text)
            b.setMinimumSize(56, 40)
            b.clicked.connect(lambda: self.jog(dx, dy, dz))
            grid.addWidget(b, r, c)
            self.jog_buttons.append(b)
        jb("Y+", 0, 1, 0, 0, 1)
        jb("X−", -1, 0, 0, 1, 0)
        jb("X+", 1, 0, 0, 1, 2)
        jb("Y−", 0, -1, 0, 2, 1)
        jb("Z+", 0, 0, 1, 0, 3)
        jb("Z−", 0, 0, -1, 2, 3)
        stop = QPushButton("■")
        stop.setToolTip("Avbryt joggning")
        stop.clicked.connect(lambda: self.sender.jog_cancel())
        grid.addWidget(stop, 1, 1)
        self.jog_buttons.append(stop)
        self.step = QComboBox()
        for v in (0.01, 0.1, 1, 5, 10, 50):
            self.step.addItem(f"{v:g} mm", v)
        self.step.setCurrentIndex(2)
        self.jog_feed = dspin(1000, 10, 5000, 100, 0, " mm/min")
        grid.addWidget(QLabel("Steg"), 3, 0)
        grid.addWidget(self.step, 3, 1, 1, 3)
        grid.addWidget(QLabel("Fart"), 4, 0)
        grid.addWidget(self.jog_feed, 4, 1, 1, 3)
        return g

    def _build_zero(self):
        g = QGroupBox("Nollpunkt")
        grid = QGridLayout(g)
        b_xy = QPushButton("X och Y = 0")
        b_xy.clicked.connect(lambda: self.zero("XY"))
        b_go = QPushButton("Åk till X0 Y0")
        b_go.clicked.connect(self.goto_zero)
        try:
            plate = float(self.settings.value("probe_plate", self.main.project.machine.probe_plate))
        except (TypeError, ValueError):
            plate = self.main.project.machine.probe_plate
        self.main.project.machine.probe_plate = plate
        self.plate = dspin(plate, 0, 50, 0.01, 3)
        self.plate.setToolTip("Touch plattans tjocklek. Sparas och används varje gång Z mäts.")
        self.plate.valueChanged.connect(self._plate_changed)
        b_plate = QPushButton("Mät Z med touch plate")
        b_plate.setToolTip("Lägg plattan på materialet under fräsen och fäst klämman på fräsen.\n"
                           "Fräsen söker nedåt tills den får kontakt och nollställer Z.")
        b_plate.clicked.connect(self.probe_z)
        b_unlock = QPushButton("Lås upp ($X)")
        b_unlock.clicked.connect(self.unlock)
        b_home = QPushButton("Hemkör ($H)")
        b_home.clicked.connect(self.home)
        self.b_home = b_home
        b_help = QPushButton("Hjälp att sätta X/Y …")
        b_help.setToolTip("Nolla X och Y mot materialets kanter (med fräsens radie och "
                          "papper inräknat), eller mitt emellan två kanter.")
        b_help.clicked.connect(self.show_xy_zero)
        grid.addWidget(b_xy, 0, 0)
        grid.addWidget(b_go, 0, 1)
        grid.addWidget(b_help, 4, 0, 1, 2)
        grid.addWidget(QLabel("Plattans tjocklek"), 1, 0)
        grid.addWidget(self.plate, 1, 1)
        grid.addWidget(b_plate, 2, 0, 1, 2)
        grid.addWidget(b_unlock, 3, 0)
        grid.addWidget(b_home, 3, 1)
        self.zero_widgets = [b_xy, b_go, b_plate, b_unlock, b_home, b_help] + self.dro_buttons
        return g

    def _build_job(self):
        g = QGroupBox("Jobb")
        v = QVBoxLayout(g)
        row = QHBoxLayout()
        self.job_combo = QComboBox()
        self.job_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        btn_reload = QPushButton("Hämta banorna")
        btn_reload.setToolTip("Läs in de aktuella verktygsbanorna igen")
        btn_reload.clicked.connect(lambda _=False: self.reload_jobs())
        row.addWidget(self.job_combo, 1)
        row.addWidget(btn_reload)
        v.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setFormat("%p %  (rad %v av %m)")
        v.addWidget(self.progress)
        self.job_info = QLabel()
        v.addWidget(self.job_info)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setVisible(False)
        v.addWidget(self.notice)
        row = QHBoxLayout()
        self.b_start = QPushButton("▶ Starta")
        self.b_start.setObjectName("exportbtn")
        self.b_start.setMinimumHeight(40)
        self.b_start.clicked.connect(self.start_job)
        self.b_pause = QPushButton("❚❚ Paus")
        self.b_pause.setMinimumHeight(40)
        self.b_pause.clicked.connect(self.pause)
        self.b_resume = QPushButton("▶ Fortsätt")
        self.b_resume.setMinimumHeight(40)
        self.b_resume.clicked.connect(self.resume)
        self.b_stop = QPushButton("■ Stoppa")
        self.b_stop.setMinimumHeight(40)
        self.b_stop.clicked.connect(self.stop)
        for b in (self.b_start, self.b_pause, self.b_resume, self.b_stop):
            row.addWidget(b)
        v.addLayout(row)
        row = QHBoxLayout()
        self.b_from_line = QPushButton("Starta från rad …")
        self.b_from_line.setToolTip("Fortsätt ett avbrutet jobb (stopp, larm, strömavbrott, "
                                    "bruten fräs) från en viss rad i G-koden")
        self.b_from_line.clicked.connect(self.start_from_line)
        row.addWidget(self.b_from_line)
        row.addStretch(1)
        v.addLayout(row)
        return g

    def _build_override(self):
        """Ändra matning, snabbrörelser och varvtal medan jobbet körs (GRBL 1.1)."""
        g = QGroupBox("Under körning")
        grid = QGridLayout(g)
        grid.setContentsMargins(8, 6, 8, 6)
        self.ov_labels = {}
        self.ov_buttons = []

        def small(text, tip, slot):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setMinimumWidth(44)
            b.clicked.connect(slot)
            self.ov_buttons.append(b)
            return b

        for r, (key, name, fn) in enumerate((("feed", "Matning", self.sender.feed_override),
                                             ("spindle", "Varvtal", self.sender.spindle_override))):
            grid.addWidget(QLabel(name), r, 0)
            for c, step in enumerate((-10, -1)):
                grid.addWidget(small(f"{step:+d} %", f"{name} {step:+d} %",
                                     lambda _=False, f=fn, s=step: f(s)), r, 1 + c)
            lab = QLabel("100 %")
            lab.setMinimumWidth(56)
            lab.setAlignment(Qt.AlignCenter)
            lab.setStyleSheet("font-weight:bold")
            self.ov_labels[key] = lab
            grid.addWidget(lab, r, 3)
            for c, step in enumerate((1, 10)):
                grid.addWidget(small(f"{step:+d} %", f"{name} {step:+d} %",
                                     lambda _=False, f=fn, s=step: f(s)), r, 4 + c)
            grid.addWidget(small("100 %", f"{name} tillbaka till det som står i G-koden",
                                 lambda _=False, f=fn: f(0)), r, 6)
        grid.addWidget(QLabel("Snabbrörelser"), 2, 0)
        for c, pct in enumerate((25, 50, 100)):
            grid.addWidget(small(f"{pct} %", f"Snabbrörelser (G0) {pct} % av full fart",
                                 lambda _=False, p=pct: self.sender.rapid_override(p)), 2, 1 + c)
        lab = QLabel("100 %")
        lab.setAlignment(Qt.AlignCenter)
        lab.setStyleSheet("font-weight:bold")
        self.ov_labels["rapid"] = lab
        grid.addWidget(lab, 2, 4, 1, 2)
        hint = QLabel("Låter fräsen illa eller går för hårt: sänk matningen. Gäller bara den här "
                      "körningen, G-koden ändras inte.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{col('muted')}")
        grid.addWidget(hint, 3, 0, 1, 7)
        return g

    def _build_probe(self):
        g = QGroupBox("Höjdkarta med sond (PCB, gravyr)")
        row = QHBoxLayout(g)
        self.probe_spacing = dspin(10, 2, 100, 1, 1)
        b = QPushButton("Mät ytan")
        b.setToolTip("Klämman på fräsen, kabeln på kopparen eller en folie. Ställ fräsen "
                     "några mm över ytan vid nollpunkten. Mätningen nollställer Z och "
                     "höjdkartan läses in automatiskt.")
        b.clicked.connect(self.run_probe_map)
        self.probe_btn = b
        self.map_label = QLabel()
        row.addWidget(QLabel("Avstånd"))
        row.addWidget(self.probe_spacing)
        row.addWidget(b)
        row.addWidget(self.map_label, 1)
        self._show_map()
        return g

    def _build_console(self):
        g = QGroupBox("Logg")
        v = QVBoxLayout(g)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.log.setFont(QFont("monospace"))
        self.cmd = QLineEdit()
        self.cmd.setPlaceholderText("Skriv ett kommando, t.ex. $$ eller G0 Z5, och tryck Enter")
        self.cmd.returnPressed.connect(self._send_cmd)
        v.addWidget(self.log, 1)
        v.addWidget(self.cmd)
        return g

    # ------------------------------------------------------------ anslutning
    def refresh_ports(self):
        cur = self.port.currentText() or self.settings.value("sender_port", "")
        self.port.clear()
        for dev, desc in GrblSender.list_ports():
            self.port.addItem(desc, dev)
        self.port.addItem(f"{SIM_PORT}  (låtsas-CNC)", SIM_PORT)
        if cur:
            i = self.port.findData(cur)
            if i >= 0:
                self.port.setCurrentIndex(i)
            else:
                self.port.setEditText(cur)

    def _port_name(self) -> str:
        i = self.port.currentIndex()
        if i >= 0 and self.port.itemText(i) == self.port.currentText():
            return self.port.itemData(i)
        return self.port.currentText().split()[0] if self.port.currentText().strip() else ""

    def toggle_connect(self):
        crashlog.note("Maskin: toggle_connect")
        if self.sender.connected:
            if self.mode == "job" and self.sender.streaming:
                if QMessageBox.question(self, "Jobbet körs", "Koppla från mitt i jobbet? "
                                        "Maskinen stannar efter det som redan skickats.") != QMessageBox.Yes:
                    return
            self.sender.disconnect()
            self._append("== Frånkopplad")
            self._set_connected(False)
            return
        port = self._port_name()
        if not port:
            QMessageBox.information(self, "Ingen port", "Välj eller skriv in porten.")
            return
        try:
            self.sender.connect(port)
        except Exception as e:
            QMessageBox.warning(self, "Kunde inte ansluta",
                                f"{e}\n\nKontrollera USB-kabeln och att inget annat program "
                                "(Candle, UGS) har porten öppen. På Linux kan du behöva vara med "
                                "i gruppen dialout.")
            return
        self.settings.setValue("sender_port", port)
        self._set_connected(True)
        self.sender.request_settings()      # t.ex. $22 (hemkörning på/av)
        self.zero_guard = ZeroGuard()
        if not self.external:            # en öppnad G-kodsfil ligger kvar i listan
            self.load_jobs()

    def _set_connected(self, on: bool):
        self.btn_conn.setText("Koppla från" if on else "Anslut")
        for w in self.jog_buttons + self.zero_widgets + [self.cmd, self.probe_btn]:
            w.setEnabled(on)
        self._update_buttons()

    # ------------------------------------------------------------ kommandon
    def _send_cmd(self):
        t = self.cmd.text().strip()
        if not t:
            return
        if not self.sender.connected:
            return
        self._append(f">> {t}")
        if t in ("?", "!", "~"):
            self.sender.realtime(t.encode())
        else:
            self.sender.send_line(t)
        self.cmd.clear()

    def jog(self, dx, dy, dz):
        s = self.step.currentData()
        self.sender.jog(dx * s, dy * s, dz * s, self.jog_feed.value())

    def guarded_set(self, axes: str, kind: str, text: str) -> str:
        """Kontrollera att en nollställning av ``axes`` är rimlig (maskinen står
        still och fräsen har flyttats sedan förra gången axeln sattes på annat
        sätt). Tom sträng = ok, annars förklaringen."""
        st = self.sender.status
        if not self.sender.connected:
            return "Anslut till maskinen först."
        if not st.state.startswith("Idle"):
            return f"Maskinen måste stå still och vara redo (nu: {STATE_NAMES.get(st.state.split(':')[0], (st.state,))[0]})."
        guard = getattr(self, "zero_guard", None) or ZeroGuard()
        self.zero_guard = guard
        if kind == "center":
            # Mitten räknas från de uppmätta kanterna, var fräsen än står
            for a in axes:
                guard.last.pop(a, None)
            return ""
        for a in axes:
            msg = guard.check(a, st.mpos["XYZ".index(a)], kind)
            if msg:
                return msg
        for a in axes:
            guard.done(a, st.mpos["XYZ".index(a)], kind, text)
        return ""

    def zero(self, axes):
        if "Z" in axes.upper() and not self._at_map_reference():
            return
        msg = self.guarded_set(axes, "zero", "nollad här")
        if msg:
            self._append("!! " + msg)
            self._notice(msg, "#ef6c00")
            return
        for c in zero_commands(axes):
            self.sender.send_line(c)
        self._append(f"== {axes} nollställd här")

    def show_xy_zero(self):
        if getattr(self, "_xy_dlg", None) is None:
            self._xy_dlg = XYZeroDialog(self)
            h = self._xy_dlg.heightForWidth(620)
            self._xy_dlg.resize(620, h if h > 0 else 640)
        self._xy_dlg.refresh()
        self._xy_dlg.show()
        self._xy_dlg.raise_()

    def goto_zero(self):
        st = self.sender.status
        if not self.sender.connected or not st.state.startswith("Idle"):
            QMessageBox.information(self, "Åk till X0 Y0", "Maskinen måste vara ansluten och redo "
                                    "(inte larm eller rörelse).")
            return
        # Över spännjärnen också, om det finns några
        z = max(self.main.project.machine.safe_z, clear_height(self.main.project) or 0.0) \
            - self.main.project.stock.origin()[2]
        s = self.main.project.stock
        far = max(abs(st.wpos[0]), abs(st.wpos[1])) > max(s.width, s.height) + 20
        warn = ("\n\nOBS: det är längre än materialet. Nollpunkten ser fel ut, sätt X och Y "
                "igen hellre än att åka dit." if far else "")
        r = QMessageBox.question(
            self, "Åk till X0 Y0",
            f"Fräsen lyfter till säker höjd och åker {move_description(st.wpos)}.{warn}\n\n"
            "Räcker maskinens rörelse åt det hållet? Annars kör den in i gränsbrytaren.")
        if r != QMessageBox.Yes:
            return
        self.sender.send_line(f"G90G0Z{z:.3f}")
        self.sender.send_line("G0X0Y0")

    def unlock(self):
        if self.sender.need_reset:
            self._append("== Återställer GRBL (krävs efter gränsbrytare) och låser upp")
        self.sender.unlock()
        if self.sender.last_alarm in (1, 2, 3):
            self._notice("Upplåst. Positionen kan ha tappats: jogga bort från brytaren och "
                         "sätt X, Y och Z igen innan du startar.", "#ef6c00")
        else:
            self._notice("")

    def home(self):
        on, text = homing_info(self.sender.settings)
        if on is False:
            QMessageBox.information(self, "Hemkörning är avstängd", text)
            return
        if on and QMessageBox.question(self, "Hemkör", text + "\n\nHemköra nu?") != QMessageBox.Yes:
            return
        self.sender.send_line("$H")

    def _plate_changed(self, v):
        self.main.project.machine.probe_plate = v
        self.settings.setValue("probe_plate", v)

    def _at_map_reference(self) -> bool:
        """Med höjdkarta får Z bara nollställas på kartans första punkt: alla höjder
        räknas därifrån. Står fräsen någon annanstans erbjuds att åka dit."""
        ref = self.main.project.probe_reference()
        if ref is None:
            return True
        ox, oy, oz = self.main.project.stock.origin()
        rx, ry = ref[0] - ox, ref[1] - oy
        wx, wy = self.sender.status.wpos[0], self.sender.status.wpos[1]
        if abs(wx - rx) > 0.3 or abs(wy - ry) > 0.3:
            # Höjdkartan räknar alla höjder från sin första punkt. Mäts Z
            # någon annanstans blir djupet fel med ytans höjdskillnad där.
            r = QMessageBox.question(
                self, "Mät Z vid höjdkartans nollpunkt",
                "Höjdkartan används. Z måste mätas på samma ställe som kartan "
                f"nollställdes (X {rx:g}, Y {ry:g}), annars blir djupet fel.\n\n"
                "Åka dit nu? Lägg sedan plattan under fräsen och nollställ Z igen.")
            if r == QMessageBox.Yes:
                # Lyft relativt: Z är inte mätt för den nya fräsen än
                self.sender.send_line("G91G0Z5")
                self.sender.send_line(f"G90G0X{rx:g}Y{ry:g}")
                self._append(f"== Åker till höjdkartans nollpunkt X{rx:g} Y{ry:g}")
            return False
        return True

    def probe_z(self):
        if self.sender.status.probe:
            QMessageBox.warning(self, "Sonden har redan kontakt",
                                "Sonden visar kontakt fast fräsen inte rör plattan. Kontrollera "
                                "att klämman inte rör plattan eller materialet.")
            return
        if not self._at_map_reference():
            return
        r = QMessageBox.question(self, "Mät Z med touch plate",
                                 f"Ligger plattan ({self.plate.value():g} mm) under fräsen och "
                                 "sitter klämman på fräsen?\n\nFräsen söker högst "
                                 f"{self.main.project.machine.probe_depth:g} mm nedåt.")
        if r != QMessageBox.Yes:
            return
        for c in touch_plate_commands(self.main.project, self.plate.value()):
            self.sender.send_line(c)
        self._append(f"== Mäter Z med touch plate ({self.plate.value():g} mm)")

    # ------------------------------------------------------------ jobb
    def load_external(self, jobs, name: str):
        """Färdig G-kod från en fil: jobben är [(sökväg, text, [Toolpath])]."""
        self.external = name
        self.jobs = list(jobs)
        self.job_combo.clear()
        for i, (p, text, tps) in enumerate(self.jobs, 1):
            tools = ", ".join(dict.fromkeys(tp.tool.name for tp in tps))
            self.job_combo.addItem(f"{i}. {p.name} – {tools}")
        self.job_index = 0
        self._update_buttons()

    def reload_jobs(self):
        """Hämta banorna: räkna om dem först om något ändrats i projektet."""
        if self.sender.streaming:
            QMessageBox.information(self, "Ett jobb körs", "Vänta tills jobbet som körs är klart.")
            return
        if self.main.ensure_generated():
            self.load_jobs()

    def load_jobs(self):
        """Projektets banor (bara de bearbetningar som är ibockade) som jobb."""
        if self.sender.streaming:
            return                       # byt inte jobblistan under ett jobb som körs
        self.external = None
        name = "jobb"
        if self.main.project_path:
            name = self.main.project_path.stem
        self.jobs = build_jobs(self.main._shown_toolpaths_all(), self.main.project,
                               name + ".nc", for_sender=True)
        self.job_combo.clear()
        for i, (p, text, tps) in enumerate(self.jobs, 1):
            tools = ", ".join(dict.fromkeys(tp.tool.name for tp in tps))
            self.job_combo.addItem(f"{i}. {p.name} – {tools}")
        self.job_index = 0
        self._update_buttons()

    def start_job(self):
        crashlog.note("Maskin: start_job")
        if not self.jobs:
            self.load_jobs()
        if not self.jobs:
            QMessageBox.information(self, "Inget att köra", "Lägg till en bearbetning först.")
            return
        st = self.sender.status.state
        if not st.startswith("Idle"):
            QMessageBox.warning(self, "Maskinen är inte redo",
                                f"Maskinen är i läget {st}. Den måste vara Redo (Idle). "
                                "Vid larm: tryck Lås upp.")
            return
        if not self.external and self.main._dirty:
            r = QMessageBox.question(
                self, "Projektet har ändrats",
                "Projektet har ändrats sedan banorna räknades. Räkna om och hämta de nya "
                "banorna?\n\nNej = kör de gamla banorna som ligger i listan.",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
            if r == QMessageBox.Yes:
                self.reload_jobs()       # listan kan ha ändrats: låt användaren välja igen
            if r != QMessageBox.No:
                return
        i = self.job_combo.currentIndex()
        p, text, tps = self.jobs[i]
        tools = ", ".join(dict.fromkeys(tp.tool.name for tp in tps))
        s = self.main.project.stock
        if self.external:
            stock_q = ("<li>Är materialet ordentligt fast?</li>"
                       "<li>Är nollpunkten satt där filen har sin X0 Y0 Z0?</li>")
        else:
            stock_q = (f"<li>Är materialet ({s.width:g} × {s.height:g} × {s.thickness:g} mm) "
                       f"ordentligt fast?</li><li>Är nollpunkten satt ({s.origin_text()})?</li>")
        r = QMessageBox.question(
            self, "Starta jobbet",
            f"<b>{p.name}</b><br>Fräs: <b>{tools}</b><ul>{stock_q}"
            "<li>Har du skyddsglasögon och är redo att trycka NÖDSTOPP?</li></ul>Starta?")
        if r != QMessageBox.Yes:
            return
        self.job_index = i
        self._run_program(text, p.name, tps)

    def _run_program(self, text: str, name: str, tps, offset: int = 0, run_text: str | None = None):
        self.run_text = run_text if run_text is not None else text
        self.run_offset = offset
        self.stopped_at = None
        self.program = Program.from_text(text, name)
        self.progress.setRange(0, len(self.program.lines))
        self.progress.setValue(0)
        m = self.main.project.machine
        self.job_seconds = sum(tp.estimate_seconds(m.rapid_rate, m.accel, m.limits()) for tp in tps)
        self.started = time.time()
        self.mode = "job"
        self._notice("")
        self.sender.start(self.program)
        self._append(f"== Startar {name} ({len(self.program.lines)} rader)")
        self._update_buttons()

    def file_line(self) -> int | None:
        """Raden i filen där körningen är nu (en bit bakåt: GRBL har ett 15-tal
        rader i sin kö som kanske inte hunnit köras)."""
        pr_ = getattr(self.sender, "program", None)
        if pr_ is None or not pr_.lines:
            return None
        k = max(0, min(len(pr_.lines) - 1, self.sender.acked - 1 - 16))
        return pr_.source_index[k] + 1 + self.run_offset

    def _remember_stop(self):
        if self.mode == "job" and self.stopped_at is None:
            self.stopped_at = self.file_line()

    def start_from_line(self):
        """Starta jobbet mitt i, t.ex. efter ett avbrott."""
        crashlog.note("Maskin: start_from_line")
        if not self.jobs:
            self.load_jobs()
        if not self.jobs:
            QMessageBox.information(self, "Inget att köra", "Lägg till en bearbetning först.")
            return
        if not self.sender.status.state.startswith("Idle"):
            QMessageBox.warning(self, "Maskinen är inte redo",
                                "Maskinen måste vara Redo (Idle). Vid larm: tryck Lås upp, "
                                "och sätt X, Y och Z igen om positionen kan vara fel.")
            return
        i = self.job_combo.currentIndex()
        p, text, tps = self.jobs[i]
        same = self.run_text == text and self.stopped_at
        n_lines = len(text.splitlines())
        start = self.stopped_at if same else 1
        line, ok = QInputDialog.getInt(
            self, "Starta från rad",
            f"<b>{p.name}</b> har {n_lines} rader.<br>"
            + (f"Förra körningen avbröts vid rad cirka {self.stopped_at} (förslaget ligger "
               "lite före, det skadar inte att fräsa samma bit två gånger).<br>" if same else "")
            + "Starta från rad:", start, 1, n_lines)
        if not ok:
            return
        new_text, desc = resume_text(text, line)
        from ..i18n import tr
        r = QMessageBox.question(
            self, "Starta från rad",
            "<br>".join(tr(d) for d in desc) +
            tr("<ul><li>Är X, Y och Z nollställda som när jobbet startade?</li>"
               "<li>Sitter rätt fräs i?</li>"
               "<li>Har du skyddsglasögon och är redo att trycka NÖDSTOPP?</li></ul>Starta?"))
        if r != QMessageBox.Yes:
            return
        self.job_index = i
        head = len(new_text.splitlines()) - (n_lines - line + 1)
        self._run_program(new_text, f"{p.name} från rad {line}", tps,
                          offset=line - 1 - head, run_text=text)

    def pause(self):
        crashlog.note("Maskin: pause")
        self.sender.hold()

    def resume(self):
        crashlog.note("Maskin: resume")
        self._notice("")
        self.sender.resume()

    def stop(self):
        crashlog.note("Maskin: stop")
        # Pausa direkt: maskinen ska inte fräsa vidare medan frågan visas
        state = self.sender.status.state
        held = state.startswith("Run") and not self.sender.paused
        if held:
            self.sender.hold()
        if QMessageBox.question(self, "Stoppa", "Stoppa jobbet? Det går att fortsätta senare "
                                "med Starta från rad.") != QMessageBox.Yes:
            if held and not self.sender.paused:      # inte om ett fel kom under tiden
                self.sender.resume()
            return
        self._remember_stop()
        self.sender.stop()
        self.mode = None
        self._update_buttons()

    def emergency(self):
        crashlog.note("Maskin: emergency")
        if not self.sender.connected:
            return
        self._remember_stop()
        self.sender.emergency_stop()
        self.mode = None
        self._notice("NÖDSTOPP. Spindeln och rörelsen har stoppats. Kontrollera maskinen. "
                     "Positionen kan vara fel: nollställ igen innan du startar.", "#c62828")
        self._update_buttons()

    # ------------------------------------------------------------ höjdkarta
    def run_probe_map(self):
        if not self.sender.status.state.startswith("Idle"):
            QMessageBox.warning(self, "Maskinen är inte redo", "Maskinen måste vara Redo (Idle).")
            return
        x0, y0, x1, y1 = pr.probe_area(self.main.toolpaths, self.main.project.stock)
        grid = pr.make_grid(x0, y0, x1, y1, self.probe_spacing.value())
        n = grid["nx"] * grid["ny"]
        r = QMessageBox.question(
            self, "Mät ytan",
            f"Mäter {n} punkter i X {x0:.1f}–{x1:.1f}, Y {y0:.1f}–{y1:.1f} mm.<ul>"
            "<li>Klämman på fräsen, kabeln på kopparen eller folien.</li>"
            "<li>Fräsen står vid nollpunkten, några mm över ytan.</li></ul>"
            "Maskinen pausar först så att du kan kontrollera. Starta?")
        if r != QMessageBox.Yes:
            return
        self.probe_grid = grid
        self.program = Program.from_text(pr.probe_gcode(grid, self.main.project), "Höjdkarta")
        self.progress.setRange(0, len(self.program.lines))
        self.progress.setValue(0)
        self.mode = "probe"
        self.started = time.time()
        self.job_seconds = 0
        self.sender.start(self.program)
        self._append(f"== Mäter höjdkarta ({n} punkter)")
        self._update_buttons()

    def _probe_done(self, probes):
        log = "\n".join(f"[PRB:{x},{y},{z}:{1 if ok else 0}]" for x, y, z, ok in probes)
        try:
            self.main.project.probe_map = pr.apply_log({**self.probe_grid, "z": None}, log)
            self.main.project.probe_apply = True
        except ValueError as e:
            self._notice(str(e), "#c62828")
            return
        self._show_map()
        self._notice("Höjdkartan är inläst och G-koden följer nu ytan. Nollställ inte Z. "
                     "Ta bort klämman och tryck Hämta banorna, sedan Starta.", "#2e7d32")
        self.probe_map_ready.emit()
        if not self.external:
            self.load_jobs()

    def _show_map(self):
        pm = self.main.project.probe_map
        if pm and pm.get("z") is not None:
            self.map_label.setText("✔ " + pr.summary(pm))
        else:
            self.map_label.setText("Ingen höjdkarta")

    # ------------------------------------------------------------ händelser
    def _notice(self, text, color="#ef6c00"):
        self.notice.setVisible(bool(text))
        self.notice.setText(text)
        self.notice.setStyleSheet(f"background:{color};color:white;padding:8px;border-radius:6px;"
                                  "font-weight:bold")

    def _append(self, text):
        self.log.appendPlainText(text)

    def _update_buttons(self):
        con = self.sender.connected
        run = con and self.sender.streaming
        self.b_start.setEnabled(con and not run)
        self.b_pause.setEnabled(con)
        self.b_resume.setEnabled(con)
        self.b_stop.setEnabled(con and (run or self.mode is not None))
        self.b_from_line.setEnabled(con and not run)
        for b in self.ov_buttons:
            b.setEnabled(con)
        self.job_combo.setEnabled(not run)
        alarm = self.sender.status.state.startswith("Alarm")
        for b in self.jog_buttons:
            b.setEnabled(con and not run and not alarm)
        if hasattr(self, "b_home"):
            on, _ = homing_info(self.sender.settings)
            self.b_home.setToolTip("Hemkörning är avstängd i maskinen ($22=0)." if on is False
                                   else "Kör mot gränsbrytarna ($H).")

    def _poll(self):
        got_status = None
        while not self.sender.events.empty():
            e = self.sender.events.get()
            if e.kind == "status":
                got_status = e.data
            elif e.kind == "log":
                self._append(e.text)
            elif e.kind == "connected":
                self._append(f"== Ansluten: {e.text}")
            elif e.kind == "error":
                self._append("!! " + e.text)
                if self.mode:
                    self._notice("Fel i G-koden: " + e.text + ". Maskinen är pausad. "
                                 "Fortsätt hoppar över raden, Stoppa avbryter.", "#c62828")
                else:
                    self._notice(e.text, "#c62828")
            elif e.kind == "alarm":
                self._append("!! " + e.text)
                hint = (" Jogga sedan bort från brytaren och sätt X, Y och Z igen."
                        if e.data in (1, 2, 3) else "")
                if e.data == "restart":
                    self._notice(e.text, "#c62828")
                else:
                    self._notice(e.text + ". Tryck Lås upp ($X) när det är åtgärdat." + hint,
                                 "#c62828")
                self._remember_stop()
                self.mode = None
            elif e.kind == "pause":
                self._append("|| " + e.text)
                self._notice("Pausad: " + e.text + "  →  tryck Fortsätt.")
            elif e.kind == "probe":
                self._append(e.text)
            elif e.kind == "disconnected":
                self._append("!! " + e.text)
                self._notice(e.text, "#c62828")
                self._remember_stop()
                self.mode = None
                self._set_connected(False)
            elif e.kind == "done":
                self._finished(e)
        st = got_status or self.sender.status
        name, color = STATE_NAMES.get(st.state.split(":")[0], (st.state, "#000"))
        self.state.setText(name)
        self.state.setStyleSheet(f"color:{color}")
        if got_status is not None:
            for a, v in zip("XYZ", st.wpos):
                self.dro[a].setText(f"{v:.3f}")
            self.mpos.setText("Maskin: " + "  ".join(f"{a} {v:.3f}" for a, v in zip("XYZ", st.mpos)))
            self.fs.setText(f"Matning {st.feed:.0f} mm/min   Spindel {st.spindle:.0f} varv")
            fo, ro, so = getattr(st, "ov", (100, 100, 100))
            for key, v in (("feed", fo), ("rapid", ro), ("spindle", so)):
                lab = self.ov_labels[key]
                lab.setText(f"{v} %")
                lab.setStyleSheet("font-weight:bold" + ("" if v == 100 else
                                                        f";color:{col('warn')}"))
            self.probe_lamp.setText("Sond: KONTAKT" if st.probe else "Sond: ingen kontakt")
            self.probe_lamp.setStyleSheet(f"color:{col('error')};font-weight:bold" if st.probe else "")
            self.position.emit(*st.wpos)
        if self.mode and self.sender.program is not None:
            self.progress.setValue(self.sender.acked)
            el = time.time() - self.started
            txt = f"Tid {_fmt(el)}"
            if self.job_seconds:
                txt += f" av cirka {_fmt(self.job_seconds)}"
            self.job_info.setText(txt)
        self._update_buttons()

    def _finished(self, e):
        mode, self.mode = self.mode, None
        self.progress.setValue(self.progress.maximum())
        if mode == "probe":
            self._append(f"== Mätningen klar ({len(e.data)} mätningar)")
            self._probe_done(e.data)
            return
        self._append(f"== Alla rader skickade: {e.text}")
        nxt = self.job_index + 1
        if nxt < len(self.jobs):
            p, _, tps = self.jobs[nxt]
            tools = ", ".join(dict.fromkeys(tp.tool.name for tp in tps))
            side = " Vänd materialet över styrstiften." if "sida2" in p.name and \
                "sida1" in self.jobs[self.job_index][0].name else ""
            import re
            v_now = re.search(r"_vy(\d)", self.jobs[self.job_index][0].name)
            v_next = re.search(r"_vy(\d)", p.name)
            if v_now and v_next and v_now.group(1) != v_next.group(1):
                n_side = int(v_next.group(1))
                quarter = "två kvarts varv (ett halvt)" if \
                    getattr(self.main.project.model_placement, "sides", 4) == 2 else "ett kvarts varv"
                self._notice(f"Vy {n_side - 1} klar. Lossa stången och vrid den {quarter} MOT DIG "
                             "(ovansidan rullar mot framkanten). Spänn fast den mot samma anslag. "
                             f"Sätt i fräs {tools}. Nolla sedan X mot stångens vänstra ände och Y mot "
                             "framkanten (Hjälp att sätta X/Y), och Z med plattan. "
                             f"Tryck Starta för {p.name}.", "#ef6c00")
                self.job_combo.setCurrentIndex(nxt)
                return
            where = ""
            if self.main.project.probe_reference() is not None and not side \
                    and not self.external:
                where = " vid höjdkartans nollpunkt (knappen Mät Z åker dit)"
            self._notice(f"Klart när maskinen stannat. Nästa: {p.name}. Byt till fräs "
                         f"{tools}.{side} Mät Z med touch plate{where} (X och Y ska vara "
                         "kvar) och tryck Starta.", "#1565c0")
            self.job_combo.setCurrentIndex(nxt)
        else:
            self._notice("Klart! Vänta tills spindeln stannat innan du tar ut delen.", "#2e7d32")

    def closeEvent(self, ev):
        # Fönstret döljs bara; anslutningen ligger kvar tills programmet stängs
        ev.accept()

    def shutdown(self):
        if self.sender.connected:
            self.sender.disconnect()


def _fmt(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def corner_edges(origin: str) -> dict | None:
    """Vilka kanter som sätter X och Y ("low" = vänster/främre, "high" =
    höger/bakre). En axel vars nollpunkt ligger mitt på materialet får None:
    den sätts bäst mitt emellan två kanter. None för mitten (båda axlarna)."""
    from ..project import ORIGIN_XY_FRAC
    fx, fy = ORIGIN_XY_FRAC.get(origin, (0.5, 0.5))
    side = lambda f: "low" if f == 0 else "high" if f == 1 else None
    want = {"X": side(fx), "Y": side(fy)}
    return None if want["X"] is None and want["Y"] is None else want


class XYZeroDialog(QDialog):
    """Sätt X/Y-nollan. Ej modalt, så att man kan jogga i maskinfönstret under tiden."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Sätt X och Y")
        self.setMinimumWidth(580)
        self.marks = {}
        lay = QVBoxLayout(self)
        self.info = QLabel()
        self.info.setWordWrap(True)
        lay.addWidget(self.info)

        g1 = QGroupBox("1. Fräsen står över nollpunkten")
        v1 = QVBoxLayout(g1)
        v1.addWidget(self._note("Jogga så att fräsens mitt står precis över punkten. Snabbt, "
                                "men bara på ögonmått (ca ±0,5 mm)."))
        b = QPushButton("X och Y = 0 här")
        b.clicked.connect(lambda: self._send(zero_commands("XY")[0], "X och Y nollställda här",
                                             "XY", "zero"))
        v1.addWidget(b)
        lay.addWidget(g1)

        g2 = QGroupBox("2. Fräsen nuddar kanten (pappersmetoden)")
        o2 = QVBoxLayout(g2)
        v2 = QGridLayout()
        o2.addWidget(self._note(
            "Stäng av spindeln. Lägg ett papper mot materialets kant och jogga fräsen "
            "mot pappret med 0,1 mm-steg tills pappret precis kläms fast. Fräsen ska stå "
            "<b>utanför</b> materialet, lite under ovansidan. Fräsens radie och pappret räknas "
            "in, så nollan hamnar där den ska vara enligt projektet."))
        self.corner_note = QLabel()
        self.corner_note.setWordWrap(True)
        self.corner_note.setStyleSheet(f"background:{col('note_bg')}; border:1px solid {col('note_border')}; "
                                       "border-radius:4px; padding:6px; color:#1b5e20")
        o2.addWidget(self.corner_note)
        o2.addLayout(v2)
        self.edge_buttons = {}
        self.dia = dspin(3.175, 0.1, 20, 0.05, 3)
        self.paper = dspin(0.1, 0, 2, 0.01, 2)
        self.paper.setToolTip("Vanligt kopieringspapper är ca 0,1 mm. 0 om du inte använder papper.")
        v2.addWidget(QLabel("Fräsens diameter"), 1, 0)
        v2.addWidget(self.dia, 1, 1)
        v2.addWidget(QLabel("Papper"), 1, 2)
        v2.addWidget(self.paper, 1, 3)
        for r, (axis, low, high) in enumerate((("X", "Vänster kant", "Höger kant"),
                                               ("Y", "Främre kant", "Bakre kant")), 2):
            for c, (side, text) in enumerate((("low", low), ("high", high))):
                bt = QPushButton(f"Nuddar {text.lower()}")
                bt.setToolTip(f"Sätter {axis}. Fräsen står utanför materialet och nuddar "
                              f"{text.lower()}" + (" (nedre kanten i bilden)." if (axis, side) == ("Y", "low")
                                                    else " (övre kanten i bilden)." if axis == "Y" else "."))
                bt.clicked.connect(lambda _=False, a=axis, sd=side, t=text: self._edge(a, sd, t))
                v2.addWidget(bt, r, c * 2, 1, 2)
                self.edge_buttons[(axis, side)] = bt
        lay.addWidget(g2)

        g3 = QGroupBox("3. Mitt emellan två kanter")
        o3 = QVBoxLayout(g3)
        v3 = QGridLayout()
        o3.addWidget(self._note(
            "Nudda ena kanten och tryck, nudda andra kanten och tryck, och sätt sedan mitten. "
            "Noggrannast, och materialets mått behöver inte stämma exakt. Fräsens radie "
            "och pappret tar ut varandra. Sätter axeln så att mitten blir materialets mitt."))
        o3.addLayout(v3)
        self.mark_labels = {}
        for r, (axis, low, high) in enumerate((("X", "Vänster", "Höger"),
                                               ("Y", "Främre", "Bakre")), 1):
            b_lo = QPushButton(f"{low} kant här")
            b_hi = QPushButton(f"{high} kant här")
            b_mid = QPushButton(f"Sätt {axis} i mitten")
            b_lo.clicked.connect(lambda _=False, a=axis: self._mark(a, "low"))
            b_hi.clicked.connect(lambda _=False, a=axis: self._mark(a, "high"))
            b_mid.clicked.connect(lambda _=False, a=axis: self._center(a))
            v3.addWidget(b_lo, r * 2 - 1, 0)
            v3.addWidget(b_hi, r * 2 - 1, 1)
            v3.addWidget(b_mid, r * 2 - 1, 2)
            lab = QLabel()
            lab.setStyleSheet(f"color:{col('muted')}")
            lab.setWordWrap(True)
            self.mark_labels[axis] = lab
            v3.addWidget(lab, r * 2, 0, 1, 3)
        lay.addWidget(g3)

        row = QHBoxLayout()
        b_go = QPushButton("Kontroll: åk till X0 Y0")
        b_go.setToolTip("Lyfter till säker höjd och åker till nollpunkten, så att du kan se att den stämmer.")
        b_go.clicked.connect(self.win.goto_zero)
        b_close = QPushButton("Stäng")
        b_close.clicked.connect(self.close)
        row.addWidget(b_go)
        row.addStretch(1)
        row.addWidget(b_close)
        lay.addLayout(row)
        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

    @staticmethod
    def _note(text):
        lab = QLabel(text)
        lab.setWordWrap(True)
        lab.setStyleSheet(f"color: {col('muted')}")
        return lab

    def refresh(self):
        p = self.win.main.project
        s = p.stock
        self.info.setText(
            f"Projektets nollpunkt: <b>{ORIGIN_XY_NAMES.get(s.origin_xy, '?').lower()}</b> "
            f"(ändras under Material). Materialet: {s.width:g} × {s.height:g} mm. "
            "Vänster/höger och främre/bakre gäller som i 2D-vyn (främre = nedre kanten i bilden, "
            "närmast dig på de flesta 3018).")
        self._show_corner(s.origin_xy)
        tps = [tp for tp in self.win.main.toolpaths if tp.moves]
        if self.win.jobs and self.win.job_index < len(self.win.jobs):
            tps = self.win.jobs[self.win.job_index][2] or tps
        if tps:
            self.dia.setValue(tps[0].tool.diameter)
        self._show_marks()

    def _show_corner(self, origin: str):
        """Nollpunkt i ett hörn: bara en X-kant och en Y-kant behövs. Visa vilka."""
        want = corner_edges(origin)
        for (axis, side), bt in self.edge_buttons.items():
            on = want is not None and want[axis] == side
            bt.setText(bt.text().lstrip("★ "))
            if on:
                bt.setText("★ " + bt.text())
            bt.setStyleSheet(f"font-weight: bold; background: {col('accent_bg')};" if on else "")
        if want is None:
            self.corner_note.setText(
                "Nollpunkten är materialets <b>mitt</b>: använd helst steg 3 nedan (mitt "
                "emellan två kanter). Här räcker det också med <b>en X-kant och en Y-kant</b> "
                "om materialets mått stämmer.")
        elif want["X"] is None or want["Y"] is None:
            mid, edge = ("X", "Y") if want["X"] is None else ("Y", "X")
            name = {("X", "low"): "vänster kant", ("X", "high"): "höger kant",
                    ("Y", "low"): "främre kant", ("Y", "high"): "bakre kant"}[(edge, want[edge])]
            self.corner_note.setText(
                f"Nollpunkten är {ORIGIN_XY_NAMES.get(origin, '').lower()}. Nudda <b>{name}</b> "
                f"(sätter {edge}, knappen med ★). {mid} ligger mitt på materialet: använd "
                f"steg 3 nedan för {mid}, eller nudda valfri {mid}-kant om materialets mått stämmer.")
        else:
            x = "vänster" if want["X"] == "low" else "höger"
            y = "främre" if want["Y"] == "low" else "bakre"
            self.corner_note.setText(
                f"<b>Du behöver bara ett X-värde och ett Y-värde.</b> Nollpunkten är "
                f"{ORIGIN_XY_NAMES.get(origin, '').lower()}, så nudda <b>{x} kant</b> "
                f"(sätter X) och <b>{y} kant</b> (sätter Y), de gröna knapparna med ★. "
                "Ordningen spelar ingen roll. De andra två knapparna behövs inte.")

    def _ok(self) -> bool:
        st = self.win.sender.status
        if not self.win.sender.connected:
            self.status.setText("Anslut till maskinen först.")
            self.status.setStyleSheet(f"color:{col('error')}")
            return False
        if not st.state.startswith("Idle"):
            self.status.setText(f"Maskinen måste stå still och vara redo (nu: {st.state}).")
            self.status.setStyleSheet(f"color:{col('error')}")
            return False
        return True

    def _send(self, cmd, text, axes="", kind=""):
        if not self._ok():
            return
        msg = self.win.guarded_set(axes, kind, text) if axes else ""
        if msg:
            self.status.setText("✖ " + msg)
            self.status.setStyleSheet(f"color:{col('error')}")
            self.win._append("!! " + msg)
            return
        self.win.sender.send_line(cmd)
        self.win._append(f"== {text} ({cmd})")
        self.status.setText("✔ " + text)
        self.status.setStyleSheet(f"color:{col('ok')}")

    def _edge(self, axis, side, text):
        cmd = edge_zero_command(axis, side, self.win.main.project.stock, self.dia.value(),
                                self.paper.value())
        self._send(cmd, f"{axis} satt mot {text.lower()}: fräsens mitt = {cmd.split(axis)[-1]} mm",
                   axis, side)

    def _mark(self, axis, side):
        if not self._ok():
            return
        i = "XYZ".index(axis)
        now = self.win.sender.status.mpos[i]
        other = self.marks.get((axis, "high" if side == "low" else "low"))
        if other is not None and abs(other - now) < ZeroGuard.TOL:
            self.status.setText("✖ Fräsen står kvar på första kanten. Jogga till den andra "
                                "kanten först och tryck sedan.")
            self.status.setStyleSheet(f"color:{col('error')}")
            return
        self.marks[(axis, side)] = now
        self._show_marks()

    def _show_marks(self):
        for axis, lab in self.mark_labels.items():
            lo, hi = self.marks.get((axis, "low")), self.marks.get((axis, "high"))
            parts = []
            if lo is not None:
                parts.append(f"första kanten {lo:.3f}")
            if hi is not None:
                parts.append(f"andra kanten {hi:.3f}")
            if lo is not None and hi is not None:
                s = self.win.main.project.stock
                size = s.width if axis == "X" else s.height
                meas = abs(hi - lo) - self.dia.value() - 2 * self.paper.value()
                parts.append(f"uppmätt {meas:.2f} mm (projektet säger {size:g} mm)")
            lab.setText(", ".join(parts) if parts else "Inga kanter mätta ännu (maskinkoordinater).")

    def _center(self, axis):
        lo, hi = self.marks.get((axis, "low")), self.marks.get((axis, "high"))
        if lo is None or hi is None:
            self.status.setText(f"Mät båda kanterna för {axis} först.")
            self.status.setStyleSheet(f"color:{col('error')}")
            return
        i = "XYZ".index(axis)
        now = self.win.sender.status.mpos[i]
        cmd = center_zero_command(axis, lo, hi, now, self.win.main.project.stock)
        self._send(cmd, f"{axis} satt efter mitten mellan kanterna", axis, "center")
