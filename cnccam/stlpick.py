"""Klicka i 3D-modellen: förstå vad man klickade på och föreslå en bearbetning.

Allt räknas på den placerade modellen (``model3d.place``), där Z = 0 är
materialets ovansida och Z är negativt nedåt. Djupen tas direkt ur modellens
trianglar, inte ur en höjdkarta, så en ficka som är 4,00 mm djup i STL-filen
blir 4,00 mm djup i G-koden (vid skala 1:1).

Grundidén: på höjden ``z0`` (golvet man klickade på) får fräsen gå överallt
där modellen inte sticker upp ovanför ``z0``. Området där modellen är högre
(``footprint_above``) räknas exakt genom att klippa trianglarna i planet
``z0`` och projicera det som är ovanför. Det fria området runt klickpunkten är
fickan; öar (delar som står upp) blir hål i området, och genomgående hål och
djupare fickor ingår i det.

* Klick på en plan, uppåtvänd yta: ficka ner till ytan. Når området
  materialets kant blir det planing (fräsen går ut över kanten).
* Klick på en vägg: golvet bredvid väggen används. Är området runt
  (en cylinder) blir det ett hål som borras eller fräses i spiral.
  Är väggen en ytterkant blir det profil längs kanten och planing runt om.
* Klick på en lutande eller rund yta: visar Z där, och föreslår 3D grov/fin.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

TOL = 0.01          # mm: så nära räknas som samma höjd
FLAT_NZ = 0.985     # normalens Z-del för en plan, uppåtvänd yta
WALL_NZ = 0.2       # under detta räknas ytan som en vägg

POCKET_ACT = "pocket"
FACE_ACT = "face"
DRILL_ACT = "drill"
PROFILE_ACT = "profile"
ROUGH_ACT = "rough3d"
FINISH_ACT = "finish3d"


# ------------------------------------------------------------------ strålar
def ray_hit(tris: np.ndarray, origin, direction):
    """Första triangeln som strålen träffar (Möller–Trumbore, vektoriserat).

    Returnerar (index, punkt, (u, v)) eller None. (u, v) är barycentriska
    koordinater, så samma punkt kan räknas ut i en annan placering av modellen."""
    if tris is None or len(tris) == 0:
        return None
    o = np.asarray(origin, float)
    d = np.asarray(direction, float)
    d = d / max(np.linalg.norm(d), 1e-12)
    v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
    e1, e2 = v1 - v0, v2 - v0
    p = np.cross(d[None, :], e2)
    det = np.einsum("ij,ij->i", e1, p)
    ok = np.abs(det) > 1e-12
    inv = np.zeros_like(det)
    inv[ok] = 1.0 / det[ok]
    t0 = o[None, :] - v0
    u = np.einsum("ij,ij->i", t0, p) * inv
    q = np.cross(t0, e1)
    v = (q @ d) * inv
    t = np.einsum("ij,ij->i", e2, q) * inv
    eps = 1e-9
    hit = ok & (u >= -eps) & (v >= -eps) & (u + v <= 1 + eps) & (t > 1e-9)
    if not hit.any():
        return None
    idx = np.nonzero(hit)[0]
    k = idx[np.argmin(t[idx])]
    return int(k), o + d * t[k], (float(u[k]), float(v[k]))


def point_on(tri: np.ndarray, uv) -> np.ndarray:
    u, v = uv
    return tri[0] * (1 - u - v) + tri[1] * u + tri[2] * v


def height_at(tris: np.ndarray, x: float, y: float) -> float | None:
    """Modellens högsta punkt rakt ovanför (x, y), eller None om den saknas där."""
    if tris is None or len(tris) == 0:
        return None
    top = float(tris[:, :, 2].max()) + 10.0
    h = ray_hit(tris, (x, y, top), (0, 0, -1))
    return None if h is None else float(h[1][2])


def normals(tris: np.ndarray) -> np.ndarray:
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    ln = np.linalg.norm(n, axis=1)
    ln[ln < 1e-15] = 1.0
    return n / ln[:, None]


# ------------------------------------------------------------------ områden
def _clip_above(tri: np.ndarray, zc: float):
    """Den del av triangeln som ligger ovanför planet z = zc, som XY-punkter."""
    out = []
    for i in range(3):
        a, b = tri[i], tri[(i + 1) % 3]
        ina, inb = a[2] >= zc, b[2] >= zc
        if ina:
            out.append(a[:2])
        if ina != inb:
            t = (zc - a[2]) / (b[2] - a[2])
            out.append((a + (b - a) * t)[:2])
    return out


def footprint_above(tris: np.ndarray, z0: float, tol: float = TOL):
    """Där modellen sticker upp mer än ``tol`` ovanför ``z0``, sett uppifrån."""
    import shapely
    from shapely.geometry import Polygon, MultiPolygon
    zc = z0 + tol
    zmax = tris[:, :, 2].max(axis=1)
    zmin = tris[:, :, 2].min(axis=1)
    xy = tris[:, :, :2]
    a = xy[:, 1] - xy[:, 0]
    b = xy[:, 2] - xy[:, 0]
    area2 = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])
    real = area2 > 1e-9                  # lodräta väggar syns inte uppifrån
    full = real & (zmin >= zc)
    part = np.nonzero(real & (zmax > zc) & (zmin < zc))[0]
    if full.sum() + len(part) > 60000:
        return _raster_above(tris, zc)
    polys = []
    if full.any():
        rings = np.concatenate([xy[full], xy[full][:, :1]], axis=1)
        polys.extend(shapely.polygons(rings).tolist())
    for k in part:
        pts = _clip_above(tris[k], zc)
        if len(pts) >= 3:
            p = Polygon(pts)
            if p.area > 1e-10:
                polys.append(p)
    if not polys:
        return MultiPolygon()
    eps = 0.002
    # Mitre-hörn: en liten buffert sluter glipor mellan trianglarna men behåller
    # skarpa hörn exakt (runda eller avfasade hörn gav fel mått)
    arr = shapely.buffer(np.array(polys, dtype=object), eps, join_style="mitre", mitre_limit=10)
    g = shapely.union_all(arr).buffer(-eps, join_style="mitre", mitre_limit=10)
    return g


def _raster_above(tris, zc, res=None):
    """Samma som footprint_above, men via en höjdkarta (för stora modeller)."""
    import contourpy
    from shapely.geometry import Polygon, MultiPolygon
    from .model3d import Grid, rasterize
    lo = tris.reshape(-1, 3).min(axis=0)
    hi = tris.reshape(-1, 3).max(axis=0)
    area = max((hi[0] - lo[0]) * (hi[1] - lo[1]), 1.0)
    res = res or max(0.05, math.sqrt(area / 3e6))
    off = np.array([lo[0] - 2 * res, lo[1] - 2 * res, 0.0])
    grid = Grid(hi[0] - lo[0] + 4 * res, hi[1] - lo[1] + 4 * res, res)
    H = rasterize(tris - off, grid, -1e9)
    mask = (H > zc).astype(float)
    mask[0, :] = mask[-1, :] = mask[:, 0] = mask[:, -1] = 0
    g = None
    rings = []
    for line in contourpy.contour_generator(z=mask, line_type="Separate").lines(0.5):
        if len(line) >= 4:
            q = Polygon(np.column_stack([line[:, 0] * grid.dx + off[0],
                                         line[:, 1] * grid.dy + off[1]])).buffer(0)
            if not q.is_empty:
                rings.append(q)
    rings.sort(key=lambda q: -q.area)
    for q in rings:
        g = q if g is None else g.symmetric_difference(q)
    return MultiPolygon() if g is None else g.buffer(0)


def _polys(g):
    from shapely.geometry import Polygon
    if g is None or g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g]
    return [p for p in getattr(g, "geoms", []) if isinstance(p, Polygon) and not p.is_empty]


def free_region(tris, z0: float, seed, rect, tol: float = TOL):
    """Området på höjden z0 som hänger ihop med ``seed`` (x, y): där fräsen kan gå
    ner till z0 utan att skära i modellen. ``rect`` = (x0, y0, x1, y1), oftast
    materialet. Returnerar (Polygon eller None, når kanten)."""
    from shapely.geometry import Point, box
    r = box(*rect)
    free = r.difference(footprint_above(tris, z0, tol))
    # Ligger modellen precis i materialets kant hamnar punkten bredvid väggen
    # utanför materialet: flytta in den.
    sx = min(max(seed[0], rect[0] + 1e-3), rect[2] - 1e-3)
    sy = min(max(seed[1], rect[1] + 1e-3), rect[3] - 1e-3)
    pt = Point(sx, sy)
    best, dist = None, None
    for p in _polys(free):
        d = p.distance(pt)
        if d < 0.3 and (dist is None or d < dist):
            best, dist = p, d
    if best is None:
        return None, False
    best = best.simplify(1e-4)
    edge = best.exterior.distance(r.exterior) < 1e-4 if hasattr(best, "exterior") else False
    if edge:
        # Rör området kanten bara i en punkt räknas det inte
        edge = best.exterior.intersection(r.exterior.buffer(1e-4)).length > 0.05
    return best, bool(edge)


def fit_circle(poly, tol: float | None = None):
    """(cx, cy, r) om området är en cirkel utan öar, annars None."""
    if poly is None or len(poly.interiors) > 0:
        return None
    pts = np.asarray(poly.exterior.coords)[:-1]
    if len(pts) < 8:
        return None
    x, y = pts[:, 0], pts[:, 1]
    A = np.column_stack([x, y, np.ones_like(x)])
    bvec = x * x + y * y
    sol, *_ = np.linalg.lstsq(A, bvec, rcond=None)
    cx, cy = sol[0] / 2, sol[1] / 2
    r = math.sqrt(max(sol[2] + cx * cx + cy * cy, 0.0))
    if r < 0.05:
        return None
    dev = np.abs(np.hypot(x - cx, y - cy) - r).max()
    lim = tol if tol is not None else max(0.02, 0.012 * r)
    if dev > lim:
        return None
    # Hela varvet ska vara med (inte en halvcirkel med rak kant)
    if abs(poly.area - math.pi * r * r) > 0.04 * math.pi * r * r:
        return None
    return (float(cx), float(cy), float(r))


# ------------------------------------------------------------------ förslag
@dataclass
class Suggestion:
    action: str                     # POCKET_ACT, FACE_ACT, DRILL_ACT, PROFILE_ACT …
    title: str                      # det som står i menyn
    depth: float = 0.0              # mm under materialets ovansida (positivt)
    polys: list = field(default_factory=list)     # shapely-polygoner
    circle: tuple | None = None     # (cx, cy, r) för hål
    through: bool = False           # går genom hela modellen
    levels: list = field(default_factory=list)    # [(djup, [polygoner])] djupare nivåer
    note: str = ""


@dataclass
class Pick:
    kind: str                       # "flat", "wall", "curved"
    point: tuple                    # (x, y, z) i materialets koordinater
    normal: tuple
    z: float                        # klickad höjd (negativt = under ovansidan)
    floor: float | None = None      # golvets höjd som förslagen använder
    suggestions: list = field(default_factory=list)
    highlight: list = field(default_factory=list)  # [(polygon, z)] att rita i 3D-vyn
    info: str = ""
    high_point: tuple | None = None


def _fmt(v: float) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return s.replace(".", ",").replace("-", "−")


def fmt_mm(v: float) -> str:
    return _fmt(v) + " mm"


def nested_levels(tris, region, z0: float, rect, tol: float = TOL, max_levels: int = 12):
    """Djupare plana golv inuti ett område (en ficka i fickan).
    Returnerar [(djup, [polygoner])], grundast först."""
    from shapely.geometry import Point
    from shapely.prepared import prep
    n = normals(tris)
    cz = tris[:, :, 2].mean(axis=1)
    flat = (n[:, 2] > FLAT_NZ) & (np.ptp(tris[:, :, 2], axis=1) < TOL) & (cz < z0 - tol)
    if not flat.any():
        return []
    pr = prep(region)
    cent = tris[flat][:, :, :2].mean(axis=1)
    zs = cz[flat]
    inside = np.array([pr.contains(Point(c)) for c in cent], bool)
    if not inside.any():
        return []
    cent, zs = cent[inside], zs[inside]
    levels = sorted(set(np.round(zs / TOL) * TOL), reverse=True)[:max_levels]
    out = []
    for zl in levels:
        sel = np.abs(zs - zl) < TOL * 0.6
        if not sel.any():
            continue
        free = region.intersection(
            __import__("shapely.geometry", fromlist=["box"]).box(*rect).difference(
                footprint_above(tris, zl, tol)))
        keep = []
        for p in _polys(free):
            pp = prep(p.buffer(1e-4))
            if any(pp.contains(Point(c)) for c in cent[sel]) and p.area > 0.01:
                keep.append(p.simplify(1e-4))
        if keep:
            out.append((round(-float(zl), 3), keep))
    return out


def analyze(tris: np.ndarray, index: int, point, stock_rect,
            model_bottom: float | None = None) -> Pick:
    """Vad klickade man på, och vad kan fräsas där?

    ``tris`` = placerade trianglar, ``index``/``point`` från ``ray_hit``,
    ``stock_rect`` = (0, 0, bredd, höjd)."""
    tri = tris[index]
    n = normals(tri[None])[0]
    px, py, pz = (float(v) for v in point)
    bottom = float(tris[:, :, 2].min()) if model_bottom is None else model_bottom
    pick = Pick("curved", (px, py, pz), tuple(n), pz)

    if abs(n[2]) > FLAT_NZ and np.ptp(tri[:, 2]) < 0.05:
        pick.kind = "flat"
        z0 = float(tri[:, 2].mean()) if np.ptp(tri[:, 2]) < TOL else pz
        pick.z = z0
        seed = (px, py)
    elif abs(n[2]) < WALL_NZ:
        pick.kind = "wall"
        h = math.hypot(n[0], n[1]) or 1.0
        dx, dy = n[0] / h, n[1] / h
        d = 0.25
        a = height_at(tris, px + dx * d, py + dy * d)
        b = height_at(tris, px - dx * d, py - dy * d)
        ha = -1e9 if a is None else a
        hb = -1e9 if b is None else b
        if ha <= hb:
            low, seed, high_pt = a, (px + dx * d, py + dy * d), (px - dx * d, py - dy * d)
        else:
            low, seed, high_pt = b, (px - dx * d, py - dy * d), (px + dx * d, py + dy * d)
        z0 = bottom if low is None else float(low)
        if low is not None:
            # Golvet bredvid väggen: ta triangelns egen höjd om den är plan
            h2 = ray_hit(tris, (seed[0], seed[1], z0 + 5), (0, 0, -1))
            if h2 is not None:
                t2 = tris[h2[0]]
                if np.ptp(t2[:, 2]) < TOL:
                    z0 = float(t2[:, 2].mean())
        pick.high_point = high_pt
    else:
        pick.info = (f"Lutande eller rund yta, Z {fmt_mm(pz)}. Sådana ytor fräses med "
                     "3D grov och 3D fin.")
        pick.suggestions = [
            Suggestion(ROUGH_ACT, "Lägg till 3D grov (hela modellen)"),
            Suggestion(FINISH_ACT, "Lägg till 3D fin (hela modellen)")]
        return pick

    pick.floor = z0
    depth = round(-z0, 3)
    through = abs(z0 - bottom) < TOL
    # Lite utanför materialet, så att en modell som fyller hela materialet
    # ändå har en utsida
    m = 2.0
    ext = (stock_rect[0] - m, stock_rect[1] - m, stock_rect[2] + m, stock_rect[3] + m)
    from shapely.geometry import box as _box
    stock_box = _box(*stock_rect)
    region, edge = free_region(tris, z0, seed, ext)
    if region is None or region.area < 0.01:
        pick.info = f"Z {fmt_mm(z0)}. Hittade inget område att fräsa här."
        return pick
    pick.highlight = [(region, z0)]

    if depth <= TOL:
        pick.info = (f"Ytan ligger i materialets ovansida (Z {fmt_mm(z0)}). "
                     "Här behöver inget fräsas.")
        if pick.kind == "wall" and edge:
            pass
        else:
            return pick

    sugg = []
    circ = fit_circle(region) if not edge else None
    if circ is not None:
        dia = 2 * circ[2]
        what = "genom modellen" if through else f"{fmt_mm(depth)} djupt"
        sugg.append(Suggestion(DRILL_ACT, f"Hål Ø {fmt_mm(dia)}, {what}", depth,
                               [region], circle=circ, through=through))
    if not edge and depth > TOL:
        levels = nested_levels(tris, region, z0, ext)
        if through:
            name = f"Ficka genom modellen ({fmt_mm(depth)})"
        else:
            name = f"Ficka {fmt_mm(depth)} djup"
        if levels:
            sugg.append(Suggestion(POCKET_ACT, f"{name} + {len(levels)} djupare nivå"
                                   f"{'er' if len(levels) > 1 else ''} i den",
                                   depth, [region], through=through, levels=levels))
            sugg.append(Suggestion(POCKET_ACT, f"{name}, bara den här nivån", depth,
                                   [region], through=through))
        else:
            sugg.append(Suggestion(POCKET_ACT, name, depth, [region], through=through))
    if edge and depth > TOL and not through:
        # (Genom hela modellen runt om = skära ut delen: det gör profilen nedan)
        face = [p for p in _polys(region.intersection(stock_box)) if p.area > 0.01]
        if not face:
            pass
        elif pick.kind == "flat":
            sugg.append(Suggestion(FACE_ACT, f"Plana ner till Z {fmt_mm(z0)} runt om",
                                   depth, face, through=through,
                                   note="Fräsen går ut över materialets kanter."))
        else:
            sugg.append(Suggestion(FACE_ACT, f"Fräs bort runt kanten ner till Z {fmt_mm(z0)}",
                                   depth, face, through=through))
    if pick.kind == "wall" and edge:
        # Ytterkant: profil runt den del som står upp
        from shapely.geometry import Point
        hp = Point(pick.high_point or (px, py))
        above = footprint_above(tris, z0)
        part = min(_polys(above), key=lambda p: p.distance(hp), default=None)
        if part is not None and part.distance(hp) < 0.5:
            from shapely.geometry import Polygon
            outline = Polygon(part.exterior).simplify(1e-4)
            pd = depth if depth > TOL else 0.0
            if through:
                title = "Skär ut delen längs kanten (med hållflikar)"
            else:
                title = f"Profil längs kanten, {fmt_mm(pd)} djup"
            if pd > TOL:
                sugg.append(Suggestion(PROFILE_ACT, title, pd, [outline], through=through))
            pick.highlight.append((outline, z0))
    pick.suggestions = sugg
    where = "golvet" if pick.kind == "flat" else "foten av väggen"
    pick.info = f"Z {fmt_mm(z0)} vid {where}" + (" (genom modellen)" if through else "")
    return pick


# ------------------------------------------------------------------ vända modellen
def align_matrix(n_from, n_to) -> np.ndarray:
    """Rotationsmatris som vrider riktningen n_from till n_to (Rodrigues)."""
    a = np.asarray(n_from, float)
    a = a / max(np.linalg.norm(a), 1e-12)
    b = np.asarray(n_to, float)
    b = b / max(np.linalg.norm(b), 1e-12)
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    if c > 1 - 1e-12:
        return np.eye(3)
    if c < -1 + 1e-12:
        # 180°: vrid runt en axel vinkelrät mot a
        axis = np.cross(a, [1, 0, 0])
        if np.linalg.norm(axis) < 1e-6:
            axis = np.cross(a, [0, 1, 0])
        axis = axis / np.linalg.norm(axis)
        return 2 * np.outer(axis, axis) - np.eye(3)
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    R = np.eye(3) + vx + vx @ vx * (1 / (1 + c))
    return R


def clean_matrix(R) -> tuple:
    """Avrunda (så att 90°-vändningar blir exakta) och spara som 9 tal."""
    R = np.asarray(R, float)
    R = np.where(np.abs(R) < 1e-9, 0.0, R)
    R = np.where(np.abs(np.abs(R) - 1) < 1e-9, np.sign(R), R)
    return tuple(float(v) for v in R.ravel())
