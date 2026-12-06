"""Ritning av en fräs med mått, för verktygsbiblioteket."""
from __future__ import annotations

import math

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QBrush, QFont, QLinearGradient
from PySide6.QtWidgets import QWidget

from ..tools import Tool, VBIT, BALL


class ToolDrawing(QWidget):
    """Visar fräsen från sidan: spännhylsa, skaft och skär, med måttpilar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tool: Tool | None = None
        self.setMinimumSize(230, 300)

    def set_tool(self, tool: Tool | None):
        self.tool = tool
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#ffffff"))
        t = self.tool
        if t is None:
            return
        D, S = t.diameter, t.shank_d()
        fl, so = t.flute_len(), t.stickout_len()
        collet_h = max(6.0, so * 0.25)
        total_h = so + collet_h
        cw_mm = max(S * 1.6, 8.0)
        width_mm = max(D, cw_mm) + 2
        margin_l, margin_r, margin_t, margin_b = 12, 100, 14, 56
        k = min((self.width() - margin_l - margin_r) / width_mm,
                (self.height() - margin_t - margin_b) / total_h)
        cx = margin_l + (self.width() - margin_l - margin_r) / 2
        extra = (self.height() - margin_t - margin_b) - total_h * k
        y0 = margin_t + extra / 2 + total_h * k            # fräsens spets (botten)

        def Y(z):          # z mm ovanför spetsen -> pixel
            return y0 - z * k

        # Spännhylsa (mutter) överst
        cw = cw_mm * k / 2
        nut = QRectF(cx - cw, Y(so + collet_h), 2 * cw, collet_h * k)
        g = QLinearGradient(nut.topLeft(), nut.topRight())
        g.setColorAt(0, QColor("#8a9097")); g.setColorAt(0.5, QColor("#d9dde1")); g.setColorAt(1, QColor("#7b8188"))
        p.setPen(QPen(QColor("#5f6368"), 1))
        p.setBrush(QBrush(g))
        p.drawRoundedRect(nut, 3, 3)

        # Skaft
        rs = S / 2 * k
        shank = QRectF(cx - rs, Y(so), 2 * rs, (so - fl) * k)
        g2 = QLinearGradient(shank.topLeft(), shank.topRight())
        g2.setColorAt(0, QColor("#9aa0a6")); g2.setColorAt(0.45, QColor("#eceff1")); g2.setColorAt(1, QColor("#8d949a"))
        p.setBrush(QBrush(g2))
        p.drawRect(shank)

        # Skär
        r = D / 2 * k
        path = QPainterPath()
        if t.type == VBIT:
            tip = t.tip / 2 * k
            ch = min(t.cone_height(), fl)
            path.moveTo(cx - r, Y(fl))
            path.lineTo(cx - r, Y(ch))
            path.lineTo(cx - tip, Y(0))
            path.lineTo(cx + tip, Y(0))
            path.lineTo(cx + r, Y(ch))
            path.lineTo(cx + r, Y(fl))
        elif t.type == BALL:
            path.moveTo(cx - r, Y(fl))
            path.lineTo(cx - r, Y(D / 2))
            path.arcTo(QRectF(cx - r, Y(D), 2 * r, 2 * r), 180, 180)
            path.lineTo(cx + r, Y(fl))
        else:
            path.addRect(QRectF(cx - r, Y(fl), 2 * r, fl * k))
        path.closeSubpath()
        g3 = QLinearGradient(QPointF(cx - r, 0), QPointF(cx + r, 0))
        g3.setColorAt(0, QColor("#b8860b")); g3.setColorAt(0.45, QColor("#ffd479")); g3.setColorAt(1, QColor("#a8780a"))
        p.setBrush(QBrush(g3))
        p.setPen(QPen(QColor("#7a5a00"), 1))
        p.drawPath(path)
        # Spiralskär (snedstreck) på raka delen
        p.setPen(QPen(QColor(120, 85, 0, 150), 1.2))
        start = t.cone_height() if t.type == VBIT else (D / 2 if t.type == BALL else 0)
        step = max(D * 0.8, 1.0)
        z = start + step * 0.3
        while z + step * 0.5 < fl and t.type != VBIT:
            p.drawLine(QPointF(cx - r, Y(z)), QPointF(cx + r, Y(z + step * 0.5)))
            z += step

        # Mått
        p.setFont(QFont(self.font().family(), 9))
        dim = QPen(QColor("#1565c0"), 1)
        p.setPen(dim)
        xr = cx + max(r, rs, cw) + 14

        def vdim(x, z0, z1, text):
            p.drawLine(QPointF(x, Y(z0)), QPointF(x, Y(z1)))
            for zz in (z0, z1):
                p.drawLine(QPointF(x - 4, Y(zz)), QPointF(x + 4, Y(zz)))
            p.drawText(QPointF(x + 6, (Y(z0) + Y(z1)) / 2 + 4), text)

        vdim(xr, 0, fl, f"skär {fl:.3g}")
        # Utstick: från spetsen upp till spännhylsan
        xs = xr + 50
        p.drawLine(QPointF(xs, Y(0)), QPointF(xs, Y(so)))
        for zz in (0, so):
            p.drawLine(QPointF(xs - 4, Y(zz)), QPointF(xs + 4, Y(zz)))
        p.save()
        p.translate(xs + 12, (Y(0) + Y(so)) / 2)
        p.rotate(-90)
        p.drawText(QPointF(-28, 0), f"utstick {so:g}")
        p.restore()

        def hdim(y, half, text):
            p.drawLine(QPointF(cx - half, y), QPointF(cx + half, y))
            for x in (cx - half, cx + half):
                p.drawLine(QPointF(x, y - 4), QPointF(x, y + 4))
            p.drawText(QRectF(cx - 60, y + 2, 120, 16), Qt.AlignHCenter, text)

        hdim(Y(0) + 14, r, f"Ø {D:g}")
        if abs(S - D) > 0.01:
            hdim(Y(so) + 18, rs, f"skaft Ø {S:g}")
        if t.type == VBIT:
            p.drawText(QRectF(cx - 90, Y(0) + 30, 180, 16), Qt.AlignHCenter,
                       f"{t.angle:g}° V, spets Ø {t.tip:g}")
