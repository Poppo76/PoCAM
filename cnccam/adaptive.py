"""Adaptiv rensning: grovfräsning av fickor med jämn belastning på fräsen.

Vanlig fickfräsning går i ringar inifrån och ut. Första spåret fräses då med
hela fräsens bredd, och i inre hörn tar fräsen plötsligt mycket mer material.
Adaptiv rensning gör i stället så här:

1. Fräsen går ner i en spiral (helix) mitt i fickan.
2. Det urfrästa området växer sedan utåt med högst ``stepover`` mm i taget.
   Fräsen följer bara "fronten" (kanten mot orört material), så den tar aldrig
   mer än en smal remsa i sidled, även i hörn.
3. Delar som inte gick att nå från starten får en egen spiral.
4. Sist ett varv längs väggarna.

Eftersom fräsen bara tar en smal remsa kan den gå djupare per varv (upp till
skärlängden) utan att bli överbelastad. Det skonar en 3018 och fräsen.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import polylabel, unary_union

from .toolpath import RAPID, PathBuilder, Toolpath, depth_levels, polygons_of, ring_coords, \
    start_at_nearest


@dataclass
class Zone:
    """En startpunkt med spiral och fronterna som växer ut från den."""
    cx: float
    cy: float
    helix_r: float                               # spiralens radius (verktygets centrum)
    passes: list = field(default_factory=list)   # [(urfräst område innan, [banor])]
    sequence: list = field(default_factory=list)  # [(bana, säker zon, urfräst innan)]


def _lines(geom) -> list[np.ndarray]:
    if geom.is_empty:
        return []
    parts = getattr(geom, "geoms", [geom])
    out = []
    for g in parts:
        if isinstance(g, LineString) and g.length > 1e-3:
            out.append(np.asarray(g.coords)[:, :2])
    return out


def _grow(area: Polygon, seed_area, step: float, sign: float, wall, max_iter: int = 3000):
    """Låt det urfrästa området växa inom ``area``. Returnerar (passes, slutområde)."""
    cleared = seed_area
    passes = []
    for _ in range(max_iter):
        grown = cleared.buffer(step, quad_segs=8).intersection(area)
        keep = [p for p in polygons_of(grown) if p.intersects(cleared)]
        if not keep:
            break
        new = unary_union(keep).simplify(0.005)
        if new.area - cleared.area < step * step * 0.3:
            break
        paths = []
        for p in polygons_of(new):
            p = orient(p, sign)
            for ring in [p.exterior, *p.interiors]:
                front = LineString(ring.coords).simplify(0.01).difference(wall)
                paths += [q for q in _lines(front) if len(q) >= 2
                          and np.sum(np.hypot(*np.diff(q, axis=0).T)) > 0.05]
        passes.append((cleared, paths))
        cleared = new.buffer(0)
    return passes, cleared


def _sequence(zone: Zone, step: float) -> list:
    """Ordna fronterna så att fräsen följer en gren i taget.

    En bit av fronten får fräsas när bitarna närmast innanför den är klara.
    Bland dem som får fräsas tas den vars ände ligger närmast; den får köras
    baklänges om det sparar en förflyttning (vid så liten ingrepp spelar med-
    eller motfräsning liten roll).
    """
    pieces = []
    prev: list[int] = []
    for k, (cleared, paths) in enumerate(zone.passes):
        safe = cleared.buffer(step * 1.1)
        cur = []
        for path in paths:
            line = LineString(path)
            deps = [i for i in prev if pieces[i][1].distance(line) < step * 1.6]
            cur.append(len(pieces))
            pieces.append((path, line, deps, safe, cleared))
        prev = cur
    done = [False] * len(pieces)
    seq = []
    pos = np.array([zone.cx + zone.helix_r, zone.cy])
    left = len(pieces)
    while left:
        best, best_d, rev = None, math.inf, False
        for i, pc in enumerate(pieces):
            if done[i] or not all(done[j] for j in pc[2]):
                continue
            p = pc[0]
            d0 = math.hypot(*(p[0] - pos))
            d1 = math.hypot(*(p[-1] - pos))
            if d0 < best_d:
                best, best_d, rev = i, d0, False
            if d1 < best_d:
                best, best_d, rev = i, d1, True
            if best_d < 1e-6:
                break
        if best is None:      # ska inte hända, men fastna aldrig
            best = done.index(False)
        done[best] = True
        left -= 1
        path, _, _, safe, cleared = pieces[best]
        if rev:
            path = path[::-1]
        seq.append((path, safe, cleared))
        pos = path[-1]
    return seq


def step_hint(w: float) -> float:
    return 2 * w


def _longest_paths(edges, min_len: float, w_max: float) -> list[np.ndarray]:
    """Dela upp Voronoi-grafen i långa sammanhängande linjer (längsta vägen först)."""
    from collections import defaultdict
    key = lambda p: (round(p[0], 6), round(p[1], 6))
    adj = defaultdict(dict)
    for e in edges:
        c = list(e.coords)
        for p, q in zip(c, c[1:]):
            a, b = key(p), key(q)
            if a != b:
                d = math.dist(a, b)
                adj[a][b] = d
                adj[b][a] = d

    def farthest(src, nodes):
        dist = {src: 0.0}
        prev = {src: None}
        stack = [src]
        while stack:                         # grafen är i stort sett ett träd
            u = stack.pop()
            for v, w in adj[u].items():
                if v not in dist:
                    dist[v] = dist[u] + w
                    prev[v] = u
                    stack.append(v)
        far = max(dist, key=dist.get)
        return far, dist[far], prev

    out = []
    while adj:
        start = next(iter(adj))
        a, _, _ = farthest(start, None)
        b, length, prev = farthest(a, None)
        path = []
        v = b
        while v is not None:
            path.append(v)
            v = prev[v]
        comp = list(prev)
        if length >= min_len or not out:
            out.append(np.asarray(LineString(path).simplify(max(0.02, 0.3 * w_max)).coords))
        # ta bort vägens kanter och isolerade noder; resten (grenar) prövas igen
        for p, q in zip(path, path[1:]):
            adj[p].pop(q, None)
            adj[q].pop(p, None)
        for n in comp:
            if n in adj and not adj[n]:
                del adj[n]
    return out


def spine(poly: Polygon) -> list[np.ndarray]:
    """Ungefärlig mittlinje (mediala axeln) för en smal yta, via Voronoi."""
    import shapely
    from shapely.ops import linemerge
    w_max = poly.exterior.distance(polylabel(poly, tolerance=0.02))
    seg = max(0.03, min(0.3, w_max * 0.5))
    pts = shapely.get_coordinates(shapely.segmentize(poly.boundary, seg))
    if len(pts) < 4:
        return []
    edges = shapely.voronoi_polygons(shapely.multipoints(pts), only_edges=True)
    keep = []
    bnd = poly.boundary
    for e in getattr(edges, "geoms", [edges]):
        if e.length < 1e-9 or not poly.contains(e):
            continue
        a, b = e.coords[0], e.coords[-1]
        # Grenar ut mot hörnen kommer nära kanten: ta bort dem
        if min(bnd.distance(Point(a)), bnd.distance(Point(b))) < 0.3 * w_max:
            continue
        keep.append(e)
    if not keep:
        c = poly.centroid
        return [np.array([[c.x, c.y], [c.x, c.y]])]
    return _longest_paths(keep, max(step_hint(w_max), 0.3), w_max)



def trochoid_path(line: np.ndarray, poly: Polygon, step: float, sign: float) -> np.ndarray:
    """Trokoid längs en mittlinje: cirklar som flyttar sig ``step`` mm per varv."""
    ls = LineString(line)
    L = ls.length
    bnd = poly.boundary
    out = []
    u = 0.0
    theta = 0.0
    ds = 0.25                                   # mm mellan punkterna längs cirkeln
    while True:
        c = ls.interpolate(min(u, L))
        rho = max(0.0, bnd.distance(c) * 0.95)
        out.append((c.x + rho * math.cos(sign * theta), c.y + rho * math.sin(sign * theta)))
        if u >= L and theta >= 2 * math.pi * (L / step + 1):
            break
        dtheta = ds / max(rho, 0.05) if rho > 0.02 else 2 * math.pi
        dtheta = min(dtheta, math.pi / 6)
        theta += dtheta
        u = min(L, theta / (2 * math.pi) * step)
        if rho <= 0.02 and u >= L:
            c = ls.interpolate(L)
            out.append((c.x, c.y))
            break
        if len(out) > 200000:
            break
    return np.array(out)


def trochoid_zones(thin: Polygon, area: Polygon, tool_r: float, step: float, sign: float,
                   cleared) -> list[Zone]:
    zones = []
    for line in spine(thin):
        # Börja i den ände som ligger närmast det som redan är urfräst
        if cleared is not None and not cleared.is_empty:
            if cleared.distance(Point(line[-1])) < cleared.distance(Point(line[0])):
                line = line[::-1]
        p = trochoid_path(line, thin.buffer(0.01), step, sign)
        if len(p) < 2:
            continue
        r_start = area.boundary.distance(Point(line[0]))
        helix_r = min(tool_r * 0.8, r_start * 0.9)
        if helix_r < 0.05:
            helix_r = 0.0
        z = Zone(float(line[0][0]), float(line[0][1]), helix_r)
        start_area = Point(line[0]).buffer(max(helix_r, 0.01))
        z.sequence = [(p, thin.buffer(step), start_area)]
        zones.append(z)
    return zones


def plan_adaptive(region, tool_r: float, step: float, climb: bool = True) -> list[tuple[Polygon, list[Zone]]]:
    """Planera adaptiv rensning. Returnerar [(område för verktygets centrum, zoner)]."""
    sign = 1.0 if climb else -1.0
    allowed = region.buffer(-tool_r, join_style="round", quad_segs=12)
    result = []
    for area in polygons_of(allowed):
        if area.area < 1e-4:
            continue
        wall = area.boundary.buffer(0.02)
        zones: list[Zone] = []
        # Smala kanaler (spår smalare än ca 1,5 × fräsdiametern) fräses trokoidalt:
        # små cirklar som flyttar sig framåt längs kanalens mittlinje. Resten växer
        # ut från en spiral som förut.
        wt = tool_r * 0.5
        wide = area.buffer(-wt, quad_segs=8).buffer(wt, quad_segs=8).intersection(area)
        wide_parts = [q for q in polygons_of(wide) if q.area > step * step]
        thin = area.difference(unary_union(wide_parts).buffer(0.02)) if wide_parts else area
        todo = list(wide_parts)
        cleared_all = None
        while todo and len(zones) < 200:
            part = todo.pop(0)
            part = part.intersection(area) if not part.within(area) else part
            if part.is_empty or part.area < 1e-4:
                continue
            part = max(polygons_of(part), key=lambda q: q.area)
            seed = polylabel(part, tolerance=0.05)
            r_in = part.exterior.distance(seed)
            for h in part.interiors:
                r_in = min(r_in, LineString(h.coords).distance(seed))
            helix_r = min(tool_r * 0.8, r_in * 0.9)
            if helix_r < 0.05:
                helix_r = 0.0
            seed_area = seed.buffer(max(helix_r, 0.01), quad_segs=16).intersection(part)
            z = Zone(seed.x, seed.y, helix_r)
            z.passes, cleared = _grow(part, seed_area, step, sign, wall)
            cleared = cleared.union(seed_area)
            z.sequence = _sequence(z, step)
            zones.append(z)
            cleared_all = cleared if cleared_all is None else cleared_all.union(cleared)
            if not todo:
                # Delar som inte nåddes från startpunkten får en egen spiral. Det som
                # ligger närmare väggen än fräsradien tas av sista varvet längs väggen.
                left = area.difference(cleared_all.buffer(tool_r * 0.9))
                left = left.difference(area.boundary.buffer(tool_r * 0.9))
                todo = []
                for p in polygons_of(left):
                    if p.area < step * step:
                        continue
                    # Smala delar tas trokoidalt nedan
                    if thin is not None and p.buffer(-0.05).within(thin.buffer(0.05)):
                        continue
                    grow_part = [q for q in polygons_of(wide.difference(cleared_all))
                                 if q.intersects(p) and q.area > step * step]
                    todo += grow_part[:1]
        # Trokoidala zoner i de smala kanalerna
        start_from = cleared_all
        for t in polygons_of(thin):
            if t.area < step * step * 0.5:
                continue
            for z in trochoid_zones(t, area, tool_r, step, sign, start_from):
                zones.append(z)
        result.append((area, zones))
    return result


def adaptive_pocket(op, tool, region, b: PathBuilder, stepdown: float, step: float, tp: Toolpath):
    """Bygg rörelserna för adaptiv rensning, ett område i taget och klart på alla djup."""
    r = tool.cutting_diameter() / 2 + op.allowance
    plan = plan_adaptive(region, r, step, op.climb)
    if not plan:
        tp.warnings.append("Fickan är för liten för verktyget.")
        return
    levels = depth_levels(op.start_depth, op.depth, stepdown)
    sign = 1.0 if op.climb else -1.0
    from .toolpath import tour
    reps = [(z[1][0].cx, z[1][0].cy) if z[1] else tuple(z[0].representative_point().coords[0])
            for z in plan]
    for k in tour(reps, (b.x, b.y)):
        area, zones = plan[k]
        walls = [ring_coords(ring) for p in [orient(area, sign)] for ring in [p.exterior, *p.interiors]]
        inside = area.buffer(0.01)
        cleared_z = -op.start_depth
        for z in levels:
            for zone in zones:
                _helix_down(b, zone, cleared_z, z, min(stepdown, tool.diameter * 0.3), inside, sign)
                for path, safe, cleared in zone.sequence:
                    _link(b, path[0], z, cleared_z, safe, cleared, step, inside)
                    for x, y in path[1:]:
                        b.feed_to(float(x), float(y), z)
            # Ett varv längs väggarna (tar bort det sista och ger rena väggar)
            for ring in walls:
                ring = start_at_nearest(ring, b.x, b.y)
                _link(b, ring[0], z, cleared_z, inside, inside, step, inside)
                for x, y in ring[1:]:
                    b.feed_to(float(x), float(y), z)
            cleared_z = z
        b.retract()


def _link(b: PathBuilder, target, z, cleared_z, safe, cleared, step, area=None):
    """Ta sig till nästa bana på nivån z utan att gå genom orört material.

    ``area`` är området för fräsens centrum (helt urfräst på förra nivån). Bara
    inom det får fräsen flytta strax över förra nivån; annars (t.ex. tvärs över
    en ö eller runt ett inre hörn) lyfts den till lyfthöjden ovanför materialet.
    """
    tx, ty = float(target[0]), float(target[1])
    d = math.hypot(tx - b.x, ty - b.y)
    if d < 1e-6:
        return
    if abs(b.z - z) < 1e-6 and (d <= step * 1.5 or safe.contains(LineString([(b.x, b.y), (tx, ty)]))):
        b.feed_to(tx, ty, z)
        return
    p = Point(tx, ty)
    if cleared.contains(p) or cleared.is_empty:
        entry = (tx, ty)
    else:
        from shapely.ops import nearest_points
        q = nearest_points(cleared, p)[0]
        entry = (q.x, q.y)
    low_ok = (cleared_z >= -1e-6 or area is None or math.hypot(entry[0] - b.x, entry[1] - b.y) < 1e-6
              or area.contains(LineString([(b.x, b.y), entry])))
    if low_ok:
        # Lyft strax över den redan frästa nivån, flytta, gå ner på urfräst yta
        lift = cleared_z + b.m.clearance
        if b.z < lift:
            b._add(RAPID, b.x, b.y, lift)
        b._add(RAPID, entry[0], entry[1], b.z)
    else:
        b.rapid_xy(*entry)
    b.plunge(z, cleared_z)
    b.feed_to(tx, ty, z)


def _helix_down(b: PathBuilder, zone: Zone, z_from: float, z_to: float, pitch: float, inside,
                sign: float = 1.0):
    """Gå ner till z_to i en spiral runt zonens startpunkt."""
    cx, cy, rh = zone.cx, zone.cy, zone.helix_r
    start = (cx + rh, cy)
    if math.hypot(start[0] - b.x, start[1] - b.y) > 1e-6:
        if inside.contains(LineString([(b.x, b.y), start])):
            # Inom området: lyft strax över förra nivån och flytta dit
            lift = z_from + b.m.clearance
            if b.z < lift:
                b._add(RAPID, b.x, b.y, lift)
            b._add(RAPID, start[0], start[1], b.z)
        else:
            b.rapid_xy(*start)
    b.plunge(z_from, z_from)
    if rh <= 0:
        b.plunge(z_to, z_from)
        return
    n = max(24, int(2 * math.pi * rh / 0.3))
    angles = sign * np.linspace(0, 2 * math.pi, n + 1)[1:]
    z = z_from
    pitch = max(pitch, 0.05)
    while z > z_to + 1e-6:
        z_next = max(z - pitch, z_to)
        for k, a in enumerate(angles, 1):
            b.feed_to(cx + rh * math.cos(a), cy + rh * math.sin(a), z + (z_next - z) * k / n)
        z = z_next
    for a in angles:      # ett varv på botten
        b.feed_to(cx + rh * math.cos(a), cy + rh * math.sin(a), z_to)
