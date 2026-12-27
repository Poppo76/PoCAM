"""Simuleringsvy: spela upp fräsningen och se materialet försvinna."""
from __future__ import annotations

import bisect
import time
from dataclasses import replace

import math

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSlider,
                               QVBoxLayout, QWidget)

try:
    import pyqtgraph.opengl as gl
    HAVE_GL = True
except Exception:  # pragma: no cover
    HAVE_GL = False

if HAVE_GL:
    from . import simgl
from .theme import is_dark
from ..simfast import Packed
from ..simulation import BarSim, HeightMap, build_steps

PLAY_CELLS = 120_000          # rutor som visas under uppspelning (mjukare bild)
PLAY_VOXELS = 350_000         # Runt om: kuber som visas under uppspelning
TURN_SPEED = 300.0            # Runt om: grader per sekund när stången vrids mellan vyerna
MESH_INTERVAL = 0.06          # Runt om/tvåsidig: räkna om ytan högst var 0,06 s under uppspelning
SNAPSHOT_EVERY = 300          # spara läget var 300:e steg för snabb bakåtspolning
SLICE = 0.03                  # s: så länge räknas simuleringen innan fönstret får svara igen
LOAD_CHUNK = 256              # steg åt gången medan simuleringen laddas
# Jämförelse med modellen: kvar ovanför modellen och inskärning i den
LEFT_THIN = np.array([0.30, 0.78, 0.74])      # 0,1–0,5 mm kvar (turkos)
LEFT_THICK = np.array([0.55, 0.36, 0.85])     # 2 mm eller mer kvar (lila)
GOUGE = np.array([1.00, 0.30, 0.62])          # inskuret i modellen (rosa)
LEFT_MIN = 0.1                                # mindre än så räknas som färdigt
FLUTE = np.array([0.80, 0.82, 0.86])         # fräsens skär, skaft och spännhylsa
SHANK = np.array([0.74, 0.76, 0.80])
NUT = np.array([0.36, 0.39, 0.44])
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
        # Laddning i omgångar (fönstret fryser inte): steget den är på väg till
        self.background = False
        self._goal: int | None = None
        self._drawn = 0.0             # när bilden senast ritades under laddningen
        self._work = 0.0              # räknetid sedan dess

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        if not HAVE_GL:
            lay.addWidget(QLabel("Simuleringen kräver OpenGL (paketet PyOpenGL)."))
            self.view = None
            return
        self.look = simgl.look_for(None)
        self.view = simgl.view_widget()
        self.view.setBackgroundColor("#2b3038" if is_dark() else "#c9ced5")
        self.view.addItem(simgl.background(is_dark()))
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
        self.load_bar = QProgressBar()
        self.load_bar.setRange(0, 1000)
        self.load_bar.setTextVisible(False)
        self.load_bar.setStyleSheet("QProgressBar { min-height: 4px; max-height: 4px; border: 0;"
                                    " margin: 0 6px; padding: 0 }")
        keep = self.load_bar.sizePolicy()
        keep.setRetainSizeWhenHidden(True)        # bilden hoppar inte när den försvinner
        self.load_bar.setSizePolicy(keep)
        self.load_bar.setVisible(False)
        lay.addWidget(self.load_bar)
        self.legend = QLabel()
        self.legend.setStyleSheet("padding: 0 6px 2px 6px")
        self.legend.setWordWrap(True)
        self.legend.setVisible(False)
        lay.addWidget(self.legend)
        self.warn = QLabel()
        self.warn.setStyleSheet("color: #ff6b4a; padding: 0 6px 4px 6px")
        self.warn.setWordWrap(True)
        self.warn.setVisible(False)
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
        self.timer.timeout.connect(self._tick)

        self.load_timer = QTimer(self)
        self.load_timer.setInterval(0)
        self.load_timer.timeout.connect(self._load_slice)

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
                 sides=None, flip=None, model=None, material=None, wait=True):
        """Ny verktygsbana: räkna om och visa det färdiga resultatet.

        ``sides`` (Runt om): kvartsvarven för vy 1, 2, … Då visas stången i 3D
        från alla håll, ``stock`` är stången som i vy 1 och banorna är alla vyers.

        ``flip`` (tvåsidig fräsning): "x" eller "y", vändaxeln. Då visas
        materialet i 3D från båda sidor och sida 2 fräses efter att det vänts
        (bearbetningarnas ``face``).

        ``model``: 3D-modellens trianglar i materialets koordinater. Då jämförs
        resultatet med modellen (kvar material och inskärningar). Bara för
        vanlig fräsning ovanifrån.

        ``material``: materialets nyckel i biblioteket (färg och yta).

        ``wait=False``: visa materialet direkt och räkna fram resultatet i
        omgångar, så att fönstret inte fryser."""
        if self.view is None:
            return
        self.dirty = False
        self.stop()
        self.background = not wait
        self.look = simgl.look_for(material)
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
        self.packed = Packed(self.steps)
        self.ends = [s.t_end for s in self.steps]
        if self.rotary:
            self.hm = BarSim(stock, flip=self.flip)
            self.hm.colors = self.look.top, self.look.cut
        else:
            self.hm = HeightMap(stock)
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
        self._go_to(len(self.steps))

    def _build_scene(self, reset_camera):
        self._mesh_tool = None
        self._partial = None
        for it in self.static_items + [self.surface, self.tool_item, self.collision_item,
                                       self.gouge_item, self.holder_item]:
            if it is not None:
                self.view.removeItem(it)
        self.static_items = []
        s = self.stock
        self._mesh_key = None
        dark = is_dark()
        self._block = None
        self.surface = gl.GLMeshItem(meshdata=gl.MeshData(), smooth=True,
                                     shader=self.look.shader())
        self.view.addItem(self.surface)
        if self.rotary:
            # Stången som en sluten yta. Den läggs på bordet i _bar_transform.
            big = s.thickness if self.flip else max(s.height, s.thickness)
            floor = -big - 0.05
            items = simgl.table(s.width, s.height if self.flip else big, floor, dark,
                                max(15.0, 0.4 * max(s.width, big)))
            items.append(simgl.shadow(s.width, s.height if self.flip else big, floor + 0.04,
                                      0.35 * big + 2, 0.4))
        else:
            floor = -s.thickness - 0.05
            items = simgl.table(s.width, s.height, floor, dark,
                                max(15.0, 0.25 * max(s.width, s.height)))
            items.append(simgl.shadow(s.width, s.height, floor + 0.04, 0.6 * s.thickness + 2))
            # Spännjärnen (hinder) som orange klossar på materialet
            for c in (getattr(self, "clamps", None) or []):
                md = _box_mesh(c["x"], c["y"], 0.0, c["w"], c["h"], c["z"])
                items.append(gl.GLMeshItem(meshdata=md, color=(*simgl.PAINT.top, 1.0),
                                           smooth=False, shader=simgl.PAINT.shader()))
        for it in items:
            self.view.addItem(it)
            self.static_items.append(it)
        # Verktyget
        self.tool_item = gl.GLMeshItem(meshdata=gl.MeshData.cylinder(rows=1, cols=24,
                                       radius=[1.5, 1.5], length=25),
                                       color=(0.8, 0.82, 0.86, 1.0), smooth=True,
                                       shader=simgl.STEEL.shader())
        self.view.addItem(self.tool_item)
        self.collision_item = self._dots((1, 0.2, 0.1, 1), 10)
        self.view.addItem(self.collision_item)
        # Inskärning i modellen (rosa) och skaft/spännhylsa i material (orange)
        self.gouge_item = self._dots((*GOUGE, 1.0), 9)
        self.view.addItem(self.gouge_item)
        self.holder_item = self._dots((1.0, 0.62, 0.1, 1), 11)
        self.view.addItem(self.holder_item)
        # Maskinens verkliga läge (när programmet skickar till maskinen)
        self.machine_item = self._dots((0.1, 0.9, 0.2, 1), 16)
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

    @staticmethod
    def _dots(color, size):
        """Prickar för varningar och maskinens läge, i sin riktiga färg."""
        return gl.GLScatterPlotItem(pos=np.zeros((0, 3)), color=color, size=size,
                                    glOptions="translucent")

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
    # ------------------------------------------------------------- laddning
    @property
    def loading(self) -> bool:
        """Räknas resultatet fram just nu?"""
        return self._goal is not None

    def _go_to(self, target: int):
        """Gå till ett steg. I bakgrundsläge visas bilden medan den räknas fram."""
        target = max(0, min(target, len(self.steps)))
        self._stop_loading()
        if not self.background:
            self._advance_to(target)
            self._arrived()
            return
        if target < self.pos:
            self._restore(target)
        self._goal = target
        self._load_from = self.pos
        self._drawn = 0.0
        self._load_slice()

    def _stop_loading(self):
        self._goal = None
        if self.view is not None:
            self.load_timer.stop()
            self.load_bar.setVisible(False)

    def _load_slice(self):
        if self._goal is None:
            self._stop_loading()
            return
        t0 = time.perf_counter()
        while self.pos < self._goal and time.perf_counter() - t0 < SLICE:
            self._advance_to(min(self.pos + LOAD_CHUNK, self._goal))
        now = time.perf_counter()
        self._work += now - t0
        if self.pos >= self._goal:
            self._stop_loading()
            self._arrived()
            return
        self.load_timer.start()
        if self._drawn == 0.0:
            self._drawn, self._work = now, 0.0
            if self._load_from == 0:                 # nytt jobb: visa materialet direkt
                self._draw_loading()
        elif self._work > max(0.1, 3 * (now - self._drawn - self._work)):
            self._draw_loading()                     # högst en fjärdedel av tiden går åt att rita

    def _draw_loading(self):
        self._drawn, self._work = time.perf_counter(), 0.0
        span = max(self._goal - self._load_from, 1)
        self.load_bar.setValue(int(1000 * (self.pos - self._load_from) / span))
        self.load_bar.setVisible(True)
        self.sim_time = self.ends[self.pos - 1] if self.pos else 0.0
        self._angle = 90.0 * self._cur_side()
        self._refresh(update_slider=not self.slider.isSliderDown())

    def _arrived(self):
        self.sim_time = self.ends[self.pos - 1] if self.pos and self.ends else 0.0
        self._angle = 90.0 * self._cur_side()
        self._refresh(update_slider=not self.slider.isSliderDown())

    def toggle_play(self):
        first = self._goal == len(self.steps)        # laddar än: spela från början
        self._stop_loading()
        if self.playing:
            self.stop()
            self._refresh()
        else:
            if self.pos >= len(self.steps) or first:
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
                target = min(target + 32, limit)
                self._advance_to(target)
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
        self._go_to(target)

    def _slider_moved(self, v):
        self._partial = None
        if self.playing:
            self.stop()
        if self.rotary:
            self._coarse = True               # mjukare dragning; full upplösning strax efter
            self._fine_timer.start()
        self._go_to(v)

    def _fine_refresh(self):
        if self.loading:
            self._fine_timer.start()          # vänta tills den räknat klart
            return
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

    def _restore(self, target: int):
        """Bakåt: hoppa till närmaste sparade läge före ``target``."""
        base = max(k for k in self.snapshots if k <= target)
        self.hm.set_state(self.snapshots[base])
        self.pos = base

    def _advance_to(self, target: int):
        target = max(0, min(target, len(self.steps)))
        if target < self.pos:
            self._restore(target)
        every = getattr(self, "snap_every", SNAPSHOT_EVERY)
        while self.pos < target:
            stop = min(target, (self.pos // every + 1) * every)
            self.hm.advance(self.packed, self.pos, stop)
            self.pos = stop
            self._maybe_snapshot(self.pos)

    # ------------------------------------------------------------- ritning
    def _colors(self, z=None):
        """Ytans färger (X, Y, 4). Genomfräst får alfa 0: där syns bordet."""
        hm = self.hm
        z = hm.z if z is None else z
        zt = np.asarray(z.T, dtype=np.float32)            # samma ordning som ytan (x, y)
        dx, dy = hm.stock.width / zt.shape[0], hm.stock.height / zt.shape[1]
        out = np.ones(zt.shape + (4,), np.float32)
        # Mindre än 0,02 mm under ovansidan räknas som orört (fräsen strök bara över)
        out[..., :3] = np.where((zt > -0.02)[..., None], np.float32(self.look.top),
                                np.float32(self.look.cut))
        cmp = self._compare_colors(z)
        if cmp is not None:
            out[..., :3] = np.where(cmp[1][..., None], cmp[0], out[..., :3])
        out[..., :3] *= simgl.hollow_shade(zt, dx, dy)[..., None]
        through = zt <= hm.bottom + 1e-4
        if through.any():
            # Väggens nedersta rad räknas som material, annars får väggen hål
            from scipy.ndimage import binary_erosion
            out[..., 3] = ~binary_erosion(through, iterations=1, border_value=1)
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
        return col.astype(np.float32), has | gouge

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
        self.legend.setText(f"{box(self.look.cut)} {tr('färdigt')}  {box(LEFT_THIN)} "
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
        if self.playing or self.loading:
            k = max(1, int(math.ceil(math.sqrt(hm.z.size / PLAY_CELLS))))
        if k > 1:
            ny, nx = (hm.ny // k) * k, (hm.nx // k) * k
            z = _block_mean(hm.z[:ny, :nx], k)
            xs = hm.xs[:nx].reshape(-1, k).mean(axis=1)
            ys = hm.ys[:ny].reshape(-1, k).mean(axis=1)
        else:
            z, xs, ys = hm.z, hm.xs, hm.ys
        if self._block is None or self._block.shape != (len(xs), len(ys)):
            st = hm.stock
            self._block = simgl.BlockMesh(xs, ys, st.width, st.height, hm.bottom)
        zt = z.T
        normals = simgl.surface_normals(zt, hm.stock.width / len(xs), hm.stock.height / len(ys))
        self.surface.setMeshData(meshdata=self._block.data(zt, normals, self._colors(z),
                                                           self.look.top))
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
        from ..i18n import tr
        total = self.ends[-1] if self.ends else 0.0
        if self.loading:
            op_text = tr("Räknar fram resultatet …")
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
        self.warn.setVisible(bool(lines))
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
        if self.playing or self._coarse or self.loading:
            step = max(1, int(math.ceil((hm.fill.size / PLAY_VOXELS) ** (1 / 3))))
        if step == 1 and not self.playing and not self.loading and hm.drop_loose():
            self._mesh_key = None             # lösa bitar föll bort: rita om
        key = (self.pos, self._partial[:3] if self._partial else None, step)
        now = time.perf_counter()
        # Under uppspelning räknas ytan om högst var MESH_INTERVAL s (fräsen flyttas
        # ändå varje bild). Bara de bitar av stången som ändrats räknas om.
        if key != self._mesh_key and (not self.playing or self._mesh_key is None
                                      or now - self._mesh_time >= MESH_INTERVAL):
            verts, faces, colors, normals = hm.mesh(step=step, smooth=0.5, normals=True)
            self.surface.setMeshData(meshdata=simgl.mesh_data(verts, faces, normals, colors))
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
        from ..i18n import tr
        total = self.ends[-1] if self.ends else 0.0
        if self.loading:
            op_text = tr("Räknar fram resultatet …")
        self.info.setText(f"{fmt(self.sim_time)} / {fmt(total)}   {op_text}")
        if update_slider:
            self.slider.blockSignals(True)
            self.slider.setValue(self.pos)
            self.slider.blockSignals(False)
        self._show_collisions()


def _block_mean(z: np.ndarray, k: int) -> np.ndarray:
    """Glesare höjdkarta för uppspelningen: medelvärdet i varje k × k-ruta.

    (Det djupaste värdet i rutan fick tidigare tunna spår, t.ex. isolering på
    kretskort, att se ut som om allt material var bortfräst, tills uppspelningen
    stannade och full upplösning visades.)"""
    ny, nx = z.shape
    return z.reshape(ny // k, k, nx // k, k).mean(axis=(1, 3), dtype=np.float64).astype(z.dtype)


def tool_mesh(tool, length: float | None = None, cols: int = 32):
    """Verktygets form som en rotationskropp: skär (plan, kula eller V-spets),
    skaft ovanför skärlängden och en spännhylsa överst."""
    r = tool.diameter / 2
    rs = tool.shank_d() / 2
    fl = tool.flute_len()
    so = tool.stickout_len()
    from ..tools import holder_radius
    cr = holder_radius(tool)
    hl = tool.holder_len() if hasattr(tool, "holder_len") else 14.0
    # Delar som (z, radie)-linjer. Mellan delarna blir det en skarp kant.
    if tool.type == "vbit":
        tip = max(tool.tip / 2, 0.0)
        h = min(tool.cone_height(), fl)
        cut = [[(0.0, 0.0), (0.0, tip)], [(0.0, tip), (h, r)], [(h, r), (fl, r)]]
    elif tool.type == "ball":
        cut = [[(r - r * math.cos(a), r * math.sin(a))
                for a in np.linspace(0, math.pi / 2, 9)] + [(max(fl, r), r)]]
    else:
        cut = [[(0.0, 0.0), (0.0, r)], [(0.0, r), (fl, r)]]
    top = so + hl
    lip = min(2.0, hl / 3)
    rest = [([(fl, r), (fl, rs)], SHANK), ([(fl, rs), (so, rs)], SHANK),
            ([(so, 0.0), (so, cr * 0.8)], NUT), ([(so, cr * 0.8), (so + lip, cr)], NUT),
            ([(so + lip, cr), (top, cr)], NUT), ([(top, cr), (top, 0.0)], NUT)]
    ang = np.linspace(0, 2 * math.pi, cols, endpoint=False)
    V, F, C = [], [], []
    base = 0
    for line, color in [(p, None) for p in cut] + rest:
        pts = [line[0]]
        for p, q in zip(line, line[1:]):
            # Skäret delas i korta ringar, så att spåren kan snurra runt det
            n = max(1, int(math.ceil((q[0] - p[0]) / (0.25 * r)))) if color is None else 1
            pts += [(p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n)
                    for i in range(1, n + 1)]
        z = np.repeat([p[0] for p in pts], cols)
        rad = np.repeat([p[1] for p in pts], cols)
        a = np.tile(ang, len(pts))
        V.append(np.column_stack([rad * np.cos(a), rad * np.sin(a), z]))
        if color is None:
            # Spånspåren som mörka band runt skäret (30 graders stigning)
            wave = 0.5 + 0.5 * np.sin(max(tool.flutes, 1) * (a - z / max(r, 1e-6) * 0.58))
            C.append(FLUTE * (0.45 + 0.55 * wave[:, None] ** 0.6))
        else:
            C.append(np.tile(color, (len(z), 1)))
        i, j = np.meshgrid(np.arange(len(pts) - 1), np.arange(cols), indexing="ij")
        p = (base + i * cols + j).ravel()
        q = (base + i * cols + (j + 1) % cols).ravel()
        F += [np.column_stack([p, q, q + cols]), np.column_stack([p, q + cols, p + cols])]
        base += len(z)
    colors = np.column_stack([np.concatenate(C), np.ones(base)])
    return safe_mesh(np.concatenate(V), np.concatenate(F), colors)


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


def safe_mesh(verts, faces, colors=None):
    """MeshData utan trianglar utan yta och med färdiga normaler, så att
    pyqtgraph inte delar med noll (RuntimeWarning: invalid value)."""
    import pyqtgraph.opengl as gl
    v, f, n = clean_mesh(verts, faces)
    md = gl.MeshData(vertexes=v, faces=f)
    md._vertexNormals = n
    if colors is not None:
        md.setVertexColors(np.asarray(colors, np.float32))
    return md
