"""Text till former, med typsnitten som finns på datorn (via Qt).

Varje bokstav blir slutna former (kontur och hål, t.ex. i "o" och "A"),
som sedan kan V-carvas, fickfräsas, graveras eller skäras ut.
"""
from __future__ import annotations

import numpy as np

from .geometry import Shape


def text_shapes(text: str, font: str = "Sans Serif", height: float = 10.0, x: float = 0.0,
                y: float = 0.0, bold: bool = False, line_spacing: float = 1.3) -> list[Shape]:
    """Gör om text till former. (x, y) är nedre vänstra hörnet, `height` är
    höjden på stora bokstäver i mm. Flera rader skiljs med radbrytning."""
    from PySide6.QtGui import QFont, QFontMetricsF, QPainterPath, QGuiApplication
    if QGuiApplication.instance() is None:
        raise RuntimeError("text_shapes kräver att Qt är startat")
    f = QFont(font)
    f.setPointSizeF(100.0)        # stor storlek för noggranna kurvor, skalas sedan om
    f.setBold(bold)
    fm = QFontMetricsF(f)
    cap = fm.capHeight() or fm.ascent() * 0.7
    k = height / cap
    path = QPainterPath()
    lines = text.split("\n")
    for n, line in enumerate(lines):
        # Qt har Y nedåt, så raderna läggs uppifrån och ner
        path.addText(0.0, n * fm.height() * line_spacing, f, line)
    shapes: list[Shape] = []
    polys = path.toSubpathPolygons()
    all_pts = []
    for poly in polys:
        pts = np.array([(p.x(), -p.y()) for p in poly], dtype=float) * k
        if len(pts) < 3:
            continue
        if np.linalg.norm(pts[0] - pts[-1]) > 1e-9:
            pts = np.vstack([pts, pts[0]])
        all_pts.append(pts)
    if not all_pts:
        return []
    allp = np.vstack(all_pts)
    shift = np.array([x, y]) - allp.min(axis=0)
    for pts in all_pts:
        shapes.append(Shape(pts + shift, True, None, "TEXT"))
    return shapes
