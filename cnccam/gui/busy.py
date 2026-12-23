"""Laddningsindikator: en snurra som visar att POcam arbetar.

* ``Spinner``: en liten snurrande båge (ritas själv, följer temats accentfärg).
* ``BusyBadge``: snurra + text. Huvudfönstret har en i statusraden och guiden
  en i sin nederkant. Alla märken som är registrerade i fönstret visar samma sak.
* ``busy(win, text)``: för saker som körs direkt (läsa in STL, öppna projekt,
  bygga simuleringen …). Visar snurran och timglaset medan blocket körs.
  Snurran står still då (programmet är upptaget), men den syns, och den snurrar
  så fort något räknas i bakgrunden (t.ex. banorna).
"""
from __future__ import annotations

from contextlib import contextmanager

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QWidget

from .theme import col

STEP_MS = 40              # 25 bilder i sekunden
STEP_DEG = 12


def draw_spinner(p: QPainter, rect: QRectF, angle: float, color: QColor | None = None):
    """Rita snurran (en svag ring och en båge som går runt) i ``rect``."""
    color = QColor(color or col("accent"))
    w = max(2.0, rect.width() / 7)
    r = rect.adjusted(w / 2, w / 2, -w / 2, -w / 2)
    p.setRenderHint(QPainter.Antialiasing)
    ring = QColor(color)
    ring.setAlpha(55)
    p.setPen(QPen(ring, w))
    p.drawEllipse(r)
    pen = QPen(color, w)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.drawArc(r, int(-angle * 16), 100 * 16)


def spinner_icon(angle: float, size: int = 20, color: QColor | None = None) -> QIcon:
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    draw_spinner(p, QRectF(1, 1, size - 2, size - 2), angle, color)
    p.end()
    ic = QIcon()
    for mode in (QIcon.Normal, QIcon.Disabled, QIcon.Active):
        ic.addPixmap(pm, mode)      # knappen är avstängd medan den räknar: ingen gråton
    return ic


class Spinner(QWidget):
    def __init__(self, size: int = 16, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.angle = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(STEP_MS)
        self.timer.timeout.connect(self._tick)

    def _tick(self):
        self.angle = (self.angle + STEP_DEG) % 360
        self.update()

    def start(self):
        if not self.timer.isActive():
            self.timer.start()

    def stop(self):
        self.timer.stop()

    @property
    def spinning(self) -> bool:
        return self.timer.isActive()

    def paintEvent(self, _ev):
        p = QPainter(self)
        draw_spinner(p, QRectF(1, 1, self.width() - 2, self.height() - 2), self.angle)
        p.end()


class BusyBadge(QWidget):
    """Snurra + text. Syns bara när något pågår.

    ``detailed``: visa vad beräkningen håller på med och hur långt den kommit
    (guiden), i stället för bara »Räknar fräsbanor …« (statusraden har redan
    en förloppsmätare)."""

    def __init__(self, size: int = 16, parent=None, detailed: bool = False):
        super().__init__(parent)
        self.detailed = detailed
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 0, 6, 0)
        lay.setSpacing(6)
        self.spinner = Spinner(size, self)
        self.label = QLabel(self)
        self.label.setStyleSheet(f"color: {col('muted')}")
        lay.addWidget(self.spinner)
        lay.addWidget(self.label)
        self.hide()

    @property
    def active(self) -> bool:
        return not self.isHidden()

    @property
    def text(self) -> str:
        return self.label.text()

    def start(self, text: str = ""):
        self.set_text(text)
        self.show()
        self.spinner.start()

    def set_text(self, text: str):
        self.label.setText(text)
        self.label.setVisible(bool(text))

    def stop(self):
        self.spinner.stop()
        self.hide()

    def paint_now(self):
        """Rita direkt, även om programmet är upptaget resten av blocket."""
        if not self.isVisible() or self.paintingActive():
            return
        top = self.window()
        lay = self.parentWidget().layout() if self.parentWidget() else None
        if lay is not None:
            lay.activate()
        if top is not None and top.layout() is not None:
            top.layout().activate()
        self.repaint()


class BusyState:
    """Håller ordning på fönstrets märken och vad som pågår.

    Två saker kan pågå samtidigt: något som körs direkt (``busy``) och
    beräkningen av banorna i bakgrunden. Det senast startade visas."""

    def __init__(self):
        self.badges: list[BusyBadge] = []
        self.stack: list[str] = []         # direkta jobb (kan vara nästlade)
        self.background: str | None = None
        self.detail: str | None = None     # t.ex. »3D finish – 45 %«

    def add(self, badge: BusyBadge):
        if badge not in self.badges:
            self.badges.append(badge)
        self._show()

    def remove(self, badge: BusyBadge):
        if badge in self.badges:
            self.badges.remove(badge)

    @property
    def text(self) -> str | None:
        if self.stack:
            return self.stack[-1]
        return self.background

    @property
    def active(self) -> bool:
        return bool(self.stack) or self.background is not None

    def _show(self, paint: bool = False):
        for b in list(self.badges):
            text = self.text
            if b.detailed and not self.stack and self.detail:
                text = self.detail
            try:
                if text is None:
                    b.stop()
                else:
                    b.start(text)
                    if paint:
                        b.paint_now()
            except RuntimeError:          # fönstret är stängt
                self.badges.remove(b)

    def push(self, text: str):
        self.stack.append(text)
        self._show(paint=True)

    def pop(self):
        if self.stack:
            self.stack.pop()
        self._show()

    def set_background(self, text: str | None, detail: str | None = None):
        self.background = text
        self.detail = detail if text is not None else None
        self._show()


def state_of(win) -> BusyState | None:
    return getattr(win, "busy_state", None)


@contextmanager
def busy(win, text: str):
    """Visa snurran och timglaset medan blocket körs."""
    st = state_of(win)
    QApplication.setOverrideCursor(Qt.WaitCursor)
    if st is not None:
        st.push(text)
    try:
        yield
    finally:
        if st is not None:
            st.pop()
        QApplication.restoreOverrideCursor()


@contextmanager
def not_busy():
    """Normal muspekare under t.ex. en fråga mitt i ett ``busy``-block."""
    n = 0
    while QApplication.overrideCursor() is not None and n < 20:
        QApplication.restoreOverrideCursor()
        n += 1
    try:
        yield
    finally:
        for _ in range(n):
            QApplication.setOverrideCursor(Qt.WaitCursor)
