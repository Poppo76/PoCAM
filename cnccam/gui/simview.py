"""Simuleringsvy: spela upp fräsningen och se materialet försvinna."""
from __future__ import annotations

import bisect
import time
from dataclasses import replace

import math

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QSlider,
                               QVBoxLayout, QWidget)

try:
    import pyqtgraph.opengl as gl
    HAVE_GL = True
except Exception:  # pragma: no cover
    HAVE_GL = False

from .theme import is_dark
from ..simulation import BarSim, HeightMap, build_steps

PLAY_CELLS = 120_000          # rutor som visas under uppspelning (mjukare bild)
PLAY_VOXELS = 350_000         # Runt om: kuber som visas under uppspelning
TURN_SPEED = 300.0            # Runt om: grader per sekund när stången vrids mellan vyerna
MESH_INTERVAL = 0.06          # Runt om/tvåsidig: räkna om ytan högst var 0,06 s under uppspelning
SNAPSHOT_EVERY = 300          # spara läget var 300:e steg för snabb bakåtspolning
WOOD_TOP = np.array([0.87, 0.73, 0.52])
WOOD_CUT = np.array([0.78, 0.60, 0.38])
THROUGH = np.array([0.20, 0.20, 0.23])
# Jämförelse med modellen: kvar ovanför modellen och inskärning i den
LEFT_THIN = np.array([0.30, 0.78, 0.74])      # 0,1–0,5 mm kvar (turkos)
LEFT_THICK = np.array([0.55, 0.36, 0.85])     # 2 mm eller mer kvar (lila)
GOUGE = np.array([1.00, 0.30, 0.62])          # inskuret i modellen (rosa)
LEFT_MIN = 0.1                                # mindre än så räknas som färdigt
SPEEDS = [("1×", 1), ("5×", 5), ("20×", 20), ("100×", 100), ("Max", 0)]


def fmt(sec: float) -> str:
    m, s = divmod(int(sec), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _box_mesh(x, y, z, w, h, d):
    """En kloss (spännjärn) som trianglar."""
    v = np.array([[x, y, z], [x + w, y, z], [x + w, y + h, z], [x, y + h, z],
                  [x, y, z + d], [x + w, y, z + d], [x + w, y + h, z + d], [x, y + h, z + d]],
                 float)
    f = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
                  [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    return gl.MeshData(vertexes=v, faces=f)


class SimulationView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.steps = []
        self.toolpaths = []
        self.hm: HeightMap | None = None
        self.pos = 0                  # antal utförda steg
        self.sim_time = 0.0
        self.snapshots: dict[int, tuple] = {}
        self.playing = False
        self.dirty = True
        self._last_tick = 0.0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        if not HAVE_GL:
            lay.addWidget(QLabel("Simuleringen kräver OpenGL (paketet PyOpenGL)."))
            self.view = None
            return
        self.view = gl.GLViewWidget()
        self.view.setBackgroundColor("#2b3038" if is_dark() else "#20242a")
        lay.addWidget(self.view, 1)

        bar = QHBoxLayout()
        bar.setContentsMargins(6, 4, 6, 6)
        self.btn_start = QPushButton("⏮")
        self.btn_start.setToolTip("Börja om")
        self.btn_play = QPushButton("▶ Spela")
        self.btn_end = QPushButton("⏭")
        self.btn_end.setToolTip("Visa färdigt resultat")
        self.speed = QComboBox()
        for name, v in SPEEDS:
            self.speed.addItem(name, v)
        self.speed.setCurrentIndex(2)
        self.speed.setToolTip("Uppspelningshastighet jämfört med verklig tid")
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setToolTip("Dra för att spola")
        self.info = QLabel()
        self.info.setMinimumWidth(260)
        self.follow = QCheckBox("Vrid stången")
        self.follow.setChecked(True)
        self.follow.setToolTip("Runt om: stången vrids ett kvarts varv mellan vyerna, som när du\n"
                               "vrider den för hand. Av: stången ligger still som i vy 1 och\n"
                               "fräsen kommer från den sida som fräses.")
        self.follow.setVisible(False)
        self.follow.toggled.connect(lambda _: self._refresh())
        self.compare = QCheckBox("Jämför med modellen")
        self.compare.setChecked(True)
        self.compare.setToolTip("Färgar materialet efter hur mycket som är kvar ovanför 3D-modellen:\n"
                                "trä = färdigt, turkos = lite kvar, lila = mycket kvar,\n"
                                "rosa = fräsen har skurit in i modellen.\n"
                                "Visas när uppspelningen står still.")
        self.compare.setVisible(False)
        self.compare.toggled.connect(lambda _: self._refresh())
        for w in (self.btn_start, self.btn_play, self.btn_end, self.speed, self.follow,
                  self.compare):
            bar.addWidget(w)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.info)
        lay.addLayout(bar)
        self.legend = QLabel()
        self.legend.setStyleSheet("padding: 0 6px 2px 6px")
        self.legend.setWordWrap(True)
        self.legend.setVisible(False)
        lay.addWidget(self.legend)
        self.warn = QLabel()
        self.warn.setStyleSheet("color: #ff6b4a; padding: 0 6px 4px 6px")
        self.warn.setWordWrap(True)
        lay.addWidget(self.warn)

        self.btn_start.clicked.connect(lambda: self.seek(0))
        self.btn_end.clicked.connect(lambda: self.seek(len(self.steps)))
        self.btn_play.clicked.connect(self.toggle_play)
        self.slider.valueChanged.connect(self._slider_moved)

        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.setTimerType(Qt.PreciseTimer)
        self._partial = None          # (x, y, z) där verktyget är mitt i ett steg
        self._mesh_tool = None
        self._disp_k = 1
        self.timer.timeout.connect(self._tick)

        self.surface = None
        self.tool_item = None
        self.collision_item = None
        self.gouge_item = None
        self.holder_item = None
        self.model = None
        self.static_items = []
        self._stock_key = None
        self.rotary = False
        self.flip = None              # tvåsidig: "x" eller "y" (materialet vänds till sida 2)
        self.sides = None
        self._mesh_time = 0.0
        self._angle = 0.0             # Runt om: hur långt stången är vriden nu (grader)
        self._mesh_key = None
        self._coarse = False          # Runt om: glesare yta medan man drar i reglaget
        self._fine_timer = QTimer(self)
        self._fine_timer.setSingleShot(True)
        self._fine_timer.setInterval(300)
        self._fine_timer.timeout.connect(self._fine_refresh)

    # ------------------------------------------------------------- data
    def invalidate(self):
        self.dirty = True

    def set_data(self, stock, toolpaths, rapid_rate, reset_camera=False, accel=500.0, limits=None,
                 sides=None, flip=None, model=None):
        """Ny verktygsbana: räkna om och visa det färdiga resultatet.

        ``sides`` (Runt om): kvartsvarven för vy 1, 2, … Då visas stången i 3D
        från alla håll, ``stock`` är stången som i vy 1 och banorna är alla vyers.

        ``flip`` (tvåsidig fräsning): "x" eller "y", vändaxeln. Då visas
        materialet i 3D från båda sidor och sida 2 fräses efter att det vänts
        (bearbetningarnas ``face``).

        ``model``: 3D-modellens trianglar i materialets koordinater. Då jämförs
        resultatet med modellen (kvar material och inskärningar). Bara för
        vanlig fräsning ovanifrån."""
        if self.view is None:
            return
        self.dirty = False
        self.stop()
        self.stock = stock
        self.toolpaths = toolpaths
        self.flip = flip if flip in ("x", "y") else None
        if self.flip:
            sides = [0, 2]
        self.rotary = bool(sides)
        self.sides = list(sides) if sides else None
        self.follow.setVisible(self.rotary)
        from ..i18n import tr
        if self.flip:
            self.follow.setText(tr("Vänd materialet"))
            self.follow.setToolTip(tr("Tvåsidig: materialet vänds till sida 2, som när du vänder "
                                      "det över styrstiften.\nAv: materialet ligger still och "
                                      "fräsen kommer underifrån på sida 2."))
        else:
            self.follow.setText(tr("Vrid stången"))
        self.steps = build_steps(toolpaths, rapid_rate, accel, limits, sides=self.sides,
                                 by_face=bool(self.flip))
        self.ends = [s.t_end for s in self.steps]
        self.hm = (BarSim(stock, flip=self.flip) if self.rotary else HeightMap(stock))
        self.model = None if self.rotary else model
        if self.model is not None:
            self.hm.set_model(self.model)
        if isinstance(self.hm, HeightMap) and not self.flip:
            self.hm.clamps = list(getattr(self, "clamps", None) or [])
        self.compare.setVisible(self.model is not None)
        self.snapshots = {0: self.hm.copy_state()}
        # Högst ca 200 MB sparade lägen, oavsett hur många steg banan har
        state_bytes = sum(getattr(a, "nbytes", 0) for a in self.snapshots[0])
        self.snap_every = max(SNAPSHOT_EVERY, int(len(self.steps) * max(state_bytes, 1) / 200e6) + 1)
        self.pos = 0
        self._build_scene(reset_camera)
        self.slider.blockSignals(True)
        self.slider.setRange(0, len(self.steps))
        self.slider.blockSignals(False)
        self._advance_to(len(self.steps))
        self.sim_time = self.ends[-1] if self.ends else 0.0
        self._angle = 90.0 * self._cur_side()
        self._refresh()

    def _build_scene(self, reset_camera):
        self._disp_k = 1
        self._mesh_tool = None
        self._partial = None
        for it in self.static_items + [self.surface, self.tool_item, self.collision_item,
                                       self.gouge_item, self.holder_item]:
            if it is not None:
                self.view.removeItem(it)
        self.static_items = []
        s = self.stock
        hm = self.hm
        self._mesh_key = None
        if self.rotary:
            # Stången som en sluten yta. Den läggs på bordet i _bar_transform.
            self.surface = gl.GLMeshItem(meshdata=gl.MeshData(), smooth=True, shader="shaded")
            self.view.addItem(self.surface)
            # Bordet under stången
            grid = gl.GLGridItem()
            big = s.thickness if self.flip else max(s.height, s.thickness)
            if self.flip:
                grid.setSize(s.width * 1.4, s.height * 1.4)
                grid.translate(s.width / 2, s.height / 2, -big - 0.05)
            else:
                grid.setSize(s.width * 1.6, big * 3)
                grid.translate(s.width / 2, big / 2, -big - 0.05)
            grid.setSpacing(5, 5)
            grid.setColor((255, 255, 255, 30))
            self.view.addItem(grid)
            self.static_items.append(grid)
        else:
            self.surface = gl.GLSurfacePlotItem(x=hm.xs, y=hm.ys, z=hm.z.T, smooth=True,
                                                computeNormals=False)
            self.view.addItem(self.surface)
            # Materialets kanter
            box = gl.GLBoxItem(size=__import__("PySide6.QtGui", fromlist=["QVector3D"]).QVector3D(
                s.width, s.height, s.thickness), color=(220, 190, 140, 120))
            box.translate(0, 0, -s.thickness)
            self.view.addItem(box)
            self.static_items.append(box)
            # Spännjärnen (hinder) som orange klossar på materialet
            for c in (getattr(self, "clamps", None) or []) if not self.flip else []:
                item = gl.GLMeshItem(meshdata=_box_mesh(c["x"], c["y"], 0.0, c["w"], c["h"],
                                                        c["z"]),
                                     color=(1.0, 0.55, 0.15, 0.85), smooth=False,
                                     shader="shaded")
                self.view.addItem(item)
                self.static_items.append(item)
        # Verktyget
        self.tool_item = gl.GLMeshItem(meshdata=gl.MeshData.cylinder(rows=1, cols=24,
                                       radius=[1.5, 1.5], length=25),
                                       color=(0.8, 0.82, 0.86, 0.9), smooth=True, shader="shaded")
        self.view.addItem(self.tool_item)
        self.collision_item = gl.GLScatterPlotItem(pos=np.zeros((0, 3)), color=(1, 0.2, 0.1, 1),
                                                   size=10)
        self.view.addItem(self.collision_item)
        # Inskärning i modellen (rosa) och skaft/spännhylsa i material (orange)
        self.gouge_item = gl.GLScatterPlotItem(pos=np.zeros((0, 3)),
                                               color=(*GOUGE, 1.0), size=9)
        self.view.addItem(self.gouge_item)
        self.holder_item = gl.GLScatterPlotItem(pos=np.zeros((0, 3)), color=(1.0, 0.62, 0.1, 1),
                                                size=11)
        self.view.addItem(self.holder_item)
        # Maskinens verkliga läge (när programmet skickar till maskinen)
        self.machine_item = gl.GLScatterPlotItem(pos=np.zeros((0, 3)), color=(0.1, 0.9, 0.2, 1),
                                                 size=16)
        self.view.addItem(self.machine_item)
        self.static_items.append(self.machine_item)
        key = (s.width, s.height, s.thickness, self.rotary, self.flip)
        if reset_camera or key != self._stock_key:
            from PySide6.QtGui import QVector3D
            if self.flip:
                # Snett underifrån, så att man ser båda sidorna efter vändningen
                self.view.setCameraPosition(pos=QVector3D(s.width / 2, s.height / 2,
                                                          -s.thickness / 2),
                                            distance=max(s.width, s.height) * 1.6,
                                            elevation=30, azimuth=-70)
            elif self.rotary:
                big = max(s.height, s.thickness)
                self.view.setCameraPosition(pos=QVector3D(s.width / 2, big / 2, -big / 2),
                                            distance=max(s.width, big * 2) * 1.5,
                                            elevation=25, azimuth=-60)
            else:
                self.view.setCameraPosition(pos=QVector3D(s.width / 2, s.height / 2,
                                                          -s.thickness / 2),
                                            distance=max(s.width, s.height) * 1.6,
                                            elevation=40, azimuth=-70)
            self._stock_key = key

    def show_machine(self, x: float, y: float, z: float):
        """Visa maskinens verkliga läge (materialets koordinater) som en grön prick
        och placera fräsen där."""
        item = getattr(self, "machine_item", None)
        if item is None:
            return
        item.setData(pos=np.array([[x, y, z]]))
        if self.tool_item is not None and not self.playing:
            self.tool_item.resetTransform()
            self.tool_item.translate(x, y, z)
            self.tool_item.setVisible(True)
            self.info.setText(f"Maskinen: X {x:.2f}  Y {y:.2f}  Z {z:.2f} (materialets koordinater)")

    # ------------------------------------------------------------- uppspelning
    def toggle_play(self):
        if self.playing:
            self.stop()
            self._refresh()
        else:
            if self.pos >= len(self.steps):
                self.seek(0)
            self.playing = True
            self.btn_play.setText("⏸ Paus")
            self._last_tick = time.perf_counter()
            self.timer.start()

    def stop(self):
        self.playing = False
        if self.view is not None:
            self.btn_play.setText("▶ Spela")
            self.timer.stop()

    def _tick(self):
        now = time.perf_counter()
        dt = min(now - self._last_tick, 0.1)
        self._last_tick = now
        speed = self.speed.currentData()
        if self._turning():
            # Runt om: vrid stången till nästa vy innan fräsningen fortsätter
            goal = 90.0 * self._cur_side()
            d = goal - self._angle
            self._angle = goal if abs(d) <= TURN_SPEED * dt else self._angle + math.copysign(
                TURN_SPEED * dt, d)
            self._refresh()
            return
        self._partial = None
        limit = self._side_end()
        if speed == 0:
            # Max: kör så många steg som hinns med på ~20 ms
            deadline = now + 0.02
            target = self.pos
            while target < limit and time.perf_counter() < deadline:
                self.hm.apply(self.steps[target])
                target += 1
                self._maybe_snapshot(target)
            self.pos = target
            self.sim_time = self.ends[self.pos - 1] if self.pos else 0.0
        else:
            self.sim_time += dt * speed
            target = bisect.bisect_right(self.ends, self.sim_time)
            if target >= limit and limit < len(self.steps):
                # Nästa vy: stanna vid sidbytet och vrid stången först
                target = limit
                self.sim_time = self.ends[limit - 1] if limit else 0.0
            self._advance_to(target)
            # Mitt i ett steg: fräs fram till där verktyget är just nu, så att
            # materialet försvinner jämnt i stället för en hel rörelse i taget
            if self.pos < len(self.steps) and self.pos < limit:
                s = self.steps[self.pos]
                t0 = self.ends[self.pos - 1] if self.pos else 0.0
                f = (self.sim_time - t0) / max(s.t_end - t0, 1e-9)
                f = min(max(f, 0.0), 1.0)
                x = s.x0 + (s.x1 - s.x0) * f
                y = s.y0 + (s.y1 - s.y0) * f
                z = s.z0 + (s.z1 - s.z0) * f
                if f > 0:
                    self.hm.apply(replace(s, x1=x, y1=y, z1=z))
                self._partial = (x, y, z, s)
        if self.pos >= len(self.steps):
            self.stop()
        self._refresh()

    def seek(self, target: int):
        self.stop()
        self._partial = None
        self._advance_to(target)
        self.sim_time = self.ends[self.pos - 1] if self.pos and self.ends else 0.0
        self._angle = 90.0 * self._cur_side()
        self._refresh()

    def _slider_moved(self, v):
        self._partial = None
        if self.playing:
            self.stop()
        self._advance_to(v)
        self.sim_time = self.ends[self.pos - 1] if self.pos and self.ends else 0.0
        self._angle = 90.0 * self._cur_side()
        if self.rotary:
            self._coarse = True               # mjukare dragning; full upplösning strax efter
            self._fine_timer.start()
        self._refresh(update_slider=False)

    def _fine_refresh(self):
        self._coarse = False
        if not self.playing:
            self._refresh(update_slider=False)

    # ------------------------------------------------------------- runt om
    def _cur_side(self) -> int:
        """Vyn (kvarts varv) som stången ligger i: nästa steg under uppspelning,
        annars det senast utförda."""
        if not self.rotary or not self.steps:
            return 0
        if self.playing and self.pos < len(self.steps):
            return self.steps[self.pos].side
        return self.steps[max(self.pos - 1, 0)].side

    def _side_end(self) -> int:
        """Första steget efter self.pos som hör till en annan vy (eller slutet)."""
        n = len(self.steps)
        if not self.rotary or self.pos >= n:
            return n
        k = self.steps[self.pos].side
        i = self.pos
        while i < n and self.steps[i].side == k:
            i += 1
        return i

    def _turning(self) -> bool:
        return (self.rotary and self.follow.isChecked() and self.playing
                and abs(self._angle - 90.0 * self._cur_side()) > 1e-6)

    def _bar_matrix(self, angle: float) -> np.ndarray:
        """4×4: stångens koordinater (vy 1) -> bordet, med stången vriden ``angle``
        grader runt X (tvåsidig höger-vänster: runt Y) och liggande på bordet med
        ovansidan vid Z = 0."""
        s = self.stock
        a = math.radians(angle)
        c, sn = math.cos(a), math.sin(a)
        if self.flip == "y":
            wk = abs(c) * s.width + abs(sn) * s.thickness
            tk = abs(sn) * s.width + abs(c) * s.thickness
            m1 = np.eye(4)
            m1[0, 3], m1[2, 3] = -s.width / 2, s.thickness / 2
            r = np.eye(4)
            r[0, 0], r[0, 2], r[2, 0], r[2, 2] = c, sn, -sn, c
            m2 = np.eye(4)
            m2[0, 3], m2[2, 3] = wk / 2, -tk / 2
            return m2 @ r @ m1
        hk = abs(c) * s.height + abs(sn) * s.thickness
        tk = abs(sn) * s.height + abs(c) * s.thickness
        m1 = np.eye(4)
        m1[1, 3], m1[2, 3] = -s.height / 2, s.thickness / 2
        r = np.eye(4)
        r[1, 1], r[1, 2], r[2, 1], r[2, 2] = c, -sn, sn, c
        m2 = np.eye(4)
        m2[1, 3], m2[2, 3] = hk / 2, -tk / 2
        return m2 @ r @ m1

    @staticmethod
    def _set_matrix(item, m: np.ndarray):
        import pyqtgraph as pg
        item.setTransform(pg.Transform3D(*[float(v) for v in m.reshape(-1)]))

    def _maybe_snapshot(self, n):
        if n % getattr(self, "snap_every", SNAPSHOT_EVERY) == 0 and n not in self.snapshots:
            self.snapshots[n] = self.hm.copy_state()

    def _advance_to(self, target: int):
        target = max(0, min(target, len(self.steps)))
        if target < self.pos:
            # Bakåt: hoppa till närmaste sparade läge före och räkna fram
            base = max(k for k in self.snapshots if k <= target)
            self.hm.set_state(self.snapshots[base])
            self.pos = base
        while self.pos < target:
            self.hm.apply(self.steps[self.pos])
            self.pos += 1
            self._maybe_snapshot(self.pos)

    # ------------------------------------------------------------- ritning
    def _colors(self, z=None):
        hm = self.hm
        z = hm.z if z is None else z
        zt = np.asarray(z.T, dtype=np.float32)            # samma ordning som ytan (x, y)
        d = np.clip(-zt / max(hm.stock.thickness, 1e-6), 0, 1)
        shade_k = 1.0 - 0.45 * d                           # djupare = mörkare
        out = np.empty(zt.shape + (4,), np.float32)
        out[..., 3] = 1.0
        shade = surface_shade(zt, hm.stock.width / zt.shape[0], hm.stock.height / zt.shape[1])
        # Mindre än 0,02 mm under ovansidan räknas som orört (fräsen strök bara över)
        top = zt > -0.02
        through = zt <= hm.bottom + 1e-4
        if through.any():
            # Väggens nedersta rad får träfärg, annars smetas den mörka färgen
            # upp längs hela väggen i genomskurna hål
            from scipy.ndimage import binary_erosion
            through = binary_erosion(through, iterations=1, border_value=1)
        cmp = self._compare_colors(z)
        for c in range(3):
            v = np.where(top, WOOD_TOP[c], WOOD_CUT[c] * shade_k)
            v = np.where(through, THROUGH[c], v)
            if cmp is not None:
                v = np.where(cmp[1], cmp[0][..., c], v)
            np.clip(v * shade, 0, 1, out=out[..., c])
        return out

    def _comparing(self, z=None) -> bool:
        hm = self.hm
        return (self.model is not None and isinstance(hm, HeightMap) and hm.model_z is not None
                and self.compare.isChecked() and not self.playing
                and (z is None or z.shape == hm.z.shape))

    def _compare_colors(self, z):
        """(färg, mask) i ytans ordning (x, y) för jämförelsen med modellen, eller None."""
        if not self._comparing(z):
            return None
        hm = self.hm
        left = hm.leftover().T                          # (x, y), NaN utanför modellen
        gouge = (hm.z < hm._gouge_z).T & np.isfinite(left)
        has = np.isfinite(left) & (left > LEFT_MIN)
        # 0,1 mm -> turkos, 2 mm och mer -> lila
        f = np.clip((np.nan_to_num(left) - LEFT_MIN) / (2.0 - LEFT_MIN), 0, 1)[..., None]
        col = LEFT_THIN * (1 - f) + LEFT_THICK * f
        col = np.where(gouge[..., None], GOUGE, col)
        return col, has | gouge

    def _update_legend(self):
        if not self._comparing():
            self.legend.setVisible(False)
            return
        from ..i18n import tr
        hm = self.hm
        left = hm.leftover()
        inside = np.isfinite(left)
        n = max(int(inside.sum()), 1)
        share = float((left[inside] > LEFT_MIN).sum()) / n * 100
        most = float(np.nanmax(left)) if inside.any() else 0.0

        def box(c):
            r, g, b = (int(v * 255) for v in c)
            return f"<span style='color: rgb({r},{g},{b})'>■</span>"
        txt = tr(f"Kvar ovanför modellen: störst {most:.2f} mm, {share:.0f} % av ytan har mer "
                 f"än {LEFT_MIN:g} mm kvar.")
        self.legend.setText(f"{box(WOOD_CUT)} {tr('färdigt')}  {box(LEFT_THIN)} "
                            f"{tr('lite kvar')}  {box(LEFT_THICK)} {tr('2 mm eller mer')}  "
                            f"{box(GOUGE)} {tr('inskuret i modellen')}   {txt}")
        self.legend.setVisible(True)

    def _refresh(self, update_slider=True):
        if self.view is None or self.hm is None:
            return
        # Under uppspelning visas en glesare bild (snabbare att rita = mjukare).
        # Stillastående visas full upplösning.
        hm = self.hm
        if self.rotary:
            self._refresh_bar(update_slider)
            return
        k = 1
        if self.playing:
            k = max(1, int(math.ceil(math.sqrt(hm.z.size / PLAY_CELLS))))
        if k > 1:
            ny, nx = (hm.ny // k) * k, (hm.nx // k) * k
            z = _block_mean(hm.z[:ny, :nx], k)
            xs = hm.xs[:nx].reshape(-1, k).mean(axis=1)
            ys = hm.ys[:ny].reshape(-1, k).mean(axis=1)
        else:
            z, xs, ys = hm.z, hm.xs, hm.ys
        colors = self._colors(z).reshape(-1, 4)
        if k != self._disp_k:
            self.surface.setData(x=xs, y=ys, z=z.T, colors=colors)
            self._disp_k = k
        else:
            self.surface.setData(z=z.T, colors=colors)
        # Verktygets läge
        if self.steps:
            if self._partial is not None:
                x, y, z, s = self._partial
            else:
                s = self.steps[self.pos - 1] if self.pos else self.steps[0]
                x, y, z = (s.x1, s.y1, s.z1) if self.pos else (s.x0, s.y0, s.z0)
            if self._mesh_tool is not s.tool:
                self.tool_item.setMeshData(meshdata=tool_mesh(s.tool))
                self._mesh_tool = s.tool
            self.tool_item.resetTransform()
            self.tool_item.translate(x, y, z)
            self.tool_item.setVisible(True)
            tp = self.toolpaths[s.op_index]
            op_text = f"{s.op_index + 1}. {tp.operation.display_name()} – {s.tool.name}"
        else:
            self.tool_item.setVisible(False)
            op_text = "Inga verktygsbanor"
        total = self.ends[-1] if self.ends else 0.0
        self.info.setText(f"{fmt(self.sim_time)} / {fmt(total)}   {op_text}")
        if update_slider:
            self.slider.blockSignals(True)
            self.slider.setValue(self.pos)
            self.slider.blockSignals(False)
        self._show_collisions()

    def _show_collisions(self):
        from ..i18n import tr
        col = self.hm.collisions
        self.collision_item.setData(pos=np.array(col) if col else np.zeros((0, 3)))
        lines = []
        if col:
            lines.append(tr(f"⚠ {len(col)} snabbförflyttning(ar) går genom material (röda "
                            "prickar). Höj säker höjd eller ändra ordningen."))
        hm = self.hm
        cm = getattr(hm, "clamp_marks", [])
        if cm:
            self.collision_item.setData(pos=np.array(list(col) + list(cm)))
        for k, h in sorted(getattr(hm, "clamp_hits", {}).items()):
            what, _, num = (h.what or "fräsen|1").partition("|")
            name = self._op_name(k)
            if what == "spännhylsan":
                lines.append(tr(f"⚠ KROCK: spännhylsan går in i spännjärn {num} i {name} "
                                "(röda prickar). Räkna om banorna eller flytta spännjärnet."))
            elif what == "skaftet":
                lines.append(tr(f"⚠ KROCK: skaftet går in i spännjärn {num} i {name} "
                                "(röda prickar). Räkna om banorna eller flytta spännjärnet."))
            else:
                lines.append(tr(f"⚠ KROCK: fräsen går in i spännjärn {num} i {name} "
                                "(röda prickar). Räkna om banorna eller flytta spännjärnet."))
        gm = getattr(hm, "gouge_marks", [])
        hmk = getattr(hm, "holder_marks", [])
        if self.gouge_item is not None:
            self.gouge_item.setData(pos=np.array(gm) if gm else np.zeros((0, 3)))
            self.holder_item.setData(pos=np.array(hmk) if hmk else np.zeros((0, 3)))
        for k, h in sorted(getattr(hm, "holder", {}).items()):
            name = self._op_name(k)
            if h.what == "hylsa":
                lines.append(tr(f"⚠ Spännhylsan går ner i materialet i {name}, upp till "
                                f"{h.worst:.1f} mm (orange prickar). Dra ut fräsen mer, ta en "
                                "längre fräs eller fräs grundare."))
            else:
                lines.append(tr(f"⚠ Skaftet går ner i materialet i {name}, upp till "
                                f"{h.worst:.1f} mm ovanför skärlängden (orange prickar). Ta en "
                                "fräs med längre skär eller fräs grundare."))
        for k, g in sorted(getattr(hm, "gouges", {}).items()):
            lines.append(tr(f"⚠ Fräsen skär in i modellen i {self._op_name(k)}, som mest "
                            f"{g.worst:.2f} mm (rosa prickar)."))
        self.warn.setText("\n".join(lines))
        self._update_legend()

    def _op_name(self, k: int) -> str:
        if 0 <= k < len(self.toolpaths):
            tp = self.toolpaths[k]
            return f"{k + 1}. {tp.operation.display_name()} ({tp.tool.name})"
        return str(k + 1)

    def _tool_state(self):
        """(x, y, z, steg) för verktyget just nu, eller None."""
        if not self.steps:
            return None
        if self._partial is not None:
            return self._partial
        s = self.steps[self.pos - 1] if self.pos else self.steps[0]
        x, y, z = (s.x1, s.y1, s.z1) if self.pos else (s.x0, s.y0, s.z0)
        if self.playing and self.pos < len(self.steps) and self.steps[self.pos].side != s.side:
            s = self.steps[self.pos]           # stången vrids: fräsen väntar ovanför
            x, y, z = s.x0, s.y0, max(s.z0, 5.0)
        return x, y, z, s

    def _refresh_bar(self, update_slider=True):
        """Runt om: hela stången i 3D, vriden som den ligger i den vy som fräses."""
        hm = self.hm
        step = 1
        if self.playing or self._coarse:
            step = max(1, int(math.ceil((hm.vox.size / PLAY_VOXELS) ** (1 / 3))))
        if step == 1 and not self.playing and hm.drop_loose():
            self._mesh_key = None             # lösa bitar föll bort: rita om
        key = (self.pos, self._partial[:3] if self._partial else None, step)
        now = time.perf_counter()
        # Under uppspelning räknas ytan om högst var MESH_INTERVAL s (fräsen flyttas
        # ändå varje bild). Bara de bitar av stången som ändrats räknas om.
        if key != self._mesh_key and (not self.playing or self._mesh_key is None
                                      or now - self._mesh_time >= MESH_INTERVAL):
            verts, faces, colors, normals = hm.mesh(step=step, smooth=0.6 if step == 1 else 0.5,
                                                    normals=True)
            md = gl.MeshData(vertexes=verts, faces=faces, vertexColors=colors)
            md._vertexNormals = normals       # färdiga normaler (pyqtgraph räknar dem långsamt)
            self.surface.setMeshData(meshdata=md)
            self._mesh_key = key
            self._mesh_time = now
        follow = self.follow.isChecked()
        bar = self._bar_matrix(self._angle if follow else 0.0)
        for it in (self.surface, self.collision_item):
            self._set_matrix(it, bar)
        st = self._tool_state()
        if st is not None:
            x, y, z, s = st
            if self._mesh_tool is not s.tool:
                self.tool_item.setMeshData(meshdata=tool_mesh(s.tool))
                self._mesh_tool = s.tool
            t = np.eye(4)
            t[:3, 3] = (x, y, z)
            if follow:
                # Fräsen står alltid lodrätt; under vridningen väntar den ovanför
                m = t
                if self._turning():
                    m = np.eye(4)
                    m[:3, 3] = (x, y, max(z, 5.0) + 5.0)
            else:
                # Stången ligger still: fräsen kommer från den sida som fräses
                m = bar @ np.linalg.inv(self._bar_matrix(90.0 * s.side)) @ t
            self._set_matrix(self.tool_item, m)
            self.tool_item.setVisible(True)
            tp = self.toolpaths[s.op_index]
            n = (self.sides.index(s.side) + 1) if s.side in self.sides else 1
            from ..i18n import tr
            label = (f"Sida {n} av {len(self.sides)}" if self.flip
                     else f"Vy {n} av {len(self.sides)}")
            op_text = (tr(label) + f"   {s.op_index + 1}. "
                       f"{tp.operation.display_name()} – {s.tool.name}")
            if self._turning():
                op_text = tr(f"Vänder materialet till sida {n} …" if self.flip
                             else f"Vrider stången till vy {n} …")
        else:
            self.tool_item.setVisible(False)
            op_text = "Inga verktygsbanor"
        total = self.ends[-1] if self.ends else 0.0
        self.info.setText(f"{fmt(self.sim_time)} / {fmt(total)}   {op_text}")
        if update_slider:
            self.slider.blockSignals(True)
            self.slider.setValue(self.pos)
            self.slider.blockSignals(False)
        self._show_collisions()


LIGHT = np.array([0.45, -0.55, 0.70]) / np.linalg.norm([0.45, -0.55, 0.70])


def _block_mean(z: np.ndarray, k: int) -> np.ndarray:
    """Glesare höjdkarta för uppspelningen: medelvärdet i varje k × k-ruta.

    (Det djupaste värdet i rutan fick tidigare tunna spår, t.ex. isolering på
    kretskort, att se ut som om allt material var bortfräst, tills uppspelningen
    stannade och full upplösning visades.)"""
    ny, nx = z.shape
    return z.reshape(ny // k, k, nx // k, k).mean(axis=(1, 3), dtype=np.float64).astype(z.dtype)


def surface_shade(zt: np.ndarray, dx: float, dy: float, sigma: float = 1.2) -> np.ndarray:
    """Ljus från ytans lutning (snett framifrån höger), som en riktig yta.

    Höjdkartan är ett rutnät, så en rund vägg blir en trappa av små raka bitar.
    Räknas ljuset direkt på trappan blir väggen randig och där trappan har
    långa raka steg (överst, nederst och på sidorna av ett hål) ser hålet
    platt ut. Lutningen räknas därför på en lätt utjämnad höjd (ca en ruta),
    och normalen normeras så att lodräta väggar får ljus efter vilket håll de
    vetter åt."""
    from scipy.ndimage import gaussian_filter
    zs = gaussian_filter(zt, sigma, mode="nearest") if sigma > 0 else zt
    gx, gy = np.gradient(zs, dx, dy)
    nz = 1.0 / np.sqrt(1.0 + gx * gx + gy * gy)
    lam = (-gx * LIGHT[0] - gy * LIGHT[1] + LIGHT[2]) * nz
    flat = LIGHT[2]
    return np.clip(0.55 + 0.45 * np.maximum(lam, 0.0) / flat, 0.45, 1.15).astype(np.float32)


def tool_mesh(tool, length: float | None = None, cols: int = 32):
    """Verktygets form som en rotationskropp: skär (plan, kula eller V-spets),
    skaft ovanför skärlängden och en spännhylsa överst."""
    import pyqtgraph.opengl as gl
    r = tool.diameter / 2
    rs = tool.shank_d() / 2
    fl = tool.flute_len()
    so = tool.stickout_len()
    if tool.type == "vbit":
        tip = max(tool.tip / 2, 0.0)
        h = min(tool.cone_height(), fl)
        prof = [(0.0, tip), (h, r), (fl, r)]
    elif tool.type == "ball":
        prof = [(r - r * math.cos(a), r * math.sin(a))
                for a in np.linspace(0, math.pi / 2, 9)] + [(fl, r)]
    else:
        prof = [(0.0, r), (fl, r)]
    if abs(rs - r) > 1e-3:
        prof.append((fl, rs))
    prof.append((so, rs))
    from ..tools import holder_radius
    cr = holder_radius(tool)
    hl = tool.holder_len() if hasattr(tool, "holder_len") else 14.0
    prof += [(so, cr * 0.8), (so + min(2.0, hl / 3), cr), (so + hl, cr), (so + hl, 0.0)]
    prof = [(0.0, 0.0)] + prof
    ang = np.linspace(0, 2 * math.pi, cols, endpoint=False)
    verts = []
    for z, rr in prof:
        verts += [(rr * math.cos(a), rr * math.sin(a), z) for a in ang]
    faces = []
    for i in range(len(prof) - 1):
        for j in range(cols):
            a, b = i * cols + j, i * cols + (j + 1) % cols
            c, d = a + cols, b + cols
            faces += [(a, b, d), (a, d, c)]
    return safe_mesh(np.array(verts, float), np.array(faces, int))


def clean_mesh(verts: np.ndarray, faces: np.ndarray, eps: float = 1e-12):
    """Tar bort trianglar utan yta (t.ex. vid verktygets spets där alla hörn
    ligger i samma punkt) och räknar ut normaler per hörn utan att dela med
    noll. Returnerar (hörn, trianglar, normaler)."""
    verts = np.asarray(verts, float).reshape(-1, 3)
    faces = np.asarray(faces, np.int64).reshape(-1, 3)
    if len(faces):
        v = verts[faces]
        fn = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
        keep = (fn * fn).sum(axis=1) > eps
        faces, fn = faces[keep], fn[keep]
    else:
        fn = np.zeros((0, 3))
    vn = np.zeros_like(verts)
    for k in range(3):
        np.add.at(vn, faces[:, k], fn)
    ln = np.sqrt((vn * vn).sum(axis=1))
    ok = ln > eps
    vn[ok] /= ln[ok, None]
    vn[~ok] = 0.0
    return verts, faces, vn.astype(np.float32)


def safe_mesh(verts, faces):
    """MeshData utan trianglar utan yta och med färdiga normaler, så att
    pyqtgraph inte delar med noll (RuntimeWarning: invalid value)."""
    import pyqtgraph.opengl as gl
    v, f, n = clean_mesh(verts, faces)
    md = gl.MeshData(vertexes=v, faces=f)
    md._vertexNormals = n
    return md
