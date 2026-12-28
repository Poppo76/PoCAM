"""3D-vy av material, 3D-modell och verktygsbanor (OpenGL via pyqtgraph).

Vänster musknapp vrider vyn, mittenknapp (eller Ctrl + vänster) flyttar den,
scrollhjulet zoomar. Ett klick (utan att dra) på 3D-modellen talar om vad
man klickade på: en ficka, ett hål, en plan yta eller en kant, och vad som
kan fräsas där. Under musen visas modellens Z (höjd) hela tiden.
"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                               QFrame)

try:
    import pyqtgraph.opengl as gl
    from .glbase import GLView
    HAVE_GL = True
except Exception:  # pragma: no cover - saknar OpenGL
    HAVE_GL = False

from .theme import is_dark
from ..toolpath import Toolpath, RAPID, PLUNGE


def _box_mesh(w, h, t):
    v = np.array([[0, 0, -t], [w, 0, -t], [w, h, -t], [0, h, -t],
                  [0, 0, 0], [w, 0, 0], [w, h, 0], [0, h, 0]], dtype=float)
    f = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
                  [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    return v, f


def shade_colors(tris: np.ndarray, base=(0.62, 0.8, 1.0)) -> np.ndarray:
    """En färg per triangel: ljusare ju mer ytan vetter mot ljuset. Plana,
    uppåtvända ytor blir ljusast, väggar mörkare (så att fickor och hål syns)."""
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    ln = np.linalg.norm(n, axis=1)
    ln[ln < 1e-15] = 1.0
    n = n / ln[:, None]
    L = np.array([0.35, -0.45, 0.82])
    L = L / np.linalg.norm(L)
    k = 0.32 + 0.68 * np.abs(n @ L)          # abs: fel vända trianglar blir också ljusa
    c = np.empty((len(tris), 4), np.float32)
    c[:, :3] = np.asarray(base)[None, :] * k[:, None]
    c[:, 3] = 1.0
    return c


# Färdiga vyer: (namn, elevation, azimut)
VIEWS = {
    "top": ("Uppifrån", 90, -90),
    "front": ("Framifrån", 0, -90),
    "side": ("Från höger", 0, 0),
    "iso": ("3D", 35, -60),
}

# Vändningar av modellen: nyckel -> (text, verktygstips)
FLIPS = {
    "flip": ("⇅ Vänd", "Vänd modellen upp och ner (undersidan blir ovansida)"),
    "tip_x": ("⤵ Tippa framåt", "Tippa modellen ett kvarts varv framåt (runt X)"),
    "tip_y": ("⤷ Tippa åt sidan", "Tippa modellen ett kvarts varv åt sidan (runt Y)"),
    "turn": ("↻ Vrid 90°", "Vrid modellen ett kvarts varv runt Z (sett uppifrån)"),
}

HINT = ("Klicka på modellen: ficka, hål, plan yta eller kant. "
        "Dra för att vrida, scrolla för att zooma.")
HINT_EMPTY = "Vänster musknapp vrider, mittenknapp flyttar, scrollhjulet zoomar."


if HAVE_GL:
    class PickView(GLView):
        """GLViewWidget som skiljer på klick och dragning, och kan räkna ut
        strålen genom en punkt i fönstret."""
        clicked = Signal(object, object)      # (QPointF lokal, QPoint global)
        hovered = Signal(object)              # QPointF eller None (musen lämnade)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.setMouseTracking(True)
            self._press = None
            self._dragged = False

        def mousePressEvent(self, ev):
            self._press = ev.position()
            self._dragged = False
            super().mousePressEvent(ev)

        def mouseMoveEvent(self, ev):
            if ev.buttons() == Qt.NoButton:
                self.hovered.emit(ev.position())
                return
            if self._press is not None and (ev.position() - self._press).manhattanLength() > 4:
                self._dragged = True
            super().mouseMoveEvent(ev)

        def mouseReleaseEvent(self, ev):
            if self._press is not None and not self._dragged and \
                    ev.button() in (Qt.LeftButton, Qt.RightButton):
                self.clicked.emit(ev.position(), ev.globalPosition().toPoint())
            self._press = None
            super().mouseReleaseEvent(ev)

        def leaveEvent(self, ev):
            self.hovered.emit(None)
            super().leaveEvent(ev)

        def ray(self, pos):
            """(start, riktning) för strålen genom punkten pos i fönstret."""
            from PySide6.QtGui import QVector3D
            vp = self.getViewport()
            m = self.projectionMatrix(vp, vp) * self.viewMatrix()
            inv, ok = m.inverted()
            if not ok:
                return None
            w, h = max(self.width(), 1), max(self.height(), 1)
            x = 2.0 * pos.x() / w - 1.0
            y = 1.0 - 2.0 * pos.y() / h
            a = inv.map(QVector3D(x, y, -1.0))
            b = inv.map(QVector3D(x, y, 1.0))
            o = np.array([a.x(), a.y(), a.z()], float)
            d = np.array([b.x() - a.x(), b.y() - a.y(), b.z() - a.z()], float)
            n = np.linalg.norm(d)
            if n < 1e-12:
                return None
            return o, d / n


class ToolpathView3D(QWidget):
    # (triangelns index, punkt (x, y, z), (u, v), global QPoint)
    model_clicked = Signal(int, object, object, object)
    view_flip = Signal(str)          # en nyckel i FLIPS
    true_scale = Signal()            # knappen "Gör 1:1"

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.items = []
        self.hl_items = []
        self._model = None
        self._stock = None
        self._origin_bottom = False
        self._thickness = 0.0
        self._hover_pos = None
        if not HAVE_GL:
            lay.addWidget(QLabel("3D-vyn kräver OpenGL (paketet PyOpenGL)."))
            self.view = None
            return

        # --- verktygsrad: färdiga vyer och vändning av modellen
        bar = QFrame()
        bar.setObjectName("view3dbar")
        hb = QHBoxLayout(bar)
        hb.setContentsMargins(6, 3, 6, 3)
        hb.setSpacing(4)
        hb.addWidget(QLabel("Vy:"))
        self.view_buttons = {}
        for key, (name, _e, _a) in VIEWS.items():
            b = QPushButton(name)
            b.setToolTip("Snett ovanifrån (standard)" if key == "iso" else
                         f"Titta på modellen {name.lower()}")
            b.clicked.connect(lambda _=False, k=key: self.set_view(k))
            hb.addWidget(b)
            self.view_buttons[key] = b
        hb.addSpacing(12)
        self.flip_label = QLabel("Modellen:")
        hb.addWidget(self.flip_label)
        self.flip_buttons = {}
        for key, (name, tip) in FLIPS.items():
            b = QPushButton(name)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, k=key: self.view_flip.emit(k))
            hb.addWidget(b)
            self.flip_buttons[key] = b
        hb.addStretch(1)
        lay.addWidget(bar)

        self.view = PickView()
        self.view.setBackgroundColor("#2b3038" if is_dark() else "#20242a")
        self.view.clicked.connect(self._clicked)
        self.view.hovered.connect(self._hovered)
        lay.addWidget(self.view, 1)

        # --- rad längst ner: Z under musen och om Z stämmer med STL-filen
        foot = QFrame()
        foot.setObjectName("view3dfoot")
        fb = QHBoxLayout(foot)
        fb.setContentsMargins(6, 3, 6, 3)
        self.z_label = QLabel(HINT_EMPTY)
        self.z_label.setMinimumWidth(200)
        fb.addWidget(self.z_label, 1)
        self.scale_label = QLabel("")
        fb.addWidget(self.scale_label)
        self.scale_btn = QPushButton("Gör 1:1")
        self.scale_btn.setToolTip("Skala 100 % och modellens egen höjd, så att alla Z-värden "
                                  "blir exakt som i STL-filen")
        self.scale_btn.clicked.connect(self.true_scale.emit)
        self.scale_btn.hide()
        fb.addWidget(self.scale_btn)
        lay.addWidget(foot)
        self._set_model_controls(False)

        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(40)
        self._hover_timer.timeout.connect(self._update_hover)

    # ------------------------------------------------------------- innehåll
    def _set_model_controls(self, on: bool):
        if self.view is None:
            return
        self.flip_label.setVisible(on)
        for b in self.flip_buttons.values():
            b.setVisible(on)
        if not on:
            self.z_label.setText(HINT_EMPTY)
            self.scale_label.setText("")
            self.scale_btn.hide()

    def set_scale_status(self, text: str, warn: bool):
        """Visa om modellens Z stämmer med STL-filen (1:1)."""
        if self.view is None:
            return
        self.scale_label.setText(text)
        self.scale_label.setStyleSheet("color: #ff9f43; font-weight: bold;" if warn
                                       else "color: #5cc97b;")
        self.scale_btn.setVisible(warn and self._model is not None)

    def set_origin_bottom(self, on: bool, thickness: float):
        self._origin_bottom = bool(on)
        self._thickness = float(thickness)

    def set_content(self, drawing, stock, toolpaths: list[Toolpath], reset_camera=False,
                    model=None):
        if self.view is None:
            return
        for it in self.items + self.hl_items:
            self.view.removeItem(it)
        self.items = []
        self.hl_items = []
        self._stock = stock
        self._model = model if model is not None and len(model) else None
        self._set_model_controls(self._model is not None)
        if self._model is not None and self.z_label.text() == HINT_EMPTY:
            self.z_label.setText(HINT)

        grid = gl.GLGridItem()
        grid.setSize(max(stock.width, 50) * 1.6, max(stock.height, 50) * 1.6)
        grid.setSpacing(10, 10)
        grid.translate(stock.width / 2, stock.height / 2, -stock.thickness)
        grid.setColor((255, 255, 255, 40))
        self._add(grid)

        v, f = _box_mesh(stock.width, stock.height, stock.thickness)
        # Med en 3D-modell visas bara materialets kanter: ytorna ligger annars i
        # samma plan som modellens ovansida och flimrar, och skymmer modellen
        has_model = model is not None and len(model) > 0
        mesh = gl.GLMeshItem(vertexes=v, faces=f, color=(0.87, 0.74, 0.52, 0.18),
                             smooth=False, drawEdges=True, edgeColor=(0.9, 0.8, 0.6, 0.6),
                             drawFaces=not has_model, glOptions="translucent")
        self._add(mesh)

        # Axlar i nollpunkten: X röd, Y grön, Z blå
        for d, c in (((10, 0, 0), (1, 0.2, 0.2, 1)), ((0, 10, 0), (0.2, 1, 0.2, 1)),
                     ((0, 0, 10), (0.3, 0.5, 1, 1))):
            o = np.array(stock.origin())
            self._add(gl.GLLinePlotItem(pos=np.array([o, o + d]), color=c, width=3))

        if drawing:
            for s in drawing.shapes:
                pts = np.column_stack([s.points, np.zeros(len(s.points))])
                self._add(gl.GLLinePlotItem(pos=pts, color=(1, 1, 1, 0.5), width=1,
                                            mode="line_strip"))

        if self._model is not None:
            verts = self._model.reshape(-1, 3).astype(np.float32)
            faces = np.arange(len(verts), dtype=np.uint32).reshape(-1, 3)
            # Tätare färg än förut, så att man ser vad man klickar på; banorna
            # syns ändå genom den
            # Hel (ogenomskinlig) modell: lätt att se vad man klickar på. Banorna
            # ritas ovanpå i den här vyn (de ligger på eller ovanför modellen).
            # Ljuset räknas här (fast ljus snett ovanifrån) i stället för i OpenGL:
            # samma utseende på alla datorer, och plana ytor syns tydligt
            # Med banor blir modellen halvgenomskinlig, så att banorna (som ligger
            # på ytan vid 3D fin) syns
            has_paths = any(len(tp.moves) for tp in toolpaths)
            cols = shade_colors(self._model)
            if has_paths:
                cols[:, 3] = 0.55
            self._add(gl.GLMeshItem(vertexes=verts, faces=faces, faceColors=cols, smooth=False,
                                    glOptions="translucent" if has_paths else "opaque"))

        segs = {RAPID: [], "cut": [], PLUNGE: []}
        for tp in toolpaths:
            mv = tp.moves
            for a, b in zip(mv, mv[1:]):
                key = RAPID if b.kind == RAPID else (PLUNGE if b.kind == PLUNGE else "cut")
                segs[key].append((a.x, a.y, a.z))
                segs[key].append((b.x, b.y, b.z))
        colors = {RAPID: (1, 0.25, 0.25, 0.45), "cut": (0.3, 0.7, 1, 1), PLUNGE: (1, 0.7, 0.1, 1)}
        for key, pts in segs.items():
            if pts:
                self._add(gl.GLLinePlotItem(pos=np.array(pts), color=colors[key], width=1.5,
                                            mode="lines", antialias=True))
        if reset_camera:
            self.reset_camera(stock)

    def set_highlight(self, outlines, point=None):
        """Rita det man klickade på: konturer [(polygon, z)] och en punkt."""
        if self.view is None:
            return
        for it in self.hl_items:
            self.view.removeItem(it)
        self.hl_items = []
        for poly, z in outlines or []:
            for p in getattr(poly, "geoms", [poly]):
                for ring in [p.exterior, *p.interiors]:
                    xy = np.asarray(ring.coords)[:, :2]
                    pts = np.column_stack([xy, np.full(len(xy), z + 0.02)])
                    it = gl.GLLinePlotItem(pos=pts, color=(1.0, 0.85, 0.1, 1), width=3,
                                           mode="line_strip", antialias=True)
                    it.setGLOptions("additive")      # syns genom modellen från alla håll
                    self.view.addItem(it)
                    self.hl_items.append(it)
        if point is not None:
            it = gl.GLScatterPlotItem(pos=np.array([point], float), color=(1, 0.3, 0.6, 1),
                                      size=12)
            it.setGLOptions("additive")
            self.view.addItem(it)
            self.hl_items.append(it)

    # ------------------------------------------------------------- kamera
    def reset_camera(self, stock):
        if self.view is None:
            return
        self.set_view("iso", stock)

    def set_view(self, key: str, stock=None):
        if self.view is None:
            return
        from PySide6.QtGui import QVector3D
        stock = stock or self._stock
        if stock is None:
            return
        _name, elev, azim = VIEWS.get(key, VIEWS["iso"])
        size = max(stock.width, stock.height)
        self.view.setCameraPosition(pos=QVector3D(stock.width / 2, stock.height / 2,
                                                  -stock.thickness / 2),
                                    distance=size * (1.8 if key == "iso" else 1.6),
                                    elevation=elev, azimuth=azim)

    # ------------------------------------------------------------- mus
    def pick(self, pos):
        """(index, punkt, uv) för modellen under punkten pos i fönstret, eller None."""
        if self.view is None or self._model is None:
            return None
        r = self.view.ray(pos)
        if r is None:
            return None
        from ..stlpick import ray_hit
        return ray_hit(self._model, *r)

    def _clicked(self, pos, gpos):
        h = self.pick(pos)
        if h is None:
            self.set_highlight([])
            return
        self.model_clicked.emit(h[0], h[1], h[2], gpos)

    def _hovered(self, pos):
        self._hover_pos = pos
        if self._model is None or len(self._model) > 400_000:
            return                   # ingen modell, eller för stor för att följa musen
        self._hover_timer.start()

    def z_text(self, z: float) -> str:
        from ..stlpick import fmt_mm
        txt = f"Under musen: Z {fmt_mm(z)}"
        if self._origin_bottom:
            txt += f" (G-kod: Z {fmt_mm(z + self._thickness)})"
        return txt

    def _update_hover(self):
        if self._hover_pos is None or self._model is None:
            self.z_label.setText(HINT if self._model is not None else HINT_EMPTY)
            return
        h = self.pick(self._hover_pos)
        if h is None:
            self.z_label.setText(HINT)
            return
        self.z_label.setText(self.z_text(float(h[1][2])) + ". Klicka för att fräsa här.")

    def _add(self, item):
        self.view.addItem(item)
        self.items.append(item)
