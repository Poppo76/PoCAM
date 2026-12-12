"""Fler fräsningsstrategier: rampad nedgång, spiralborrning, V-carve,
fasning och restmaterial.

Alla funktioner bygger rörelser med samma PathBuilder som profil och ficka.
"""
from __future__ import annotations

import math

import numpy as np
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from .geometry import Shape
from .tools import Tool, VBIT
from .toolpath import (PathBuilder, Toolpath, RAPID, depth_levels, polygons_of, region_from_shapes,
                       ring_coords, start_at_nearest, shape_polygon)


# ---------------------------------------------------------------------- rampad nedgång

def ramp_along(b: PathBuilder, ring: np.ndarray, z_from: float, z_to: float, angle_deg: float,
               tab_fn=None, partial: bool = False):
    """Se nedan. Med ``partial`` (och en ring som är längre än rampen) går
    fräsen ner längs rampens längd och fortsätter sedan plant på z_to resten
    av varvet. Returnerar då rampens längd: bara den biten behöver köras en
    gång till på botten (förr ett helt extra varv). Annars None."""
    drop = z_from - z_to
    if partial and drop > 1e-6:
        need = drop / math.tan(math.radians(max(angle_deg, 0.5)))
        seg = np.hypot(*np.diff(ring, axis=0).T)
        if need < float(seg.sum()) - 1e-6:
            from .toolpath import insert_breaks
            # Tät punkter längs rampen när den går över flikar: max(ramp, flik)
            # är inte rak mellan glesa punkter och skulle annars skära av flikhörnen
            extra = list(np.arange(0.25, need, 0.25)) if tab_fn is not None else []
            r2 = insert_breaks(ring, extra + [need])
            seg = np.hypot(*np.diff(r2, axis=0).T)
            dist = 0.0
            for k in range(1, len(r2)):
                dist += seg[k - 1]
                z = z_from - drop * min(1.0, dist / need)
                if tab_fn is not None:
                    z = tab_fn(dist, z)
                b.feed_to(float(r2[k][0]), float(r2[k][1]), z)
            return need
    _ramp_laps(b, ring, z_from, z_to, angle_deg, tab_fn)
    return None


def _ramp_laps(b: PathBuilder, ring: np.ndarray, z_from: float, z_to: float, angle_deg: float,
               tab_fn=None) -> None:
    """Gå ner från z_from till z_to längs en sluten ring i stället för rakt ner.

    Rampen är så lång att lutningen blir `angle_deg`. Är ringen kortare går
    den flera varv. Verktyget står i ringens första punkt efteråt, på z_to.
    """
    drop = z_from - z_to
    if drop <= 1e-6:
        return
    length_needed = drop / math.tan(math.radians(max(angle_deg, 0.5)))
    seg = np.hypot(*np.diff(ring, axis=0).T)
    ring_len = float(seg.sum())
    if ring_len < 0.5:
        b.feed_to(b.x, b.y, z_to)
        return
    # Gör rampen ett helt antal varv lång så att den slutar i startpunkten
    laps = max(1, int(math.ceil(length_needed / ring_len)))
    total = laps * ring_len
    dist = 0.0
    for _ in range(laps):
        for k in range(1, len(ring)):
            dist += seg[k - 1]
            z = z_from - drop * min(1.0, dist / total)
            if tab_fn is not None:
                z = tab_fn(dist % ring_len, z)
            b.feed_to(float(ring[k][0]), float(ring[k][1]), z)


# ---------------------------------------------------------------------- spiralborrning

def helix_hole(b: PathBuilder, cx: float, cy: float, hole_r: float, tool_r: float,
               top: float, bottom: float, pitch: float) -> bool:
    """Fräs ett runt hål med en spiral (helix). Returnerar False om hålet är för litet."""
    rh = hole_r - tool_r
    if rh < 0.05:
        return False
    n = max(24, int(2 * math.pi * rh / 0.3))
    angles = np.linspace(0, 2 * math.pi, n + 1)[1:]
    b.rapid_xy(cx + rh, cy)
    b.plunge(top, top)            # snabbt ner till strax ovanför ytan
    z = top
    pitch = max(pitch, 0.05)
    while z > bottom + 1e-6:
        z_next = max(z - pitch, bottom)
        for k, a in enumerate(angles, 1):
            zz = z + (z_next - z) * k / n
            b.feed_to(cx + rh * math.cos(a), cy + rh * math.sin(a), zz)
        z = z_next
    # Ett varv på botten för rak vägg
    for a in angles:
        b.feed_to(cx + rh * math.cos(a), cy + rh * math.sin(a), bottom)
    b.feed_to(cx, cy, bottom)     # in mot mitten innan lyft, så att väggen inte repas
    b.retract()
    return True


# ---------------------------------------------------------------------- V-carve

def vcarve(op, tool: Tool, shapes: list[Shape], b: PathBuilder, stepdown: float, tp: Toolpath,
           step: float | None = None) -> None:
    """V-carve: djupet varierar så att V-fräsen precis når konturen.

    Smala delar blir grunda, breda delar djupa, och hörnen blir skarpa.
    Fräsen går i tätt liggande offset-ringar (0,1 mm) där djupet för varje
    ring är avståndet till kanten delat med tan(halva spetsvinkeln).
    """
    if tool.type != VBIT:
        tp.warnings.append("V-carve kräver en V-fräs. Välj en V-fräs som verktyg.")
        return
    region = region_from_shapes(shapes)
    if region is None or region.is_empty:
        tp.warnings.append("V-carve kräver slutna former (t.ex. text eller figurer).")
        return
    t = math.tan(math.radians(max(tool.angle, 1.0) / 2))
    rt = tool.tip / 2
    if step is None:
        # Tätare ringar för spetsiga fräsar, glesare när spetsen är bredare
        step = min(0.3, max(0.1, tool.tip + 0.05))
    max_depth = op.depth
    cone_depth = (tool.diameter / 2 - rt) / t     # djupare än så skär inte V-delen längre
    if max_depth > cone_depth:
        max_depth = cone_depth
        tp.warnings.append(f"V-fräsen räcker bara till {cone_depth:.1f} mm djup – "
                           "djupet har begränsats.")
    # Avstånd mellan ringarna där botten blir platt. V-fräsen skär bara botten med
    # spetsen, så mellan två varv blir en ås kvar. Förr var avståndet 70 % av hela
    # skärbredden, och åsarna blev 70 % av djupet (botten var inte platt alls).
    # Nu väljs avståndet så att åsarna blir högst ca 10 % av djupet.
    ridge = min(0.25, max(0.05, 0.1 * max_depth))
    flat_step = 2 * (rt + ridge * t)
    rings: list[tuple[float, float, np.ndarray]] = []   # (avstånd, z, ring)
    sign = 1.0 if op.climb else -1.0

    def depth_at(dd):
        return -min(max((dd - rt) / t, 0.0), max_depth)

    def add(dd, polys):
        z = depth_at(dd)
        for p in polys:
            p = orient(p, sign)
            rings.append((dd, z, ring_coords(p.exterior)))
            for h in p.interiors:
                rings.append((dd, z, ring_coords(h)))

    d = max(rt, 0.02)
    flat = False
    prev_polys = None
    prev_d = d
    while True:
        off = region.buffer(-d, join_style="round", quad_segs=8)
        polys = polygons_of(off)
        if prev_polys is not None and not flat:
            # Delar som försvann mellan två ringar (smala streck): leta upp mittlinjen
            # med intervallhalvering, så att även smala streck får sitt fulla djup
            for P in prev_polys:
                if any(P.buffer(1e-6).intersects(q) for q in polys):
                    continue
                lo, hi = 0.0, d - prev_d
                best = None
                for _ in range(7):
                    mid = (lo + hi) / 2
                    q = polygons_of(P.buffer(-mid, join_style="round", quad_segs=8))
                    if q:
                        lo, best = mid, q
                    else:
                        hi = mid
                if best is not None and lo > 1e-3:
                    add(prev_d + lo, best)
        if not polys:
            break
        add(d, polys)
        if -depth_at(d) >= max_depth - 1e-9:
            flat = True
        prev_polys, prev_d = polys, d
        d += step if not flat else max(step, flat_step)
        if len(rings) > 200_000:
            tp.warnings.append("Väldigt många ringar – minska djupet eller storleken.")
            break
    if flat:
        tp.warnings.append(f"Breda partier får platt botten på {max_depth:.3g} mm djup. "
                           "V-fräsen måste gå tätt där, vilket tar tid: stora plana ytor går "
                           "fortare med en Ficka och planfräs först. Öka djupet om du vill "
                           "ha spetsig V-botten.")
    if not rings:
        tp.warnings.append("Formerna är för smala för V-fräsen.")
        return
    levels = depth_levels(0.0, max(-min(z for _, z, _ in rings), 0.01), stepdown)
    # Dela upp ringarna per delområde (t.ex. en bokstav) och gör klart ett i taget,
    # i närmaste-granne-ordning. Förr togs alla bokstäver för varje ringavstånd,
    # vilket gav hundratals lyft och långa förflyttningar.
    parts = polygons_of(region)
    groups: dict[int, list] = {}
    for item in rings:
        pt = Point(*item[2][0])
        k = next((i for i, P in enumerate(parts) if P.buffer(1e-3).contains(pt)), None)
        if k is None:
            k = min(range(len(parts)), key=lambda i: parts[i].distance(pt)) if parts else 0
        groups.setdefault(k, []).append(item)
    todo_groups = [sorted(g, key=lambda it: it[0]) for g in groups.values()]
    from .toolpath import tour
    reps = [np.mean(g[0][2], axis=0) for g in todo_groups]
    todo_groups = [todo_groups[i] for i in tour(reps, (b.x, b.y))]
    while todo_groups:
        group = todo_groups.pop(0)
        prev_level = 0.0
        last_d = None
        for level in levels:
            todo = [(d, z, r) for d, z, r in group if z < prev_level - 1e-6]
            # Närmaste ring bland de närmast följande avstånden (inifrån-ut-ordningen
            # behålls ungefär, men grenar av samma bokstav tas i en följd)
            while todo:
                window = todo[:40]
                k = min(range(len(window)), key=lambda i: float(np.min(np.hypot(
                    window[i][2][:, 0] - b.x, window[i][2][:, 1] - b.y))))
                d, z, ring = todo.pop(k)
                zz = max(z, level)
                ring = start_at_nearest(ring, b.x, b.y)
                sx, sy = ring[0]
                moved = False
                if last_d is not None and b.z < 0:
                    link = LineString([(b.x, b.y), (sx, sy)])
                    dd = min(d, last_d)
                    # På höjden för det mindre avståndet ryms konen inom dd från kanten:
                    # flytten skär inte utanför formen. Gör det om det går fortare än att lyfta.
                    zl = max(b.z, zz, depth_at(dd))
                    if link.length < 1e-6 or (cheaper_than_lift(link.length, b.z, zl, b) and
                                              region.buffer(-(dd - 1e-3)).contains(link)):
                        b.feed_to(b.x, b.y, zl)
                        b.feed_to(sx, sy, zl)
                        b.feed_to(sx, sy, zz)
                        moved = True
                if not moved:
                    b.rapid_xy(sx, sy)
                    b.plunge(zz, min(prev_level, 0.0))
                for x, y in ring[1:]:
                    b.feed_to(float(x), float(y), zz)
                last_d = d
            prev_level = level
        b.retract()
        last_d = None


def cheaper_than_lift(dist: float, z_now: float, z_link: float, b: PathBuilder) -> bool:
    """Går det fortare att flytta med matning på låg höjd än att lyfta, flytta och gå ner?

    Z är långsam på en 3018 (LUNYEE: 300 mm/min), så korta lyft kostar mycket.
    """
    m = b.m
    zr = max(getattr(m, "rapid_z", 500.0), 1.0) / 60.0
    xyr = max(m.rapid_rate, 1.0) / 60.0
    hop = min(getattr(m, "hop_z", m.safe_z), m.safe_z)
    feed = max(b.feed, 1.0) / 60.0
    stay = dist / feed + max(z_link - z_now, 0) / zr
    lift = (hop - z_now) / zr + dist / xyr + (hop - z_now - m.clearance) / zr + \
        m.clearance / (max(b.plunge_rate, 1.0) / 60.0) + 0.3
    return stay < lift


# ---------------------------------------------------------------------- fasning

def chamfer_depth(tool: Tool, width: float) -> float:
    """Hur djupt V-fräsen ska gå för att fasen ska bli `width` bred i ovankant."""
    t = math.tan(math.radians(max(tool.angle, 1.0) / 2))
    return max((width - tool.tip / 2) / t, 0.01)


# ---------------------------------------------------------------------- restmaterial

def rest_pieces(region, big_r: float, small_r: float, rings: list[np.ndarray],
                keep=None) -> list[np.ndarray]:
    """Delar av ringarna som ligger där ett större verktyg (radie big_r) inte kom åt.
    ``keep(yta) -> bool`` väljer vilka restytor som ska fräsas (None = alla)."""
    reach = region.buffer(-big_r).buffer(big_r)          # det stora verktyget har rensat här
    rest = region.difference(reach)
    # Bort med hårfina flisor som bara kommer av att kurvorna är kantiga
    # (förr kunde en hel ring i ett runt hål räknas som restmaterial)
    rest = rest.buffer(-0.01).buffer(0.01)
    if keep is not None and not rest.is_empty:
        rest = unary_union([q for q in getattr(rest, "geoms", [rest]) if keep(q)])
    if rest.is_empty:
        return []
    zone = rest.buffer(small_r + 0.3)
    out = []
    for ring in rings:
        inter = LineString(ring).intersection(zone)
        geoms = [inter] if isinstance(inter, LineString) else list(getattr(inter, "geoms", []))
        for g in geoms:
            if isinstance(g, LineString) and g.length > 0.05:
                out.append(np.asarray(g.coords)[:, :2])
    return out
