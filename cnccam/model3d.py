"""3D-modeller (STL): inläsning, placering och höjdkarta.

Modellen görs om till en höjdkarta: för varje ruta i materialet räknas
modellens högsta punkt ut. Det räcker för 3-axlig fräsning, där fräsen
alltid kommer uppifrån.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass
class ModelPlacement:
    """Hur modellen ligger i materialet. Sparas i projektet."""
    scale: float = 1.0          # 1.0 = originalstorlek
    rot_x: int = 0              # 0/90/180/270 grader (tippa modellen)
    rot_z: int = 0              # 0/90/180/270 grader (vrid runt)
    depth: float = 0.0          # 0 = modellens egen höjd, annars skala om Z till detta djup
    top_offset: float = 0.0     # hur långt under materialets ovansida modellens topp ligger
    x: float | None = None      # modellens mitt i X (None = mitt på materialet)
    y: float | None = None
    # Runt om (3+1): stången vrids för hand ett kvarts varv runt X mellan sidorna.
    rotary: bool = False
    sides: int = 4              # 4 = runt om, 2 = fram och bak (ovan och under)
    side: int = 0               # vilken sida som ligger uppåt (0 … 3)
    overlap: float = 0.5        # så här långt under stångens mitt fräser varje sida
    tab: float = 4.0            # hållpinne längs mittlinjen (fyrkant, mm), 0 = ingen
    # Var hållpinnarna sitter: "center" = längs stångens mittlinje (standard),
    # "ends" = där modellen sticker ut längst i varje ände (t.ex. öronen)
    tab_at: str = "center"
    # Fri vridning (3x3-matris som 9 tal), sätts när man väljer "den här ytan
    # uppåt/nedåt" i 3D-vyn. Görs före rot_x och rot_z. None = ingen.
    orient: tuple | None = None
    # Enheten som STL-filen är ritad i. STL har ingen enhet; programmet räknar i
    # mm, så en fil i tum eller meter räknas om när den läses in (aldrig skalas).
    unit: str = "mm"

    def __post_init__(self):
        # Från JSON kommer en lista; en tupel går att jämföra och använda som nyckel
        if self.orient is not None:
            self.orient = tuple(float(v) for v in self.orient)

    def is_true_scale(self) -> bool:
        """Stämmer Z (och X, Y) med STL-filen? Skala 1 och inget eget djup."""
        return abs(self.scale - 1.0) < 1e-9 and not (self.depth and self.depth > 0)


# Filens enhet → mm. Ordningen är den som visas i menyerna.
UNITS = {"mm": 1.0, "cm": 10.0, "inch": 25.4, "m": 1000.0}
UNIT_NAMES = {"mm": "millimeter", "cm": "centimeter", "inch": "tum", "m": "meter"}


def unit_factor(unit: str | None) -> float:
    return UNITS.get(unit or "mm", 1.0)


def load_stl(path: str | Path, unit: str = "mm") -> np.ndarray:
    """Läs en STL-fil och returnera trianglarna som en (N, 3, 3)-array i mm.

    ``unit`` är enheten filen är ritad i (se UNITS). Modellen behåller alltid
    sina proportioner: X, Y och Z räknas om med samma tal."""
    import trimesh
    mesh = trimesh.load(str(path), force="mesh")
    if mesh.is_empty or len(mesh.faces) == 0:
        raise ValueError("Hittade inga trianglar i filen.")
    tris = np.asarray(mesh.triangles, dtype=np.float64)
    k = unit_factor(unit)
    return tris * k if k != 1.0 else tris


def guess_unit(size) -> str | None:
    """Gissa om en STL-fil inte är i mm, utifrån hur stor modellen är.

    Returnerar en annan enhet ("inch" eller "m") om modellen är misstänkt liten,
    annars None (mm är rimligt). Det är bara ett förslag: programmet frågar."""
    biggest = max(float(v) for v in size)
    if biggest <= 0:
        return None
    if biggest < 0.5:
        return "m"         # t.ex. 0,12 → 120 mm
    if biggest < 3.0:
        return "inch"      # t.ex. 2,5 → 63,5 mm
    return None


def stock_for_model(stock, size, margin: float = 5.0, grow_only: bool = False):
    """Gör materialet lika stort som modellen i 1:1 (modellen skalas aldrig).

    Bredd och längd blir modellens plus ``margin`` mm runt om, tjockleken blir
    modellens höjd (avrundad uppåt till 0,5 mm). Det gäller åt båda hållen, så
    att materialet alltid följer den nya modellen och inte blir kvar i en
    gammal storlek. Med ``grow_only`` görs materialet bara större, aldrig
    mindre. Returnerar en lista med det som ändrades, som text."""
    x, y, z = (float(v) for v in size)
    w = float(math.ceil(x + 2 * margin - 1e-9))
    h = float(math.ceil(y + 2 * margin - 1e-9))
    t = max(0.5, math.ceil(z * 2 - 1e-9) / 2)
    if grow_only:
        w, h, t = max(w, stock.width), max(h, stock.height), max(t, stock.thickness)
    changed = []
    if abs(w - stock.width) > 1e-6:
        stock.width = w
        changed.append(f"bredd {stock.width:g} mm")
    if abs(h - stock.height) > 1e-6:
        stock.height = h
        changed.append(f"längd {stock.height:g} mm")
    if abs(t - stock.thickness) > 1e-6:
        stock.thickness = t
        changed.append(f"tjocklek {stock.thickness:g} mm")
    return changed


def machine_warnings(size, machine) -> list[str]:
    """Varningar om modellen (i 1:1) är större än maskinens arbetsområde."""
    x, y, z = (float(v) for v in size)
    out = []
    wx, wy, wz = (getattr(machine, k, 0) or 0 for k in ("work_x", "work_y", "work_z"))
    if (wx and x > wx) or (wy and y > wy):
        out.append(f"Modellen är {x:.1f} × {y:.1f} mm men maskinen når bara "
                   f"{wx:g} × {wy:g} mm.")
    if wz and z > wz:
        out.append(f"Modellen är {z:.1f} mm hög men maskinen når bara {wz:g} mm i Z.")
    return out


def _rot(axis: str, deg: int) -> np.ndarray:
    a = math.radians(deg)
    c, s = round(math.cos(a), 12), round(math.sin(a), 12)
    if axis == "x":
        return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def orientation(pl: ModelPlacement) -> np.ndarray:
    """Hela vridningen av modellen (fri vridning, tippa, vrid) som en 3x3-matris."""
    R = np.eye(3)
    o = getattr(pl, "orient", None)
    if o is not None and len(o) == 9:
        R = np.asarray(o, float).reshape(3, 3)
    return _rot("z", pl.rot_z) @ _rot("x", pl.rot_x) @ R


def oriented(tris: np.ndarray, pl: ModelPlacement) -> np.ndarray:
    """Modellens punkter vridna som i placeringen (men inte skalade eller flyttade)."""
    return tris.reshape(-1, 3) @ orientation(pl).T


def place(tris: np.ndarray, pl: ModelPlacement, stock) -> np.ndarray:
    """Vrid, skala och flytta modellen så att toppen ligger vid Z = -top_offset."""
    pts = oriented(tris, pl)
    pts = pts * pl.scale
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    height = hi[2] - lo[2]
    if pl.depth > 0 and height > 0:
        pts[:, 2] = (pts[:, 2] - lo[2]) * (pl.depth / height) + lo[2]
        hi[2] = lo[2] + pl.depth
    cx = stock.width / 2 if pl.x is None else pl.x
    cy = stock.height / 2 if pl.y is None else pl.y
    if getattr(pl, "rotary", False):
        # ``stock`` är stången så som den ligger för den här sidan (side_stock).
        # Modellen vrids som stången och läggs sedan på stångens mittlinje
        # (vridaxeln). En rektangulär stång byter bredd och höjd (Y och Z)
        # varje kvarts varv, så mittlinjen räknas från den här sidans mått.
        k = int(pl.side) % 4
        pts = pts - np.array([(lo[0] + hi[0]) / 2 - cx, (lo[1] + hi[1]) / 2,
                              (lo[2] + hi[2]) / 2])
        if k:
            # Stången rullas mot operatören: ovansidan går mot framkanten (−Y)
            pts = pts @ _rot("x", 90 * k).T
        pts = pts + np.array([0, stock.height / 2, -stock.thickness / 2])
        return pts.reshape(-1, 3, 3)
    pts = pts - np.array([(lo[0] + hi[0]) / 2 - cx, (lo[1] + hi[1]) / 2 - cy, hi[2] + pl.top_offset])
    return pts.reshape(-1, 3, 3)


def side_stock(stock, pl, side: int | None = None):
    """Stången så som den ligger på bordet för en sida vid Runt om.

    Projektets material är stången i vy 1. Efter ett kvarts varv ligger den
    andra sidan uppåt: en rektangulär stång (t.ex. 15 mm i Y och 20 mm i Z) är
    då 20 mm i Y och 15 mm hög. Vid vy 1 och 3, eller utan Runt om, är det
    samma material. Att byta två gånger ger tillbaka originalet."""
    from dataclasses import replace
    if not getattr(pl, "rotary", False):
        return stock
    k = int(pl.side if side is None else side) % 4
    if k % 2 == 0:
        return stock
    return replace(stock, height=stock.thickness, thickness=stock.height)


# Runt om: vridningar som lägger modellens X, Y eller Z längs stången (X)
BAR_AXIS = {
    "x": np.eye(3),
    "y": np.array([[0, 1, 0], [-1, 0, 0], [0, 0, 1]], float),   # Y -> X (vrid runt Z)
    "z": np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]], float),   # Z -> X (tippa runt Y)
}


def longest_axis(size) -> str:
    """Modellens längsta sida: "x", "y" eller "z" (X vinner vid lika)."""
    x, y, z = (float(v) for v in size)
    if z > max(x, y) + 1e-6:
        return "z"
    if y > x + 1e-6:
        return "y"
    return "x"


def rotation_xyz(rx: float, ry: float, rz: float) -> np.ndarray:
    """Vridning i grader: först runt X, sedan Y, sist Z (materialets axlar)."""
    def m(axis, deg):
        a = math.radians(deg)
        c, s_ = math.cos(a), math.sin(a)
        if axis == "x":
            return np.array([[1, 0, 0], [0, c, -s_], [0, s_, c]])
        if axis == "y":
            return np.array([[c, 0, s_], [0, 1, 0], [-s_, 0, c]])
        return np.array([[c, -s_, 0], [s_, c, 0], [0, 0, 1]])
    return m("z", rz) @ m("y", ry) @ m("x", rx)


def angles_xyz(R) -> tuple[float, float, float]:
    """Vinklarna (X, Y, Z i grader) för vridningen R = rotation_xyz(X, Y, Z)."""
    R = np.asarray(R, float)
    sy = -float(np.clip(R[2, 0], -1.0, 1.0))
    ry = math.degrees(math.asin(sy))
    if abs(sy) < 1 - 1e-9:
        rx = math.degrees(math.atan2(R[2, 1], R[2, 2]))
        rz = math.degrees(math.atan2(R[1, 0], R[0, 0]))
    else:                                   # X och Z vrider runt samma axel: lägg allt i X
        rz = 0.0
        rx = math.degrees(math.atan2(-R[1, 2], R[1, 1]))
    out = []
    for v in (rx, ry, rz):
        v = round(v, 3) + 0.0
        out.append(0.0 if abs(v) < 1e-9 else (180.0 if abs(v + 180) < 1e-6 else v))
    return tuple(out)


def set_rotation(pl, rx: float, ry: float, rz: float) -> None:
    """Sätt modellens hela vridning till X, Y, Z grader (ersätter tippa/vrid)."""
    R = rotation_xyz(rx, ry, rz)
    R = np.where(np.abs(R) < 1e-9, 0.0, R)
    R = np.where(np.abs(np.abs(R) - 1) < 1e-9, np.sign(R), R)
    pl.orient = None if np.allclose(R, np.eye(3)) else tuple(float(v) for v in R.ravel())
    pl.rot_x = pl.rot_z = 0


def tab_anchors(P: np.ndarray, tab: float) -> list[tuple[float, float, float]]:
    """Runt om: var hållpinnarna fäster i modellen, en i varje ände.

    ``P`` är den placerade modellen (trianglar). För varje ände tas modellens
    yttersta punkt längs X (t.ex. ett öras spets) och den del av modellen som
    hänger ihop med den inom de ``tab`` mm som sticker ut längst. Pinnen sätts
    mitt i den delen i Y och Z. Returnerar [(x, y, z) vänster, höger], där x är
    modellens yttersta punkt.

    Förr togs mitten av allt som stack ut i änden. Hade änden två spetsar (t.ex.
    ett öra uppe och en tass nere) hamnade pinnen mitt emellan, i luften, och
    nådde aldrig figuren."""
    T = np.asarray(P, float).reshape(-1, 3, 3)
    x0, x1 = float(T[:, :, 0].min()), float(T[:, :, 0].max())
    out = []
    for edge, sign in ((x0, 1.0), (x1, -1.0)):
        dist = (T[:, :, 0] - edge) * sign            # hur långt in från änden
        part = T[_tip_part(T, dist <= tab, int(np.argmin(dist.ravel())))]
        pts = np.concatenate([part.reshape(-1, 3), part.mean(axis=1),
                              (part[:, [0, 1, 2]] + part[:, [1, 2, 0]]).reshape(-1, 3) / 2])
        q = pts[(pts[:, 0] - edge) * sign <= tab]
        out.append((edge, float(q[:, 1].mean()), float(q[:, 2].mean())))
    return out


def pin_zones(model, project) -> list:
    """Runt om: hållpinnarna sedda uppifrån i första vyn, som [(rektangel, ovansida)].

    Samma pinnar som läggs i 3D-banornas höjdkarta (toolpath3d.heightmap_for):
    längs mittlinjen, eller en i varje ände från modellens yttersta spetsar."""
    from dataclasses import replace
    from shapely.geometry import box
    pl = project.model_placement
    s = project.stock
    t = float(getattr(pl, "tab", 0.0) or 0.0)
    if not getattr(pl, "rotary", False) or t <= 0 or model is None:
        return []
    if getattr(pl, "tab_at", "center") != "ends":
        return [(box(-1.0, s.height / 2 - t / 2, s.width + 1.0, s.height / 2 + t / 2),
                 -s.thickness / 2 + t / 2)]
    P = place(model, replace(pl, side=0), side_stock(s, pl, 0))
    (xl, yl, zl), (xr, yr, zr) = tab_anchors(P, t)
    return [(box(-1.0, yl - t / 2, xl + t / 2, yl + t / 2), zl + t / 2),
            (box(xr - t / 2, yr - t / 2, s.width + 1.0, yr + t / 2), zr + t / 2)]


def _tip_part(T: np.ndarray, near: np.ndarray, tip: int) -> np.ndarray:
    """Trianglarna i änden som hänger ihop (delar hörn) med spetsens triangel.

    ``near`` [n, 3] säger vilka hörn som ligger i änden, ``tip`` är det yttersta
    hörnets index i ``T.reshape(-1, 3)``. Bara trianglar med något hörn i änden
    räknas, så två spetsar som möts först längre in blir två delar."""
    tri = np.nonzero(near.any(axis=1))[0]
    _, vid = np.unique(np.round(T[tri].reshape(-1, 3), 6), axis=0, return_inverse=True)
    vid = vid.reshape(-1, 3)
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    n = int(vid.max()) + 1
    g = coo_matrix((np.ones(2 * len(vid)), (np.concatenate([vid[:, 0], vid[:, 0]]),
                                            np.concatenate([vid[:, 1], vid[:, 2]]))), shape=(n, n))
    _, lab = connected_components(g, directed=False)
    start = int(np.nonzero(tri == tip // 3)[0][0])
    keep = lab[vid[:, 0]] == lab[vid[start, 0]]
    return tri[keep]


def rotary_sides(pl) -> list[int]:
    """Sidorna som fräses, i ordning (0 = första ovansidan)."""
    if not getattr(pl, "rotary", False):
        return [0]
    return [0, 2] if pl.sides == 2 else [0, 1, 2, 3]


def model_size(tris: np.ndarray) -> tuple[float, float, float]:
    pts = tris.reshape(-1, 3)
    d = pts.max(axis=0) - pts.min(axis=0)
    return float(d[0]), float(d[1]), float(d[2])


class Grid:
    """Rutnät över materialet. Index [j, i] = (y, x)."""

    def __init__(self, width: float, height: float, res: float):
        self.res = res
        self.nx = max(2, int(math.ceil(width / res)) + 1)
        self.ny = max(2, int(math.ceil(height / res)) + 1)
        self.xs = np.linspace(0, width, self.nx)
        self.ys = np.linspace(0, height, self.ny)
        self.dx = self.xs[1] - self.xs[0]
        self.dy = self.ys[1] - self.ys[0]


def rasterize(tris: np.ndarray, grid: Grid, floor: float) -> np.ndarray:
    """Höjdkarta: högsta Z för varje rutpunkt. Rutor utan modell får `floor`."""
    H = np.full((grid.ny, grid.nx), -np.inf)
    if len(tris) == 0:
        return np.full_like(H, floor)
    p0, p1, p2 = tris[:, 0], tris[:, 1], tris[:, 2]
    # Triangelns ruta i index
    xmin = np.minimum(np.minimum(p0[:, 0], p1[:, 0]), p2[:, 0])
    xmax = np.maximum(np.maximum(p0[:, 0], p1[:, 0]), p2[:, 0])
    ymin = np.minimum(np.minimum(p0[:, 1], p1[:, 1]), p2[:, 1])
    ymax = np.maximum(np.maximum(p0[:, 1], p1[:, 1]), p2[:, 1])
    i0 = np.clip(np.ceil(xmin / grid.dx), 0, grid.nx - 1).astype(int)
    i1 = np.clip(np.floor(xmax / grid.dx), -1, grid.nx - 1).astype(int)
    j0 = np.clip(np.ceil(ymin / grid.dy), 0, grid.ny - 1).astype(int)
    j1 = np.clip(np.floor(ymax / grid.dy), -1, grid.ny - 1).astype(int)
    w = i1 - i0 + 1
    h = j1 - j0 + 1
    valid = (w > 0) & (h > 0) & (xmax >= 0) & (ymax >= 0)
    # Trianglar som är lodräta (ingen yta uppifrån) hoppas över
    area2 = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1])
    valid &= np.abs(area2) > 1e-12
    # Nästan lodräta trianglar (väggar) ger ingen yta uppifrån men ger numeriskt
    # brus: en grå, hackig rand längs sneda kanter. Hoppa över dem.
    e1, e2 = p1 - p0, p2 - p0
    area3 = np.linalg.norm(np.cross(e1, e2), axis=1)
    valid &= np.abs(area2) > 1e-3 * area3

    def fill(idx, K):
        """Fyll trianglarna `idx` som alla får plats i K x K rutor, vektoriserat."""
        if len(idx) == 0:
            return
        oy, ox = np.mgrid[0:K, 0:K]
        ox = ox.ravel()[None, :]
        oy = oy.ravel()[None, :]
        ii = i0[idx, None] + ox
        jj = j0[idx, None] + oy
        ok = (ii <= i1[idx, None]) & (jj <= j1[idx, None])
        px = ii * grid.dx
        py = jj * grid.dy
        a, b, c = p0[idx], p1[idx], p2[idx]
        # Barycentriska koordinater
        d = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
        d = d[:, None]
        l1 = ((b[:, 1, None] - c[:, 1, None]) * (px - c[:, 0, None]) +
              (c[:, 0, None] - b[:, 0, None]) * (py - c[:, 1, None])) / d
        l2 = ((c[:, 1, None] - a[:, 1, None]) * (px - c[:, 0, None]) +
              (a[:, 0, None] - c[:, 0, None]) * (py - c[:, 1, None])) / d
        l3 = 1 - l1 - l2
        eps = -1e-6
        inside = ok & (l1 >= eps) & (l2 >= eps) & (l3 >= eps)
        z = l1 * a[:, 2, None] + l2 * b[:, 2, None] + l3 * c[:, 2, None]
        zlo = np.minimum(np.minimum(a[:, 2], b[:, 2]), c[:, 2])[:, None]
        zhi = np.maximum(np.maximum(a[:, 2], b[:, 2]), c[:, 2])[:, None]
        z = np.clip(z, zlo, zhi)
        np.maximum.at(H, (jj[inside], ii[inside]), z[inside])

    size = np.maximum(w, h)
    for K in (2, 4, 8, 16, 32):
        lo = K // 2 if K > 2 else 0
        sel = np.nonzero(valid & (size > lo) & (size <= K))[0]
        for start in range(0, len(sel), 20000):
            fill(sel[start:start + 20000], K)
    # Stora trianglar en och en
    for t in np.nonzero(valid & (size > 32))[0]:
        K = int(size[t])
        fill(np.array([t]), K)

    # Obs: hörnpunkterna stämplas inte in. Det gav små toppar strax utanför
    # kanterna (punkten avrundades till närmaste ruta), som syntes som prickar
    # och gjorde att fräsen lyfte där, så kanterna inte blev hela.
    H[~np.isfinite(H)] = floor
    return np.maximum(H, floor)


# ------------------------------------------------------------------ 2D ur 3D
LAYER_OUTLINE = "STL kontur"
LAYER_FLAT = "STL plan yta"


_group_counter = [0]


def _rings_to_shapes(geom, layer: str, depth: float | None):
    from shapely.geometry import Polygon, MultiPolygon
    from .geometry import Shape
    polys = [geom] if isinstance(geom, Polygon) else list(getattr(geom, "geoms", []))
    out = []
    for p in polys:
        if not isinstance(p, Polygon) or p.is_empty:
            continue
        _group_counter[0] += 1
        for ring in [p.exterior, *p.interiors]:
            pts = np.asarray(ring.coords)[:-1, :2]
            if len(pts) >= 3:
                out.append(Shape(points=pts, closed=True, layer=layer, depth=depth,
                                 group=_group_counter[0]))
    return out


def _raster_silhouette(tris: np.ndarray, min_area: float, res: float = 0.1):
    import contourpy
    from shapely.geometry import Polygon, MultiPolygon
    lo = tris.reshape(-1, 3).min(axis=0)
    hi = tris.reshape(-1, 3).max(axis=0)
    off = np.array([lo[0] - 2 * res, lo[1] - 2 * res, 0.0])
    t = tris - off
    grid = Grid(hi[0] - lo[0] + 4 * res, hi[1] - lo[1] + 4 * res, res)
    H = rasterize(t, grid, -1e9)
    mask = (H > -1e8).astype(float)
    mask[0, :] = mask[-1, :] = mask[:, 0] = mask[:, -1] = 0
    rings = []
    for line in contourpy.contour_generator(z=mask, line_type="Separate").lines(0.5):
        if len(line) >= 4:
            q = Polygon(np.column_stack([line[:, 0] * grid.dx + off[0], line[:, 1] * grid.dy + off[1]]))
            q = q.buffer(0)
            if not q.is_empty:
                rings.append(q)
    rings.sort(key=lambda q: -q.area)
    g = None
    for q in rings:
        g = q if g is None else g.symmetric_difference(q)
    if g is None:
        return MultiPolygon()
    g = g.buffer(0).simplify(0.03)
    return MultiPolygon([q for q in getattr(g, "geoms", [g])
                         if q.geom_type == "Polygon" and q.area >= min_area])


def model_shapes(tris: np.ndarray, min_area: float = 1.0) -> list:
    """Ta fram 2D-former ur en placerad modell, så att vanliga 2D-bearbetningar
    kan användas på den:

    * Konturen (modellens skugga uppifrån), en form per objekt och hål.
      Passar för profil med hållflikar, så att varje objekt sitter kvar.
    * Plana, uppåtvända ytor under materialets ovansida, grupperade per djup.
      Passar för ficka; formen får sitt djup med sig.
    """
    import shapely
    if tris is None or len(tris) == 0:
        return []
    if len(tris) > 20000:
        # Stora modeller (t.ex. reliefer från bilder): konturen tas från en
        # rasterbild i stället för att slå ihop alla trianglar, och plana ytor
        # letas inte efter (det blir tusentals små ytor i ett foto).
        return _rings_to_shapes(_raster_silhouette(tris, min_area), LAYER_OUTLINE, None)
    xy = tris[:, :, :2]
    a = xy[:, 1] - xy[:, 0]
    b = xy[:, 2] - xy[:, 0]
    area2 = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    keep = np.abs(area2) > 1e-9
    if not keep.any():
        return []
    rings = np.concatenate([xy[keep], xy[keep][:, :1]], axis=1)
    polys = shapely.polygons(rings)
    eps = 0.02
    sil = shapely.union_all(shapely.buffer(polys, eps, quad_segs=1)).buffer(-eps, quad_segs=1)
    sil = sil.simplify(0.02)
    sil = shapely.MultiPolygon([p for p in getattr(sil, "geoms", [sil])
                                if p.geom_type == "Polygon" and p.area >= min_area])
    shapes = _rings_to_shapes(sil, LAYER_OUTLINE, None)

    # Plana ytor: normal rakt upp (z-komponent nära 1)
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    ln = np.linalg.norm(n, axis=1)
    ok = ln > 1e-12
    nz = np.zeros(len(tris))
    nz[ok] = n[ok, 2] / ln[ok]
    zmean = tris[:, :, 2].mean(axis=1)
    flat = (nz > 0.999) & (np.ptp(tris[:, :, 2], axis=1) < 0.01) & (zmean < -0.05) & keep
    if flat.any():
        zr = np.round(zmean[flat] / 0.05) * 0.05
        fpolys = polys[flat[keep]]
        zmax = tris[keep][:, :, 2].max(axis=1)
        for z in sorted(set(zr.tolist()), reverse=True):
            g = shapely.union_all(shapely.buffer(fpolys[zr == z], eps, quad_segs=1)).buffer(-eps, quad_segs=1)
            # Ta bort det som ligger högre upp (t.ex. en upphöjning som står på ytan)
            above = polys[zmax > z + 0.03]
            if len(above):
                g = g.difference(shapely.union_all(shapely.buffer(above, eps, quad_segs=1)))
            g = g.simplify(0.02)
            g = shapely.MultiPolygon([p for p in getattr(g, "geoms", [g])
                                      if p.geom_type == "Polygon" and p.area >= min_area])
            shapes += _rings_to_shapes(g, f"{LAYER_FLAT} {-z:.2f} mm", round(-z, 2))
    return shapes
