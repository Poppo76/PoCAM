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
        win = self.z[j0:j1, i0:i1]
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

    def apply(self, s: Step) -> None:
        tool = s.tool
        r = tool.diameter / 2
        if self.clamps:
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
        if s.kind != RAPID:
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
    som krockar (även om materialet sitter kvar från en annan vy)."""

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
        self.vox = np.ones((self.nx, self.ny, self.nz), dtype=bool)
        # Krockar i stångens koordinater (som i vy 1)
        self.collisions: list[tuple[float, float, float]] = []
        # När varje X-kolumn senast ändrades: ytan räknas bara om där något hänt
        self._clock = 1
        self._colver = np.ones(self.nx, np.int64)
        self._slabs: dict = {}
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

    def reset(self):
        self.vox[:] = True
        self.collisions.clear()
        self._side = 0
        self.loose_removed = 0.0
        self._touch()

    def drop_loose(self) -> int:
        """Ta bort lösa bitar: material som inte längre sitter ihop med någon av
        stångens ändar (där den är fastspänd). I verkligheten faller de bort när
        fräsen skär loss dem, eller när stången vrids. Returnerar antal kuber."""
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
            self.vox[loose] = False
            cols = np.flatnonzero(loose.any(axis=(1, 2)))
            self._touch(int(cols[0]), int(cols[-1]) + 1)
            self._dropped_at = self._clock
            self.loose_removed += cnt * self.dx * self.dy * self.dz
        return cnt

    def copy_state(self):
        return np.packbits(self.vox, axis=None), list(self.collisions), self._side

    def set_state(self, state):
        n = self.vox.size
        new = np.unpackbits(state[0], count=n).astype(bool).reshape(self.vox.shape)
        changed = np.flatnonzero((new != self.vox).any(axis=(1, 2)))
        if len(changed):
            self._touch(int(changed[0]), int(changed[-1]) + 1)
        self.vox = new
        self.collisions = list(state[1])
        self._side = state[2] if len(state) > 2 else 0

    def removed_volume(self) -> float:
        return float((~self.vox).sum() * self.dx * self.dy * self.dz)

    # ---------------------------------------------------------------- vyer
    def _x_reversed(self, k: int) -> bool:
        return self.flip == "y" and k % 4 == 2

    def side_view(self, k: int):
        """Kuberna så som stången ligger i vy k: (array, dy, dz, höjd i Y, tjocklek)."""
        k %= 4
        if self._x_reversed(k):
            # Vänd höger-vänster (runt Y): X och Z byter håll
            return self.vox[::-1, :, ::-1], self.dy, self.dz, self.stock.height, self.stock.thickness
        v = np.rot90(self.vox, k, axes=(1, 2))
        if k % 2:
            return v, self.dz, self.dy, self.stock.thickness, self.stock.height
        return v, self.dy, self.dz, self.stock.height, self.stock.thickness

    def to_bar(self, k: int, x: float, y: float, z: float) -> tuple[float, float, float]:
        """En punkt i vy k:s materialkoordinater till stångens koordinater (vy 1)."""
        if self._x_reversed(k):
            return self.stock.width - x, y, -self.stock.thickness - z
        _, _, _, hk, tk = self.side_view(k)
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
        k = getattr(s, "side", 0) % 4
        if k != self._side:
            # Stången lossas och vrids: det som skurits loss har fallit bort
            self.drop_loose()
            self._side = k
        # Långa rörelser delas upp, så att rutan runt rörelsen inte blir hela stången
        L = math.hypot(s.x1 - s.x0, s.y1 - s.y0)
        n = int(L // 8.0) + 1
        if n > 1:
            from dataclasses import replace
            for m in range(n):
                f0, f1 = m / n, (m + 1) / n
                self._apply(replace(s, x0=s.x0 + (s.x1 - s.x0) * f0, y0=s.y0 + (s.y1 - s.y0) * f0,
                                    z0=s.z0 + (s.z1 - s.z0) * f0, x1=s.x0 + (s.x1 - s.x0) * f1,
                                    y1=s.y0 + (s.y1 - s.y0) * f1, z1=s.z0 + (s.z1 - s.z0) * f1))
        else:
            self._apply(s)

    def _apply(self, s: Step) -> None:
        tool = s.tool
        r = tool.diameter / 2
        if min(s.z0, s.z1) >= 0 and s.kind != RAPID:
            return
        k = getattr(s, "side", 0) % 4
        v, dyk, dzk, hk, tk = self.side_view(k)
        nx, ny, nz = v.shape
        i0 = max(0, int((min(s.x0, s.x1) - r) / self.dx))
        i1 = min(nx, int((max(s.x0, s.x1) + r) / self.dx) + 2)
        j0 = max(0, int((min(s.y0, s.y1) - r) / dyk))
        j1 = min(ny, int((max(s.y0, s.y1) + r) / dyk) + 2)
        # Bara kuber ovanför rörelsens lägsta punkt kan nås
        l0 = max(0, int((min(s.z0, s.z1) + tk) / dzk))
        if i0 >= i1 or j0 >= j1 or l0 >= nz:
            return
        sub = v[i0:i1, j0:j1, l0:]
        if s.kind != RAPID and not sub.any():
            return                                # redan bortfräst här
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
        if s.kind == RAPID:
            zl = (np.arange(l0, nz) + 0.5) * dzk - tk          # kubernas mitt i Z
            hit = inside[..., None] & (zl[None, None, :] > cut[..., None] + 0.05) & sub
            if hit.any():
                a, b, c = np.argwhere(hit)[0]
                self.collisions.append(self.to_bar(k, float(X[a, b]), float(Y[a, b]),
                                                   float(zl[c])))
            return
        # Kuber vars mitt ligger över skäret tas bort: från index lc och uppåt i
        # varje kolumn. Jämförelsen görs med heltal (snabbare än med flyttal i 3D).
        lc = (np.floor((cut + tk) / dzk - 0.5 - l0) + 1).astype(np.int32)
        lc = np.where(inside, np.clip(lc, 0, nz - l0), nz - l0)
        remove = np.arange(nz - l0, dtype=np.int32)[None, None, :] >= lc[..., None]
        if not (sub & remove).any():
            return
        sub &= ~remove
        if self._x_reversed(k):
            i0, i1 = nx - i1, nx - i0
        self._touch(i0, i1)

    # ---------------------------------------------------------------- yta
    def mesh(self, step: int = 1, smooth: float = 0.7, normals: bool = False):
        """Stångens yta som trianglar (marching cubes), i stångens koordinater.

        ``step`` > 1 ger en glesare yta (snabbare under uppspelning). Ytan räknas
        i bitar längs X; bara de bitar där något har fräst bort sedan förra
        gången räknas om. Returnerar (hörn, trianglar, färger) och med ``normals``
        även normalerna per hörn."""
        nxc = self.nx // step
        if nxc < 1:
            step, nxc = 1, self.nx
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
        """Kuberna i rutorna c0 … c1 (glesa rutor om step > 1) som flyttal,
        med en ruta luft runt hela stången (index c = 0 är luften före X = 0)."""
        nxc = self.nx // step
        nyc, nzc = self.ny // step, self.nz // step
        if step == 1:
            nyc, nzc = self.ny, self.nz
        out = np.zeros((c1 - c0, nyc + 2, nzc + 2), np.float32)
        lo, hi = max(c0, 1), min(c1, nxc + 1)          # rutor med material
        if hi > lo:
            v = self.vox[(lo - 1) * step:(hi - 1) * step, :nyc * step, :nzc * step]
            if step > 1:
                v = v.reshape(hi - lo, step, nyc, step, nzc, step).mean(axis=(1, 3, 5))
            out[lo - c0:hi - c0, 1:-1, 1:-1] = v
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
        # Samma håll som pyqtgraph får från trianglarna nedan (dess ljus kommer
        # snett nedifrån, så så här blir det som i 1.7).
        idx = verts.copy()
        idx[:, 0] += a - lo
        grads = np.gradient(f)
        normals = np.stack([map_coordinates(gr, idx.T, order=1, mode="nearest")
                            for gr in grads], axis=1)
        d = np.array([self.dx, self.dy, self.dz]) * step
        normals /= d                                    # rutor -> mm (olika storlek i X, Y, Z)
        ln = np.linalg.norm(normals, axis=1, keepdims=True)
        normals = (normals / np.maximum(ln, 1e-12)).astype(np.float32)
        verts[:, 0] += a
        verts = (verts - 0.5) * d                      # rutans mitt -> mm (pad = 1 ruta)
        verts[:, 2] -= self.stock.thickness
        # Ursprunglig yta (nära stångens sidor) ljus, fräst yta mörkare
        s = self.stock
        tol = 1.5 * float(d.max())
        orig = ((verts[:, 1] < tol) | (verts[:, 1] > s.height - tol)
                | (verts[:, 2] > -tol) | (verts[:, 2] < -s.thickness + tol)
                | (verts[:, 0] < tol) | (verts[:, 0] > s.width - tol))
        colors = np.empty((len(verts), 4), np.float32)
        colors[:] = (0.78, 0.60, 0.38, 1.0)
        colors[orig] = (0.87, 0.73, 0.52, 1.0)
        # Trianglarna vänds så att normalerna pekar ut ur materialet (rätt ljus)
        return verts, np.asarray(faces, dtype=np.int64)[:, ::-1].copy(), colors, normals


def simulate(toolpaths: list[Toolpath], stock: Stock, rapid_rate: float = 1000.0,
             resolution: float | None = None, model=None) -> HeightMap:
    """Kör hela simuleringen på en gång (används i tester). ``model``: trianglar
    att jämföra med (se ``HeightMap.set_model``)."""
    hm = HeightMap(stock, resolution)
    hm.set_model(model)
    for s in build_steps(toolpaths, rapid_rate):
        hm.apply(s)
    return hm
