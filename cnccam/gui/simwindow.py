"""Fönster för låtsas-CNC:n: läge, position, banan ovanifrån och logg."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QPointF
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QComboBox, QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QSplitter, QVBoxLayout, QWidget)

from ..grblsim import GrblSim, Server
from .theme import col


class TrailView(QWidget):
    """Banan ovanifrån i arbetskoordinater: grå = snabb, blå = fräsning."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(360, 260)
        self.segs = []          # (x0, y0, x1, y1, cutting)
        self.pos = (0.0, 0.0, 0.0)

    def add(self, a, b, cutting):
        if a[:2] != b[:2] or cutting:
            self.segs.append((a[0], a[1], b[0], b[1], cutting))
            if len(self.segs) > 60000:
                self.segs = self.segs[-50000:]
        self.pos = b
        self.update()

    def clear(self):
        self.segs.clear()
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#fafafa"))
        xs = [s[0] for s in self.segs] + [s[2] for s in self.segs] + [0, 10, self.pos[0]]
        ys = [s[1] for s in self.segs] + [s[3] for s in self.segs] + [0, 10, self.pos[1]]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        m = 20
        sc = min((self.width() - 2 * m) / max(x1 - x0, 1e-6), (self.height() - 2 * m) / max(y1 - y0, 1e-6))
        tr = lambda x, y: QPointF(m + (x - x0) * sc, self.height() - m - (y - y0) * sc)
        p.setPen(QPen(QColor("#e53935"), 1.5))
        p.drawLine(tr(0, 0), tr(5 / sc * 20 if sc else 5, 0))
        p.setPen(QPen(QColor("#43a047"), 1.5))
        p.drawLine(tr(0, 0), tr(0, 5 / sc * 20 if sc else 5))
        grey = QPen(QColor("#bdbdbd"), 1, Qt.DashLine)
        blue = QPen(QColor("#1e88e5"), 1.2)
        for a, b, c, d, cut in self.segs:
            p.setPen(blue if cut else grey)
            p.drawLine(tr(a, b), tr(c, d))
        p.setPen(QPen(QColor("#ff6f00"), 2))
        p.setBrush(QColor("#ffb74d"))
        p.drawEllipse(tr(self.pos[0], self.pos[1]), 5, 5)


class SimWindow(QWidget):
    def __init__(self, port, speed, filelog, logpath):
        super().__init__()
        self.setWindowTitle(f"Låtsas-CNC (GRBL 1.1) – socket://localhost:{port}")
        self.resize(1000, 640)
        self.pending = []
        self.filelog = filelog

        def log(text):
            self.pending.append(text)
            filelog(text)
        self.sim = GrblSim(log, speed)
        self.server = Server(self.sim, port, log)
        self.server.start()

        big = QFont()
        big.setPointSize(15)
        big.setBold(True)
        self.state = QLabel("Idle")
        self.state.setFont(big)
        self.wpos = QLabel()
        self.wpos.setFont(big)
        self.mpos = QLabel()
        self.info = QLabel()
        self.speed = QComboBox()
        for v in (1, 2, 5, 10, 50):
            self.speed.addItem(f"Hastighet ×{v}", v)
        self.speed.setCurrentIndex(max(0, self.speed.findData(int(speed))))
        self.speed.currentIndexChanged.connect(lambda: setattr(self.sim, "speed",
                                                               float(self.speed.currentData())))
        from PySide6.QtWidgets import QDoubleSpinBox
        self.plate = QDoubleSpinBox()
        self.plate.setRange(0, 50)
        self.plate.setDecimals(2)
        self.plate.setPrefix("Touch plate ")
        self.plate.setSuffix(" mm")
        self.plate.setToolTip("Låtsas att en touch plate ligger under fräsen (för Z-mätning).\n"
                              "Sätt 0 för höjdkarta (sonden känner direkt på ytan).")
        self.plate.setValue(15.0)
        self.sim.plate = 15.0
        self.plate.valueChanged.connect(lambda v: setattr(self.sim, "plate", v))
        clear = QPushButton("Rensa")
        clear.clicked.connect(self._clear)
        top = QHBoxLayout()
        top.addWidget(self.state)
        top.addSpacing(20)
        top.addWidget(self.wpos)
        top.addStretch(1)
        top.addWidget(self.plate)
        top.addWidget(self.speed)
        top.addWidget(clear)

        self.trail = TrailView()
        self.logview = QPlainTextEdit()
        self.logview.setReadOnly(True)
        self.logview.setMaximumBlockCount(20000)
        self.logview.setFont(QFont("monospace"))
        split = QSplitter()
        split.addWidget(self.trail)
        split.addWidget(self.logview)
        split.setSizes([500, 500])

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.mpos)
        lay.addWidget(self.info)
        lay.addWidget(split, 1)
        hint = QLabel(f"I POcam: Skicka > port <b>socket://localhost:{port}</b>.  Logg: {logpath}")
        hint.setStyleSheet(f"color: {col('muted')}")
        lay.addWidget(hint)

        self.last = self.sim.wpos()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(33)

    def _clear(self):
        self.trail.clear()
        self.logview.clear()

    def _poll(self):
        if self.pending:
            lines, self.pending = self.pending, []
            self.logview.appendPlainText("\n".join(lines))
        s = self.sim
        with s.lock:
            w = s.wpos()
            m = list(s.mpos)
            st = "Hold" if s.hold else s.state
            cutting = s.cur is not None and s.cur[0] == "move" and s.motion != 0 or s.state == "Jog"
            info = (f"Matning {s.feed:.0f} mm/min   Spindel {'PÅ S%.0f' % s.spindle if s.spindle_on else 'av'}"
                    f"   Rader {s.lines_in}   Kö {len(s.queue)}/15   Buffert {len(s.rx)}/128"
                    + ("   ⚠ BUFFERTEN SVÄMMADE ÖVER" if s.overflow else ""))
        colors = {"Idle": "#2e7d32", "Run": "#1565c0", "Hold": "#ef6c00", "Alarm": "#c62828",
                  "Jog": "#6a1b9a"}
        self.state.setText(st)
        self.state.setStyleSheet(f"color: {colors.get(st, '#000')}")
        self.wpos.setText(f"X {w[0]:9.3f}   Y {w[1]:9.3f}   Z {w[2]:9.3f}")
        self.mpos.setText(f"Maskinposition: X {m[0]:.3f}  Y {m[1]:.3f}  Z {m[2]:.3f}")
        self.info.setText(info)
        if w != self.last:
            self.trail.add(self.last, w, cutting and w[2] < 0.001 + 0 * w[2])
            self.last = w


def run_window(port, speed, filelog, logpath):
    app = QApplication.instance() or QApplication([])
    w = SimWindow(port, speed, filelog, logpath)
    w.show()
    app.exec()
