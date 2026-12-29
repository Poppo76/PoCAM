"""Beräkning av verktygsbanor för profil, ficka och borrning.

Offset-beräkningarna (verktygsradiekompensation och fickfräsning) görs med
Shapely, som bygger på GEOS – samma geometribibliotek som används i QGIS
och PostGIS.

En verktygsbana är en lista med `Move`. Alla Z-värden är negativa ner i
materialet, Z = 0 är materialets ovansida.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from shapely.geometry import LineString, Point, Polygon, MultiPolygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from .geometry import Drawing, Shape
from .project import (Operation, Project, Machine, PROFILE, POCKET, DRILL,
                      OUTSIDE, INSIDE, ON, OPS_3D, VCARVE, CHAMFER, ISOLATE,
                      CLEAR_COPPER)
from .tools import Tool, VBIT
from . import progress

RAPID = "rapid"
FEED = "feed"
PLUNGE = "plunge"


@dataclass
class Move:
    kind: str        # RAPID, FEED eller PLUNGE
    x: float
    y: float
    z: float
    f: float = 0.0   # matning för FEED/PLUNGE


@dataclass
class Toolpath:
    operation: Operation
    tool: Tool
    rpm: int
    moves: list[Move] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # Hållflikarnas mitt (x, y), för att visa och dra dem i ritningen
    tabs_xy: list = field(default_factory=list)
    # Hållflikarnas kropp: [(yta i XY, flikens ovansida Z)], se protect_tabs
    tab_zones: list = field(default_factory=list)
    # Profilen har redan varnat för skaftet (se _profile, skaftfrigång)
    shank_noted: bool = False

    def length(self, kind: str | None = None) -> float:
        total = 0.0
        for a, b in zip(self.moves, self.moves[1:]):
            if kind is None or b.kind == kind:
                total += math.dist((a.x, a.y, a.z), (b.x, b.y, b.z))
        return total

    def estimate_seconds(self, rapid_rate: float, accel: float = 500.0, limits=None) -> float:
        times = move_times(self.moves, rapid_rate, accel, limits)
        return float(times.sum()) if len(times) else 0.0


def move_times(moves: list[Move], rapid_rate: float, accel: float = 500.0,
               limits=None) -> np.ndarray:
    """Tid i sekunder för varje rörelse (moves[i] -> moves[i+1]).

    Räknar med att maskinen accelererar och bromsar (GRBL $120-$122): i skarpa
    hörn måste den sakta in, i flacka svängar kan den hålla farten. Korta
    rörelser når därför aldrig full fart. Det ger en mycket mer verklighetstrogen
    tid än sträcka/matning, särskilt för 3D- och V-carve-banor med många små steg.

    Med ``limits`` = ((fart X, Y, Z), (acc X, Y, Z)) räknas som i GRBL: varje
    rörelse får den fart och acceleration som den långsammaste inblandade axeln
    tillåter (t.ex. Z 300 mm/min begränsar både nedmatning och lyft).
    """
    n = len(moves) - 1
    if n <= 0:
        return np.zeros(0)
    P = np.array([(m.x, m.y, m.z) for m in moves], float)
    seg = np.diff(P, axis=0)
    d = np.linalg.norm(seg, axis=1)
    rapid = np.array([m.kind == RAPID for m in moves[1:]])
    feed = np.array([max(m.f, 1.0) for m in moves[1:]], float)
    u_abs = np.abs(seg) / np.maximum(d, 1e-12)[:, None]
    if limits is not None:
        rates = np.maximum(np.asarray(limits[0], float), 1.0)
        accs = np.maximum(np.asarray(limits[1], float), 1.0)
        with np.errstate(divide="ignore"):
            vmax = np.min(np.where(u_abs > 1e-9, rates / u_abs, np.inf), axis=1)
            a = np.min(np.where(u_abs > 1e-9, accs / u_abs, np.inf), axis=1)
        vmax[~np.isfinite(vmax)] = rates.max()
        a[~np.isfinite(a)] = accs.max()
    else:
        vmax = np.full(n, float(rapid_rate))
        a = np.full(n, max(accel, 1.0))
    v = np.where(rapid, vmax, np.minimum(feed, vmax)) / 60.0
    # Fart i skarven mellan två rörelser: full fart om riktningen nästan är densamma,
    # stopp vid 90° eller skarpare. Däremellan en mjuk övergång.
    u = seg / np.maximum(d, 1e-12)[:, None]
    cosang = np.einsum("ij,ij->i", u[:-1], u[1:]) if n > 1 else np.zeros(0)
    vj = np.minimum(v[:-1], v[1:]) * np.clip(cosang, 0.0, 1.0) ** 2
    vj[(d[:-1] < 1e-9) | (d[1:] < 1e-9)] = 0.0
    v_in = np.concatenate([[0.0], vj])
    v_out = np.concatenate([vj, [0.0]])
    # Hur fort man hinner komma upp i/ner från farten på sträckan begränsar skarvfarten
    for _ in range(2):
        v_out = np.minimum(v_out, np.sqrt(v_in ** 2 + 2 * a * d))
        v_in[1:] = np.minimum(v_in[1:], v_out[:-1])
        v_in = np.minimum(v_in, np.sqrt(v_out ** 2 + 2 * a * d))
        v_out[:-1] = np.minimum(v_out[:-1], v_in[1:])
    d_acc = np.maximum(v ** 2 - v_in ** 2, 0) / (2 * a)
    d_dec = np.maximum(v ** 2 - v_out ** 2, 0) / (2 * a)
    full = d_acc + d_dec <= d
    t = np.empty(n)
    t[full] = ((v - v_in) / a + (v - v_out) / a + (d - d_acc - d_dec) / v)[full]
    vp = np.sqrt(np.maximum((2 * a * d + v_in ** 2 + v_out ** 2) / 2, 0))
    tp_ = (np.maximum(vp - v_in, 0) + np.maximum(vp - v_out, 0)) / a
    t[~full] = tp_[~full]
    t[d < 1e-9] = 0.0
    return t


class PathBuilder:
    """Hjälpklass som håller reda på verktygets läge och bygger rörelser."""

    def __init__(self, machine: Machine, feed: float, plunge: float):
        self.m = machine
        self.feed = feed
        self.plunge_rate = plunge
        self.moves: list[Move] = []
        self.x = self.y = 0.0
        self.z = machine.safe_z
        # Materialets yta i XY. Inom den räcker ett kort lyft (hop_z) mellan
        # formerna; utanför (där spännjärn kan sitta) lyfts till säker höjd.
        self.bounds: tuple[float, float, float, float] | None = None

    def _inside(self, x, y) -> bool:
        if self.bounds is None:
            return False
        x0, y0, x1, y1 = self.bounds
        return x0 - 1e-6 <= x <= x1 + 1e-6 and y0 - 1e-6 <= y <= y1 + 1e-6

    def _hop(self) -> float:
        return min(getattr(self.m, "hop_z", self.m.safe_z), self.m.safe_z)

    def _add(self, kind, x, y, z, f=0.0):
        if len(self.moves) % 4096 == 4095:
            progress.check()          # Avbryt-knappen i programmet
        # Hoppa över rörelser som inte flyttar verktyget
        if self.moves and math.isclose(x, self.x, abs_tol=1e-6) and \
                math.isclose(y, self.y, abs_tol=1e-6) and math.isclose(z, self.z, abs_tol=1e-6):
            return
        self.moves.append(Move(kind, x, y, z, f))
        self.x, self.y, self.z = x, y, z

    def retract(self, full: bool = False):
        """Lyft verktyget. Inom materialet räcker lyfthöjden, annars säker höjd."""
        top = self.m.safe_z if (full or not self._inside(self.x, self.y)) else self._hop()
        if self.z < top - 1e-6:
            self._add(RAPID, self.x, self.y, top)

    def rapid_xy(self, x, y):
        if self._inside(x, y) and self._inside(self.x, self.y):
            top = self._hop()
        else:
            top = self.m.safe_z
        if self.z < top - 1e-6:
            self._add(RAPID, self.x, self.y, top)
        self._add(RAPID, x, y, self.z)

    def plunge(self, z, cleared_z=0.0):
        """Gå ner till z. Snabbt ner till strax ovanför redan fräst nivå, sedan matning."""
        # Aldrig snabbt under målet: står fräsen på en hållflik (målet ovanför förra
        # nivån) gick snabbrörelsen förr ner i fliken och matningen sedan upp igen
        fast_z = max(cleared_z, z) + self.m.clearance
        if self.z > fast_z:
            self._add(RAPID, self.x, self.y, fast_z)
        self._add(PLUNGE, self.x, self.y, z, self.plunge_rate)

    def feed_to(self, x, y, z=None):
        z = self.z if z is None else z
        kind = PLUNGE if (z < self.z - 1e-6 and math.isclose(x, self.x) and math.isclose(y, self.y)) else FEED
        self._add(kind, x, y, z, self.plunge_rate if kind == PLUNGE else self.feed)


def depth_levels(start: float, depth: float, stepdown: float) -> list[float]:
    """Z-nivåer för varje varv, t.ex. start 0, djup 3, steg 1 -> [-1, -2, -3]."""
    if depth <= start:
        return []
    stepdown = max(stepdown, 0.01)
    n = int(math.ceil((depth - start) / stepdown - 1e-9))
    return [-(start + (depth - start) * (i + 1) / n) for i in range(n)]


# ---------------------------------------------------------------------- geometri

def shape_polygon(shape: Shape) -> Polygon | None:
    if not shape.closed or len(shape.points) < 4:
        return None
    poly = Polygon(shape.points)
    if not poly.is_valid:
        poly = poly.buffer(0)
    return poly if not poly.is_empty else None


def region_from_shapes(shapes: list[Shape]):
    """Slå ihop slutna former till ett område med jämn-udda-regeln.

    En form inuti en annan blir ett hål (ö), en form inuti ett hål blir
    material igen, precis som de flesta CAD-program fyller ytor.
    """
    region = None
    for s in shapes:
        p = shape_polygon(s)
        if p is None:
            continue
        region = p if region is None else region.symmetric_difference(p)
    return region


def polygons_of(geom) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    return [g for g in getattr(geom, "geoms", []) if isinstance(g, Polygon)]


def tour(points, start, max_iter: int = 60) -> list[int]:
    """Ordning att besöka punkterna i, med start i ``start``: närmaste granne
    och sedan 2-opt (vänd delsträckor så länge vägen blir kortare)."""
    P = np.asarray(points, float).reshape(-1, 2)
    n = len(P)
    if n <= 1:
        return list(range(n))
    cur = np.asarray(start, float)
    left = list(range(n))
    order = []
    while left:
        d = np.hypot(*(P[left] - cur).T)
        k = int(np.argmin(d))
        order.append(left.pop(k))
        cur = P[order[-1]]
    if n < 3 or n > 800:
        return order
    S = np.asarray(start, float)
    pts = np.vstack([S, P[order]])           # nod 0 = start (fast), öppen väg
    idx = np.arange(n + 1)
    dist = lambda a, b: math.hypot(*(pts[a] - pts[b]))
    for _ in range(max_iter):
        better = False
        for i in range(0, n - 1):
            a, a1 = idx[i], idx[i + 1]
            d_a = dist(a, a1)
            for j in range(i + 2, n + 1):
                b = idx[j]
                b1 = idx[j + 1] if j < n else None
                old = d_a + (dist(b, b1) if b1 is not None else 0.0)
                new = dist(a, b) + (dist(a1, b1) if b1 is not None else 0.0)
                if new < old - 1e-9:
                    idx[i + 1:j + 1] = idx[i + 1:j + 1][::-1].copy()
                    a1 = idx[i + 1]
                    d_a = dist(a, a1)
                    better = True
        if not better:
            break
    return [order[k - 1] for k in idx[1:]]


def order_nearest(shapes, start) -> list:
    """Närmaste-granne-ordning: börja vid `start` och ta alltid den närmaste formen."""
    shapes = list(shapes)
    if len(shapes) <= 1:
        return shapes
    # Sluten form: man går in och ut i samma punkt, så mittpunkten är en bra
    # representant. Öppen linje: startpunkten.
    rep = [s.points.mean(axis=0) if s.closed else s.points[0] for s in shapes]
    return [shapes[i] for i in tour(rep, start)]


def nested_order(levels: list[list[Polygon]], start) -> list[Polygon]:
    """Ordning att fräsa offset-ringar i: inifrån och ut, en gren i taget.

    ``levels[k]`` är ytorna efter k sidsteg inåt. En yta på nivå k+1 ligger
    inuti en yta på nivå k (dess förälder). Varje yta fräses efter allt som
    ligger innanför den (annars blir det ett fullbrett spår), men en gren görs
    klar innan nästa påbörjas. Förr togs alla grenar för varje nivå, och fräsen
    hoppade fram och tillbaka mellan t.ex. två delar av en ficka runt en ö.
    Bland syskonen tas det närmaste härnäst."""
    from shapely.geometry import Point
    kids: dict[tuple[int, int], list[tuple[int, int]]] = {}
    roots = []
    for k, polys in enumerate(levels):
        for i, p in enumerate(polys):
            node = (k, i)
            kids[node] = []
            if k == 0:
                roots.append(node)
                continue
            rp = p.representative_point()
            par = next((j for j, q in enumerate(levels[k - 1]) if q.contains(rp)), None)
            if par is None:
                par = min(range(len(levels[k - 1])), key=lambda j: levels[k - 1][j].distance(rp))
            kids[(k - 1, par)].append(node)
    poly = lambda n: levels[n[0]][n[1]]
    out: list[Polygon] = []
    cur = Point(*start)
    # Iterativ efterordning (djupa fickor har många nivåer)
    stack = [(None, list(roots))]
    while stack:
        node, todo = stack[-1]
        if todo:
            j = min(range(len(todo)), key=lambda i: poly(todo[i]).exterior.distance(cur))
            child = todo.pop(j)
            stack.append((child, list(kids[child])))
            continue
        stack.pop()
        if node is not None:
            p = poly(node)
            out.append(p)
            from shapely.ops import nearest_points
            cur = nearest_points(p.exterior, cur)[0]
    return out


def _exit_point(item, n_levels: int):
    """Där fräsen står efter en bana: sluten = där den gick in, öppen linje =
    andra änden efter ett udda antal djup (den går fram och tillbaka)."""
    pts, closed = item[0], item[1]
    if closed or n_levels % 2 == 0:
        return tuple(pts[0])
    return tuple(pts[-1])


def _travel(items, start, n_levels: int) -> float:
    """Sträckan mellan banorna (in i varje bana där den börjar, se ovan)."""
    cur = np.asarray(start, float)
    total = 0.0
    for pts, closed, *_ in items:
        if closed:
            d = np.hypot(pts[:, 0] - cur[0], pts[:, 1] - cur[1])
            k = int(np.argmin(d))
            total += float(d[k])
            cur = pts[k]
        else:
            total += float(np.hypot(*(pts[0] - cur)))
            cur = np.asarray(_exit_point((pts, closed), n_levels), float)
    return total


def order_paths(items, start, n_levels: int = 1) -> list:
    """Ordning för profilbanor: ``items`` = [(pts, sluten, ...)].

    Närmaste granne räknat på riktiga avstånd: en sluten bana går in i punkten
    närmast fräsen (inte i formens mitt), och en öppen linje får fräsas från
    den ände som är närmast (den vänds då). Jämförs med ordningen efter
    formernas mittpunkter (närmaste granne + 2-opt), och den kortaste väljs."""
    items = list(items)
    if len(items) <= 1:
        return items
    # 1) Formernas mittpunkter (som förut), utan att vända linjer
    rep = [q[0].mean(axis=0) if q[1] else q[0][0] for q in items]
    base = [items[i] for i in tour(rep, start)]
    # 2) Närmaste granne på riktiga in- och utgångar, linjer får vändas
    left = list(items)
    greedy = []
    cur = np.asarray(start, float)
    while left:
        best = None
        for i, q in enumerate(left):
            pts, closed = q[0], q[1]
            if closed:
                d = float(np.min(np.hypot(pts[:, 0] - cur[0], pts[:, 1] - cur[1])))
                cand = (d, i, q)
            else:
                d0 = float(np.hypot(*(pts[0] - cur)))
                d1 = float(np.hypot(*(pts[-1] - cur)))
                cand = (d0, i, q) if d0 <= d1 else (d1, i, (pts[::-1].copy(),) + tuple(q[1:]))
            if best is None or cand[0] < best[0]:
                best = cand
        _, i, q = best
        left.pop(i)
        greedy.append(q)
        pts, closed = q[0], q[1]
        if closed:
            k = int(np.argmin(np.hypot(pts[:, 0] - cur[0], pts[:, 1] - cur[1])))
            cur = pts[k]
        else:
            cur = np.asarray(_exit_point(q, n_levels), float)
    if _travel(greedy, start, n_levels) < _travel(base, start, n_levels) - 1e-6:
        return greedy
    return base


def ring_coords(ring) -> np.ndarray:
    return np.asarray(ring.coords)[:, :2]


def start_at_nearest(ring: np.ndarray, x: float, y: float) -> np.ndarray:
    """Rotera en sluten ring så att den börjar i punkten närmast (x, y)."""
    pts = ring[:-1] if np.allclose(ring[0], ring[-1]) else ring
    i = int(np.argmin(np.hypot(pts[:, 0] - x, pts[:, 1] - y)))
    pts = np.vstack([pts[i:], pts[:i]])
    return np.vstack([pts, pts[:1]])


# ---------------------------------------------------------------------- hållflikar

def tab_intervals(length: float, count: int, width: float) -> list[tuple[float, float]]:
    if count <= 0 or length <= 0:
        return []
    width = min(width, length / count * 0.5)
    spacing = length / count
    return [(spacing * (i + 0.5) - width / 2, spacing * (i + 0.5) + width / 2) for i in range(count)]


def has_tabs(op) -> bool:
    """Har profilen hållflikar (antal eller flikavstånd)?"""
    return op.tabs > 0 or float(getattr(op, "tab_spacing", 0.0) or 0.0) > 0


def tab_count(op, pts) -> int:
    """Antal flikar på en kontur: ``op.tabs``, eller fler med flikavstånd (2.5):
    minst en flik per ``tab_spacing`` mm, så att stora delar hålls lika säkert
    som små. Med flikavstånd blir det alltid minst 2 flikar."""
    n = max(int(op.tabs), 0)
    sp = float(getattr(op, "tab_spacing", 0.0) or 0.0)
    if sp > 0:
        p = np.asarray(pts, float)
        length = float(np.sum(np.hypot(*np.diff(p[:, :2], axis=0).T))) if len(p) > 1 else 0.0
        n = max(n, 2, int(math.ceil(length / sp - 1e-9)))
    return n


def ring_tab_intervals(pts: np.ndarray, count: int, width: float, positions=(),
                       reach: float = 6.0) -> list[tuple[float, float]]:
    """Flikarnas lägen längs en sluten ring (avstånd från ringens startpunkt).

    Jämnt fördelade räknas de från en fast punkt på ringen (längst till vänster,
    sedan längst ner), inte från startpunkten. Förr berodde lägena på var fräsen
    började, så två likadana ringar (t.ex. STL-konturen och den plana ytan med samma
    kant) fick flikarna på olika ställen och den andra ringen fräste bort den
    förstas flikar.

    ``positions``: egna lägen (x, y) från ritningen. De som ligger inom ``reach`` mm
    från ringen används; finns inga sådana blir flikarna jämnt fördelade.
    """
    from shapely.geometry import LineString, Point
    line = LineString(pts)
    length = line.length
    if length <= 0:
        return []
    centers = [line.project(Point(x, y)) for x, y in positions
               if line.distance(Point(x, y)) <= reach]
    if centers:
        width = min(width, length / max(len(centers), 1) * 0.5)
    else:
        if count <= 0:
            return []
        width = min(width, length / count * 0.5)
        p = np.asarray(pts)
        k = int(np.lexsort((p[:, 1], p[:, 0]))[0])
        d0 = line.project(Point(float(p[k, 0]), float(p[k, 1])))
        spacing = length / count
        centers = [(d0 + spacing * (i + 0.5)) % length for i in range(count)]
    out = []
    for c in centers:
        a, b = c - width / 2, c + width / 2
        # Över ringens start: dela i två bitar
        if a < 0:
            out += [(0.0, b), (length + a, length)]
        elif b > length:
            out += [(a, length), (0.0, b - length)]
        else:
            out.append((a, b))
    out.sort()
    merged = []
    for a, b in out:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def tab_bodies(pts: np.ndarray, intervals, r: float, tab_top: float) -> list:
    """Flikarnas kropp i XY: banans bit över fliken, bred som fräsen. Det är
    materialet som ska stå kvar upp till ``tab_top``."""
    if not intervals:
        return []
    from shapely.ops import substring
    line = LineString(pts)
    out = []
    for a, b in intervals:
        piece = substring(line, max(a, 0.0), min(b, line.length))
        if not piece.is_empty:
            out.append((piece.buffer(max(r, 0.05), cap_style="flat"), float(tab_top)))
    return out


def protect_tabs(toolpaths: list[Toolpath]) -> None:
    """Låt 3D-banorna (och mellanrummen i en restprofil) gå över hållflikarna i profilerna.

    3D grov/fin fräser runt modellen ända ner till dess botten, och har
    modellen samma djup som profilen tog 3D-fräsen bort materialet där
    flikarna skulle stå innan (eller efter) profilen kom dit: delen satt inte
    fast. Nu höjs 3D-banan till flikens ovansida där fräsen annars skulle
    skära i en flik. Flikarna bryts loss och putsas som vanligt efteråt."""
    zones = [(z, getattr(tp.operation, "face", 1)) for tp in toolpaths
             if tp.operation.kind == PROFILE for z in getattr(tp, "tab_zones", [])]
    if not zones:
        return
    for tp in toolpaths:
        rest = tp.operation.kind == PROFILE and float(getattr(tp.operation, "rest_diameter",
                                                                0.0) or 0.0) > 0
        if (tp.operation.kind not in OPS_3D and not rest) or not tp.moves \
                or getattr(tp, "side", None):
            continue
        face = getattr(tp.operation, "face", 1)
        r = tp.tool.diameter / 2 + 0.2
        mine = [((poly.buffer(r), top)) for (poly, top), f in zones if f == face]
        if not mine:
            continue
        lift_over(tp, mine)


def lift_over(tp: Toolpath, zones) -> bool:
    """Höj banan till ``top`` där fräsen är inom någon av ``zones`` = [(yta, top)].
    Ytan ska redan vara utökad med fräsens radie. Returnerar True om något ändrades."""
    from shapely import contains_xy
    mine = zones
    if not mine or not tp.moves:
        return False
    lowest = min(top for _, top in mine)
    out = [tp.moves[0]]
    changed = False
    for m in tp.moves[1:]:
        a = out[-1]
        if min(a.z, m.z) >= lowest - 1e-6:
            out.append(m)
            continue
        # Dela långa rörelser så att höjningen följer flikens kant
        n = max(1, int(math.ceil(math.hypot(m.x - a.x, m.y - a.y) / 0.25)))
        t = np.linspace(0.0, 1.0, n + 1)[1:]
        xs, ys, zs = a.x + (m.x - a.x) * t, a.y + (m.y - a.y) * t, a.z + (m.z - a.z) * t
        zz = zs.copy()
        for poly, top in mine:
            inside = contains_xy(poly, xs, ys)
            zz = np.where(inside, np.maximum(zz, top), zz)
        if np.allclose(zz, zs):
            out.append(m)
            continue
        changed = True
        for x, y, z in zip(xs, ys, zz):
            out.append(Move(m.kind, float(x), float(y), float(z), m.f))
    if changed:
        tp.moves = out
    return changed


def note_gap_passes(toolpaths: list[Toolpath]) -> None:
    """Ta bort varningen om nära delar från en profil när en senare profil med
    "Restmaterial efter" just den fräsen (en mindre fräs, samma former) fräser
    mellanrummen. Då blir inget material kvar och varningen stämmer inte längre."""
    for k, tp in enumerate(toolpaths):
        op = tp.operation
        if op.kind != PROFILE or getattr(op, "rest_diameter", 0.0):
            continue
        dia = tp.tool.cutting_diameter()
        covered = any(
            t.operation.kind == PROFILE and t.moves
            and abs(float(getattr(t.operation, "rest_diameter", 0.0) or 0.0) - dia) < 1e-6
            and getattr(t.operation, "face", 1) == getattr(op, "face", 1)
            and set(op.shape_ids) <= set(t.operation.shape_ids)
            for t in toolpaths[k + 1:])
        if covered:
            tp.warnings[:] = [w for w in tp.warnings if "närmare varandra" not in w]


def tab_centers_xy(pts: np.ndarray, intervals) -> list[tuple[float, float]]:
    """Mitten på varje flik som (x, y) (en flik över startpunkten räknas en gång)."""
    from shapely.geometry import LineString
    line = LineString(pts)
    L = line.length
    iv = list(intervals)
    if len(iv) >= 2 and iv[0][0] <= 1e-9 and iv[-1][1] >= L - 1e-9:
        a, b = iv[-1][0], iv[0][1] + L
        iv = iv[1:-1] + [(a, b)]
    out = []
    for a, b in iv:
        q = line.interpolate(((a + b) / 2) % L)
        out.append((float(q.x), float(q.y)))
    return out


def _same_ring(p, q, tol: float = 0.05) -> bool:
    """Är två slutna ringar (nästan) samma kurva?"""
    try:
        P, Q = Polygon(p), Polygon(q)
        if not (P.is_valid and Q.is_valid):
            P, Q = P.buffer(0), Q.buffer(0)
        if abs(P.area - Q.area) > max(0.01 * P.area, 0.5):
            return False
        return P.exterior.hausdorff_distance(Q.exterior) <= tol
    except Exception:
        return False


def tab_z(dist: float, z: float, intervals, tab_top: float) -> float:
    """Höjd vid avståndet `dist` längs ringen: över en flik lyfts verktyget till
    flikens topp. Flikarna har sneda sidor (45°), så att fräsen glider upp och
    ner i stället för att hacka rakt upp och rakt ner."""
    h = -1e9
    for a, b in intervals:
        if a <= dist <= b:
            return max(z, tab_top)
        out = (a - dist) if dist < a else (dist - b)
        h = max(h, tab_top - out)
    return max(z, h)


def insert_breaks(ring: np.ndarray, dists) -> np.ndarray:
    """Lägg in punkter på ringen vid de angivna avstånden från starten."""
    seg = np.hypot(*np.diff(ring, axis=0).T)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    extra = [d for d in dists if 0 < d < cum[-1]]
    if not extra:
        return ring
    d_all = np.unique(np.concatenate([cum, extra]))
    return np.c_[np.interp(d_all, cum, ring[:, 0]), np.interp(d_all, cum, ring[:, 1])]


def tab_breaks(intervals, depth_below_tab: float, n: int = 4) -> list[float]:
    """Brytpunkter för flikarna inklusive de sneda sidorna."""
    out = []
    s = max(depth_below_tab, 0.0)
    for a, b in intervals:
        for k in range(n + 1):
            out += [a - s * k / n, b + s * k / n]
    return out


def ring_with_tabs(ring: np.ndarray, z: float, tab_top: float,
                   intervals: list[tuple[float, float]]) -> list[tuple[float, float, float]]:
    """Gör om en ring till 3D-punkter där verktyget lyfts över hållflikarna."""
    if not intervals or z >= tab_top:
        return [(p[0], p[1], z) for p in ring]
    r2 = insert_breaks(ring, tab_breaks(intervals, tab_top - z, 1))
    seg = np.hypot(*np.diff(r2, axis=0).T)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    return [(float(x), float(y), tab_z(float(d), z, intervals, tab_top))
            for (x, y), d in zip(r2, cum)]


# ---------------------------------------------------------------------- bearbetningar

def _settings(op: Operation, tool: Tool):
    feed = op.feed or tool.feed
    plunge = op.plunge or tool.plunge
    stepdown = op.stepdown or tool.stepdown
    stepover = op.stepover_distance(tool, tool.cutting_diameter())
    rpm = op.rpm or tool.rpm
    return feed, plunge, stepdown, stepover, rpm


def generate(op: Operation, tool: Tool, drawing: Drawing | None, project: Project,
             model=None, start=None) -> Toolpath:
    """Beräkna en bearbetning. `model` är STL-trianglarna (krävs för 3D).

    ``start`` = (x, y) där fräsen står när bearbetningen börjar (där förra
    bearbetningen slutade, se ``chain_start``). Utan den: nollpunkten."""
    if op.kind in OPS_3D:
        from .toolpath3d import generate_3d
        return generate_3d(op, tool, model, project)
    feed, plunge, stepdown, stepover, rpm = _settings(op, tool)
    tp = Toolpath(op, tool, rpm)
    if drawing is None:
        tp.warnings.append("Ingen ritning öppnad.")
        return tp
    shapes = [drawing.shapes[i] for i in op.shape_ids if 0 <= i < len(drawing.shapes)]
    if not shapes:
        tp.warnings.append("Inga former valda.")
        return tp
    if getattr(op, "face", 1) == 2:
        # Sida 2: materialet är vänt, så formerna speglas
        shapes = [mirror_shape(s, project) for s in shapes]
        if not project.two_sided:
            tp.warnings.append("Sida 2 kräver att tvåsidig fräsning är påslagen.")
    b = PathBuilder(project.machine, feed, plunge)
    b.bounds = (0.0, 0.0, project.stock.width, project.stock.height)
    if start is not None:
        b.x, b.y = float(start[0]), float(start[1])
    from .clamps import keepout
    b.keepout = keepout(project, tool=tool, depth=getattr(op, "depth", None))
    if op.kind == PROFILE:
        _profile(op, tool, shapes, b, stepdown, tp)
    elif op.kind == POCKET:
        _pocket(op, tool, shapes, b, stepdown, stepover, tp)
    elif op.kind == DRILL:
        _drill(op, tool, shapes, b, tp, stepdown, stepover)
    elif op.kind == VCARVE:
        from .strategies import vcarve
        vcarve(op, tool, shapes, b, stepdown, tp)
    elif op.kind == CHAMFER:
        _chamfer(op, tool, shapes, b, stepdown, tp)
    elif op.kind == ISOLATE:
        _isolate(op, tool, shapes, b, tp)
    elif op.kind == CLEAR_COPPER:
        _clear_copper(op, tool, shapes, b, stepdown, stepover, tp)
    b.retract(full=True)
    tp.moves = b.moves
    if op.start_depth >= op.depth - 1e-9 and op.start_depth > 0 and \
            not any(m.kind != RAPID for m in tp.moves):
        tp.warnings.append(f"Startdjupet ({op.start_depth:g} mm) är lika djupt som eller djupare "
                           f"än djupet ({op.depth:g} mm): inget fräses.")
    if op.depth > project.stock.thickness + 0.5:
        tp.warnings.append(f"Djupet {op.depth:g} mm är mer än 0,5 mm djupare än materialet "
                           f"({project.stock.thickness:g} mm). Fräsen går ner i offerskivan.")
    return tp


def _profile(op, tool, shapes, b: PathBuilder, stepdown, tp):
    r = tool.cutting_diameter() / 2 + op.allowance
    levels = depth_levels(op.start_depth, op.depth, stepdown)
    tab_top = -op.depth + op.tab_height
    # Minsta former först, så att hål fräses innan delen skärs loss
    def area(s):
        p = shape_polygon(s)
        return p.area if p is not None else 0.0
    paths: list = []
    from .edges import corner_reliefs, insert_reliefs
    relief = getattr(op, "corner_relief", "off") or "off"
    n_relief = 0
    n_nolead = 0
    # Automatisk bågradie: halva fräsens diameter (större bågar gör onödigt stora hack
    # i spillet). Mycket tunna fräsar får hela diametern, annars blir bågen för liten.
    d_cut = tool.cutting_diameter()
    lead_r = getattr(op, "lead_radius", 0.0) or max(d_cut / 2, min(d_cut, 0.5))
    # Former som ligger inuti en annan vald form (hål) fräses först, sedan resten.
    # Inom varje grupp tas närmaste form härnäst, så att förflyttningarna blir korta.
    polys = [shape_polygon(s) if s.closed else None for s in shapes]
    part_polys = [q for q in polys if q is not None]
    inner = []
    for i, p in enumerate(polys):
        rp = p.representative_point() if p is not None else None
        inner.append(rp is not None and any(
            j != i and q is not None and q.area > p.area and q.contains(rp)
            for j, q in enumerate(polys)))
    ordered = order_nearest([s for s, k in zip(shapes, inner) if k], (b.x, b.y)) 
    n_inner = len(ordered)
    last = ordered[-1].points[0] if ordered else (b.x, b.y)
    ordered += order_nearest([s for s, k in zip(shapes, inner) if not k], tuple(last))
    # Utsida på en del med hål: hålen (former inuti en annan vald form, udda
    # antal nivåer in) fräses på sin insida. Förr fräste profilen utanför hålet,
    # rakt in i delen. Delar som ligger närmare varandra än fräsens diameter
    # fräses ut tillsammans (runt båda), annars skar fräsen i grannen.
    sel_polys = [shape_polygon(s) if (s.closed and op.side != ON) else None for s in ordered]
    nest = []
    for i, p in enumerate(sel_polys):
        rp = p.representative_point() if p is not None else None
        nest.append(0 if rp is None else sum(
            1 for j, q in enumerate(sel_polys)
            if j != i and q is not None and q.area > p.area + 1e-9 and q.contains(rp)))
    eff_side = [INSIDE if (op.side == OUTSIDE and n % 2) else op.side for n in nest]
    merged_into = list(range(len(ordered)))
    if op.side == OUTSIDE:
        def root(k):
            while merged_into[k] != k:
                k = merged_into[k]
            return k
        outs = [i for i, p in enumerate(sel_polys) if p is not None and eff_side[i] == OUTSIDE]
        for a_i, i in enumerate(outs):
            for j in outs[a_i + 1:]:
                if nest[i] == nest[j] and sel_polys[i].distance(sel_polys[j]) < 2 * r - 1e-3 \
                        and not sel_polys[i].intersects(sel_polys[j]):
                    ri, rj = root(i), root(j)
                    if ri != rj:
                        merged_into[max(ri, rj)] = min(ri, rj)
        merged_into = [root(k) for k in range(len(ordered))]
        n_merged = sum(1 for k in range(len(ordered)) if merged_into[k] != k)
        if n_merged:
            n_parts = n_merged + len({merged_into[k] for k in range(len(ordered))
                                      if merged_into[k] != k})
            tp.warnings.append(
                f"{n_parts} delar ligger närmare varandra än fräsens diameter "
                f"({tool.cutting_diameter():g} mm) och fräses ut tillsammans: mellanrummet "
                "mellan dem blir kvar. Fräs det med en mindre fräs (knappen nedan) eller "
                "flytta isär delarna.")
    for si, s in enumerate(ordered):
        grp = 0 if si < n_inner else 1
        if merged_into[si] != si:
            continue                        # fräses ut tillsammans med en granne
        side = eff_side[si]
        if op.side == ON or not s.closed:
            if op.side != ON and not s.closed:
                tp.warnings.append("Öppen form fräses på linjen (kan inte ha utsida/insida).")
            pts = s.points
            if s.closed:
                # Medfräsning på linjen = medurs, som en utsida
                if Polygon(pts).exterior.is_ccw != (not op.climb):
                    pts = pts[::-1]
                # Sluten form: se till att sista punkten = första. Annars tappades ett
                # hörn (en rektangel blev en triangel vid fasning/gravering på linjen).
                if not np.allclose(pts[0], pts[-1]):
                    pts = np.vstack([pts, pts[:1]])
            paths.append((pts, s.closed, None, grp))
            continue
        poly = sel_polys[si]
        if poly is None:
            continue
        members = [sel_polys[k] for k in range(len(ordered)) if merged_into[k] == si]
        if len(members) > 1:
            poly = unary_union(members)
        off = poly.buffer(r if side == OUTSIDE else -r, join_style="round", quad_segs=16)
        polys = polygons_of(off)
        if not polys:
            tp.warnings.append("En form är för liten för verktyget och hoppas över.")
            continue
        reliefs = corner_reliefs(poly, r, relief, cut_inside=(side == INSIDE)) \
            if relief != "off" else []
        for p in polys:
            # Sammanslagna delar kan stänga in ett mellanrum: fräs runt det också
            for hole in (p.interiors if len(members) > 1 else ()):
                hp = ring_coords(hole)
                if hole.is_ccw != op.climb:
                    hp = hp[::-1]
                paths.append((hp, True, None, grp))
            ring = p.exterior
            # Medfräsning med medurs spindel: utsida medurs, insida moturs
            want_ccw = (side == INSIDE) == op.climb
            pts = ring_coords(ring)
            if ring.is_ccw != want_ccw:
                pts = pts[::-1]
            if reliefs:
                pts, used = insert_reliefs(pts, reliefs, max(0.02, 0.002 * r))
                n_relief += used
            # Det som bågarna för in- och utkörning måste hålla sig ifrån/inom
            if side == OUTSIDE:
                # Bågen får inte heller skära i grannarna (andra delar i samma profil)
                near = [q for q in part_polys if q is not poly and not q.contains(poly)
                        and q.distance(poly) < 2 * (r + lead_r)]
                guard = (True, unary_union([poly] + near) if near else poly, p)
            else:
                guard = (False, poly, p)
            paths.append((pts, True, guard, grp))

    # Samma kurva två gånger (t.ex. STL-konturen och kanten på en plan yta): fräs
    # den bara en gång. Annars tar den andra varvet bort flikarna.
    uniq = []
    for item in paths:
        pts, closed = item[0], item[1]
        if closed and any(c and _same_ring(pts, q) for q, c, *_ in uniq):
            continue
        uniq.append(item)
    rest_d = float(getattr(op, "rest_diameter", 0.0) or 0.0)
    if rest_d > 0 and op.side != ON:
        if rest_d <= tool.cutting_diameter() + 1e-6:
            tp.warnings.append(f"Restmaterial efter Ø{rest_d:g} mm: fräsen i den här "
                               "profilen måste vara mindre. Hela profilen fräses.")
        else:
            _profile_rest(op, tool, sel_polys, [q[0] for q in uniq if q[1]], b, levels, tp,
                          r, rest_d)
            return
    # Kortaste ordning med de verkliga in- och utgångspunkterna (hål först)
    paths = order_paths([q for q in uniq if q[3] == 0], (b.x, b.y), len(levels))
    paths = [q[:3] for q in paths + order_paths([q for q in uniq if q[3] == 1],
                                                 _exit_point(paths[-1], len(levels))
                                                 if paths else (b.x, b.y), len(levels))]
    if relief != "off" and op.side != ON and not n_relief:
        tp.warnings.append("Hörnfrigång: inga innerhörn hittades (bara rundade eller trubbiga hörn).")
    tab_reach = max(6.0, 2 * tool.cutting_diameter())
    # Skaftfrigång: går profilen djupare än skärlängden och skaftet är tjockare
    # än skäret, fräses spåret bredare upptill på spillsidan så att skaftet får
    # plats. Förr gned skaftet mot båda väggarna i det smala spåret.
    from .toolpath3d import shank_relief
    relief_sh = shank_relief(tool, op.depth) if op.side != ON else 0.0
    clear_depth = op.depth - tool.flute_len() + 0.3
    if has_tabs(op):
        clear_depth = min(clear_depth, op.depth - op.tab_height)
    n_clear = n_noclear = 0
    for pts, closed, guard in paths:
        if closed and relief_sh > 0 and guard is not None and clear_depth > op.start_depth:
            ok = _shank_clearance(op, b, pts, guard, part_polys, r, relief_sh, clear_depth, stepdown)
            n_clear += ok
            n_noclear += not ok
        if closed:
            pts = start_at_nearest(pts, b.x, b.y)
            tw = op.tab_width + tool.cutting_diameter()
            tab_pos = getattr(op, "tab_positions", None) or ()
            tabs = ring_tab_intervals(pts, tab_count(op, pts), tw, tab_pos, tab_reach) \
                if has_tabs(op) else []
            if getattr(op, "lead_in", False) and guard is not None:
                from .edges import lead_arcs, lead_guards
                waste, fits = lead_guards(guard[0], guard[1], guard[2], r, b.bounds,
                                          tool.cutting_diameter() / 2)
                lead = lead_arcs(pts, lead_r, waste, fits, b.x, b.y,
                                 avoid=tab_centers_xy(pts, tabs),
                                 avoid_r=tw / 2 + lead_r + 0.5)
                if lead is not None:
                    ring_l, arc_in, arc_out = lead
                    tabs = ring_tab_intervals(ring_l, tab_count(op, ring_l), tw, tab_pos,
                                              tab_reach) if has_tabs(op) else []
                    tp.tabs_xy += tab_centers_xy(ring_l, tabs)
                    tp.tab_zones += tab_bodies(ring_l, tabs, r, tab_top)
                    _profile_lead(op, b, ring_l, arc_in, arc_out, levels, tab_top, tabs)
                    b.retract()
                    continue
                n_nolead += 1
            length = float(np.sum(np.hypot(*np.diff(pts, axis=0).T)))
            tp.tabs_xy += tab_centers_xy(pts, tabs)
            tp.tab_zones += tab_bodies(pts, tabs, r, tab_top)
            b.rapid_xy(*pts[0])
            cleared = -op.start_depth
            bottom = levels[-1] if levels else -op.depth
            if op.ramp and length > 1.0:
                # Sammanhängande ramp: fräsen skruvar sig ner varv för varv (ingen
                # extra plan runda på varje nivå) och kör ett plant varv på botten.
                # Flikarna läggs in som brytpunkter, så att rampen aldrig skär i dem.
                from .strategies import ramp_along
                ring_r = insert_breaks(pts, tab_breaks(tabs, tab_top - bottom))

                def tab_fn(dist, zz):
                    return tab_z(dist, zz, tabs, tab_top) if tabs else zz
                b.plunge(cleared, cleared)
                # Rampen tar bara början av varje varv, resten går plant. På botten
                # behöver då bara rampens bit köras igen (förr ett helt varv).
                clean = 0.0
                for z in levels:
                    used = ramp_along(b, ring_r, cleared, z, op.ramp_angle, tab_fn, partial=True)
                    clean = math.inf if used is None else max(clean, used)
                    cleared = z
                bottom_pts = ring_with_tabs(pts, bottom, tab_top, tabs)
                if clean < length - 1e-6:
                    seg = np.hypot(*np.diff(np.asarray(bottom_pts)[:, :2], axis=0).T)
                    cum = np.concatenate([[0.0], np.cumsum(seg)])
                    k = int(np.searchsorted(cum, clean))
                    bottom_pts = bottom_pts[:k + 1]
                for x, y, zz in bottom_pts[1:]:
                    b.feed_to(x, y, zz)
            else:
                for z in levels:
                    pts3 = ring_with_tabs(pts, z, tab_top, tabs)
                    b.plunge(pts3[0][2], cleared)
                    for x, y, zz in pts3[1:]:
                        b.feed_to(x, y, zz)
                    cleared = z
        else:
            # Öppen linje: fräs fram och tillbaka för varje djup
            b.rapid_xy(*pts[0])
            cleared = -op.start_depth
            forward = True
            for z in levels:
                seq = pts if forward else pts[::-1]
                b.plunge(z, cleared)
                for x, y in seq[1:]:
                    b.feed_to(x, y, z)
                cleared = z
                forward = not forward
        b.retract()
    if n_clear or n_noclear:
        fl, extra = tool.flute_len(), op.depth - tool.flute_len()
        if n_clear:
            tp.warnings.append(
                f"Djupet {op.depth:g} mm är större än skärlängden {fl:g} mm, och skaftet "
                f"({tool.shank_d():g} mm) är tjockare än skäret. Spåret fräses därför bredare de "
                f"översta {clear_depth:.1f} mm på spillsidan, så att skaftet inte gnider där. "
                f"Mot delens egen kant gnider skaftet ändå de översta {extra:.1f} mm. Välj en "
                f"fräs med minst {math.ceil(op.depth)} mm skärlängd för profilen.")
        else:
            tp.warnings.append(
                f"Djupet {op.depth:g} mm är större än skärlängden {fl:g} mm. Skaftet "
                f"({tool.shank_d():g} mm) är tjockare än skäret och kommer att gnida mot väggarna.")
        if n_noclear:
            tp.warnings.append(f"Skaftfrigång: på {n_noclear} kontur(er) fick det bredare spåret "
                               "inte plats (för nära en annan del eller för litet hål).")
        tp.shank_noted = True
    if n_nolead:
        tp.warnings.append(f"Mjuk in- och utkörning fick inte plats på {n_nolead} kontur(er): "
                           "där går fräsen ner som vanligt.")


def parts_area(polys) -> object | None:
    """Delarnas material: de slutna formerna fyllda med jämn-udda-regeln, så
    att en form inuti en annan blir ett hål (och en ö i hålet blir material)."""
    out = None
    for q in polys:
        if q is None or q.is_empty:
            continue
        out = q if out is None else out.symmetric_difference(q)
    return out


def narrowest_gap(polys, limit: float) -> float | None:
    """Minsta avstånd mellan två delar som ligger närmare än ``limit`` mm (och inte
    överlappar). None = inga så nära delar. Används för att föreslå en mindre fräs."""
    polys = [q for q in polys if q is not None and not q.is_empty]
    best = None
    for i, a in enumerate(polys):
        for q in polys[i + 1:]:
            if a.intersects(q):
                continue
            d = a.distance(q)
            if d < limit - 1e-3 and (best is None or d < best):
                best = d
    return best


def _profile_rest(op, tool, sel_polys, rings, b: PathBuilder, levels, tp, r, rest_d):
    """Profil som bara fräser det ett större verktyg (Ø ``rest_d``) inte kom åt:
    mellanrummen mellan delar som låg närmare varandra än den stora fräsen,
    och hål som den stora fräsen inte kom in i. Den mindre fräsen följer varje dels kontur, men bara
    där det finns material kvar. Med hållflikar får varje bit en flik i mitten,
    så att delarna hänger kvar i grannen tills de bryts loss."""
    from .strategies import cheaper_than_lift, rest_pieces
    parts = parts_area(sel_polys)
    if parts is None or not rings:
        tp.warnings.append("Restmaterial: inga slutna former att fräsa runt.")
        return
    big_r = rest_d / 2 + op.allowance
    x0, y0, x1, y1 = parts.bounds
    pad = 4 * big_r + 2 * r + 2.0
    from shapely.geometry import box as _box
    free = _box(x0 - pad, y0 - pad, x1 + pad, y1 + pad).difference(parts)
    # Bara mellanrum: restytor som rör minst två delar, eller hål som den stora
    # fräsen inte kom in i alls. Innerhörnen i en och samma del lämnas (de tar
    # lång tid med en liten fräs och behövs inte för att få loss delarna).
    comps = polygons_of(parts)
    corner = Point(x0 - pad, y0 - pad)
    holes = [q for q in polygons_of(free) if q.distance(corner) > 1e-6
             and q.buffer(-big_r).is_empty]

    def keep(q):
        if sum(1 for c in comps if c.distance(q) < 0.05) >= 2:
            return True
        return any(h.intersects(q) for h in holes)
    pieces = rest_pieces(free, big_r, r, rings, keep)
    if not pieces:
        tp.warnings.append(f"Fräsen Ø{rest_d:g} mm kom åt allt – inga mellanrum att fräsa.")
        return
    tabs_on = has_tabs(op)
    tab_top = -op.depth + op.tab_height
    tw = op.tab_width + tool.cutting_diameter()
    # Spåret som den stora fräsen redan har rensat. Fräsen får gå genom det på
    # djupet från ett mellanrum till nästa i stället för att lyfta (det skär inget),
    # och varje bit börjar och slutar en bit ute i det.
    groove = free.buffer(-big_r).boundary.buffer(rest_d / 2 + 0.01)
    done = []
    for i in tour([p[0] for p in pieces], (b.x, b.y)):
        piece = pieces[i]
        seg = np.hypot(*np.diff(piece, axis=0).T)
        length = float(seg.sum())
        linked = False
        if done:
            link = LineString([(b.x, b.y), tuple(piece[0])])
            safe = groove.union(unary_union(done))
            if link.length < 1e-6 or (cheaper_than_lift(link.length, b.z, b.z, b)
                                      and safe.contains(link.buffer(r - 0.02))
                                      and not link.buffer(r - 0.02).intersects(parts)):
                b.feed_to(float(piece[0][0]), float(piece[0][1]), b.z)
                linked = True
        tabs = []
        if tabs_on and length > 0:
            mid = length / 2
            tabs = [(max(0.0, mid - tw / 2), min(length, mid + tw / 2))]
            tp.tabs_xy += tab_centers_xy(piece, tabs)
            tp.tab_zones += tab_bodies(piece, tabs, r, tab_top)
        cleared = -op.start_depth
        for li, z in enumerate(levels):
            pts3 = ring_with_tabs(piece, z, tab_top, tabs)
            closed = math.dist(piece[0], piece[-1]) < 1e-6
            if li == 0 and linked:
                pass                          # kom hit genom spåret
            elif li > 0 and closed:
                pass                          # står redan i början
            elif li > 0 and cheaper_than_lift(length, b.z, b.z, b):
                # Tillbaka i spåret som just fräses (skär inget) i stället för att lyfta
                for x, y, zz in ring_with_tabs(piece, cleared, tab_top, tabs)[-2::-1]:
                    b.feed_to(x, y, zz)
            else:
                b.rapid_xy(*piece[0])
            if b.z < pts3[0][2] - 1e-6:
                b.feed_to(b.x, b.y, pts3[0][2])   # upp i spåret till första nivån
            else:
                b.plunge(pts3[0][2], cleared)
            for x, y, zz in pts3[1:]:
                b.feed_to(x, y, zz)
            cleared = z
        done.append(LineString(piece).buffer(r))
    b.retract()


def _shank_clearance(op, b: PathBuilder, pts, guard, part_polys, r, relief, depth, stepdown) -> bool:
    """Fräs ett extra varv ``relief`` mm längre ut på spillsidan, ner till
    ``depth``, så att skaftet får plats i spåret. False = fick inte plats."""
    outside, keep, p = guard
    off = p.buffer(relief if outside else -relief, join_style="round", quad_segs=16)
    rings = [q for q in polygons_of(off) if q.length > 1e-3]
    if not rings:
        return False
    swept = unary_union([LineString(q.exterior.coords).buffer(r, quad_segs=8) for q in rings])
    if outside:
        if swept.intersects(keep):
            return False
    else:
        if not keep.buffer(1e-3).contains(swept):
            return False
        if any(q.area < keep.area - 1e-6 and keep.contains(q) and swept.intersects(q)
               for q in part_polys):
            return False
    ccw = LinearRingCCW(pts)
    levels = depth_levels(op.start_depth, depth, stepdown)
    for q in rings:
        ring = ring_coords(q.exterior)
        if q.exterior.is_ccw != ccw:
            ring = ring[::-1]
        ring = start_at_nearest(ring, b.x, b.y)
        b.rapid_xy(*ring[0])
        cleared = -op.start_depth
        for z in levels:
            if op.ramp and len(ring) > 2:
                from .strategies import ramp_along
                b.plunge(cleared, cleared)
                ramp_along(b, ring, cleared, z, op.ramp_angle)
            else:
                b.plunge(z, cleared)
            for x, y in ring[1:]:
                b.feed_to(float(x), float(y), z)
            cleared = z
        b.retract()
    return True


def LinearRingCCW(pts) -> bool:
    """Går punkterna moturs (positiv area)?"""
    a = np.asarray(pts, float)[:, :2]
    x, y = a[:, 0], a[:, 1]
    return float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y)) > 0


def _profile_lead(op, b: PathBuilder, ring, arc_in, arc_out, levels, tab_top, tabs):
    """Profil med mjuk in- och utkörning: för varje djup går fräsen ner ute i
    spillet, glider in i en båge, fräser varvet och glider ut i en båge.

    Med rampning går nedgången längs bågen in (och resten rakt ner där, om
    bågen är för kort för vinkeln). Väggen fräses alltid på full nivå hela
    varvet: inget märke där fräsen gick ner, inget snett ramp-spår kvar."""
    seg = np.hypot(*np.diff(arc_in, axis=0).T)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    arc_len = float(cum[-1])
    cleared = -op.start_depth
    for z in levels:
        b.rapid_xy(*arc_in[0])
        z0 = z
        if op.ramp and arc_len > 0:
            z0 = min(cleared, z + arc_len * math.tan(math.radians(max(op.ramp_angle, 0.5))))
        b.plunge(z0, cleared)
        for (x, y), d in zip(arc_in[1:], cum[1:]):
            b.feed_to(float(x), float(y), z0 + (z - z0) * d / arc_len)
        for x, y, zz in ring_with_tabs(ring, z, tab_top, tabs)[1:]:
            b.feed_to(x, y, zz)
        for x, y in arc_out[1:]:
            b.feed_to(float(x), float(y), z)
        cleared = z


def _pocket_rings(region, r: float, stepover: float) -> list[list[tuple[Polygon, list[np.ndarray]]]]:
    """Offset-ringar för en ficka, ordnade inifrån och ut för varje delområde."""
    rings_per_level = []
    k = 0
    while True:
        off = region.buffer(-(r + k * stepover), join_style="round", quad_segs=12)
        polys = polygons_of(off)
        if not polys:
            break
        if k:
            polys = polys + uncut_centres(region, r + (k - 1) * stepover, r, stepover, off)
        rings_per_level.append(polys)
        k += 1
        if k > 2000:
            break
    if k:
        last = uncut_centres(region, r + (k - 1) * stepover, r, stepover, None)
        if last:
            rings_per_level.append(last)
    return rings_per_level


def uncut_centres(region, d: float, r: float, stepover: float, inner) -> list[Polygon]:
    """Det som blir kvar i mitten med stort sidsteg (över halva fräsdiametern).

    En ring på avståndet ``d`` från kanten fräser in till ``d + r``. Finns ingen
    nästa ring där (``inner``, avståndet ``d + stepover``) står en smal ås kvar i
    mitten. Den fräses med ett extra varv längs åsens kant."""
    if stepover <= r + 1e-9:
        return []
    left = region.buffer(-(d + r), join_style="round", quad_segs=12)
    return [p for p in polygons_of(left)
            if p.area > 1e-4 and (inner is None or not p.intersects(inner))]


def _pocket(op, tool, shapes, b: PathBuilder, stepdown, stepover, tp):
    region = region_from_shapes(shapes)
    if region is None or region.is_empty:
        tp.warnings.append("Fickor kräver slutna former.")
        return
    if getattr(op, "overhang", False) and b.bounds is not None:
        region = overhang_region(region, b.bounds, tool.cutting_diameter() / 2 + op.allowance)
    keep = getattr(b, "keepout", None)
    if keep is not None and not keep.is_empty and region.intersects(keep):
        # Spännjärn: fräs inte där (fräsen håller avståndet till dem i sidled)
        left = region.difference(keep)
        if left.area < region.area - 1e-6:
            tp.warnings.append("Fickan når in till ett spännjärn: den delen fräses inte. "
                               "Flytta spännjärnet om allt ska fräsas.")
        region = left
        if region.is_empty:
            return
    _pocket_region(op, tool, region, b, stepdown, stepover, tp)


def overhang_region(region, bounds, r: float):
    """Planing: där området når materialets kant läggs en remsa utanför kanten
    till, så att fräsen går ut över kanten och inte lämnar en list kvar.
    Remsan läggs bara intill området (inte runt hela materialet)."""
    from shapely.geometry import box
    rect = box(*bounds)
    w = r + 0.3
    band = rect.buffer(w, join_style="mitre").difference(rect)
    touch = region.buffer(1e-3).intersection(rect.exterior)
    if touch.is_empty or touch.length < 0.05:
        return region
    near = band.intersection(touch.buffer(w + 1e-3, cap_style="square", join_style="mitre"))
    return region.union(near).buffer(0)


def _pocket_region(op, tool, region, b: PathBuilder, stepdown, stepover, tp):
    relief = getattr(op, "corner_relief", "off") or "off"
    if relief != "off" and (op.rest_diameter or getattr(op, "strategy", "offset") == "adaptive"):
        tp.warnings.append("Hörnfrigång görs bara med vanlig strategi (inte adaptiv eller "
                           "restmaterial). Lägg till en vanlig ficka eller en profil på insidan.")
        relief = "off"
    if getattr(op, "strategy", "offset") == "adaptive" and not op.rest_diameter:
        from .adaptive import adaptive_pocket
        d = tool.cutting_diameter()
        # Smal remsa i sidled (högst 20 % av diametern) men dubbelt skärdjup,
        # dock inte djupare än skärlängden
        step = max(0.05, min(stepover, 0.2 * d))
        deep = min(stepdown * 2, max(stepdown, tool.flute_len() * 0.8))
        # Smal remsa ger tunnare spån: matningen kan höjas (spånförtunning)
        ae = step / d
        thin = 1.0 / math.sqrt(max(1e-3, 1 - (1 - 2 * ae) ** 2)) if ae < 0.5 else 1.0
        # Med matning efter ingrepp (feedadapt) mäts det i stället längs banan
        if not (getattr(op, "adapt_feed", True) and getattr(b.m, "feed_adapt", True)):
            b.feed = b.feed * min(thin, 1.3)
        adaptive_pocket(op, tool, region, b, deep, step, tp)
        return
    r = tool.cutting_diameter() / 2 + op.allowance
    levels = depth_levels(op.start_depth, op.depth, stepdown)
    rings_per_level = _pocket_rings(region, r, stepover)
    if not rings_per_level:
        tp.warnings.append("Fickan är för liten för verktyget.")
        return
    first_area = rings_per_level[0]
    sign = 1.0 if op.climb else -1.0

    # Ordna ringarna inifrån och ut, ett delområde i taget (färre förflyttningar).
    # Delområdena tas i närmaste-granne-ordning och fräses klart på alla djup
    # innan nästa påbörjas (färre lyft och långa förflyttningar).
    areas: list[tuple[Polygon, list[np.ndarray]]] = []
    for outer in first_area:
        zone = outer.buffer(0.01)
        rings: list[np.ndarray] = []
        mine = [[p for p in polys if zone.contains(p)] for polys in rings_per_level]
        while mine and not mine[-1]:
            mine.pop()
        for p in nested_order(mine, (b.x, b.y)):
            p = orient(p, sign)
            rings.append(ring_coords(p.exterior))
            for hole in p.interiors:
                rings.append(ring_coords(hole))
        if rings:
            areas.append((outer, rings))
    if relief != "off":
        from .edges import corner_reliefs, insert_reliefs
        reliefs = corner_reliefs(region, r, relief, cut_inside=True)
        keep = getattr(b, "keepout", None)
        if keep is not None and not keep.is_empty:
            # Hörn som spännjärnen skapade ska inte få frigång in mot spännjärnet
            reliefs = [(P, C) for P, C in reliefs if keep.distance(Point(*C)) > r + 1e-3]
        n_relief = 0
        for _, rings in areas:
            for k, ring in enumerate(rings):
                rings[k], used = insert_reliefs(ring, reliefs, max(0.02, 0.002 * r))
                n_relief += used
        if not n_relief:
            tp.warnings.append("Hörnfrigång: inga innerhörn hittades (bara rundade eller "
                               "trubbiga hörn).")
    ordered = [r for _, rs in areas for r in rs]

    if op.rest_diameter and op.rest_diameter > tool.cutting_diameter():
        from .strategies import rest_pieces
        pieces = rest_pieces(region, op.rest_diameter / 2 + op.allowance, r, ordered)
        if not pieces:
            tp.warnings.append("Det större verktyget kom åt allt – inget restmaterial.")
            return
        # En bit i taget, klar på alla djup, i kortaste ordning. Förr togs alla
        # bitar för varje djup: fräsen åkte mellan hörnen en gång per djup.
        # Tillbaka till bitens början för nästa djup: mata baklänges i spåret som
        # just fräses (skär inget) om det går fortare än att lyfta och sänka.
        from .strategies import cheaper_than_lift
        for i in tour([p[0] for p in pieces], (b.x, b.y)):
            piece = pieces[i]
            seg = np.hypot(*np.diff(piece, axis=0).T)
            back = float(seg.sum())
            closed = math.dist(piece[0], piece[-1]) < 1e-6
            cleared = -op.start_depth
            for li, z in enumerate(levels):
                if li > 0 and closed:
                    pass                      # står redan i början
                elif li > 0 and cheaper_than_lift(back, b.z, b.z, b):
                    for x, y in piece[-2::-1]:
                        b.feed_to(x, y, b.z)
                else:
                    b.rapid_xy(*piece[0])
                b.plunge(z, cleared)
                for x, y in piece[1:]:
                    b.feed_to(x, y, z)
                cleared = z
            b.retract()
        return

    def go_down(ring, z_from, z):
        if op.ramp and len(ring) > 2 and z < z_from - 1e-6:
            from .strategies import ramp_along
            b.plunge(z_from, z_from)
            ramp_along(b, ring, z_from, z, op.ramp_angle)
        else:
            b.plunge(z, z_from)

    rest = list(areas)
    while rest:
        k = min(range(len(rest)), key=lambda i: float(np.min(np.hypot(
            rest[i][1][0][:, 0] - b.x, rest[i][1][0][:, 1] - b.y))))
        outer, rings = rest.pop(k)
        area_cut = outer.buffer(0.01)
        cleared = -op.start_depth
        for li, z in enumerate(levels):
            for i, ring in enumerate(rings):
                ring = start_at_nearest(ring, b.x, b.y)
                sx, sy = ring[0]
                link = LineString([(b.x, b.y), (sx, sy)])
                if i == 0 and li > 0 and area_cut.contains(link):
                    # Ny nivå: flytta på den redan urfrästa nivån och gå ner där
                    b.feed_to(sx, sy, b.z)
                    go_down(ring, cleared, z)
                elif i > 0 and b.z <= z + 1e-6 and area_cut.contains(link):
                    if link.length <= tool.cutting_diameter() * 1.5:
                        b.feed_to(sx, sy, z)          # kort förflyttning inne i fickan
                    else:
                        # Lyft lite över förra nivån (redan urfräst), flytta snabbt, gå ner igen
                        b._add(RAPID, b.x, b.y, cleared + b.m.clearance)
                        b._add(RAPID, sx, sy, b.z)
                        b.plunge(z, cleared)
                else:
                    b.rapid_xy(sx, sy)
                    go_down(ring, cleared, z)
                for x, y in ring[1:]:
                    b.feed_to(x, y, z)
            cleared = z
        b.retract()


def _drill(op, tool, shapes, b: PathBuilder, tp, stepdown=0.5, stepover=1.0):
    """Borra små hål rakt ner. Hål större än fräsen fräses med spiral (helix),
    och riktigt stora hål (mer än dubbla fräsdiametern) fräses som en ficka."""
    from .strategies import helix_hole
    points = []
    big = []
    small = []
    n_open = 0
    for s in shapes:
        if s.circle:
            cx, cy, cr = s.circle
            # Spiralen behöver minst 0,05 mm att gå runt i. Ett hål som är nästan
            # lika stort som fräsen borras rakt ner (förr hoppades det över helt).
            if cr * 2 > tool.diameter * 1.05 and cr - tool.diameter / 2 >= 0.05:
                big.append(s)
            else:
                points.append((cx, cy))
                if cr * 2 < tool.diameter * 0.95:
                    small.append(cr * 2)
        elif s.closed:
            x0, y0, x1, y1 = s.bounds()
            points.append(((x0 + x1) / 2, (y0 + y1) / 2))
        else:
            n_open += 1
    if n_open:
        tp.warnings.append(f"{n_open} öppna linjer borras inte: borrning kräver cirklar eller "
                           "slutna former.")
    if small:
        tp.warnings.append(f"{len(small)} hål är mindre än fräsen (minsta {min(small):g} mm): "
                           f"de blir {tool.diameter:g} mm. Välj en mindre fräs för dem.")
    # Små och stora hål i en gemensam kortaste ordning (förr alla små hål
    # först och sedan de stora, så fräsen åkte över materialet två gånger)
    bottom = -op.depth
    items = [("p", xy) for xy in points] + [("b", s) for s in big]
    reps = [it[1] if it[0] == "p" else it[1].circle[:2] for it in items]
    for i in (tour(reps, (b.x, b.y)) if items else []):
        kind, it = items[i]
        if kind == "p":
            x, y = it
            b.rapid_xy(x, y)
            cleared = -op.start_depth
            if op.peck and op.peck > 0:
                z = cleared
                while z > bottom + 1e-6:
                    z = max(z - op.peck, bottom)
                    b.plunge(z, cleared)
                    b._add(RAPID, x, y, -op.start_depth + b.m.clearance)  # lyft ut spånor
                    cleared = z
            else:
                b.plunge(bottom, cleared)
            b.retract()
            continue
        cx, cy, cr = it.circle
        if cr * 2 <= tool.diameter * 2:
            helix_hole(b, cx, cy, cr, tool.diameter / 2, -op.start_depth, bottom,
                       min(stepdown, tool.diameter * 0.3))
        else:
            _pocket(op, tool, [it], b, stepdown, stepover, tp)
            b.retract()


def _chamfer(op, tool, shapes, b: PathBuilder, stepdown, tp):
    """Fasa kanter med V-fräs: fräsen går på konturen så djupt att fasen får rätt bredd."""
    import copy
    from .strategies import chamfer_depth
    if tool.type != "vbit":
        tp.warnings.append("Fasning kräver en V-fräs.")
        return
    o = copy.copy(op)
    o.side = ON
    o.tabs = 0
    o.allowance = 0.0
    o.start_depth = 0.0
    o.depth = chamfer_depth(tool, op.chamfer_width)
    if tool.angle < 60:
        tp.warnings.append(f"Fasning med {tool.angle:g}° V-fräs blir brant och djup "
                           f"({o.depth:.1f} mm). En 90° V-fräs ger en vanlig 45°-fas.")
    _profile(o, tool, shapes, b, stepdown, tp)


def stepover_reference(op: Operation, tool: Tool) -> float:
    """Diametern som sidsteget i procent räknas på för bearbetningen.

    Isolering: spårets bredd på fräsdjupet. 3D: fräsens diameter.
    Övrigt (2D): skärdiametern (V-fräs: spetsen)."""
    if op.kind == ISOLATE:
        return isolation_width(tool, op.depth)
    if op.kind in OPS_3D:
        return tool.diameter
    return tool.cutting_diameter()


def isolation_width(tool: Tool, depth: float) -> float:
    """Hur brett spår fräsen gör på djupet ``depth`` (V-fräs: bredare ju djupare)."""
    if tool.type == VBIT:
        half = math.radians(max(tool.angle, 1.0) / 2)
        return min(tool.diameter, tool.tip + 2 * max(depth, 0.0) * math.tan(half))
    return tool.diameter


def copper_region(shapes: list[Shape]):
    """Kopparytan: former med samma grupp är en yta med hål (från Gerber),
    övriga slås ihop med jämn-udda-regeln."""
    groups: dict[int, list[Shape]] = {}
    loose = []
    for s in shapes:
        if s.group is not None and s.closed:
            groups.setdefault(s.group, []).append(s)
        else:
            loose.append(s)
    polys = []
    for g in groups.values():
        rings = [s.points for s in g if len(s.points) >= 4]
        if not rings:
            continue
        p = Polygon(rings[0], rings[1:])
        polys.append(p if p.is_valid else p.buffer(0))
    reg = region_from_shapes(loose) if loose else None
    if reg is not None:
        polys.append(reg)
    return unary_union(polys) if polys else None


def _clear_copper(op, tool, shapes, b: PathBuilder, stepdown, stepover, tp):
    """Rensa koppar: fräs bort all koppar som inte hör till ledarna, som en ficka
    av kortet minus kopparytorna. Fräsens kant håller avståndet ``op.allowance``
    till kopparen; närmast ledarna tar isoleringen (finskäret) resten.
    Formerna är kopparytorna och (om den finns) kortets kontur."""
    edge = [s for s in shapes if s.layer.startswith("Kontur")]
    copper_shapes = [s for s in shapes if not s.layer.startswith("Kontur")]
    copper = copper_region(copper_shapes) if copper_shapes else None
    if copper is None or copper.is_empty:
        tp.warnings.append("Rensa koppar kräver kopparytor (slutna former).")
        return
    board = region_from_shapes([s for s in edge if not s.layer.endswith("(urtag)")]) \
        if edge else None
    if board is None or board.is_empty:
        x0, y0, x1, y1 = b.bounds
        board = Polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
    else:
        # Utanför konturen skärs allt bort ändå: låt fräsen gå ut över kanten så
        # att kopparen ända ut till kanten försvinner
        board = board.buffer(tool.cutting_diameter() / 2 + 0.05, quad_segs=8)
    keep = max(op.allowance, 0.0)
    region = board.difference(copper.buffer(keep, quad_segs=12))
    if region.is_empty:
        tp.warnings.append("Ingen koppar att rensa.")
        return
    from dataclasses import replace
    # Kopparen är tunn: ett enda djup räcker, och ingen extra marginal (den är
    # redan inräknad i ytan)
    pop = replace(op, allowance=0.0, start_depth=0.0, rest_diameter=0.0, strategy="offset")
    before = len(b.moves)
    _pocket_region(pop, tool, region, b, max(stepdown, op.depth), stepover, tp)
    if len(b.moves) == before:
        tp.warnings[:] = [w for w in tp.warnings if "för liten" not in w]
        tp.warnings.append("Fräsen är för stor för ytorna mellan kopparen: ta en mindre fräs.")


def _isolate(op, tool, shapes, b: PathBuilder, tp):
    """Isoleringsfräsning för kretskort: fräsen går runt kopparen på ett litet djup
    så att ledarna skiljs från resten. Första varvet tangerar kopparen, nästa varv
    ligger ett sidsteg längre ut (bredare isolering, lättare att löda)."""
    copper = copper_region(shapes)
    if copper is None or copper.is_empty:
        tp.warnings.append("Isolering kräver kopparytor (slutna former).")
        return
    z = -op.depth
    w = isolation_width(tool, op.depth)
    if w <= 0.01:
        tp.warnings.append("Fräsen är för smal på det djupet: öka djupet.")
        return
    step = max(0.02, op.stepover_distance(tool, w, default=0.5))
    n = max(1, int(op.passes or 1))
    stock = Polygon([(0, 0), (b.m.work_x * 10, 0), (b.m.work_x * 10, b.m.work_y * 10),
                     (0, b.m.work_y * 10)])
    if b.bounds is not None:
        x0, y0, x1, y1 = b.bounds
        stock = Polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
    # Kopparbitar som ligger närmare varandra än fräsbredden växer ihop när de
    # förskjuts: där går ingen fräs emellan, så de blir inte isolerade (kortslutning)
    n_copper = len(polygons_of(copper))
    n_merged = len(polygons_of(copper.buffer(w / 2 - 1e-3, quad_segs=8)))
    if n_merged < n_copper:
        tp.warnings.append(
            f"{n_copper - n_merged} kopparbitar ligger närmare en annan än fräsens bredd "
            f"({w:.2f} mm på {op.depth:g} mm djup) och isoleras inte från den. Ta en "
            "smalare fräs, gå grundare eller öka avståndet i kretskortet.")
    sign = 1.0 if op.climb else -1.0
    rings_all = []
    for k in range(n):
        off = copper.buffer(w / 2 + k * step, quad_segs=16)
        for p in polygons_of(off):
            p = orient(p, -sign)   # utanför kopparen: medfräsning åt andra hållet
            for ring in [p.exterior, *p.interiors]:
                line = LineString(ring.coords).intersection(stock)
                for piece in (getattr(line, "geoms", None) or [line]):
                    if piece.is_empty or piece.length < 0.05:
                        continue
                    rings_all.append(np.asarray(piece.coords))
    if not rings_all:
        tp.warnings.append("Ingen isolering ryms inom materialet.")
        return
    from .strategies import cheaper_than_lift
    # Närmaste varv härnäst, räknat till närmaste punkt på varvet (där fräsen går
    # in), inte till varvets första punkt. Ligger nästa varv nära (t.ex. nästa
    # varv runt samma kopparbit) och vägen dit inte kommer närmare kopparen än
    # fräsens halva bredd, matas fräsen dit på djupet i stället för att lyfta:
    # den tar då bara bort koppar som ändå inte hör till någon ledare.
    keep_off = copper.buffer(w / 2 - 0.01, quad_segs=8)
    items = [(r, True) if np.allclose(r[0], r[-1]) else (r, False) for r in rings_all]
    # Öppna bitar (kapade vid materialets kant) vänds inte: medfräsningen behålls
    left = [items[i] for i in tour([tuple(r[0]) for r, _ in items], (b.x, b.y))]
    while left:
        cur = (b.x, b.y)
        k = min(range(len(left)), key=lambda i: float(np.min(np.hypot(
            left[i][0][:, 0] - cur[0], left[i][0][:, 1] - cur[1]))) if left[i][1]
            else math.dist(left[i][0][0], cur))
        r, closed = left.pop(k)
        if closed:
            r = start_at_nearest(r, b.x, b.y)
        sx, sy = float(r[0][0]), float(r[0][1])
        dist = math.hypot(sx - b.x, sy - b.y)
        if b.z <= z + 1e-6 and dist <= 3 * w and \
                not LineString([(b.x, b.y), (sx, sy)]).intersects(keep_off) and \
                cheaper_than_lift(dist, b.z, b.z, b):
            b.feed_to(sx, sy, z)
        else:
            b.retract()
            b.rapid_xy(sx, sy)
            b.plunge(z, 0.0)
        for x, y in r[1:]:
            b.feed_to(float(x), float(y), z)
    b.retract()


def mirror_xy(x, y, project: Project):
    """Var en punkt hamnar när materialet vänds enligt projektets vändaxel."""
    if project.flip_axis == "x":
        return x, project.stock.height - y
    return project.stock.width - x, y


def display_toolpath(tp: Toolpath, project: Project, flip_z: bool = False) -> Toolpath:
    """Banor för sida 2 speglade tillbaka, så att de syns där de hamnar på delen.

    Med flip_z ritas de dessutom från undersidan (för 3D-vyn).
    """
    if getattr(tp.operation, "face", 1) != 2:
        return tp
    import copy
    out = copy.copy(tp)
    t = project.stock.thickness
    mv = []
    for m in tp.moves:
        x, y = mirror_xy(m.x, m.y, project)
        mv.append(Move(m.kind, x, y, (-t - m.z) if flip_z else m.z, m.f))
    out.moves = mv
    zones = getattr(tp, "tab_zones", None)
    if zones:
        import shapely

        def _mir(c):
            c = np.array(c, float)
            if project.flip_axis == "x":
                c[:, 1] = project.stock.height - c[:, 1]
            else:
                c[:, 0] = project.stock.width - c[:, 0]
            return c
        out.tab_zones = [(shapely.transform(poly, _mir), z) for poly, z in zones]
    return out


def mirror_shape(s: Shape, project: Project) -> Shape:
    import copy
    m = copy.copy(s)
    pts = np.array(s.points, float).copy()
    if project.flip_axis == "x":
        pts[:, 1] = project.stock.height - pts[:, 1]
    else:
        pts[:, 0] = project.stock.width - pts[:, 0]
    m.points = pts
    if s.circle:
        cx, cy = mirror_xy(s.circle[0], s.circle[1], project)
        m.circle = (cx, cy, s.circle[2])
    return m


def dowel_positions(project: Project) -> list[tuple[float, float]]:
    """Två styrhål som byter plats med varandra när materialet vänds.

    Vänd höger-vänster: hålen sitter vid vänster och höger kant på mitten.
    Vänd upp-ner: hålen sitter vid nedre och övre kant på mitten.
    """
    w, h, m = project.stock.width, project.stock.height, project.dowel_margin
    if project.flip_axis == "x":
        return [(w / 2, m), (w / 2, h - m)]
    return [(m, h / 2), (w - m, h / 2)]


def two_sided_fit(bounds, project: Project, edge: float = 5.0) -> tuple[float, float]:
    """Materialets längd (X) och bredd (Y) för tvåsidig fräsning av det som
    ligger inom ``bounds`` (x0, y0, x1, y1).

    Där styrhålen sitter (vänster/höger kant vid vändning höger-vänster,
    nedre/övre kant vid upp-ner) behövs en kant på hålets avstånd + halva
    diametern + 3 mm (fräsens radie och lite luft). På de andra två kanterna
    räcker ``edge`` mm. Avrundas uppåt till hela mm."""
    x0, y0, x1, y1 = bounds
    hole = project.dowel_margin + project.dowel_d / 2 + 3.0
    ex, ey = (edge, hole) if project.flip_axis == "x" else (hole, edge)
    return float(math.ceil(x1 - x0 + 2 * ex - 1e-9)), float(math.ceil(y1 - y0 + 2 * ey - 1e-9))


def dowel_toolpath(project: Project, library, drawing: Drawing | None = None) -> Toolpath | None:
    """Styrhål för tvåsidig fräsning: borras först, rakt igenom och ner i offerskivan."""
    if not project.two_sided:
        return None
    from .tools import FLAT
    face1 = [o for o in project.operations if o.enabled and getattr(o, "face", 1) == 1]
    # Helst en fräs som ändå används på sida 1 (inget extra verktygsbyte), den största,
    # men inte en tunn borr (kretskort): då blir spiralen lång och borren går av
    used = [library.get(o.tool_id) for o in face1]
    used = [t for t in used if t is not None and t.type == FLAT
            and 1.0 - 1e-6 <= t.diameter <= project.dowel_d + 1e-6]
    tool = max(used, key=lambda t: t.diameter) if used else None
    if tool is None:
        flats = [t for t in library.tools if t.type == FLAT and t.diameter <= project.dowel_d + 1e-6]
        if not flats:
            return None
        tool = max(flats, key=lambda t: t.diameter)
    op = Operation(DRILL, tool.id, name="Styrhål (tvåsidig)",
                   depth=project.stock.thickness + project.dowel_extra, peck=0)
    src = next((o for o in face1 if o.tool_id == tool.id), None)
    feed, plunge, stepdown, stepover, rpm = _settings(src or op, tool)
    tp = Toolpath(op, tool, rpm)
    b = PathBuilder(project.machine, feed, plunge)
    b.bounds = (0.0, 0.0, project.stock.width, project.stock.height)
    r = project.dowel_d / 2
    shapes = []
    for cx, cy in dowel_positions(project):
        a = np.linspace(0, 2 * math.pi, 65)
        shapes.append(Shape(np.c_[cx + r * np.cos(a), cy + r * np.sin(a)], True, circle=(cx, cy, r)))
    _drill(op, tool, shapes, b, tp, min(stepdown, tool.diameter * 0.3), stepover)
    b.retract(full=True)
    tp.moves = b.moves
    if drawing is not None:
        holes = unary_union([Point(x, y).buffer(r + tool.diameter / 2 + 0.5)
                             for x, y in dowel_positions(project)])
        for s in drawing.shapes:
            geo = shape_polygon(s) or (LineString(s.points) if len(s.points) > 1 else None)
            if geo is not None and geo.intersects(holes):
                tp.warnings.append("Styrhålen ligger i ritningen. Gör materialet större eller "
                                   "ändra avståndet från kanten.")
                break
    return tp


def chain_start(previous: list[Toolpath], op: Operation, tool: Tool):
    """Var fräsen står när ``op`` börjar: där förra bearbetningen med samma fräs
    och på samma sida slutade (då börjar ``op`` med det närmaste i stället för
    det som ligger närmast nollpunkten). Annars None (verktygsbyte eller vändning:
    då börjar den från nollpunkten som förut). Bara 2D-bearbetningar."""
    if op.kind in OPS_3D or not previous:
        return None
    last = previous[-1]
    if getattr(last, "dowel", False) or last.tool.id != tool.id or not last.moves or \
            getattr(last.operation, "face", 1) != getattr(op, "face", 1):
        return None
    m = last.moves[-1]
    return (m.x, m.y)


def generate_all(project: Project, drawing: Drawing, library, model=None) -> list[Toolpath]:
    from . import clamps
    result = []
    dw = dowel_toolpath(project, library, drawing)
    if dw is not None:
        clamps.check(dw, project)
        result.append(dw)
    pl = project.model_placement
    if getattr(pl, "rotary", False) and model is not None:
        return result + _generate_rotary(project, drawing, library, model)
    for op in project.operations:
        if not op.enabled:
            continue
        tool = library.get(op.tool_id)
        if tool is None:
            continue
        tp = generate(op, tool, drawing, project, model,
                      start=chain_start([t for t in result if t is not dw], op, tool))
        check_tool_reach(tp, library)
        clamps.check(tp, project)
        result.append(tp)
    protect_tabs(result)
    note_gap_passes(result)
    from .holderclear import clear_all
    clear_all([t for t in result if t is not dw], project, drawing, model)
    from .feedadapt import adapt_feeds
    adapt_feeds(result, project)
    return result


def _generate_rotary(project: Project, drawing, library, model) -> list[Toolpath]:
    """Runt om (3+1): alla 3D-bearbetningar görs för varje sida, med modellen
    vriden ett kvarts varv per sida. 2D-bearbetningar görs bara på första sidan.
    Banorna får ``side`` = 1, 2, … i den ordning sidorna fräses."""
    import copy
    from dataclasses import replace
    from .holderclear import Stockmap, clear_one, is_deep, part_area
    from .model3d import rotary_sides, side_stock
    pl = project.model_placement
    s = project.stock
    out = []
    for n, k in enumerate(rotary_sides(pl), 1):
        pk = copy.copy(project)
        pk.model_placement = replace(pl, side=k)
        pk.stock = side_stock(s, pl, k)      # rektangulär stång: Y och Z byter plats
        first = len(out)
        for op in project.operations:
            if not op.enabled or (op.kind not in OPS_3D and n > 1):
                continue
            tool = library.get(op.tool_id)
            if tool is None:
                continue
            if op.kind in OPS_3D:
                op2 = copy.copy(op)
                op2.depth = min(op.depth, pk.stock.thickness / 2 + pl.overlap)
                op2.boundary = "model"          # stångens ändar får sitta kvar
                tp = generate(op2, tool, drawing, pk, model)
                tp.operation = op
            else:
                tp = generate(op, tool, drawing, project, model)
                _keep_pins(tp, project, model)
            tp.side = n
            check_tool_reach(tp)
            out.append(tp)
        # Stångens ändar fräses ner där spännhylsan annars skulle ta i dem
        mine = [t for t in out[first:] if t.moves]
        if any(is_deep(t) for t in mine):
            sm, area = Stockmap(pk.stock), part_area(pk, None, model, rotary=True)
            for t in mine:
                clear_one(t, t.operation, sm, pk, area)
    from .feedadapt import adapt_feeds
    adapt_feeds(out, project)
    from .model3d import place
    P0 = place(model, replace(pl, side=0), s).reshape(-1, 3)
    my = float(P0[:, 1].max() - P0[:, 1].min())
    mz = float(P0[:, 2].max() - P0[:, 2].min())
    if out and (my > s.height + 1e-3 or mz > s.thickness + 1e-3):
        out[0].warnings.append(f"Modellen är {my:.1f} × {mz:.1f} mm i tvärsnitt (Y × Z) men "
                               f"stången bara {s.height:g} × {s.thickness:g} mm. Ta en grövre "
                               "stång eller skala ner modellen.")
    mx = float(P0[:, 0].max() - P0[:, 0].min())
    if out and max(my, mz) > mx + 1e-3:
        out[0].warnings.append(f"Modellen är bara {mx:.1f} mm lång längs stången men "
                               f"{max(my, mz):.1f} mm på tvären, så hållarna i stångens ändar "
                               "hamnar på dess sidor. Tryck Längsta sidan längs stången under "
                               "Runt om (eller vrid den med X, Y och Z).")
    if P0[:, 0].min() < 1 or P0[:, 0].max() > s.width - 1:
        if out:
            out[0].warnings.append(f"Modellen är {P0[:, 0].max() - P0[:, 0].min():.1f} mm lång "
                                   f"men stången bara {s.width:g} mm (X): inget blir kvar i "
                                   "ändarna som håller delen. Gör stången längre.")
    return out


def _keep_pins(tp: Toolpath, project: Project, model) -> None:
    """Runt om: en 2D-bearbetning (t.ex. en profil runt figuren) får inte skära
    av hållpinnarna. Förr skar profilen runt modellens kontur rakt igenom båda
    pinnarna, figuren lossnade och föll bort i simuleringen. Nu lyfts banan
    till pinnens ovansida där den korsar en pinne, som över en hållflik."""
    from .model3d import pin_zones
    r = tp.tool.diameter / 2 + 0.2
    zones = [(box.buffer(r), top) for box, top in pin_zones(model, project)]
    if lift_over(tp, zones):
        tp.warnings.append("Runt om: banan lyfts över hållpinnarna, så att figuren sitter "
                           "kvar i stångens ändar. Behövs profilen? 3D-banorna fräser redan "
                           "fram figuren runt om.")


def check_tool_reach(tp: Toolpath, library=None) -> None:
    """Varna om banan går djupare än fräsens skärlängd eller utstick.
    ``library``: nämn en fräs i biblioteket som når hela djupet."""
    n0 = len(tp.warnings)
    _check_tool_reach(tp)
    if library is None or (len(tp.warnings) == n0 and not tp.shank_noted):
        return
    from .tools import reach, reaching_tool, FLAT
    cuts = [m.z for m in tp.moves if m.kind != RAPID]
    if not cuts:
        return
    deepest = -min(cuts)
    types = (tp.tool.type,) if tp.tool.type != FLAT else (FLAT,)
    alt = reaching_tool(getattr(library, "tools", []), None, deepest, types)
    if alt is not None and alt.id != tp.tool.id:
        tp.warnings.append(f"I verktygsbiblioteket når {alt.name} ({reach(alt):g} mm skär) hela "
                           f"djupet: välj den i bearbetningen.")


def holder_is_clear(tp: Toolpath) -> None:
    """Banan är kontrollerad mot materialet och spännhylsan går fri: ta bort
    varningen om att utsticket är för kort (skaftet kan fortfarande gnida)."""
    n = len(tp.warnings)
    tp.warnings[:] = [w for w in tp.warnings if not ("är för stort för" in w and "spännhylsan" in w)]
    if len(tp.warnings) < n:
        _check_tool_reach(tp, holder=False)


def _check_tool_reach(tp: Toolpath, holder: bool = True) -> None:
    t = tp.tool
    cuts = [m.z for m in tp.moves if m.kind != RAPID]
    if not cuts:
        return
    deepest = -min(cuts)
    if deepest <= 0:
        return
    fl, so = t.flute_len(), t.stickout_len()
    if holder and deepest > so - 1:
        tp.warnings.append(f"Djupet {deepest:.1f} mm är för stort för {t.name}: spännhylsan "
                           f"kommer ner i materialet (utstick {so:g} mm). Dra ut fräsen mer "
                           "eller fräs grundare.")
    elif deepest > fl + 0.01 and tp.shank_noted:
        pass                            # profilen har redan förklarat (skaftfrigång)
    elif deepest > fl + 0.01:
        if t.shank_d() > t.diameter + 0.01 or t.type == VBIT:
            tp.warnings.append(f"Djupet {deepest:.1f} mm är större än skärlängden {fl:g} mm. "
                               f"Skaftet ({t.shank_d():g} mm) är tjockare än skäret och kommer "
                               "att gnida mot väggarna.")
        else:
            tp.warnings.append(f"Djupet {deepest:.1f} mm är större än skärlängden {fl:g} mm: "
                               "skaftet gnider mot väggarna och spånen kommer inte ut.")
