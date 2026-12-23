"""2D-vy av ritningen. Klicka för att markera former, Ctrl-klick för flera,
dra en ruta för att markera många. Mittenknapp eller högerknapp panorerar,
scrollhjulet zoomar."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QRectF, QPointF, QEvent
from PySide6.QtGui import (QBrush, QCursor, QColor, QPainter, QPainterPath, QPainterPathStroker,
                           QPen)
from PySide6.QtWidgets import (QGraphicsPathItem, QGraphicsScene, QGraphicsView, QGraphicsItem,
                               QGraphicsRectItem)

from ..geometry import Drawing
from ..toolpath import Toolpath, RAPID

from .theme import col, is_dark

# Färgerna följer temat (mörkt: ljusa linjer på mörk botten, som i ett CAD-program)
COL_SHAPE = QColor(col("shape"))
COL_SELECTED = QColor(col("selected"))
COL_OP = QColor(col("op"))
COL_HOVER = QColor(col("hover"))
COL_FEED = QColor(91, 157, 255, 210) if is_dark() else QColor(30, 110, 220, 200)
COL_RAPID = QColor(255, 107, 107, 150) if is_dark() else QColor(220, 40, 40, 140)
COL_STOCK = QColor(201, 165, 107, 38) if is_dark() else QColor(222, 196, 150, 120)


COL_CLAMP = QColor(255, 140, 40, 150)
COL_CLAMP_EDGE = QColor(230, 110, 20)


class ClampItem(QGraphicsRectItem):
    """Ett spännjärn sett ovanifrån. Dra det för att flytta det, dubbelklicka
    för att ändra eller ta bort."""

    def __init__(self, index: int, c: dict, margin: float):
        super().__init__(QRectF(c["x"], c["y"], c["w"], c["h"]))
        self.index = index
        self.active = False
        self.update_pen()
        self.setBrush(QBrush(COL_CLAMP, Qt.BDiagPattern))
        self.setZValue(900)
        self._handles = []
        from ..clamps import clamp_name
        from ..i18n import tr
        self.setToolTip(tr(f"{clamp_name(c, index)}: {c['w']:g} × {c['h']:g} mm, "
                           f"{c['z']:g} mm högt. Banorna håller {margin:g} mm avstånd. "
                           "Dra för att flytta, dra i en kant eller ett hörn för att "
                           "ändra storleken. R vrider, Delete tar bort, dubbelklicka för mått."))
        if margin > 0:
            r = QRectF(c["x"] - margin, c["y"] - margin, c["w"] + 2 * margin, c["h"] + 2 * margin)
            m = QGraphicsRectItem(r, self)
            mp = QPen(COL_CLAMP_EDGE, 1.0, Qt.DashLine)
            mp.setCosmetic(True)
            m.setPen(mp)
            m.setBrush(Qt.NoBrush)
            m.setAcceptedMouseButtons(Qt.NoButton)

    def update_pen(self):
        pen = QPen(QColor(COL_SELECTED) if self.active else COL_CLAMP_EDGE,
                   2.6 if self.active else 1.6)
        pen.setCosmetic(True)
        self.setPen(pen)

    def set_active(self, on: bool):
        self.active = on
        self.update_pen()
        for h in self._handles:
            if h.scene() is not None:
                h.scene().removeItem(h)
        self._handles = []
        if on:
            # Handtag i hörnen och mitt på kanterna: dra i dem för att ändra storleken
            for _ in range(8):
                h = QGraphicsRectItem(-4, -4, 8, 8, self)
                h.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
                h.setPen(QPen(QColor("#1d2327"), 1))
                h.setBrush(QBrush(QColor("#ffffff")))
                h.setAcceptedMouseButtons(Qt.NoButton)
                h.setZValue(1)
                self._handles.append(h)
            self.place_handles()

    def place_handles(self):
        r = self.rect()
        xs = (r.left(), r.center().x(), r.right())
        ys = (r.top(), r.center().y(), r.bottom())
        pts = [(x, y) for y in ys for x in xs if (x, y) != (xs[1], ys[1])]
        for h, (x, y) in zip(self._handles, pts):
            h.setPos(x, y)

    def set_live_rect(self, r: QRectF):
        """Under storleksändring: visa den nya storleken (avståndsramen göms)."""
        self.setRect(r)
        for ch in self.childItems():
            if ch not in self._handles:
                ch.setVisible(False)
        self.place_handles()


def tab_zone_path(toolpaths) -> tuple[QPainterPath, int]:
    """Alla hållflikars kroppar (tab_zones) som en ritväg, och antalet flikar."""
    path = QPainterPath()
    n = 0
    for tp in toolpaths:
        for poly, _z in getattr(tp, "tab_zones", None) or []:
            geoms = getattr(poly, "geoms", None) or [poly]
            for g in geoms:
                if g.is_empty or not hasattr(g, "exterior"):
                    continue
                pts = list(g.exterior.coords)
                if len(pts) < 3:
                    continue
                path.moveTo(pts[0][0], pts[0][1])
                for x, y in pts[1:]:
                    path.lineTo(x, y)
                path.closeSubpath()
                n += 1
    return path, n


class TabHandle(QGraphicsRectItem):
    """En hållflik i ritningen. Dra den längs banan för att flytta fliken."""

    def __init__(self, view, x: float, y: float):
        super().__init__(-6, -6, 12, 12)
        self.view = view
        self.setPos(x, y)
        # Samma storlek på skärmen oavsett zoom
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
        self.setFlag(QGraphicsItem.ItemIsMovable, True)
        self.setCursor(Qt.SizeAllCursor)
        self.setZValue(900)
        self.setPen(QPen(QColor("#ffffff" if is_dark() else "#1d2327"), 1.5))
        self.setBrush(QBrush(QColor(COL_SELECTED)))
        self.setToolTip("Hållflik: dra den längs banan för att flytta den")
        self._start = None

    def mousePressEvent(self, e):
        self._start = self.pos()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if self._start is not None and self.pos() != self._start:
            self.view.tabs_dragged()
        self._start = None


class ShapeItem(QGraphicsPathItem):
    def __init__(self, index: int, path: QPainterPath, closed: bool):
        super().__init__(path)
        self.index = index
        self.closed = closed
        self.in_op = False
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.hover = False
        self.update_pen()

    def update_pen(self):
        """Tydlig markering: valda former får tjock orange kant och en genomskinlig
        fyllning och ritas överst, former i vald bearbetning blir gröna."""
        brush = QBrush(Qt.NoBrush)
        z = 0
        if self.isSelected():
            color, w = COL_SELECTED, 3.5
            if self.closed:
                brush = QBrush(QColor(COL_SELECTED.red(), COL_SELECTED.green(), COL_SELECTED.blue(), 60))
            z = 700
        elif self.in_op:
            color, w = COL_OP, 2.5
            if self.closed:
                brush = QBrush(QColor(COL_OP.red(), COL_OP.green(), COL_OP.blue(), 35))
            z = 600
        else:
            color, w = COL_SHAPE, 1.2
        if self.hover:
            w += 1.5
            if not self.isSelected():
                color = COL_HOVER
            z = max(z, 650)
        pen = QPen(color, w)
        pen.setCosmetic(True)
        pen.setJoinStyle(Qt.RoundJoin)
        self.setPen(pen)
        self.setBrush(brush)
        self.setZValue(z)

    def paint(self, painter, option, widget=None):
        # Ingen streckad ruta runt valda former (Qt:s standard), vår egen markering räcker
        from PySide6.QtWidgets import QStyle
        option.state &= ~QStyle.State_Selected
        super().paint(painter, option, widget)

    def boundingRect(self):
        # shape() nedan är bara 1 mm bred (för musen). Qt räknar annars ut
        # ritområdet från den, och då klipps den tjocka markeringslinjen
        # (3,5 bildpunkter) när man zoomat ut: en kant kunde försvinna helt.
        r = self.path().controlPointRect()
        px = self.pen().widthF() + 2.0
        scale = 1.0
        sc = self.scene()
        if sc is not None and sc.views():
            t = sc.views()[0].transform()
            scale = max(abs(t.m11()), abs(t.m22()), 1e-6)
        m = max(0.6, px / scale)
        return r.adjusted(-m, -m, m, m)

    def shape(self):
        # Gör linjen lättare att träffa med musen (1 mm bred)
        stroker = QPainterPathStroker()
        stroker.setWidth(1.0)
        return stroker.createStroke(self.path())

    def hoverEnterEvent(self, e):
        self.hover = True
        self.update_pen()

    def hoverLeaveEvent(self, e):
        self.hover = False
        self.update_pen()

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemSelectedHasChanged:
            self.update_pen()
        return super().itemChange(change, value)


class DrawingView(QGraphicsView):
    selection_changed = Signal(list)
    layout_moved = Signal(float, float)    # flytta allt på materialet så här många mm
    tabs_moved = Signal(str, list)         # bearbetningens id, flikarnas (x, y)
    selection_moved = Signal(float, float) # flytta de markerade objekten så här många mm
    figure_drawn = Signal(str, float, float, float, float)   # typ, x0, y0, x1, y1
    clamp_double_clicked = Signal(int)     # spännjärnets nummer (0, 1, …)
    clamp_moved = Signal(int, float, float)    # spännjärnets nummer, dx, dy (mm)
    clamp_placed = Signal(float, float, bool)  # mitt X, Y och vridet 90°
    clamp_rotate = Signal(int)                 # vrid spännjärnet 90°
    clamp_delete = Signal(int)                 # ta bort spännjärnet
    clamp_resized = Signal(int, float, float, float, float)   # nummer, x, y, bredd, djup
    item_double_clicked = Signal(list)     # formerna under musen (för att ändra mått)
    delete_pressed = Signal()
    draw_cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scene_ = QGraphicsScene(self)
        self.setScene(self.scene_)
        self.setRenderHint(QPainter.Antialiasing)
        # Rita om hela vyn vid ändringar: tjocka kosmetiska linjer lämnar annars
        # rester eller klipps vid kanterna när markeringen ändras
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setBackgroundBrush(QColor(col("view_bg")))
        self.scale(4, -4)   # Y uppåt som på maskinen
        self.shape_items: list[ShapeItem] = []
        self.path_items = []
        self.tab_zone_items = []
        self.tab_items: list[TabHandle] = []
        self._tab_op = None
        self.stock_item = None
        self.model_item = None
        self._pan = None
        self.move_mode = False
        self._move_start = None
        self.draw_mode = None          # "line", "rect", "circle", "clamp", "place_clamp" eller None
        self.clamp_items: list[ClampItem] = []
        self.active_clamp = -1         # senast klickade spännjärnet (för Delete och R)
        self._clamp_drag = None        # (nummer, startpunkt, flyttat) när ett spännjärn dras
        self._clamp_resize = None      # (nummer, kanter, ursprunglig rektangel, start)
        self._cursor_set = False
        self._place = None             # (bredd, djup, namn) för spännjärnet som placeras
        self._place_rot = False
        self._place_item = None
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self._clamps: list[dict] = []
        self._clamp_margin = 3.0
        self._draw_start = None
        self._draw_item = None
        self._sel_drag = None          # (startpunkt, objekt) när markerade former dras
        self.can_drag = lambda ids: False   # sätts av huvudfönstret
        self.scene_.selectionChanged.connect(self._on_selection)

    # ------------------------------------------------------------- innehåll
    def set_content(self, drawing: Drawing | None, stock, fit=False):
        self.scene_.blockSignals(True)
        self._clear_scene()
        self._forget_items()
        # Material
        self.stock_item = self.scene_.addRect(QRectF(0, 0, stock.width, stock.height),
                                              QPen(QColor(col("stock_edge")), 0), QBrush(COL_STOCK))
        self.stock_item.setZValue(-1000)
        # Nollpunkt
        px = QPen(QColor("#ff5c5c" if is_dark() else "red"), 0)
        py = QPen(QColor("#4ade80" if is_dark() else "green"), 0)
        ox, oy, _ = stock.origin()
        self.scene_.addLine(ox, oy, ox + 10, oy, px).setZValue(1000)
        self.scene_.addLine(ox, oy, ox, oy + 10, py).setZValue(1000)
        dot = self.scene_.addEllipse(ox - 1.2, oy - 1.2, 2.4, 2.4, QPen(QColor("black"), 0),
                                     QBrush(QColor("white")))
        dot.setZValue(1001)
        dot.setToolTip("Nollpunkt (X0 Y0)")
        if drawing:
            for i, s in enumerate(drawing.shapes):
                path = QPainterPath(QPointF(*s.points[0]))
                for x, y in s.points[1:]:
                    path.lineTo(x, y)
                if s.closed:
                    # Stäng konturen uttryckligen. Annars ritas inte sista kanten
                    # (fyllningen syns men t.ex. överkanten saknar ram) när sista
                    # punkten inte är exakt samma som den första.
                    path.closeSubpath()
                item = ShapeItem(i, path, s.closed)
                x0, y0, x1, y1 = s.bounds()
                item.setZValue(-(x1 - x0) * (y1 - y0))  # små former överst
                self.scene_.addItem(item)
                self.shape_items.append(item)
        self._add_clamp_items()
        self.scene_.blockSignals(False)
        self.setSceneRect(self.scene_.itemsBoundingRect().adjusted(-50, -50, 50, 50))
        if fit:
            self.fit()
        self.repaint_all()

    def set_clamps(self, clamps, margin: float = 3.0):
        """Visa spännjärnen (de ligger kvar när ritningen byggs om)."""
        self._clamps = [dict(c) for c in (clamps or [])]
        self._clamp_margin = float(margin)
        for it in self.clamp_items:
            if it.scene() is self.scene_:
                self.scene_.removeItem(it)
        self.clamp_items = []
        self._add_clamp_items()
        self.repaint_all()

    def _add_clamp_items(self):
        from ..clamps import DEFAULT_HEIGHT
        for i, c in enumerate(self._clamps):
            c = dict(c)
            c.setdefault("z", DEFAULT_HEIGHT)
            it = ClampItem(i, c, self._clamp_margin)
            it.set_active(i == self.active_clamp)
            self.scene_.addItem(it)
            self.clamp_items.append(it)

    def _clear_scene(self):
        """Ta bort allt ur scenen. Inte med scene_.clear(): den raderar objekten i
        C++ medan Python fortfarande har pekare till dem (t.ex. spännjärnens
        handtag), och när pekarna sedan släpps raderas de en gång till, vilket
        kraschar programmet (Windows: 0xc0000374). removeItem() lämnar över
        objekten till Python, som raderar dem en gång när pekarna släpps."""
        for it in self.scene_.items():
            if it.parentItem() is None and it.scene() is self.scene_:
                self.scene_.removeItem(it)

    def _forget_items(self):
        """Glöm allt som låg i scenen (_clear_scene() har tagit bort det). Även
        halvfärdiga drag, ritade förhandsvisningar och flikhandtag: pekare till
        borttagna objekt ger annars gamla rester eller krascher."""
        self.model_item = None
        self.stock_item = None
        self.tab_items = []
        self._tab_op = None
        self.shape_items = []
        self.path_items = []
        self.tab_zone_items = []
        self.clamp_items = []
        self._clamp_drag = None
        self._clamp_resize = None
        self._place_item = None
        self._draw_item = None
        self._draw_start = None
        self._sel_drag = None
        self._move_start = None

    def repaint_all(self):
        """Rita om hela fönstret (inga sparade bilder av gamla objekt)."""
        self.resetCachedContent()
        self.scene_.update()
        self.viewport().update()

    def item_counts(self) -> dict:
        """Hur många objekt av varje slag som ligger i scenen (för tester och felsökning)."""
        items = self.scene_.items()
        return {"shapes": sum(isinstance(i, ShapeItem) for i in items),
                "tabs": sum(isinstance(i, TabHandle) for i in items),
                "clamps": sum(isinstance(i, ClampItem) for i in items),
                "paths": len([i for i in self.path_items if i.scene() is self.scene_]),
                "model": int(self.model_item is not None and self.model_item.scene() is self.scene_),
                "all": len(items)}

    def set_model_image(self, H, grid):
        """Visa 3D-modellen som en gråskalebild (ljust = högt, mörkt = djupt)."""
        import numpy as np
        from PySide6.QtGui import QImage, QPixmap
        if getattr(self, "model_item", None) is not None:
            try:
                if self.model_item.scene() is self.scene_:
                    self.scene_.removeItem(self.model_item)
            except RuntimeError:
                pass
            self.model_item = None
        if H is None:
            self.repaint_all()
            return
        lo, hi = float(H.min()), float(H.max())
        g = ((H - lo) / max(hi - lo, 1e-6) * 200 + 40).astype(np.uint8)
        g = np.ascontiguousarray(g)
        img = QImage(g.data, g.shape[1], g.shape[0], g.strides[0], QImage.Format_Grayscale8).copy()
        item = self.scene_.addPixmap(QPixmap.fromImage(img))
        item.setTransformationMode(Qt.SmoothTransformation)
        item.setScale(1.0)
        from PySide6.QtGui import QTransform
        item.setTransform(QTransform.fromScale(grid.dx, grid.dy))
        item.setOffset(-0.5, -0.5)
        item.setOpacity(0.85)
        item.setZValue(-900)
        item.setAcceptedMouseButtons(Qt.NoButton)
        self.model_item = item

    def set_toolpaths(self, toolpaths: list[Toolpath], faded: list[Toolpath] = ()):
        """``faded``: inaktuella banor (ändrade sedan Generera), ritas svagt grå."""
        for it in self.path_items:
            if it.scene() is self.scene_:
                self.scene_.removeItem(it)
        self.path_items = []
        if faded:
            old = QPainterPath()
            for tp in faded:
                mv = tp.moves
                for a, b in zip(mv, mv[1:]):
                    if b.kind == RAPID or (math_close(a.x, b.x) and math_close(a.y, b.y)):
                        continue
                    old.moveTo(a.x, a.y)
                    old.lineTo(b.x, b.y)
            pen = QPen(QColor(150, 160, 172, 70) if is_dark() else QColor(120, 130, 140, 70), 1.0)
            pen.setCosmetic(True)
            it = self.scene_.addPath(old, pen)
            it.setZValue(490)
            it.setAcceptedMouseButtons(Qt.NoButton)
            self.path_items.append(it)
        feed = QPainterPath()
        rapid = QPainterPath()
        for tp in toolpaths:
            mv = tp.moves
            for a, b in zip(mv, mv[1:]):
                if math_close(a.x, b.x) and math_close(a.y, b.y):
                    continue
                target = rapid if b.kind == RAPID else feed
                target.moveTo(a.x, a.y)
                target.lineTo(b.x, b.y)
        pf = QPen(COL_FEED, 1.0); pf.setCosmetic(True)
        pr = QPen(COL_RAPID, 1.0, Qt.DashLine); pr.setCosmetic(True)
        for path, pen in ((feed, pf), (rapid, pr)):
            it = self.scene_.addPath(path, pen)
            it.setZValue(500)
            it.setAcceptedMouseButtons(Qt.NoButton)
            self.path_items.append(it)
        # Förhandsvisning av hållflikarna (2.5): flikens kropp, så bred som fräsen
        # lämnar den, som en orange bro över banan
        for it in getattr(self, "tab_zone_items", []):
            if it.scene() is self.scene_:
                self.scene_.removeItem(it)
        self.tab_zone_items = []
        tabs = tab_zone_path(toolpaths)
        self.tab_zone_count = tabs[1]
        if tabs[1]:
            pen = QPen(QColor(COL_SELECTED), 1.4)
            pen.setCosmetic(True)
            brush = QBrush(QColor(COL_SELECTED), Qt.BDiagPattern)
            it = self.scene_.addPath(tabs[0], pen, brush)
            it.setZValue(510)
            it.setToolTip("Hållflik: här står materialet kvar som en bro")
            it.setAcceptedMouseButtons(Qt.NoButton)
            self.tab_zone_items.append(it)
            fill = QColor(COL_SELECTED)
            fill.setAlpha(70)
            it2 = self.scene_.addPath(tabs[0], QPen(Qt.NoPen), QBrush(fill))
            it2.setZValue(509)
            it2.setAcceptedMouseButtons(Qt.NoButton)
            self.tab_zone_items.append(it2)
        self.repaint_all()

    def set_tabs(self, op_id: str | None, points=()):
        """Visa hållflikarna för en bearbetning som handtag som går att dra."""
        for it in self.tab_items:
            if it.scene() is self.scene_:
                self.scene_.removeItem(it)
        self.tab_items = []
        self._tab_op = op_id
        if op_id is None:
            return
        for x, y in points:
            h = TabHandle(self, float(x), float(y))
            self.scene_.addItem(h)
            self.tab_items.append(h)

    def tabs_dragged(self):
        if self._tab_op is not None:
            pts = [(round(h.pos().x(), 3), round(h.pos().y(), 3)) for h in self.tab_items]
            self.tabs_moved.emit(self._tab_op, pts)

    def highlight_op_shapes(self, ids: list[int]):
        ids = set(ids)
        for it in self.shape_items:
            it.in_op = it.index in ids
            it.update_pen()

    def selected_ids(self) -> list[int]:
        return sorted(it.index for it in self.shape_items if it.isSelected())

    def select_ids(self, ids: list[int]):
        ids = set(ids)
        self.scene_.blockSignals(True)
        for it in self.shape_items:
            it.setSelected(it.index in ids)
        self.scene_.blockSignals(False)
        self.selection_changed.emit(self.selected_ids())

    def select_all(self):
        self.select_ids([it.index for it in self.shape_items])

    def fit(self):
        r = self.scene_.itemsBoundingRect()
        if r.isValid():
            self.fitInView(r.adjusted(-5, -5, 5, 5), Qt.KeepAspectRatio)
            self._zoom_changed()

    def _on_selection(self):
        self.selection_changed.emit(self.selected_ids())

    # ------------------------------------------------------------- mus
    def wheelEvent(self, e):
        if not e.angleDelta().y():
            e.ignore()               # rullning i sidled (styrplatta): zooma inte
            return
        f = 1.25 if e.angleDelta().y() > 0 else 1 / 1.25
        self.scale(f, f)
        self._zoom_changed()

    def _zoom_changed(self):
        # Ritområdet för markerade linjer beror på zoomen
        for it in self.shape_items:
            it.prepareGeometryChange()

    # ------------------------------------------------------------- flytta allt
    def set_move_mode(self, on: bool):
        """Flyttläge: vänsterknappen drar allt som ligger på materialet."""
        self.move_mode = on
        self.setDragMode(QGraphicsView.NoDrag if on else QGraphicsView.RubberBandDrag)
        if on:
            self.viewport().setCursor(Qt.SizeAllCursor)
            self.setFocus()
        else:
            self.viewport().unsetCursor()

    def set_place_clamp(self, w: float, h: float, name: str = ""):
        """Placera spännjärn: en skugga med måtten följer musen, klick lägger dit
        ett (flera klick: flera), R vrider 90°, Esc avslutar."""
        self._place = (float(w), float(h), name)
        self._place_rot = False
        self.set_draw_mode("place_clamp")

    def place_size(self) -> tuple[float, float]:
        w, h, _ = self._place or (0.0, 0.0, "")
        return (h, w) if self._place_rot else (w, h)

    def rotate_place(self):
        self._place_rot = not self._place_rot
        if self._place_item is not None:
            c = self._place_item.rect().center()
            self._place_preview(c)

    def _place_preview(self, p: QPointF):
        w, h = self.place_size()
        r = QRectF(p.x() - w / 2, p.y() - h / 2, w, h)
        if self._place_item is None:
            pen = QPen(COL_CLAMP_EDGE, 1.6, Qt.DashLine)
            pen.setCosmetic(True)
            self._place_item = self.scene_.addRect(r, pen, QBrush(COL_CLAMP, Qt.BDiagPattern))
            self._place_item.setZValue(950)
            self._place_item.setAcceptedMouseButtons(Qt.NoButton)
            self._place_item.setAcceptHoverEvents(False)
        else:
            self._place_item.setRect(r)
        win = self.window()
        if hasattr(win, "statusBar"):
            name = (self._place or (0, 0, ""))[2]
            win.statusBar().showMessage(
                f"{name or 'Spännjärn'} {w:g} × {h:g} mm, mitt X {p.x():.1f} Y {p.y():.1f}. "
                "Klicka för att lägga dit det, R vrider 90°, Esc avslutar.")

    def _clear_place(self):
        if self._place_item is not None and self._place_item.scene() is self.scene_:
            self.scene_.removeItem(self._place_item)
        self._place_item = None

    def set_active_clamp(self, index: int):
        self.active_clamp = index
        for it in self.clamp_items:
            it.set_active(it.index == index)

    def _clamp_at(self, pos) -> "ClampItem | None":
        for it in self.items(pos):
            if isinstance(it, ClampItem):
                return it
            if isinstance(it.parentItem(), ClampItem):
                continue        # avståndsramen runt ett spännjärn: titta under den
        return None

    EDGE_PX = 7          # så nära en kant (pixlar) som musen tar tag i kanten

    def _clamp_edge(self, pos) -> tuple["ClampItem | None", str]:
        """Spännjärnet vars kant eller hörn musen är vid, och vilka kanter
        ("l", "r", "b", "t" = vänster, höger, nederkant, överkant i mm)."""
        sp = self.mapToScene(pos)
        tol = self.EDGE_PX / max(abs(self.transform().m11()), 1e-9)
        best = None
        for it in reversed(self.clamp_items):          # överst först
            r = it.rect()
            if not r.adjusted(-tol, -tol, tol, tol).contains(sp):
                continue
            edges = ""
            if abs(sp.x() - r.left()) <= tol:
                edges += "l"
            elif abs(sp.x() - r.right()) <= tol:
                edges += "r"
            if abs(sp.y() - r.top()) <= tol:
                edges += "b"
            elif abs(sp.y() - r.bottom()) <= tol:
                edges += "t"
            if edges:
                # Ett litet spännjärn: ta hellre tag mitt i än i kanten
                if r.contains(sp) and min(r.width(), r.height()) < 4 * tol and \
                        len(edges) == 1:
                    continue
                return it, edges
            if best is None:
                best = it
        return None, ""

    @staticmethod
    def _edge_cursor(edges: str):
        if edges in ("l", "r"):
            return Qt.SizeHorCursor
        if edges in ("b", "t"):
            return Qt.SizeVerCursor
        # Y uppåt i ritningen: vänster-nederkant är nere till vänster på skärmen
        return Qt.SizeBDiagCursor if edges in ("lb", "rt") else Qt.SizeFDiagCursor

    def _resized_rect(self, r0: QRectF, edges: str, dx: float, dy: float) -> QRectF:
        x0, y0, x1, y1 = r0.left(), r0.top(), r0.right(), r0.bottom()
        m = 1.0                                         # minst 1 × 1 mm
        if "l" in edges:
            x0 = min(self._snap(x0 + dx), x1 - m)
        if "r" in edges:
            x1 = max(self._snap(x1 + dx), x0 + m)
        if "b" in edges:
            y0 = min(self._snap(y0 + dy), y1 - m)
        if "t" in edges:
            y1 = max(self._snap(y1 + dy), y0 + m)
        return QRectF(x0, y0, x1 - x0, y1 - y0)

    def _hover_clamp(self, pos):
        """Muspekaren över spännjärnen: hand att flytta med, pilar vid kanterna."""
        it, edges = self._clamp_edge(pos)
        cur = None
        if edges:
            cur = self._edge_cursor(edges)
        elif self._clamp_at(pos) is not None:
            cur = Qt.OpenHandCursor
        if cur is not None:
            self.viewport().setCursor(cur)
            self._cursor_set = True
        elif self._cursor_set:
            self._cursor_set = False
            if self.draw_mode == "place_clamp":
                self.viewport().setCursor(Qt.CrossCursor)
            elif self.move_mode:
                self.viewport().setCursor(Qt.SizeAllCursor)
            else:
                self.viewport().unsetCursor()
        return cur is not None

    def _start_clamp_grab(self, e) -> bool:
        """Vänster musknapp på ett spännjärn: flytta det (mitt i) eller ändra
        storleken (vid en kant eller ett hörn). Gäller även när spännjärn placeras."""
        pos = e.position().toPoint()
        it, edges = self._clamp_edge(pos)
        if it is None:
            it = self._clamp_at(pos)
        if it is None:
            return False
        self.set_active_clamp(it.index)
        self.setFocus()
        it = self.clamp_items[it.index]
        start = self.mapToScene(pos)
        if edges:
            self._clamp_resize = (it.index, edges, QRectF(it.rect()), start)
            self.viewport().setCursor(self._edge_cursor(edges))
        else:
            self._clamp_drag = (it.index, start, False)
            self.viewport().setCursor(Qt.ClosedHandCursor)
        self._cursor_set = True
        if self._place_item is not None:
            self._place_item.setVisible(False)
        return True

    def set_draw_mode(self, kind):
        self.draw_mode = kind
        if kind != "place_clamp":
            self._clear_place()
        if kind:
            self.set_move_mode(False)
            self.setDragMode(QGraphicsView.NoDrag)
            self.viewport().setCursor(Qt.CrossCursor)
            self.setFocus()
        else:
            self.setDragMode(QGraphicsView.RubberBandDrag)
            self.viewport().unsetCursor()
            self._clear_draw()

    def _clear_draw(self):
        if self._draw_item is not None and self._draw_item.scene() is self.scene_:
            self.scene_.removeItem(self._draw_item)
        self._draw_item = None
        self._draw_start = None

    def _draw_preview(self, a: QPointF, b: QPointF):
        import math
        path = QPainterPath()
        if self.draw_mode in ("rect", "clamp"):
            path.addRect(QRectF(a, b).normalized())
            w, h = abs(b.x() - a.x()), abs(b.y() - a.y())
            msg = (f"Spännjärn {w:.1f} × {h:.1f} mm" if self.draw_mode == "clamp"
                   else f"Rektangel {w:.1f} × {h:.1f} mm")
        elif self.draw_mode == "circle":
            r = math.hypot(b.x() - a.x(), b.y() - a.y())
            path.addEllipse(a, r, r)
            msg = f"Cirkel Ø {2 * r:.1f} mm, mitt X {a.x():.1f} Y {a.y():.1f}"
        else:
            path.moveTo(a)
            path.lineTo(b)
            msg = f"Linje {math.hypot(b.x() - a.x(), b.y() - a.y()):.1f} mm"
        if self._draw_item is None:
            pen = QPen(QColor(col("accent")), 1.6, Qt.DashLine)
            pen.setCosmetic(True)
            self._draw_item = self.scene_.addPath(path, pen)
            self._draw_item.setZValue(950)
        else:
            self._draw_item.setPath(path)
        w = self.window()
        if hasattr(w, "statusBar"):
            w.statusBar().showMessage(msg)

    def _snap_pt(self, p: QPointF) -> QPointF:
        return QPointF(self._snap(p.x()), self._snap(p.y()))

    def _selected_items(self):
        return [it for it in self.shape_items if it.isSelected()]

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton and not self.draw_mode:
            it = self.itemAt(e.position().toPoint())
            if it is not None and isinstance(it.parentItem(), ClampItem):
                it = it.parentItem()
            if isinstance(it, ClampItem):
                self.clamp_double_clicked.emit(it.index)
                return
            if isinstance(it, ShapeItem):
                self.item_double_clicked.emit([it.index])
                return
        super().mouseDoubleClickEvent(e)

    def _movable(self):
        items = list(self.shape_items) + list(self.path_items)
        if self.model_item is not None:
            items.append(self.model_item)
        return items

    @staticmethod
    def _snap(v: float) -> float:
        return round(v * 10) / 10          # 0,1 mm

    def _clamp_key(self, e) -> bool:
        """R och Delete gäller spännjärnet (inte hela ritningen) när ett spännjärn
        är markerat eller placeras."""
        if e.modifiers() & ~Qt.KeypadModifier:
            return False
        if e.key() == Qt.Key_R:
            return self.draw_mode == "place_clamp" or (
                not self.draw_mode and 0 <= self.active_clamp < len(self.clamp_items))
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            return not self.selected_ids() and 0 <= self.active_clamp < len(self.clamp_items)
        return False

    def event(self, e):
        # Kortkommandot R (vrid ritningen) ska inte ta tangenten när ett
        # spännjärn är markerat: då vrids spännjärnet
        # Esc avslutar ritandet (kortkommandot Avmarkera tog annars tangenten)
        if e.type() == QEvent.ShortcutOverride and (
                self._clamp_key(e) or (e.key() == Qt.Key_Escape and self.draw_mode)):
            e.accept()
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self.draw_mode:
            self.draw_cancelled.emit()
            return
        if self._clamp_key(e):
            if e.key() != Qt.Key_R:
                self.clamp_delete.emit(self.active_clamp)
            elif self.draw_mode == "place_clamp":
                self.rotate_place()
            else:
                self.clamp_rotate.emit(self.active_clamp)
            return
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.selected_ids():
            self.delete_pressed.emit()
            return
        if self.move_mode:
            step = 10.0 if e.modifiers() & Qt.ShiftModifier else \
                0.1 if e.modifiers() & Qt.ControlModifier else 1.0
            d = {Qt.Key_Left: (-step, 0), Qt.Key_Right: (step, 0),
                 Qt.Key_Up: (0, step), Qt.Key_Down: (0, -step)}.get(e.key())
            if d is not None:
                self.layout_moved.emit(*d)
                return
        super().keyPressEvent(e)

    def _after_clamp_grab(self):
        self._cursor_set = True
        self._hover_clamp(self.viewport().mapFromGlobal(QCursor.pos()))
        if self.draw_mode == "place_clamp" and not self._cursor_set:
            self.viewport().setCursor(Qt.CrossCursor)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and not self.move_mode and \
                self.draw_mode in (None, "place_clamp") and self._start_clamp_grab(e):
            return
        if self.draw_mode == "place_clamp" and e.button() == Qt.LeftButton:
            p = self._snap_pt(self.mapToScene(e.position().toPoint()))
            self.clamp_placed.emit(p.x(), p.y(), self._place_rot)
            return
        if self.draw_mode and e.button() == Qt.LeftButton:
            self._draw_start = self._snap_pt(self.mapToScene(e.position().toPoint()))
            return
        if e.button() == Qt.LeftButton and not self.move_mode and not e.modifiers():
            # Dra en markerad text/figur direkt (utan Flytta)
            it = self.itemAt(e.position().toPoint())
            if isinstance(it, ShapeItem) and it.isSelected() and self.can_drag(self.selected_ids()):
                self._sel_drag = (self.mapToScene(e.position().toPoint()), False)
                return
        if e.button() == Qt.LeftButton and not self.move_mode and not self.draw_mode:
            self.set_active_clamp(-1)
        if self.move_mode and e.button() == Qt.LeftButton:
            self._move_start = self.mapToScene(e.position().toPoint())
            self.viewport().setCursor(Qt.ClosedHandCursor)
            return
        if e.button() in (Qt.MiddleButton, Qt.RightButton):
            self._pan = e.position()
            self.setCursor(Qt.ClosedHandCursor)
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._clamp_resize is not None:
            i, edges, r0, start = self._clamp_resize
            d = self.mapToScene(e.position().toPoint()) - start
            if i < len(self.clamp_items):
                r = self._resized_rect(r0, edges, d.x(), d.y())
                self.clamp_items[i].set_live_rect(r)
                win = self.window()
                if hasattr(win, "statusBar"):
                    win.statusBar().showMessage(
                        f"Spännjärn {i + 1}: {r.width():.1f} × {r.height():.1f} mm, "
                        f"X {r.x():.1f} Y {r.y():.1f}")
            return
        if self.draw_mode == "place_clamp" and self._clamp_drag is None:
            if e.buttons() == Qt.NoButton and self._hover_clamp(e.position().toPoint()):
                if self._place_item is not None:
                    self._place_item.setVisible(False)     # klick tar tag i spännjärnet
                return
            self._place_preview(self._snap_pt(self.mapToScene(e.position().toPoint())))
            self._place_item.setVisible(True)
            return
        if self._clamp_drag is not None:
            i, start, _ = self._clamp_drag
            d = self.mapToScene(e.position().toPoint()) - start
            dx, dy = self._snap(d.x()), self._snap(d.y())
            if i < len(self.clamp_items) and (dx or dy or self._clamp_drag[2]):
                self._clamp_drag = (i, start, True)
                self.viewport().setCursor(Qt.ClosedHandCursor)
                it = self.clamp_items[i]
                it.setPos(dx, dy)
                win = self.window()
                if hasattr(win, "statusBar"):
                    r = it.rect()
                    win.statusBar().showMessage(
                        f"Spännjärn {i + 1}: X {r.x() + dx:.1f} Y {r.y() + dy:.1f} "
                        f"(flyttat X {dx:+.1f}, Y {dy:+.1f} mm)")
            return
        if self.draw_mode and self._draw_start is not None:
            self._draw_preview(self._draw_start, self._snap_pt(self.mapToScene(e.position().toPoint())))
            return
        if self._sel_drag is not None:
            start, _ = self._sel_drag
            d = self.mapToScene(e.position().toPoint()) - start
            dx, dy = self._snap(d.x()), self._snap(d.y())
            if dx or dy:
                self._sel_drag = (start, True)
                self.viewport().setCursor(Qt.ClosedHandCursor)
                for it in self._selected_items():
                    it.setPos(dx, dy)
            return
        if self._pan is not None:
            d = e.position() - self._pan
            self._pan = e.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(d.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(d.y()))
            return
        if not self.draw_mode and not self.move_mode and e.buttons() == Qt.NoButton \
                and self._sel_drag is None:
            super().mouseMoveEvent(e)
            self._hover_clamp(e.position().toPoint())
            return
        if self._move_start is not None:
            d = self.mapToScene(e.position().toPoint()) - self._move_start
            dx, dy = self._snap(d.x()), self._snap(d.y())
            sel = self.selected_ids()
            for it in (self._selected_items() if sel and self.can_drag(sel) else self._movable()):
                it.setPos(dx, dy)
            self.window().statusBar().showMessage(f"Flyttar X {dx:+.1f} mm, Y {dy:+.1f} mm") \
                if hasattr(self.window(), "statusBar") else None
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self.draw_mode and self._draw_start is not None and e.button() == Qt.LeftButton:
            a = self._draw_start
            b = self._snap_pt(self.mapToScene(e.position().toPoint()))
            self._clear_draw()
            self.figure_drawn.emit(self.draw_mode, a.x(), a.y(), b.x(), b.y())
            return
        if self._clamp_resize is not None:
            i, edges, r0, start = self._clamp_resize
            self._clamp_resize = None
            self._after_clamp_grab()
            d = self.mapToScene(e.position().toPoint()) - start
            r = self._resized_rect(r0, edges, d.x(), d.y())
            if i < len(self.clamp_items):
                if r != r0:
                    self.clamp_resized.emit(i, round(r.x(), 3), round(r.y(), 3),
                                            round(r.width(), 3), round(r.height(), 3))
                elif i < len(self.clamp_items):
                    self.clamp_items[i].set_live_rect(r0)
            return
        if self._clamp_drag is not None:
            i, start, moved = self._clamp_drag
            self._clamp_drag = None
            self._after_clamp_grab()
            d = self.mapToScene(e.position().toPoint()) - start
            if i < len(self.clamp_items):
                self.clamp_items[i].setPos(0, 0)
            dx, dy = self._snap(d.x()), self._snap(d.y())
            if moved and (dx or dy):
                self.clamp_moved.emit(i, dx, dy)
            return
        if self._sel_drag is not None:
            start, moved = self._sel_drag
            self._sel_drag = None
            self.viewport().unsetCursor()
            d = self.mapToScene(e.position().toPoint()) - start
            for it in self._selected_items():
                it.setPos(0, 0)
            dx, dy = self._snap(d.x()), self._snap(d.y())
            if moved and (dx or dy):
                self.selection_moved.emit(dx, dy)
            return
        if self._move_start is not None:
            d = self.mapToScene(e.position().toPoint()) - self._move_start
            self._move_start = None
            for it in self._movable():
                it.setPos(0, 0)
            self.viewport().setCursor(Qt.SizeAllCursor)
            dx, dy = self._snap(d.x()), self._snap(d.y())
            if dx or dy:
                self.layout_moved.emit(dx, dy)
            return
        if self._pan is not None:
            self._pan = None
            self.unsetCursor()
            if self.move_mode:
                self.viewport().setCursor(Qt.SizeAllCursor)
            return
        super().mouseReleaseEvent(e)


def math_close(a, b):
    return abs(a - b) < 1e-9
