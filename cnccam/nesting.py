"""Placera många delar tätt på materialet (nestning).

En *del* är allt som sitter ihop: en yttre kontur med sina hål, gravyrer och
texter. Delarna vrids och läggs så att avståndet mellan dem är minst ``gap``.

Metoden är no-fit-polygoner (NFP): för två delar A och B räknas alla lägen ut
där B skulle hamna närmare A än ``gap``. Det som blir kvar av materialet när
de lägena räknats bort är exakt de lägen där B får ligga, och det bästa hörnet
väljs. NFP:n är Minkowskisumman A + (-B), som är föreningen av alla kantpars
parallellogram plus A och -B själva. Då behövs ingen uppdelning i trianglar,
och delar med vikar kan gripa in i varandra.

Allt här är ren geometri (Shapely), utan Qt. ``nest`` flyttar aldrig något: den
ger var varje kopia ska ligga.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, MultiPolygon, Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

from . import progress

MAX_VERTS = 60              # fler hörn än så förenklas konturen (gap ökas lika mycket)
SLIT = 0.0005               # så att delar som passar på pricken får plats


# --------------------------------------------------------------------------- delar

@dataclass
class Part:
    """En del: numren på formerna i ritningen och ytan den tar."""
    ids: list[int]
    outline: Polygon

    @property
    def size(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.outline.bounds
        return x1 - x0, y1 - y0


def _area_of(shape) -> Polygon:
    """Ytan en form täcker. Hål räknas inte bort."""
    pts = np.asarray(shape.points, float)
    if shape.closed and len(pts) >= 4:
        p = Polygon(pts)
        if not p.is_valid:
            p = p.buffer(0)
        if not p.is_empty and p.area > 1e-6:
            return _filled(p)
    return LineString(pts).buffer(0.01, quad_segs=1) if len(pts) > 1 else \
        shapely.Point(pts[0]).buffer(0.01, quad_segs=1)


def _filled(g):
    polys = [g] if isinstance(g, Polygon) else [q for q in getattr(g, "geoms", [])
                                                if isinstance(q, Polygon)]
    return unary_union([Polygon(q.exterior) for q in polys])


def find_parts(shapes, together=()) -> list[Part]:
    """Dela upp formerna i delar. Former som ligger i eller rör vid varandra
    hör ihop. ``together``: listor med nummer som alltid hör ihop (bokstäverna
    i en text)."""
    if not shapes:
        return []
    areas = [_area_of(s) for s in shapes]
    parent = list(range(len(shapes)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(i, j):
        a, b = root(i), root(j)
        if a != b:
            parent[max(a, b)] = min(a, b)

    for ids in together:
        for i in ids[1:]:
            join(ids[0], i)
    a, b = STRtree(areas).query(areas, predicate="intersects")
    for i, j in zip(a.tolist(), b.tolist()):
        if i < j:
            join(i, j)
    groups: dict[int, list[int]] = {}
    for i in range(len(shapes)):
        groups.setdefault(root(i), []).append(i)
    out = []
    for ids in groups.values():
        g = _filled(unary_union([areas[i] for i in ids]))
        if isinstance(g, MultiPolygon):      # lösa bokstäver: håll ihop dem
            g = g.convex_hull
        out.append(Part(ids, g))
    return out


# --------------------------------------------------------------------------- NFP

def _simple(poly: Polygon) -> tuple[Polygon, float]:
    """Konturen med högst ungefär MAX_VERTS hörn, och hur mycket den kan avvika."""
    tol = 0.002
    while True:
        p = poly.simplify(tol)
        if not isinstance(p, Polygon) or p.is_empty or not p.is_valid:
            p = poly.convex_hull
            return p.simplify(0.05), 0.05
        if len(p.exterior.coords) <= MAX_VERTS or tol > 1.0:
            return p, (0.0 if p.symmetric_difference(poly).area < 1e-9 else tol)
        tol *= 2


def no_fit(a: Polygon, b: Polygon, gap: float):
    """Alla förflyttningar av ``b`` där den ligger närmare ``a`` än ``gap``."""
    pa = shapely.get_coordinates(a.exterior)
    pb = -shapely.get_coordinates(b.exterior)
    a0, a1, b0, b1 = pa[:-1], pa[1:], pb[:-1], pb[1:]
    n, m = len(a0), len(b0)
    A0, A1 = np.repeat(a0, m, 0), np.repeat(a1, m, 0)
    B0, B1 = np.tile(b0, (n, 1)), np.tile(b1, (n, 1))
    quads = np.stack([A0 + B0, A1 + B0, A1 + B1, A0 + B1, A0 + B0], axis=1)
    u, v = A1 - A0, B1 - B0
    quads = quads[np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]) > 1e-9]
    polys = list(shapely.polygons(quads)) if len(quads) else []
    polys.append(Polygon(pa + pb[0]))
    polys.append(Polygon(pb + pa[0]))
    g = shapely.union_all(np.array(polys, dtype=object), grid_size=1e-5)
    return g.buffer(max(gap - SLIT, 0.0), quad_segs=16)


# --------------------------------------------------------------------------- placera

@dataclass
class Placed:
    """En kopia: delen vrids ``angle`` grader moturs runt (0, 0) och flyttas (dx, dy)."""
    part: int
    angle: float
    dx: float
    dy: float


@dataclass
class Result:
    placed: list[Placed] = field(default_factory=list)
    missing: list[int] = field(default_factory=list)     # antal som inte fick plats, per del
    used: tuple = (0.0, 0.0, 0.0, 0.0)                    # ytan som används (x0, y0, x1, y1)
    waste_area: float = 0.0

    def count(self, part: int) -> int:
        return sum(1 for p in self.placed if p.part == part)


def transform(geom, p: Placed):
    return affinity.translate(affinity.rotate(geom, p.angle, origin=(0, 0)), p.dx, p.dy)


class _Packer:
    def __init__(self, parts, sheet, gap, angles, obstacles, obstacle_gap):
        self.gap = gap
        self.sheet = sheet
        self.shape, self.tol = [], []
        for p in parts:
            s, t = _simple(p.outline)
            self.shape.append(s)
            self.tol.append(t)
        self.angles = [self._unique_angles(s, angles) for s in self.shape]
        self.rot = {(i, a): affinity.rotate(s, a, origin=(0, 0))
                    for i, s in enumerate(self.shape) for a in self.angles[i]}
        self._nfp: dict = {}
        self.obstacles = [(o if isinstance(o, Polygon) else o.convex_hull) for o in obstacles]
        self.obstacle_gap = obstacle_gap
        self.start = {k: self._start_region(*k) for k in self.rot}

    @staticmethod
    def _unique_angles(s, angles):
        """Vinklar som ger samma form (en kvadrat, en cirkel) räknas bara en gång."""
        out, seen = [], []
        for a in angles:
            r = affinity.rotate(s, a, origin=(0, 0))
            r = affinity.translate(r, -r.bounds[0], -r.bounds[1])
            if any(r.symmetric_difference(q).area < 0.002 * s.area for q in seen):
                continue
            out.append(a)
            seen.append(r)
        return out

    def _start_region(self, i, a):
        """Alla lägen där delen ligger på materialet och fritt från hindren."""
        x0, y0, x1, y1 = self.rot[i, a].bounds
        t = self.tol[i]
        sx0, sy0, sx1, sy1 = self.sheet
        lo = (sx0 - x0 + t - SLIT, sy0 - y0 + t - SLIT)
        hi = (sx1 - x1 - t + SLIT, sy1 - y1 - t + SLIT)
        if hi[0] < lo[0] or hi[1] < lo[1]:
            return Polygon()
        g = box(*lo, *hi)
        for o in self.obstacles:
            g = g.difference(no_fit(o, self.rot[i, a], self.obstacle_gap + t))
        return g

    def nfp(self, i, a, j, b):
        """NFP för del j (vinkel b) mot del i (vinkel a) som ligger i (0, 0)."""
        key = (i, j, round((b - a) % 360, 6))
        g = self._nfp.get(key)
        if g is None:
            progress.check()
            other = affinity.rotate(self.shape[j], key[2], origin=(0, 0))
            g = no_fit(self.shape[i], other, self.gap + self.tol[i] + self.tol[j])
            self._nfp[key] = g
        return affinity.rotate(g, a, origin=(0, 0)) if a % 360 else g

    def run(self, order, strip: str, target=None):
        """Lägg delarna i tur och ordning. ``strip``: "x" fyller från vänster,
        "y" nerifrån, så att det som blir över är en hel, användbar bit."""
        free = {k: g for k, g in self.start.items() if k[0] in set(order)}
        placed: list[Placed] = []
        full: set[int] = set()
        ax, ay = (0, 1) if strip == "x" else (1, 0)
        ext = [-math.inf, -math.inf]
        for n, i in enumerate(order):
            if i in full:
                continue
            progress.check()
            best = None
            for a in self.angles[i]:
                g = free[i, a]
                if g.is_empty:
                    continue
                c = shapely.get_coordinates(g)
                b = self.rot[i, a].bounds
                hi = c + (b[2], b[3])
                # Minst ny längd först, sedan längst ner/till vänster
                far = np.maximum(hi[:, ax], ext[ax])
                k = np.lexsort((np.round(c[:, ay] + b[ay], 3), np.round(hi[:, ax], 3),
                                np.round(far, 3)))[0]
                score = (round(far[k], 3), round(hi[k, ax] + 0.3 * hi[k, ay], 3), hi[k, ay])
                if best is None or score < best[0]:
                    best = (score, a, float(c[k, 0]), float(c[k, 1]), hi[k])
            if best is None:
                full.add(i)
                continue
            _, a, dx, dy, hi = best
            placed.append(Placed(i, a, dx, dy))
            ext = [max(ext[0], hi[0]), max(ext[1], hi[1])]
            left = set(order[n + 1:]) - full
            for (j, b), g in free.items():
                if j in left and not g.is_empty:
                    free[j, b] = g.difference(
                        affinity.translate(self.nfp(i, a, j, b), dx, dy))
        return placed


def nest(parts: list[Part], counts: list[int], width: float, height: float, gap: float,
         margin: float = 0.0, angles=(0, 90, 180, 270), obstacles=(), obstacle_gap: float = 0.0,
         fill: int | None = None, max_parts: int = 500) -> Result:
    """Placera ``counts[i]`` kopior av varje del på ett material ``width`` × ``height``.

    ``gap``: minsta avstånd mellan delar, ``margin``: minsta avstånd till kanten.
    ``obstacles``: ytor där inget får ligga (spännjärn, styrhål), med ``obstacle_gap``
    runt om. ``fill``: numret på en del som fyller resten av materialet.

    Flera ordningar och riktningar prövas och den bästa väljs: flest delar, sedan
    minst använt material."""
    if not parts:
        return Result()
    sheet = (margin, margin, width - margin, height - margin)
    pk = _Packer(parts, sheet, gap, tuple(angles), obstacles, obstacle_gap)
    idx = range(len(parts))
    by_area = sorted(idx, key=lambda i: -parts[i].outline.area)
    by_len = sorted(idx, key=lambda i: -max(parts[i].size))
    tail: list[int] = []
    if fill is not None:
        room = max(sheet[2] - sheet[0], 0) * max(sheet[3] - sheet[1], 0)
        n = int(room / max(parts[fill].outline.area, 1e-3)) + 1
        tail = [fill] * max(min(n, max_parts - sum(counts)), 0)

    orders = []
    for base in (by_area, by_len):
        big = [i for i in base for _ in range(counts[i])] + tail
        # En av varje först: då kommer alla sorter med även om allt inte får plats
        each = [i for i in base if counts[i]] + \
            [i for i in base for _ in range(counts[i] - 1)] + tail
        for o in (big, each):
            if o not in orders:
                orders.append(o)
    best = None
    runs = [(o, s) for o in orders for s in ("x", "y")]
    for k, (order, strip) in enumerate(runs):
        progress.step(k / len(runs))
        placed = pk.run(order, strip)
        res = _result(parts, counts, placed)
        kinds = len({p.part for p in placed})
        x0, y0, x1, y1 = res.used
        # Minsta remsan som måste kapas av: längs X eller längs Y
        need = min(x1 / max(width, 1e-9), y1 / max(height, 1e-9))
        score = (-kinds, sum(res.missing), -len(placed), round(need, 4), (x1 - x0) * (y1 - y0))
        if best is None or score < best[0]:
            best = (score, res)
    return best[1]


def _result(parts, counts, placed) -> Result:
    r = Result(placed)
    r.missing = [max(c - r.count(i), 0) for i, c in enumerate(counts)]
    if placed:
        b = np.array([transform(parts[p.part].outline, p).bounds for p in placed])
        r.used = (float(b[:, 0].min()), float(b[:, 1].min()),
                  float(b[:, 2].max()), float(b[:, 3].max()))
        r.waste_area = (r.used[2] - r.used[0]) * (r.used[3] - r.used[1]) - \
            sum(parts[p.part].outline.area for p in placed)
    return r


# --------------------------------------------------------------------------- filens former

def compose(p1, p2):
    """Vridning och flytt p1 = (vinkel, x, y) följd av p2."""
    a = math.radians(p2[0])
    c, s = math.cos(a), math.sin(a)
    if abs(p2[0] % 90) < 1e-9:
        c, s = round(c), round(s)
    return ((p1[0] + p2[0]) % 360, c * p1[1] - s * p1[2] + p2[1], s * p1[1] + c * p1[2] + p2[2])


def apply_layout(shapes, layout: dict | None):
    """Filens former efter placeringen (``Project.nest``).

    ``layout`` = {"count": antal former i filen, "first": [...], "copies": [...]}
    där varje post är {"ids", "a", "x", "y"}. Originalen behåller sina nummer
    (bearbetningarna pekar på dem) och kopiorna kommer efter."""
    import copy
    from .geometry import rotate_shapes
    if not layout or layout.get("count") != len(shapes):
        return shapes

    def moved(ids, e):
        out = [copy.deepcopy(shapes[i]) for i in ids]
        rotate_shapes(out, float(e.get("a", 0.0)), 0.0, 0.0)
        d = np.array([float(e.get("x", 0.0)), float(e.get("y", 0.0))])
        for s in out:
            s.points = s.points + d
            if s.circle:
                s.circle = (s.circle[0] + d[0], s.circle[1] + d[1], s.circle[2])
        return out

    out = list(shapes)
    for e in layout.get("first", []):
        ids = [i for i in e["ids"] if 0 <= i < len(shapes)]
        for i, s in zip(ids, moved(ids, e)):
            out[i] = s
    for e in layout.get("copies", []):
        out += moved([i for i in e["ids"] if 0 <= i < len(shapes)], e)
    return out
