"""Simulering av materialborttagning med en höjdkarta.

Materialets ovansida delas upp i ett rutnät (t.ex. 0,25 mm). Varje ruta har
en höjd. För varje fräsrörelse sänks rutorna som verktyget passerar till
verktygets profil (plan, kula eller V). Det är samma metod som enklare
CAM-program använder, och den räcker väl för 3-axlig fräsning.

Snabbförflyttningar (G0) som går genom material räknas som krockar.

Två kontroller till (1.9):

* **Jämförelse med 3D-modellen** (``set_model``): där fräsen skär under
  modellens yta räknas det som en inskärning, och efteråt kan man se hur
  mycket material som är kvar ovanför modellen (``leftover``).
* **Skaft och spännhylsa** (``holder_hits``): går fräsen så djupt att skaftet
  ovanför skärlängden, eller spännhylsan ovanför utsticket, kommer ner i
  material som finns kvar, räknas det som en krock.

Och (2.3.4) **spännjärn** (``clamps``): kommer fräsen, skaftet eller
spännhylsan (verktygshuvudet) in i ett spännjärn räknas det som en krock
(``clamp_hits``), även för snabbförflyttningar och ovanför materialet.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .project import Stock
from .tools import Tool, BALL, VBIT, holder_radius
from .toolpath import Toolpath, RAPID


@dataclass
class Step:
    tool: Tool
    x0: float
    y0: float
    z0: float
    x1: float
    y1: float
    z1: float
    kind: str
    op_index: int      # vilken bearbetning steget hör till
    t_end: float       # tid (s) från start när steget är klart
    side: int = 0      # Runt om: hur många kvarts varv stången är vriden (0–3)


def build_steps(toolpaths: list[Toolpath], rapid_rate: float, accel: float = 500.0,
                limits=None, sides: list[int] | None = None,
                by_face: bool = False) -> list[Step]:
    """Alla rörelser som steg. ``sides`` (Runt om) är kvartsvarven för vy 1, 2, …
    (t.ex. [0, 1, 2, 3]); banans ``side`` (1, 2, …) väljer bland dem.

    ``by_face`` (tvåsidig fräsning): sidan tas från bearbetningens ``face``
    (1 = ovansidan, 2 = undersidan), med ``sides`` = [0, 2]."""
    from .toolpath import move_times
    steps: list[Step] = []
    t = 0.0
    for k, tp in enumerate(toolpaths):
        mv = tp.moves
        side = 0
        n = getattr(tp.operation, "face", 1) if by_face else getattr(tp, "side", None)
        if sides and n:
            side = int(sides[min(int(n), len(sides)) - 1]) % 4
        times = move_times(mv, rapid_rate, accel, limits)
        for (a, b), dt in zip(zip(mv, mv[1:]), times):
            t += float(dt)
            steps.append(Step(tp.tool, a.x, a.y, a.z, b.x, b.y, b.z, b.kind, k, t, side))
    return steps


def auto_resolution(stock: Stock, max_cells: int = 800_000) -> float:
    """Välj rutstorlek så att rutnätet inte blir för stort (snabbare simulering)."""
    res = math.sqrt(stock.width * stock.height / max_cells)
    return max(0.05, round(res, 3))


GOUGE_TOL = 0.05          # så här långt under modellen (mm) räknas som inskärning
HOLDER_TOL = 0.05         # skaftet/hylsan får nudda så här mycket (mm) utan att det räknas
MAX_MARKS = 400           # högst så många prickar sparas för visning


@dataclass
class OpHit:
    """En sorts fel i en bearbetning: hur många steg och hur djupt som värst."""
    count: int = 0
    worst: float = 0.0        # mm (djupast under modellen / längst in i materialet)
    x: float = 0.0            # där det var värst
    y: float = 0.0
    z: float = 0.0
    what: str = ""            # hållare: "skaft" eller "hylsa"


class HeightMap:
    def __init__(self, stock: Stock, resolution: float | None = None):
        self.stock = stock
        self.res = resolution or auto_resolution(stock)
        self.nx = max(2, int(math.ceil(stock.width / self.res)))
        self.ny = max(2, int(math.ceil(stock.height / self.res)))
        # Rutornas mittpunkter
        self.xs = (np.arange(self.nx) + 0.5) * stock.width / self.nx
        self.ys = (np.arange(self.ny) + 0.5) * stock.height / self.ny
        self.dx = stock.width / self.nx
        self.dy = stock.height / self.ny
        self.bottom = -stock.thickness
        self.z = np.zeros((self.ny, self.nx), dtype=np.float32)
        self.collisions: list[tuple[float, float, float]] = []
        # Modellen (set_model): höjd per ruta, -inf där modellen inte finns
        self.model_z: np.ndarray | None = None
        self._gouge_z: np.ndarray | None = None       # lägsta tillåtna Z per ruta
        self.gouges: dict[int, OpHit] = {}            # bearbetning -> inskärning
        self.gouge_marks: list[tuple[float, float, float]] = []
        self.holder: dict[int, OpHit] = {}            # bearbetning -> skaft/hylsa i material
        self.holder_marks: list[tuple[float, float, float]] = []
        # Spännjärnen (clamps.clamp_list) och krockar med dem
        self.clamps: list[dict] = []
        self.clamp_hits: dict[int, OpHit] = {}        # bearbetning -> krock med spännjärn
        self.clamp_marks: list[tuple[float, float, float]] = []

    def reset(self):
        self.z[:] = 0.0
        self.collisions.clear()
        self.gouges.clear()
        self.gouge_marks.clear()
        self.holder.clear()
        self.holder_marks.clear()
        self.clamp_hits.clear()
        self.clamp_marks.clear()

    def copy_state(self):
        from copy import deepcopy
        return (self.z.copy(), list(self.collisions), deepcopy(self.gouges),
                list(self.gouge_marks), deepcopy(self.holder), list(self.holder_marks),
                deepcopy(self.clamp_hits), list(self.clamp_marks))

    def set_state(self, state):
        from copy import deepcopy
        self.z = state[0].copy()
        self.collisions = list(state[1])
        if len(state) > 2:
            self.gouges = deepcopy(state[2])
            self.gouge_marks = list(state[3])
            self.holder = deepcopy(state[4])
            self.holder_marks = list(state[5])
        if len(state) > 6:
            self.clamp_hits = deepcopy(state[6])
            self.clamp_marks = list(state[7])

    # ------------------------------------------------------------ modellen
    def set_model(self, tris: np.ndarray | None) -> None:
        """Jämför med 3D-modellen (trianglar i materialets koordinater, som
        ``model3d.place`` ger dem). ``None`` stänger av jämförelsen."""
        if tris is None or len(tris) == 0:
            self.model_z = self._gouge_z = None
            return
        from types import SimpleNamespace
        from scipy.ndimage import minimum_filter
        from .model3d import rasterize
        dx, dy = self.stock.width / self.nx, self.stock.height / self.ny
        # rasterize räknar i rutornas hörn (i * dx); flytta modellen en halv ruta
        # så att värdena hamnar i rutornas mitt, som höjdkartan
        t = np.array(tris, dtype=np.float64).reshape(-1, 3, 3).copy()
        t[:, :, 0] -= dx / 2
        t[:, :, 1] -= dy / 2
        grid = SimpleNamespace(nx=self.nx, ny=self.ny, dx=dx, dy=dy)
        mz = rasterize(t, grid, -np.inf).astype(np.float32)
        self.model_z = mz
        # En ruta är en punkt: på en sluttning kan fräsen med rätta stå lägre än
        # modellen mitt i rutan bredvid. Lägsta modellhöjden i rutan och dess
        # grannar är därför gränsen, minus en liten tolerans.
        self._gouge_z = minimum_filter(mz, size=3, mode="nearest") - GOUGE_TOL

    def leftover(self) -> np.ndarray | None:
        """Material kvar ovanför modellen (mm) per ruta, NaN där ingen modell finns.
        Negativt = inskuret i modellen."""
        if self.model_z is None:
            return None
        inside = np.isfinite(self.model_z)
        return np.where(inside, self.z - np.where(inside, self.model_z, 0.0), np.nan)

    def _note(self, hits: dict, marks: list, op: int, depth: float, x, y, z, what=""):
        h = hits.get(op)
        if h is None:
            h = hits[op] = OpHit(what=what)
        h.count += 1
        if depth > h.worst:
            h.worst, h.x, h.y, h.z = float(depth), float(x), float(y), float(z)
            if what:
                h.what = what
        if len(marks) < MAX_MARKS:
            marks.append((float(x), float(y), float(z)))

    def _check_holder(self, s: "Step", r: float) -> None:
        """Kommer skaftet (ovanför skärlängden) eller spännhylsan (ovanför
        utsticket) ner i material som finns kvar? Görs före fräsningen."""
        tool = s.tool
        fl, so = tool.flute_len(), tool.stickout_len()
        zmin = min(s.z0, s.z1)
        top = 0.0                       # materialets ovansida; höjdkartan sänks bara
        if zmin + min(fl, so) >= top - HOLDER_TOL:
            return                      # skaftet och hylsan är ovanför allt material
        rs = max(tool.shank_d() / 2, r)
        rh = holder_radius(tool)
        reach = rh if zmin + so < top - HOLDER_TOL else rs
        i0, i1, j0, j1 = self._window(s.x0, s.y0, s.x1, s.y1, reach)
        if i0 >= i1 or j0 >= j1:
            return
        win = self.z[j0:j1, i0:i1]
        # Inget material så högt i närheten: klart (det vanligaste)
        if float(win.max()) <= zmin + (so if rs <= r + 1e-6 else min(fl, so)) + HOLDER_TOL:
            return
        X, Y = np.meshgrid(self.xs[i0:i1], self.ys[j0:j1])
        ax, ay = s.x1 - s.x0, s.y1 - s.y0
        L2 = ax * ax + ay * ay
        if L2 > 1e-12:
            t = np.clip(((X - s.x0) * ax + (Y - s.y0) * ay) / L2, 0.0, 1.0)
            zc = s.z0 + t * (s.z1 - s.z0)
        else:
            t = np.zeros_like(X)
            zc = np.full_like(X, min(s.z0, s.z1))
        d = np.hypot(X - (s.x0 + t * ax), Y - (s.y0 + t * ay))
        cell = max(self.stock.width / self.nx, self.stock.height / self.ny)
        # Skaftet: bara där det är bredare än det fräsen redan skär (minus en
        # halv ruta, så att väggen precis vid skäret inte räknas)
        shank = (d <= rs - 0.5 * cell) & (win > zc + fl + HOLDER_TOL)
        if rs <= r + 1e-6:
            shank &= d > r                 # lika smalt skaft: skäret tar materialet först
        coll = (d <= rh) & (win > zc + so + HOLDER_TOL)
        for mask, base, what in ((coll, so, "hylsa"), (shank, fl, "skaft")):
            if mask.any():
                over = np.where(mask, win - (zc + base), -np.inf)
                jj, ii = np.unravel_index(int(np.argmax(over)), over.shape)
                self._note(self.holder, self.holder_marks, s.op_index, float(over[jj, ii]),
                           X[jj, ii], Y[jj, ii], float(win[jj, ii]), what)
                return

    def _window(self, x0, y0, x1, y1, r):
        """Index för de rutor som verktyget kan nå under rörelsen."""
        dx = self.stock.width / self.nx
        dy = self.stock.height / self.ny
        i0 = max(0, int((min(x0, x1) - r) / dx))
        i1 = min(self.nx, int((max(x0, x1) + r) / dx) + 2)
        j0 = max(0, int((min(y0, y1) - r) / dy))
        j1 = min(self.ny, int((max(y0, y1) + r) / dy) + 2)
        return i0, i1, j0, j1

    def _check_clamps(self, s: "Step") -> None:
        """Kommer fräsen, skaftet eller spännhylsan in i ett spännjärn?"""
        from .clamps import reach, _seg_hits
        zlow = min(s.z0, s.z1)
        P = np.array([[s.x0, s.y0]], float)
        Q = np.array([[s.x1, s.y1]], float)
        for k, c in enumerate(self.clamps, 1):
            if zlow >= c["z"] - HOLDER_TOL:
                continue                    # hela verktyget är ovanför spännjärnet
            rr = reach(s.tool, zlow, c)
            if not _seg_hits(P, Q, c, rr)[0]:
                continue
            # Hur långt in, och var (närmaste punkten på spännjärnet)
            from shapely.geometry import LineString, Point
            from shapely.ops import nearest_points
            from .clamps import clamp_box
            seg = (Point(s.x0, s.y0) if (s.x0, s.y0) == (s.x1, s.y1)
                   else LineString([(s.x0, s.y0), (s.x1, s.y1)]))
            bx = clamp_box(c)
            d = seg.distance(bx)
            pt = nearest_points(bx, seg)[0]
            what = ("fräsen" if rr <= s.tool.diameter / 2 + 1e-9 else "spännhylsan"
                    if zlow + s.tool.stickout_len() < c["z"] else "skaftet")
            self._note(self.clamp_hits, self.clamp_marks, s.op_index, rr - d,
                       pt.x, pt.y, c["z"], f"{what}|{k}")

    def advance(self, packed, a: int, b: int) -> None:
        """Kör stegen a … b (``simfast.Packed``), många åt gången."""
        from .simfast import advance
        advance(self, packed, a, b)

    def apply(self, s: Step, clamps: bool = True, holder: bool = True) -> None:
        tool = s.tool
        r = tool.diameter / 2
        if self.clamps and clamps:
            self._check_clamps(s)
        if min(s.z0, s.z1) >= 0 and s.kind != RAPID:
            return  # ovanför materialet
        i0, i1, j0, j1 = self._window(s.x0, s.y0, s.x1, s.y1, r)
        if i0 >= i1 or j0 >= j1:
            return
        X, Y = np.meshgrid(self.xs[i0:i1], self.ys[j0:j1])
        ax, ay = s.x1 - s.x0, s.y1 - s.y0
        L2 = ax * ax + ay * ay
        if L2 > 1e-12:
            t = np.clip(((X - s.x0) * ax + (Y - s.y0) * ay) / L2, 0.0, 1.0)
        else:
            t = np.zeros_like(X)
        cx = s.x0 + t * ax
        cy = s.y0 + t * ay
        # Lägsta Z i rörelsen vid närmaste punkt (för lodräta rörelser: lägsta punkten)
        zc = s.z0 + t * (s.z1 - s.z0) if L2 > 1e-12 else np.full_like(X, min(s.z0, s.z1))
        d = np.hypot(X - cx, Y - cy)
        inside = d <= r
        if not inside.any():
            return
        if L2 > 1e-12 and abs(s.z1 - s.z0) > 1e-9 and tool.type not in (BALL, VBIT):
            # Planfräs på en sluttande rörelse: rutan skärs ner till det lägsta
            # läget där fräsen täcker den, inte bara där fräsens mitt är närmast.
            # Förr blev det kvar en kil bakom fräsen i en ramp nedåt, och lyftet
            # efteråt såg ut som en krock med materialet.
            tu = ((X - s.x0) * ax + (Y - s.y0) * ay) / L2
            dp2 = (X - s.x0) ** 2 + (Y - s.y0) ** 2 - tu * tu * L2
            h = np.sqrt(np.maximum(r * r - dp2, 0.0) / L2)
            tt = np.clip(tu + h if s.z1 < s.z0 else tu - h, 0.0, 1.0)
            zc = s.z0 + tt * (s.z1 - s.z0)
        if tool.type == BALL:
            prof = r - np.sqrt(np.maximum(r * r - d * d, 0.0))
        elif tool.type == VBIT:
            half = math.radians(max(tool.angle, 1.0) / 2)
            prof = np.maximum(d - tool.tip / 2, 0.0) / math.tan(half)
        else:
            prof = np.zeros_like(d)
        cut = zc + prof
        cut = np.maximum(cut, self.bottom)
        win = self.z[j0:j1, i0:i1]
        if s.kind != RAPID and holder:
            self._check_holder(s, r)
        if s.kind == RAPID:
            hit = inside & (cut < win - 0.05)
            if hit.any():
                jj, ii = np.argwhere(hit)[0]
                self.collisions.append((float(X[jj, ii]), float(Y[jj, ii]), float(cut[jj, ii])))
            return  # snabbförflyttningar räknas inte som fräsning
        if self._gouge_z is not None:
            lim = self._gouge_z[j0:j1, i0:i1]
            bad = inside & (cut < lim) & (cut < win)
            if bad.any():
                depth = np.where(bad, lim + GOUGE_TOL - cut, -np.inf)
                jj, ii = np.unravel_index(int(np.argmax(depth)), depth.shape)
                self._note(self.gouges, self.gouge_marks, s.op_index, float(depth[jj, ii]),
                           X[jj, ii], Y[jj, ii], float(cut[jj, ii]))
        np.minimum(win, np.where(inside, cut, win).astype(np.float32), out=win)

    def removed_volume(self) -> float:
        """Bortfräst volym i mm³."""
        cell = (self.stock.width / self.nx) * (self.stock.height / self.ny)
        return float(-self.z.sum() * cell)


def _tool_profile(tool: Tool, d: np.ndarray) -> np.ndarray:
    """Hur högt över spetsen verktygets skär är på avståndet ``d`` från mitten."""
    r = tool.diameter / 2
    if tool.type == BALL:
        return r - np.sqrt(np.maximum(r * r - d * d, 0.0))
    if tool.type == VBIT:
        half = math.radians(max(tool.angle, 1.0) / 2)
        return np.maximum(d - tool.tip / 2, 0.0) / math.tan(half)
    return np.zeros_like(d)


def bar_resolution(stock: Stock, max_cells: int = 2_500_000) -> float:
    """Rutstorlek för stången i 3D, så att den inte får fler än ``max_cells`` kuber."""
    res = (stock.width * stock.height * stock.thickness / max_cells) ** (1 / 3)
    return max(0.1, round(res, 3))


MESH_SLAB = 24            # så här många rutor i X per bit av ytan (bara ändrade bitar räknas om)


def vertex_normals(verts: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Normaler per hörn (summan av trianglarnas normaler, viktat med ytan).

    pyqtgraph räknar dem i en Python-loop per hörn, vilket tog 0,2–0,7 s per
    bild för stången i Runt om. Här görs samma sak med numpy på några ms."""
    if len(faces) == 0:
        return np.zeros((len(verts), 3), np.float32)
    v = verts[faces]
    fn = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    n = np.zeros((len(verts), 3), np.float64)
    idx = faces.reshape(-1)
    for c in range(3):
        n[:, c] = np.bincount(idx, weights=np.repeat(fn[:, c], 3), minlength=len(verts))
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    return (n / np.maximum(ln, 1e-12)).astype(np.float32)


class _Size:
    """Ungefär hur mycket minne ett sparat läge tar (för gränsen i simuleringsvyn)."""

    def __init__(self, nbytes: int):
        self.nbytes = nbytes


class BarSim:
    """Simulering i 3D med små kuber (voxlar): Runt om (3+1) och tvåsidig fräsning.

    Stången ligger längs X. ``vox[i, j, l]`` är kuben vid X-index i, Y-index j
    och Z-index l (l = 0 är undersidan) när stången ligger som i vy 1. I en
    annan vy är stången vriden k kvarts varv runt X, precis som modellen i
    ``model3d.place``: ovansidan rullas mot framkanten (−Y). Kuberna för vy k
    är då ``np.rot90(vox, k, axes=(1, 2))``, en vy av samma data, så det som
    fräses i en vy syns i alla andra.

    Tvåsidig fräsning (``flip``): materialet vänds ett halvt varv till sida 2,
    runt X (``"x"``, upp-ner, samma som vy 3 runt om) eller runt Y (``"y"``,
    höger-vänster). Sida 2 är ``k = 2``.

    Fräsrörelserna är i den vyns materialkoordinater (Y från 0, Z = 0 överst),
    som i höjdkartan. Snabbförflyttningar genom kvarvarande material räknas
    som krockar (även om materialet sitter kvar från en annan vy).

    Fräsningen görs först på en höjdkarta per vy (``_maps``), ``SUB`` gånger
    finare än kuberna i sidled, och förs över till kuberna när de behövs
    (``flush``). Det är mycket snabbare än att fräsa i kuberna direkt. Kartan
    säger också hur stor del av varje kub som är kvar (``fill``, 0–255). Ytan
    ritas efter den och blir slät i stället för trappstegsformad."""

    SUB = 3                       # udda: mitten av kuben är en av kartans rutor

    def __init__(self, stock: Stock, resolution: float | None = None, flip: str | None = None):
        self.stock = stock
        self.flip = flip
        self.res = resolution or bar_resolution(stock)
        self.nx = max(2, int(math.ceil(stock.width / self.res)))
        self.ny = max(2, int(math.ceil(stock.height / self.res)))
        self.nz = max(2, int(math.ceil(stock.thickness / self.res)))
        self.dx = stock.width / self.nx
        self.dy = stock.height / self.ny
        self.dz = stock.thickness / self.nz
        self._vox = np.ones((self.nx, self.ny, self.nz), dtype=bool)
        self.fill = np.full(self._vox.shape, 255, np.uint8)
        self._maps: dict[int, np.ndarray] = {}      # vy -> höjdkarta [Y, X] (fin)
        self._shared: set[int] = set()              # kartor som ett sparat läge delar
        self._tops: dict[int, np.ndarray] = {}      # vy -> materialets ovansida när vyn började
        self._dirty: tuple | None = None            # område i vyns karta som inte förts över
        self._loose = None                          # packade kuber som fallit bort
        # Krockar i stångens koordinater (som i vy 1)
        self.collisions: list[tuple[float, float, float]] = []
        # När varje X-kolumn senast ändrades: ytan räknas bara om där något hänt
        self._clock = 1
        self._colver = np.ones(self.nx, np.int64)
        self._slabs: dict = {}
        # Färg på orörd och fräst yta (simuleringsvyn sätter materialets)
        self.colors = (0.87, 0.73, 0.52), (0.78, 0.60, 0.38)
        # Lösa bitar (som inte längre sitter ihop med stångens ändar) faller bort.
        # Bara vid Runt om: där hålls stången i ändarna.
        self.drop_loose_pieces = flip is None
        self._side = 0                # vyn som senaste steget fräste i
        self._dropped_at = 1          # klockan när lösa bitar senast togs bort
        self.loose_removed = 0.0      # mm³ som fallit bort

    # ---------------------------------------------------------------- läge
    def _touch(self, i0: int = 0, i1: int | None = None):
        """Kolumnerna i0 … i1 (stångens X-index) har ändrats."""
        self._clock += 1
        self._colver[i0:self.nx if i1 is None else i1] = self._clock

    @property
    def vox(self) -> np.ndarray:
        self.flush()
        return self._vox

    @vox.setter
    def vox(self, v: np.ndarray):
        self._dirty = None
        self._vox = v
        self.fill = np.where(v, 255, 0).astype(np.uint8)
        self._touch()

    def reset(self):
        self._dirty = None
        self._maps.clear()
        self._shared.clear()
        self._tops.clear()
        self._loose = None
        self._vox[:] = True
        self.fill[:] = 255
        self.collisions.clear()
        self._side = 0
        self.loose_removed = 0.0
        self._touch()

    def drop_loose(self) -> int:
        """Ta bort lösa bitar: material som inte längre sitter ihop med någon av
        stångens ändar (där den är fastspänd). I verkligheten faller de bort när
        fräsen skär loss dem, eller när stången vrids. Returnerar antal kuber."""
        self.flush()
        if not self.drop_loose_pieces or self._dropped_at == self._clock:
            return 0
        self._dropped_at = self._clock
        from scipy import ndimage
        lab, n = ndimage.label(self.vox)
        if n <= 1:
            return 0
        held = np.union1d(np.unique(lab[0]), np.unique(lab[-1]))
        held = held[held > 0]
        if len(held) == 0:
            # Ändarna är bortfrästa: behåll den största biten
            held = np.array([int(np.argmax(np.bincount(lab.ravel())[1:])) + 1])
        loose = (lab > 0) & ~np.isin(lab, held)
        cnt = int(loose.sum())
        if cnt:
            self._vox[loose] = False
            self.fill[loose] = 0
            old = 0 if self._loose is None else self._loose
            self._loose = np.packbits(loose, axis=None) | old
            cols = np.flatnonzero(loose.any(axis=(1, 2)))
            self._touch(int(cols[0]), int(cols[-1]) + 1)
            self._dropped_at = self._clock
            self.loose_removed += cnt * self.dx * self.dy * self.dz
        return cnt

    def copy_state(self):
        """Läget nu. Kartorna kopieras först när de ändras nästa gång."""
        self._shared = set(self._maps)
        nbytes = _Size(self.nx * self.ny * self.SUB ** 2 * 4)       # en karta per läge
        return (nbytes, dict(self._maps), list(self.collisions), self._side, self._loose,
                self.loose_removed)

    def set_state(self, state):
        _, maps, col, self._side, self._loose, self.loose_removed = state
        self._dirty = None
        self._maps = dict(maps)
        self._shared = set(maps)
        self._tops.clear()
        old = self._vox
        self._vox = np.ones_like(old)
        self.fill = np.full(old.shape, 255, np.uint8)
        for k, H in self._maps.items():
            self._carve(k, H, (0, H.shape[1], 0, H.shape[0]))
        if self._loose is not None:
            gone = np.unpackbits(self._loose, count=old.size).astype(bool).reshape(old.shape)
            self._vox[gone] = False
            self.fill[gone] = 0
        self._touch()
        self.collisions = list(col)

    def removed_volume(self) -> float:
        return float((~self.vox).sum() * self.dx * self.dy * self.dz)

    # ---------------------------------------------------------------- vyer
    def _x_reversed(self, k: int) -> bool:
        return self.flip == "y" and k % 4 == 2

    def side_view(self, k: int):
        """Kuberna så som stången ligger i vy k: (array, dy, dz, höjd i Y, tjocklek)."""
        self.flush()
        return self._view(self._vox, k)

    def _view(self, arr: np.ndarray, k: int):
        k %= 4
        if self._x_reversed(k):
            # Vänd höger-vänster (runt Y): X och Z byter håll
            return arr[::-1, :, ::-1], self.dy, self.dz, self.stock.height, self.stock.thickness
        v = np.rot90(arr, k, axes=(1, 2))
        if k % 2:
            return v, self.dz, self.dy, self.stock.thickness, self.stock.height
        return v, self.dy, self.dz, self.stock.height, self.stock.thickness

    def to_bar(self, k: int, x: float, y: float, z: float) -> tuple[float, float, float]:
        """En punkt i vy k:s materialkoordinater till stångens koordinater (vy 1)."""
        if self._x_reversed(k):
            return self.stock.width - x, y, -self.stock.thickness - z
        hk, tk = self._view(self._vox, k)[3:]
        yc, zc = y - hk / 2, z + tk / 2          # från stångens mittlinje
        for _ in range(k % 4):                   # vrid tillbaka: (y, z) -> (z, -y)
            yc, zc = zc, -yc
        return x, yc + self.stock.height / 2, zc - self.stock.thickness / 2

    def top_height(self, k: int = 0) -> np.ndarray:
        """Högsta kvarvarande materialet i varje ruta i vy k, [Y, X] som höjdkartan."""
        v, _, dzk, _, tk = self.side_view(k)
        any_ = v.any(axis=2)
        last = v.shape[2] - 1 - np.argmax(v[:, :, ::-1], axis=2)
        z = np.where(any_, (last + 1) * dzk - tk, -tk)
        return z.T.astype(np.float32)

    # ---------------------------------------------------------------- fräsning
    def apply(self, s: Step) -> None:
        from .simfast import Packed
        self.advance(Packed([s]), 0, 1)

    def advance(self, packed, a: int, b: int) -> None:
        """Kör stegen a … b (``simfast.Packed``), många åt gången."""
        from .simfast import CHUNK, lower
        steps = packed.steps
        while a < b:
            e = min(b, a + CHUNK, packed.group_end(a))
            k = steps[a].side % 4
            if k != self._side:
                self.flush()                       # hör till vyn som var
                # Stången lossas och vrids: det som skurits loss har fallit bort
                self.drop_loose()
                self._side = k
            idx = np.arange(a, e)[~packed.skip[a:e]]
            if len(idx):
                H, dx, dy, tk = self._map(k)
                tool = steps[a].tool
                stops = idx[packed.rapid[idx]]
                lo = 0
                for stop in list(stops) + [None]:
                    hi = len(idx) if stop is None else int(np.searchsorted(idx, stop))
                    if hi > lo:
                        area = lower(H, dx, dy, packed.p[idx[lo:hi]], tool, -tk)
                        if area is not None:
                            self._mark(area)
                    if stop is not None:
                        self._rapid(steps[stop], H)
                    lo = hi + 1
            a = e

    def _map(self, k: int):
        """Vyns höjdkarta (redo att ändras), rutornas storlek och tjockleken i vyn."""
        v, dyk, _, _, tk = self._view(self._vox, k)
        n = self.SUB
        H = self._maps.get(k)
        if H is None:
            H = self._maps[k] = np.zeros((v.shape[1] * n, v.shape[0] * n), np.float32)
        elif k in self._shared:
            H = self._maps[k] = H.copy()
        self._shared.discard(k)
        return H, self.dx / n, dyk / n, tk

    def _mark(self, area):
        d = self._dirty
        self._dirty = area if d is None else (min(d[0], area[0]), max(d[1], area[1]),
                                              min(d[2], area[2]), max(d[3], area[3]))

    def flush(self) -> None:
        """För över det som frästs i höjdkartan till kuberna."""
        area, self._dirty = self._dirty, None
        if area is not None:
            self._carve(self._side, self._maps[self._side], area)

    def _carve(self, k: int, H: np.ndarray, area) -> None:
        n = self.SUB
        vox, _, dzk, _, tk = self._view(self._vox, k)
        fill = self._view(self.fill, k)[0]
        i0, i1 = area[0] // n, min(vox.shape[0], -(-area[1] // n))
        j0, j1 = area[2] // n, min(vox.shape[1], -(-area[3] // n))
        nz = vox.shape[2]
        lev = (H[j0 * n:j1 * n, i0 * n:i1 * n] + tk) / np.float32(dzk)     # höjd i kuber
        low = float(lev.min())
        if low >= nz:
            return
        l0 = max(0, int(low - 1e-4))
        # Kuber vars mitt ligger över skäret tas bort (mitten = kartans mittruta)
        mid = lev[n // 2::n, n // 2::n].T
        lc = np.floor(mid - 0.5 + 1e-5).astype(np.int32) + 1
        sub = vox[i0:i1, j0:j1, l0:]
        sub &= np.arange(l0, nz, dtype=np.int32) < lc[..., None]
        # Hur stor del av varje kub som är kvar: medel av kartans rutor i kuben
        lev = lev.reshape(j1 - j0, n, i1 - i0, n).transpose(2, 0, 1, 3).reshape(
            i1 - i0, j1 - j0, n * n)
        top = lev.max(axis=2)
        # Bara kolumner där något hänt, i bitar som ryms i cachen
        ii, jj = np.nonzero(lev.min(axis=2) < nz)
        zl = np.arange(l0, nz, dtype=np.float32)
        view = fill[i0:i1, j0:j1, l0:]
        same = top - lev.min(axis=2) < 1e-6              # plan botten i kuben: en ruta räcker
        for flat in (True, False):
            pick = np.flatnonzero(same[ii, jj] == flat)
            for a in range(0, len(pick), 2048):
                p = pick[a:a + 2048]
                c = lev[ii[p], jj[p], :1 if flat else None]
                part = np.clip(c[:, None, :] - zl[None, :, None], 0, 1).mean(axis=2)
                part = (part * 255 + 0.5).astype(np.uint8)
                view[ii[p], jj[p]] = np.minimum(view[ii[p], jj[p]], part)
        if self._x_reversed(k):
            i0, i1 = self.nx - i1, self.nx - i0
        self._touch(i0, i1)

    def _rapid(self, s: Step, H: np.ndarray) -> None:
        """Snabbförflyttning nere i materialet: krockar den?"""
        k = s.side % 4
        tool = s.tool
        r = tool.diameter / 2
        v, dyk, dzk, hk, tk = self._view(self._vox, k)
        nx, ny, nz = v.shape
        i0 = max(0, int((min(s.x0, s.x1) - r) / self.dx))
        i1 = min(nx, int((max(s.x0, s.x1) + r) / self.dx) + 2)
        j0 = max(0, int((min(s.y0, s.y1) - r) / dyk))
        j1 = min(ny, int((max(s.y0, s.y1) + r) / dyk) + 2)
        # Bara kuber ovanför rörelsens lägsta punkt kan nås
        l0 = max(0, int((min(s.z0, s.z1) + tk) / dzk))
        if i0 >= i1 or j0 >= j1 or l0 >= nz:
            return
        xs = (np.arange(i0, i1) + 0.5) * self.dx
        ys = (np.arange(j0, j1) + 0.5) * dyk
        X, Y = np.meshgrid(xs, ys, indexing="ij")
        ax, ay = s.x1 - s.x0, s.y1 - s.y0
        L2 = ax * ax + ay * ay
        if L2 > 1e-12:
            t = np.clip(((X - s.x0) * ax + (Y - s.y0) * ay) / L2, 0.0, 1.0)
            zc = s.z0 + t * (s.z1 - s.z0)
        else:
            t = np.zeros_like(X)
            zc = np.full_like(X, min(s.z0, s.z1))
        d = np.hypot(X - (s.x0 + t * ax), Y - (s.y0 + t * ay))
        inside = d <= r
        if not inside.any():
            return
        cut = zc + _tool_profile(tool, d)
        # Snabbt nej: ovansidan när vyn började och det som frästs sedan dess
        top = self._tops.get(k)
        if top is None:
            top = self._tops[k] = self.top_height(k)
        n = self.SUB
        now = np.minimum(top[j0:j1, i0:i1],
                         H[j0 * n + n // 2:j1 * n:n, i0 * n + n // 2:i1 * n:n]).T
        if not (inside & (cut < now + dzk)).any():
            return
        sub = self.side_view(k)[0][i0:i1, j0:j1, l0:]
        zl = (np.arange(l0, nz) + 0.5) * dzk - tk              # kubernas mitt i Z
        hit = inside[..., None] & (zl[None, None, :] > cut[..., None] + 0.05) & sub
        if hit.any():
            a, b, c = np.argwhere(hit)[0]
            self.collisions.append(self.to_bar(k, float(X[a, b]), float(Y[a, b]), float(zl[c])))

    # ---------------------------------------------------------------- yta
    def mesh(self, step: int = 1, smooth: float = 0.7, normals: bool = False):
        """Stångens yta som trianglar (marching cubes), i stångens koordinater.

        ``step`` > 1 ger en glesare yta (snabbare under uppspelning). Ytan räknas
        i bitar längs X; bara de bitar där något har fräst bort sedan förra
        gången räknas om. Returnerar (hörn, trianglar, färger) och med ``normals``
        även normalerna per hörn."""
        self.flush()
        nxc = self.nx // step
        if nxc < 1:
            step, nxc = 1, self.nx
        self._hollow = None
        n_slabs = (nxc + 2 + MESH_SLAB - 1) // MESH_SLAB      # +2: kanten (pad) runt
        parts = []
        for si in range(n_slabs):
            key = (step, smooth, si)
            a, b = si * MESH_SLAB, min((si + 1) * MESH_SLAB, nxc + 1)
            # Kolumnerna som påverkar biten (utjämningen når några rutor åt sidan)
            f0 = max(0, (a - 6) * step)
            f1 = min(self.nx, (b + 6) * step)
            ver = int(self._colver[f0:f1].max()) if f1 > f0 else 0
            hit = self._slabs.get(key)
            if hit is None or hit[0] != ver:
                hit = (ver, self._slab_mesh(a, b, step, smooth, nxc))
                self._slabs[key] = hit
            parts.append(hit[1])
        off = 0
        V, F, C, N = [], [], [], []
        for verts, faces, colors, nrm in parts:
            if len(faces) == 0:
                continue
            V.append(verts)
            F.append(faces + off)
            C.append(colors)
            N.append(nrm)
            off += len(verts)
        if not F:
            out = (np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros((0, 4), np.float32),
                   np.zeros((0, 3), np.float32))
        else:
            out = np.concatenate(V), np.concatenate(F), np.concatenate(C), np.concatenate(N)
        return out if normals else out[:3]

    def _coarse(self, c0: int, c1: int, step: int) -> np.ndarray:
        """Hur fyllda rutorna c0 … c1 är (glesa rutor om step > 1), 0–1,
        med en ruta luft runt hela stången (index c = 0 är luften före X = 0)."""
        nxc = self.nx // step
        nyc, nzc = self.ny // step, self.nz // step
        if step == 1:
            nyc, nzc = self.ny, self.nz
        out = np.zeros((c1 - c0, nyc + 2, nzc + 2), np.float32)
        lo, hi = max(c0, 1), min(c1, nxc + 1)          # rutor med material
        if hi > lo:
            v = self.fill[(lo - 1) * step:(hi - 1) * step, :nyc * step, :nzc * step]
            if step > 1:
                v = v.reshape(hi - lo, step, nyc, step, nzc, step).mean(axis=(1, 3, 5),
                                                                        dtype=np.float32)
            out[lo - c0:hi - c0, 1:-1, 1:-1] = v
            out /= 255.0
        return out

    def _slab_mesh(self, a: int, b: int, step: int, smooth: float, nxc: int):
        """Ytan i rutorna a … b (i X, med luftkanten inräknad)."""
        from scipy.ndimage import gaussian_filter, map_coordinates
        from pyqtgraph.functions import isosurface
        m = 6                                           # extra rutor för utjämningen
        total = nxc + 2
        lo, hi = max(0, a - m), min(total, b + 1 + m)
        f = self._coarse(lo, hi, step)
        if smooth > 0:
            # Samma kantregel i X för alla bitar: m rutor in från bitens kant blir
            # det exakt som om hela stången hade utjämnats på en gång (inga skarvar)
            f = gaussian_filter(f, smooth, mode=("nearest", "reflect", "reflect"))
        g = f[a - lo:min(b + 1, hi) - lo]
        empty = (np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros((0, 4), np.float32),
                 np.zeros((0, 3), np.float32))
        if g.shape[0] < 2:
            return empty
        verts, faces = isosurface(g, 0.5)
        if len(faces) == 0:
            return empty
        verts = np.asarray(verts, dtype=np.float64)
        # Normaler från fältets lutning: samma på båda sidor om en skarv mellan bitar.
        # De pekar ut ur materialet, liksom trianglarna.
        idx = verts.copy()
        idx[:, 0] += a - lo
        grads = np.gradient(f)
        normals = np.stack([map_coordinates(gr, idx.T, order=1, mode="nearest")
                            for gr in grads], axis=1)
        d = np.array([self.dx, self.dy, self.dz]) * step
        normals /= -d                                   # rutor -> mm (olika storlek i X, Y, Z)
        ln = np.linalg.norm(normals, axis=1, keepdims=True)
        normals = (normals / np.maximum(ln, 1e-12)).astype(np.float32)
        verts[:, 0] += a
        verts = (verts - 0.5) * d                      # rutans mitt -> mm (pad = 1 ruta)
        verts[:, 2] -= self.stock.thickness
        # Ursprunglig yta (stångens sidor) ljus, fräst yta mörkare
        s = self.stock
        tol = 0.25 * d
        orig = ((verts[:, 1] < tol[1]) | (verts[:, 1] > s.height - tol[1])
                | (verts[:, 2] > -tol[2]) | (verts[:, 2] < -s.thickness + tol[2])
                | (verts[:, 0] < tol[0]) | (verts[:, 0] > s.width - tol[0]))
        colors = np.ones((len(verts), 4), np.float32)
        colors[:, :3] = np.where(orig[:, None], self.colors[0], self.colors[1])
        colors[:, :3] *= self._hollow_shade(verts)[:, None]
        return verts, np.asarray(faces, dtype=np.int64), colors, normals

    def _hollow_shade(self, verts: np.ndarray) -> np.ndarray:
        """Mörkare i fördjupningar: hur mycket material som finns runt varje hörn."""
        from scipy.ndimage import gaussian_filter, map_coordinates
        k = max(1, int(round(1.0 / max(self.dx, self.dy, self.dz))))        # rutor på ca 1 mm
        if self._hollow is None:
            n = [max(1, -(-m // k)) for m in self.fill.shape]
            pad = [(0, a * k - m) for a, m in zip(n, self.fill.shape)]
            f = np.pad(self.fill, pad).reshape(n[0], k, n[1], k, n[2], k)
            f = f.mean(axis=(1, 3, 5), dtype=np.float32) / 255.0
            self._hollow = gaussian_filter(np.pad(f, 3), 1.6)
        size = np.array([self.dx, self.dy, self.dz]) * k
        p = (verts + (0, 0, self.stock.thickness)) / size + 2.5             # 3 rutors kant
        near = map_coordinates(self._hollow, p.T, order=1, mode="nearest")
        # Plan yta: hälften material runt om. Inne i ett hörn eller en ficka: mer.
        return np.clip(1.0 - 1.5 * (near - 0.52), 0.5, 1.0).astype(np.float32)


def simulate(toolpaths: list[Toolpath], stock: Stock, rapid_rate: float = 1000.0,
             resolution: float | None = None, model=None) -> HeightMap:
    """Kör hela simuleringen på en gång (används i tester). ``model``: trianglar
    att jämföra med (se ``HeightMap.set_model``)."""
    hm = HeightMap(stock, resolution)
    hm.set_model(model)
    for s in build_steps(toolpaths, rapid_rate):
        hm.apply(s)
    return hm
