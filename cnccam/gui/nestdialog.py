"""Placera många delar tätt (2.9): dialogen och det som ändrar projektet.

Geometrin finns i ``nesting.py``. ``NestMixin`` är den del av huvudfönstret som
hittar delarna, visar dialogen och lägger ut kopiorna. Bearbetningarna följer med:
en ficka eller profil på en del gäller efteråt alla kopior av den.
"""
from __future__ import annotations

import copy
import uuid

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QHeaderView, QLabel, QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from .. import crashlog, nesting, progress
from ..geometry import rotate_point
from ..project import OUTSIDE, PROFILE
from .theme import col
from .widgets import dspin, ispin

ANGLES = (("Kvarts varv (bäst för det mesta)", (0, 90, 180, 270)),
          ("Bara halvt varv (behåll fiberriktningen)", (0, 180)),
          ("Vrid inte", (0,)),
          ("Fria vinklar, 15° i taget (långsammare)", tuple(range(0, 360, 15))))
MAX_PARTS = 500


def cutter_needs(project, library) -> tuple[float, float]:
    """(minsta avstånd mellan delar, avstånd till kanten) för utskärningarna i
    projektet. Utan flikar räcker fräsens bredd. Med flikar måste det stå kvar
    material mellan spåren som flikarna kan hålla i, annars skär den ena delens
    spår av den andras flikar."""
    gap = edge = 0.0
    found = False
    for op in project.operations:
        if not op.enabled or op.kind != PROFILE or op.side != OUTSIDE:
            continue
        tool = library.get(op.tool_id)
        if tool is None:
            continue
        found = True
        d = tool.cutting_diameter() + 2 * max(op.allowance, 0.0)
        tabs = op.tabs > 0 or float(op.tab_spacing or 0) > 0
        gap = max(gap, 2 * d + 1.0 if tabs else d + 0.5)
        edge = max(edge, d + 2.0)
    if not found:                 # inget skärs ut än: räkna med en vanlig 1/8"-fräs och flikar
        gap, edge = 7.5, 5.0
    return round(gap + 0.049, 1), round(edge + 0.049, 1)


class NestWorker(QThread):
    done = Signal(object)

    def __init__(self, args: dict, parent=None):
        super().__init__(parent)
        self.args = args
        self.reporter = progress.Reporter()

    def cancel(self):
        self.reporter.cancel()

    def run(self):
        progress.set_reporter(self.reporter)
        try:
            res = nesting.nest(**self.args)
        except progress.Cancelled:
            res = None
        except Exception as e:
            import traceback
            crashlog.write("Fel i placeringen:\n" + traceback.format_exc())
            res = e
        finally:
            progress.set_reporter(None)
        self.done.emit(res)


COLORS = ("#3d8bfd", "#4ade80", "#ffa94d", "#c084fc", "#f472b6", "#22d3ee", "#facc15", "#fb7185")


class NestPreview(QWidget):
    """Materialet med delarna så som de kommer att ligga."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(420, 300)
        self.sheet = (100.0, 80.0)
        self.parts, self.result, self.obstacles = [], None, []
        self.busy = False

    def show_result(self, sheet, parts, result, obstacles, busy=False):
        self.sheet, self.parts, self.result = sheet, parts, result
        self.obstacles, self.busy = obstacles, busy
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(col("view_bg")))
        w, h = self.sheet
        k = min((self.width() - 24) / w, (self.height() - 24) / h)
        ox, oy = (self.width() - w * k) / 2, (self.height() + h * k) / 2

        def path(g):
            out = QPainterPath()
            for q in getattr(g, "geoms", [g]):
                if hasattr(q, "exterior"):
                    pts = [QPointF(ox + x * k, oy - y * k) for x, y in q.exterior.coords]
                    out.moveTo(pts[0])
                    for a in pts[1:]:
                        out.lineTo(a)
                    out.closeSubpath()
            return out

        p.setPen(QPen(QColor(col("stock_edge")), 1.5))
        p.setBrush(QColor(col("stock")))
        p.drawRect(QRectF(ox, oy - h * k, w * k, h * k))
        p.setPen(QPen(QColor("#b91c1c"), 1))
        p.setBrush(QColor(185, 28, 28, 120))
        for g in self.obstacles:
            p.drawPath(path(g))
        for q in (self.result.placed if self.result else ()):
            c = QColor(COLORS[q.part % len(COLORS)])
            fill = QColor(c)
            fill.setAlpha(60 if self.busy else 190)
            p.setPen(QPen(QColor("#1b1f24"), 1))
            p.setBrush(fill)
            p.drawPath(path(nesting.transform(self.parts[q.part].outline, q)))
        p.end()


class NestDialog(QDialog):
    def __init__(self, parts, names, stock, gap: float, margin: float, obstacles=(),
                 obstacle_gap: float = 0.0, counts=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Placera delar tätt")
        self.resize(900, 560)
        self.parts, self.obstacles, self.obstacle_gap = parts, list(obstacles), obstacle_gap
        self.result = None
        self._job: NestWorker | None = None
        self._again = False
        self._closing = False
        lay = QHBoxLayout(self)
        left = QVBoxLayout()
        lay.addLayout(left, 0)
        self.preview = NestPreview()
        lay.addWidget(self.preview, 1)
        intro = QLabel("Välj hur många du vill ha av varje del. De vrids och läggs så att så "
                       "lite material som möjligt går åt. Bearbetningarna följer med till "
                       "alla kopior.")
        intro.setWordWrap(True)
        left.addWidget(intro)
        self.table = QTableWidget(len(parts), 3)
        self.table.setHorizontalHeaderLabels(["Del", "Storlek (mm)", "Antal"])
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.counts = []
        for i, (pt, name) in enumerate(zip(parts, names)):
            it = QTableWidgetItem(name)
            it.setForeground(QColor(COLORS[i % len(COLORS)]))
            it.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(i, 0, it)
            w, h = pt.size
            it = QTableWidgetItem(f"{w:.1f} × {h:.1f}")
            it.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(i, 1, it)
            n = ispin((counts or {}).get(i, 1), 1, MAX_PARTS, 1, "")
            n.valueChanged.connect(self.schedule)
            self.table.setCellWidget(i, 2, n)
            self.counts.append(n)
        self.table.setMinimumWidth(340)
        left.addWidget(self.table, 1)
        f = QFormLayout()
        self.fill = QComboBox()
        self.fill.addItem("Nej", None)
        for i, name in enumerate(names):
            self.fill.addItem(name, i)
        self.fill.setToolTip("Fyll allt material som blir över med så många som får plats av en del")
        f.addRow("Fyll resten med", self.fill)
        self.w = dspin(stock.width, 5, 3000, 5, 1)
        self.h = dspin(stock.height, 5, 3000, 5, 1)
        size = QHBoxLayout()
        size.addWidget(self.w, 1)
        size.addWidget(QLabel("×"))
        size.addWidget(self.h, 1)
        f.addRow("Material (X × Y)", size)
        self.gap = dspin(gap, 0, 100, 0.5, 1)
        self.gap.setToolTip("Minsta avstånd mellan delarna. Förslaget räknas ut från fräsen som "
                            "skär ut dem. Med hållflikar behövs två fräsbredder, så att det står "
                            "kvar material som flikarna sitter fast i.")
        f.addRow("Avstånd mellan delar", self.gap)
        self.margin = dspin(margin, 0, 100, 0.5, 1)
        f.addRow("Avstånd till kanten", self.margin)
        self.angles = QComboBox()
        for text, a in ANGLES:
            self.angles.addItem(text, a)
        f.addRow("Får vridas", self.angles)
        left.addLayout(f)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setMinimumHeight(54)
        left.addWidget(self.info)
        bb = QDialogButtonBox()
        self.ok = bb.addButton("Placera", QDialogButtonBox.AcceptRole)
        bb.addButton("Avbryt", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        left.addWidget(bb)
        self.min_gap = gap
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.compute)
        for s in (self.w, self.h, self.gap, self.margin):
            s.valueChanged.connect(self.schedule)
        self.fill.currentIndexChanged.connect(self.schedule)
        self.angles.currentIndexChanged.connect(self.schedule)
        self.compute()

    def args(self) -> dict:
        return dict(parts=self.parts, counts=[c.value() for c in self.counts],
                    width=self.w.value(), height=self.h.value(), gap=self.gap.value(),
                    margin=self.margin.value(), angles=self.angles.currentData(),
                    obstacles=self.obstacles, obstacle_gap=self.obstacle_gap,
                    fill=self.fill.currentData(), max_parts=MAX_PARTS)

    def schedule(self, *_):
        self.result = None
        self.ok.setEnabled(False)
        self.info.setText("Räknar …")
        if self._job is not None:
            self._again = True
            self._job.cancel()
        self._timer.start()

    def compute(self):
        if self._job is not None:            # den gamla avbryts, sedan räknas det om
            self._again = True
            return
        self.ok.setEnabled(False)
        self.info.setText("Räknar …")
        self._again = False
        self._job = NestWorker(self.args(), self)
        self._job.done.connect(self._done)
        self._job.start()

    def _done(self, res):
        self._job.wait()
        self._job = None
        if self._closing:
            return
        if self._again:
            self._timer.start()
            return
        if isinstance(res, Exception) or res is None:
            self.info.setText(f"⚠ Det gick inte att placera delarna: {res}")
            return
        self.result = res
        sheet = (self.w.value(), self.h.value())
        self.preview.show_result(sheet, self.parts, res, self.obstacles)
        lines = []
        zero = [i for i in range(len(self.parts)) if not res.count(i)]
        if res.placed:
            x0, y0, x1, y1 = res.used
            area = sum(self.parts[q.part].outline.area for q in res.placed)
            lines.append(f"{len(res.placed)} delar på {x1 - x0:.0f} × {y1 - y0:.0f} mm. "
                         f"{100 * area / (sheet[0] * sheet[1]):.0f} % av materialet blir delar.")
        if sum(res.missing):
            lines.append(f"⚠ {sum(res.missing)} delar fick inte plats. Öka materialet eller "
                         "minska antalet.")
        if self.gap.value() < self.min_gap - 1e-6:
            lines.append(f"⚠ Fräsen som skär ut delarna behöver {self.min_gap:g} mm mellan dem.")
        self.info.setText("\n".join(lines))
        self.ok.setEnabled(bool(res.placed) and not zero)

    def done(self, r):
        self._closing = True
        self._timer.stop()
        if self._job is not None:
            self._job.cancel()
            self._job.wait()
        super().done(r)


# --------------------------------------------------------------------------- projektet

def _stage(project, bounds):
    """Hela ritningens vridning och flytt som (vinkel, x, y) runt (0, 0)."""
    a = float(project.drawing_rotation or 0.0)
    cx, cy = (bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2
    rx, ry = rotate_point(cx, cy, a, 0, 0)
    ox, oy = project.drawing_offset
    return a, cx - rx + ox, cy - ry + oy


def _near(shapes, ids, pt):
    from shapely.geometry import LineString, Point
    p = Point(pt)
    return min(ids, key=lambda i: LineString(shapes[i].points).distance(p), default=None)


class NestMixin:
    """Delar av MainWindow som rör placeringen av många delar."""

    # Filens former så som den lästes in. ``raw_drawing`` är samma former efter
    # placeringen (project.nest), så att vrida, flytta och ångra fungerar som vanligt.
    _file_drawing = None
    _nested = None

    @property
    def raw_drawing(self):
        d = self._file_drawing
        layout = getattr(self.project, "nest", None)
        if d is None or not layout:
            return d
        key = (id(d), repr(layout))
        if self._nested is None or self._nested[0] != key:
            from ..geometry import Drawing
            self._nested = (key, Drawing(nesting.apply_layout(d.shapes, layout), d.source))
        return self._nested[1]

    @raw_drawing.setter
    def raw_drawing(self, d):
        self._file_drawing = d
        self._nested = None

    # ------------------------------------------------------------- vad som finns
    def _nest_sources(self):
        """(ursprung, objekt): vilken form i ritningen varje form är en kopia av
        (sig själv för originalen), och vilka objekt (texter/figurer) som är original."""
        p = self.project
        src: dict[int, int] = {}
        n_file = len(self._file_drawing.shapes) if self._file_drawing else 0
        n_now = len(self.raw_drawing.shapes) if self._file_drawing else 0
        for i in range(n_file):
            src[i] = i
        k = n_file
        if n_now > n_file:
            for e in p.nest.get("copies", []):
                for i in e["ids"]:
                    src[k] = i
                    k += 1
        start = (self._segments[0] + self._segments[1]) if self._segments else 0
        first = {t["nest_id"]: k for k, t in enumerate(p.texts)
                 if t.get("nest_id") and not t.get("nest_copy")}
        items = []
        for k, (a, c) in enumerate(self._item_ranges):
            t = p.texts[k]
            o = first.get(t.get("nest_id")) if t.get("nest_copy") else None
            if o is None or self._item_ranges[o][1] != c:
                items.append(k)
                o = k
            for j in range(c):
                src[start + a + j] = start + self._item_ranges[o][0] + j
        return src, items

    def nest_parts(self):
        """Delarna på materialet (kopior från förra gången räknas inte), och
        hur många det finns av varje."""
        src, items = self._nest_sources()
        base = [i for i, s in src.items() if i == s]
        pos = {i: k for k, i in enumerate(base)}
        shapes = self.drawing.shapes
        groups = [[pos[i] for i in self._item_ids([k])] for k in items]
        parts = nesting.find_parts([shapes[i] for i in base], [g for g in groups if g])
        for pt in parts:
            pt.ids = [base[k] for k in pt.ids]
        copies: dict[int, int] = {}
        for i, s in src.items():
            copies[s] = copies.get(s, 0) + 1
        counts = {n: copies[pt.ids[0]] for n, pt in enumerate(parts)}
        return parts, counts

    def nest_layout(self) -> bool:
        """Placera delar tätt: dialogen."""
        if self.generating:
            self.statusBar().showMessage("Vänta tills banorna är beräknade, eller tryck Avbryt.", 5000)
            return False
        if self.model is not None:
            QMessageBox.information(self, "Placera delar tätt", "Det här fungerar för ritningar, "
                                    "texter och figurer. En 3D-modell (STL) kan inte kopieras.")
            return False
        if self.drawing is None or not self.drawing.shapes:
            QMessageBox.information(self, "Placera delar tätt",
                                    "Öppna en ritning eller rita en figur först.")
            return False
        from shapely.geometry import Point, box
        from ..sketch import describe
        parts, counts = self.nest_parts()
        if len(parts) > MAX_PARTS:
            QMessageBox.information(self, "Placera delar tätt",
                                    f"Ritningen har {len(parts)} lösa delar. Det går att "
                                    f"placera högst {MAX_PARTS}.")
            return False
        names = []
        for n, pt in enumerate(parts, 1):
            items = self._items_for_ids(pt.ids)
            names.append(describe(self.project.texts[items[0]]) if items and len(items) == 1
                         else f"Del {n}")
        p = self.project
        gap, margin = cutter_needs(p, self.library)
        obstacles = [box(c["x"], c["y"], c["x"] + c["w"], c["y"] + c["h"]) for c in p.clamps]
        if p.two_sided:
            from ..toolpath import dowel_positions
            obstacles += [Point(x, y).buffer(p.dowel_d / 2) for x, y in dowel_positions(p)]
        dlg = NestDialog(parts, names, p.stock, gap, margin, obstacles,
                         float(p.clamp_margin) + margin, counts, self)
        if p.two_sided:                      # styrhålens läge följer materialets storlek
            dlg.w.setEnabled(False)
            dlg.h.setEnabled(False)
        if not dlg.exec() or dlg.result is None:
            return False
        p.stock.width, p.stock.height = dlg.w.value(), dlg.h.value()
        return self.apply_nest(parts, dlg.result)

    # ------------------------------------------------------------- lägg ut
    def apply_nest(self, parts, result) -> bool:
        """Flytta originalen till sina nya platser och lägg till kopiorna."""
        if any(not result.count(n) for n in range(len(parts))):
            return False
        self._checkpoint()                   # läget före ska gå att ångra till
        p = self.project
        shapes = self.drawing.shapes
        src, _ = self._nest_sources()
        n_file = len(self._file_drawing.shapes) if self._file_drawing else 0
        ranges = list(self._item_ranges)
        start_old = (self._segments[0] + self._segments[1]) if self._segments else 0
        # Var filens former ligger nu, räknat från filens egna koordinater
        now = {i: (0.0, 0.0, 0.0) for i in range(n_file)}
        if n_file:
            stage = _stage(p, self.raw_drawing.bounds())
            for e in (p.nest or {}).get("first", []):
                for i in e["ids"]:
                    now[i] = (float(e["a"]), float(e["x"]), float(e["y"]))
            now = {i: nesting.compose(g, stage) for i, g in now.items()}

        def entries(ids, q):
            groups: dict = {}
            for i in ids:
                groups.setdefault(now[i], []).append(i)
            out = []
            for g, group in groups.items():
                a, x, y = nesting.compose(g, (q.angle, q.dx, q.dy))
                out.append({"ids": group, "a": round(a, 6), "x": round(x, 5), "y": round(y, 5)})
            return out

        def moved_item(t, k, q):
            ids = range(start_old + ranges[k][0], start_old + ranges[k][0] + ranges[k][1])
            b = [shapes[i].bounds() for i in ids]
            t = copy.deepcopy(t)
            if b:
                cx = (min(v[0] for v in b) + max(v[2] for v in b)) / 2
                cy = (min(v[1] for v in b) + max(v[3] for v in b)) / 2
                # Objekt vrids runt den ovridna formens mitt (se sketch.item_shapes)
                from ..sketch import item_shapes, _center
                tc = _center(item_shapes(t, rotate=False))
                nx, ny = rotate_point(tc[0], tc[1], q.angle, 0, 0)
                t["x"] = round(float(t.get("x", 5)) + nx + q.dx - tc[0], 4)
                t["y"] = round(float(t.get("y", 5)) + ny + q.dy - tc[1], 4)
                t["angle"] = round((float(t.get("angle", 0.0) or 0.0) + q.angle) % 360, 6)
            return t

        item_of = {start_old + a + j: k for k, (a, c) in enumerate(ranges) for j in range(c)}
        first, copies = [], []
        new_ids: dict[int, list[int]] = {}   # ny plats för originalet och dess kopior
        next_file = n_file
        texts_first: dict[int, dict] = {}
        text_copies: list[tuple[int, dict]] = []
        spots: dict[int, list] = {}          # original → placeringarna, för hållflikarna
        for n, pt in enumerate(parts):
            fids = [i for i in pt.ids if i < n_file]
            items = sorted({item_of[i] for i in pt.ids if i >= n_file})
            where = [q for q in result.placed if q.part == n]
            for i in pt.ids:
                spots[i] = where
            for i in fids:
                new_ids[i] = [i]
            for m, q in enumerate(where):
                if fids:
                    es = entries(fids, q)
                    if m == 0:
                        first += es
                    else:
                        copies += es
                        for e in es:
                            for i in e["ids"]:
                                new_ids[i].append(next_file)
                                next_file += 1
                for k in items:
                    t = moved_item(p.texts[k], k, q)
                    if m == 0:
                        t.pop("nest_copy", None)
                        t["nest_id"] = uuid.uuid4().hex[:8]
                        texts_first[k] = t
                    else:
                        t["nest_id"] = texts_first[k]["nest_id"]
                        t["nest_copy"] = True
                        text_copies.append((k, t))
        # Texterna: originalen i samma ordning, sedan kopiorna
        kept = sorted(texts_first)
        texts = [texts_first[k] for k in kept] + [t for _, t in text_copies]
        at = next_file if n_file else 0
        for k in kept + [k for k, _ in text_copies]:
            a, c = ranges[k]
            for j in range(c):
                new_ids.setdefault(start_old + a + j, []).append(at)
                at += 1
        # Bearbetningarna: varje vald form gäller också kopiorna av den
        for op in p.operations:
            tabs = []
            for pos in getattr(op, "tab_positions", None) or []:
                i = _near(shapes, [i for i in op.shape_ids if i < len(shapes)], pos)
                if i is None or src.get(i) != i:
                    continue                 # hörde till en kopia som läggs om
                for q in spots.get(i, []):
                    x, y = rotate_point(pos[0], pos[1], q.angle, 0, 0)
                    tabs.append([round(x + q.dx, 4), round(y + q.dy, 4)])
            if getattr(op, "tab_positions", None):
                op.tab_positions = tabs
            ids = []
            for i in op.shape_ids:
                for k in new_ids.get(src.get(i, -1), []):
                    if k not in ids:
                        ids.append(k)
            op.shape_ids = ids
        p.texts[:] = texts
        p.nest = {"count": n_file, "first": first, "copies": copies} if n_file else None
        p.drawing_offset = (0.0, 0.0)
        p.drawing_rotation = 0.0
        self._segments = None                # numren är redan omräknade
        self._apply_offset()
        self.view2d.select_ids([])
        self.panel.set_operations(p.operations)
        self.tabs.setCurrentWidget(self.view2d)
        self.refresh_all(fit=True)
        self._checkpoint()
        crashlog.note(f"Placerade {len(result.placed)} delar")
        self.statusBar().showMessage(f"Placerade {len(result.placed)} delar. Tryck Generera "
                                     "(Ctrl+R). Ångra med Ctrl+Z.", 8000)
        return True
