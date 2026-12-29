"""Fräs ner material som spännhylsan (colleten) annars skulle slå i.

Går fräsen djupare än utsticket kommer colleten ner under materialets ovansida.
Runt en 3D-modell fräses bara en smal remsa, så utanför den står materialet kvar
och colleten, som är mycket bredare än fräsen, slår i det.

Här följs varje bana mot en höjdkarta av materialet, i den ordning allt fräses.
Där colleten skulle komma närmare än ``GAP`` mm ovanför material som ligger
**utanför delen** fräses det ner först, med samma fräs, i början av samma
bearbetning (inget extra verktygsbyte). Bara så djupt och så brett som behövs.

Delen är 3D-modellens kontur, formerna som skärs ut med en profil på utsidan och
allt annat som är ritat. Där fräses inget extra. Tar colleten i själva delen går
det inte att fräsa bort, och då varnas det i stället. Vet programmet inte vad som
är delen (ingen modell och ingen utsida-profil) ändras ingenting.
"""
from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import shapely
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

from . import progress
from .project import OUTSIDE, POCKET, PROFILE
from .tools import BALL, VBIT, holder_radius
from .toolpath import RAPID, PathBuilder, Toolpath

GAP = 1.0            # mm luft under colleten (samma gräns som varningen i toolpath)
GAP_TOL = 0.5        # mm: så mycket mindre luft godtas innan något fräses. Då fräser inte
                     # finfräsningen om allt som grovfräsningen (0,3 mm grundare) redan sänkt
SIDE_GAP = 0.5       # mm luft i sidled runt colleten
LEAVE = 0.5          # mm som lämnas mot delen
CHUNK_MOVES = 64     # så många rörelser kollas högst på en gång mot kartan ...
CHUNK_LEN = 20.0     # ... och högst så lång sträcka (mm)
CHUNK_DZ = 0.5       # ... och högst så stor höjdskillnad (mm)
MIN_HELP = 0.1       # minst så stor andel av krockarna ska försvinna


class Stockmap:
    """Materialets höjd när bearbetningarna körs i ordning."""

    def __init__(self, stock):
        from .simulation import HeightMap
        self.hm = HeightMap(stock, max(0.25, math.sqrt(stock.width * stock.height / 400_000)))

    def cut(self, tool, p: np.ndarray, rapid: np.ndarray, z=None) -> None:
        from .simfast import lower
        z = self.hm.z if z is None else z
        q = p[~rapid & (np.minimum(p[:, 2], p[:, 5]) < 0)]
        for a in range(0, len(q), 512):
            lower(z, self.hm.dx, self.hm.dy, q[a:a + 512], tool, self.hm.bottom)


def _segments(moves) -> tuple[np.ndarray, np.ndarray]:
    P = np.array([(m.x, m.y, m.z) for m in moves], float).reshape(-1, 3)
    return np.hstack([P[:-1], P[1:]]), np.array([m.kind == RAPID for m in moves[1:]], bool)


def is_deep(tp) -> bool:
    """Kommer colleten så lågt att den kan nå materialet?"""
    return bool(tp.moves) and min(m.z for m in tp.moves) + tp.tool.stickout_len() < GAP - 1e-6


def _chunks(p: np.ndarray, deep: np.ndarray):
    """Dela banan i korta bitar (a, b): antingen helt djupa eller helt grunda."""
    n = len(p)
    ln = np.hypot(p[:, 3] - p[:, 0], p[:, 4] - p[:, 1])
    low = np.minimum(p[:, 2], p[:, 5])
    a = 0
    while a < n:
        b = a + 1
        if not deep[a]:
            while b < n and not deep[b]:
                b += 1
        else:
            s, lo, hi = ln[a], low[a], low[a]
            while b < n and deep[b] and b - a < CHUNK_MOVES:
                s += ln[b]
                lo, hi = min(lo, low[b]), max(hi, low[b])
                if s > CHUNK_LEN or hi - lo > CHUNK_DZ:
                    break
                b += 1
        yield a, b
        a = b


def _follow(sm: Stockmap, tool, p, rapid, z: np.ndarray, part: np.ndarray):
    """Kör banan ``p`` på kartan ``z`` (ändras) och kolla colleten före varje bit.

    ``part``: rutorna som hör till delen. Returnerar (need, bad, worst_part, worst_waste):
    ``need`` är höjden materialet får ha per ruta (+inf = rör inte), ``bad`` anger
    vilka bitar av banan som tar i något, och ``worst_*`` hur djupt colleten går ner
    i delen respektive i materialet utanför (mm, <= 0 = tar inte i)."""
    hm = sm.hm
    so = tool.stickout_len()
    rh = holder_radius(tool) + SIDE_GAP
    low = np.minimum(p[:, 2], p[:, 5])
    deep = low + so < GAP - 1e-6
    need = np.full(z.shape, np.inf, np.float32)
    bad = []
    worst = [0.0, 0.0]
    for n, (a, b) in enumerate(_chunks(p, deep)):
        if n % 256 == 255:
            progress.check()
        hit = False
        if deep[a]:
            q = p[a:b]
            top = float(low[a:b].min()) + so
            i0, i1, j0, j1 = hm._window(q[:, [0, 3]].min(), q[:, [1, 4]].min(),
                                        q[:, [0, 3]].max(), q[:, [1, 4]].max(), rh)
            if i0 < i1 and j0 < j1:
                win = z[j0:j1, i0:i1]
                jj, ii = np.nonzero(win > top - GAP + GAP_TOL)
                if len(jj):
                    pts = np.vstack([q[:1, :2], q[:, 3:5]])
                    geo = LineString(pts) if np.ptp(pts, axis=0).max() > 1e-6 else Point(pts[0])
                    area = geo.buffer(rh)
                    ok = shapely.contains_xy(area, hm.xs[i0 + ii], hm.ys[j0 + jj])
                    jj, ii = jj[ok] + j0, ii[ok] + i0
                    if len(jj):
                        hit = True
                        need[jj, ii] = np.minimum(need[jj, ii], top - GAP)
                        over = z[jj, ii] - top
                        mine = part[jj, ii]
                        for k, sel in enumerate((mine, ~mine)):
                            if sel.any():
                                worst[k] = max(worst[k], float(over[sel].max()))
            bad.append(hit)
        sm.cut(tool, p[a:b], rapid[a:b], z)
    return need, np.array(bad, bool), worst[0], worst[1]


def part_area(project, drawing, model, face: int = 1, rotary: bool = False):
    """Allt som inte får fräsas ner (sett från sidan ``face``), eller None om det
    inte går att veta vad som är delen."""
    from .toolpath import dowel_positions, mirror_xy, polygons_of, shape_polygon
    from shapely.geometry import Polygon
    parts = []
    if model is not None:
        from .toolpath3d import heightmap_for, model_outline, resolution_for
        heightmap_for(model, project, resolution_for(project, False))
        out = model_outline()
        if out is not None and not out.is_empty:
            parts += [Polygon(q.exterior) for q in polygons_of(out)]
    shapes = drawing.shapes if drawing is not None and not rotary else []
    polys = [shape_polygon(s) for s in shapes]
    cut_out = {i for op in project.operations if op.kind == PROFILE and op.side == OUTSIDE
               for i in op.shape_ids}
    parts += [Polygon(q.exterior) for i in cut_out if 0 <= i < len(polys)
              and polys[i] is not None for q in polygons_of(polys[i])]
    if not parts:
        return None
    known = unary_union(parts)
    extra = []
    for s, q in zip(shapes, polys):
        if q is None:
            if len(s.points) > 1:
                extra.append(LineString(s.points).buffer(1.0))
        elif not (q.area > known.area and q.buffer(1e-3).contains(known)):
            extra.append(q)              # annars en ram runt delen, t.ex. materialets kant
    if project.two_sided and not rotary:
        # Materialet runt styrhålen styr och bär upp delen när den vänds
        extra += [Point(*c).buffer(project.dowel_d / 2 + 3.0) for c in dowel_positions(project)]
    area = unary_union([known] + extra)
    if face == 2:
        def flip(c):
            x, y = mirror_xy(c[:, 0], c[:, 1], project)
            return np.column_stack([x, y])
        area = shapely.transform(area, flip)
    return area


def _mask_area(hm, mask: np.ndarray):
    """Rutorna i ``mask`` som en yta (varje rad som rektanglar)."""
    rects = []
    for j in np.flatnonzero(mask.any(axis=1)):
        d = np.diff(np.concatenate([[0], mask[j].astype(np.int8), [0]]))
        for a, b in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
            rects.append((a * hm.dx, j * hm.dy, b * hm.dx, (j + 1) * hm.dy))
    r = np.array(rects)
    return shapely.union_all(shapely.box(r[:, 0], r[:, 1], r[:, 2], r[:, 3]))


def _clear_moves(tp, op, need, hm, project, part, start) -> list:
    """Banan som fräser ner materialet till ``need`` utanför ``part``."""
    from .clamps import check, keepout
    from .toolpath import _pocket_region, _settings
    from .toolpath3d import shank_relief
    tool = tp.tool
    d = tool.diameter
    feed, plunge, stepdown, _, _ = _settings(op, tool)
    base = replace(op, kind=POCKET, shape_ids=[], stepover=None, stepover_mm=None, allowance=0.0,
                   rest_diameter=0.0, strategy="offset", corner_relief="off", overhang=False)
    stepover = min(base.stepover_distance(tool, d), 0.8 * d)
    if tool.type == BALL:
        stepover = max(stepover, 0.35 * d)       # bara grovt: räfflorna blir ca 0,1 mm
    # Etager: varje nivå fräses bara där det behövs. Lika stora nivåer slås ihop.
    # Rutorna är punkter mitt i 0,25 mm; en halv ruta till täcker kanterna.
    grow = d / 2 + 0.3 + max(hm.dx, hm.dy) / 2
    deepest = -float(need[np.isfinite(need)].min())
    step = max(stepdown, 0.5)
    bands = []                                    # [start, djup, mask]
    z = 0.0
    while z < deepest - 1e-6:
        m = need < -z - 1e-6
        e = min(z + step, deepest)
        if bands and m.sum() > 0.9 * bands[-1][2].sum():
            bands[-1][1] = e
        else:
            bands.append([z, e, m])
        z = e
    if shank_relief(tool, deepest) > 0:
        # Tjockt skaft: dela etagerna, så att den övre delen kan göras bredare
        k = len(bands) - 1
        while k >= 0:
            z0, z1, m = bands[k]
            cut = z1 - tool.flute_len() + 0.1
            if z0 < cut - 1e-6:
                bands[k:k + 1] = [[z0, cut, m], [cut, z1, m]]
            else:
                k -= 1
    s = project.stock
    limit = box(0, 0, s.width, s.height).buffer(d / 2 + 0.3, join_style="mitre")
    b = PathBuilder(project.machine, feed, plunge)
    b.bounds = (0.0, 0.0, s.width, s.height)
    b.x, b.y = start
    tmp = Toolpath(op, tool, tp.rpm)
    regions = [_mask_area(hm, m).buffer(grow, quad_segs=8).simplify(0.02).intersection(limit)
               for _, _, m in bands]
    leave = [LEAVE] * len(bands)
    # Djupare än skärlängden med ett skaft som är tjockare än skäret: varje etage
    # ovanför blir bredare och etaget under håller längre från delen, så att
    # skaftet får plats
    wide = [shank_relief(tool, z1) + 0.1 for _, z1, _ in bands]
    over = [[k for k in range(j) if wide[j] > 0.1 and
             bands[k][0] < bands[j][1] - tool.flute_len() + 0.1] for j in range(len(bands))]
    for j in range(len(bands)):
        for k in over[j]:
            leave[j] = max(leave[j], leave[k] + wide[j])
    for j in reversed(range(len(bands))):
        for k in over[j]:
            regions[k] = regions[k].union(regions[j].buffer(wide[j], quad_segs=8))
    for (z0, z1, _), region, gap in zip(bands, regions, leave):
        region = region.difference(part.buffer(gap + 0.02))
        keep = keepout(project, tool=tool, depth=z1)
        if keep is not None:
            region = region.difference(keep)
        if not region.is_empty:
            _pocket_region(replace(base, start_depth=z0, depth=z1), tool, region, b,
                           stepdown, stepover, tmp)
    if not b.moves:
        return []
    b.retract(full=True)
    tmp.moves = b.moves
    check(tmp, project)                           # lyft över spännjärnen
    return tmp.moves


def clear_one(tp, op, sm: Stockmap, project, area) -> None:
    """Kolla en bana mot materialet ``sm`` och lägg in frigången först i den.
    ``sm`` fräses ner med banan. ``area`` = delen (``part_area``), eller None."""
    from .clamps import lift_rapids
    from .toolpath import holder_is_clear
    hm, tool = sm.hm, tp.tool
    p, rapid = _segments(tp.moves)
    if area is None:
        part = np.ones(hm.z.shape, bool)
    else:
        X, Y = np.meshgrid(hm.xs, hm.ys)
        part = shapely.contains_xy(area.buffer(LEAVE), X, Y)
    before = hm.z.copy()
    need, bad, w_part, w_waste = _follow(sm, tool, p, rapid, hm.z, part)
    if not bad.any():
        holder_is_clear(tp)
        return
    on = getattr(op, "holder_clear", True) and area is not None and tool.type != VBIT
    want = np.where(part, np.inf, need)
    if on and np.isfinite(want).any():
        # Frigången får inte själv gå så djupt att colleten tar i, och inte igenom
        # materialet (ramen ska hålla ihop)
        cap = min(tool.stickout_len() - GAP, project.stock.thickness - 1.0)
        pl = project.model_placement
        if getattr(pl, "rotary", False):          # stångens ändar håller i hållpinnarna
            cap = min(cap, (project.stock.thickness - pl.tab) / 2 - 1.0)
        want = np.maximum(want, -max(cap, 0.0))
        first = tp.moves[0]
        extra = _clear_moves(tp, op, want, hm, project, area, (first.x, first.y)) \
            if float(want.min()) < -1e-6 else []
        if extra:
            z = before.copy()
            sm.cut(tool, *_segments(extra), z)
            _, bad2, w_part2, w_waste2 = _follow(sm, tool, p, rapid, z, part)
            if bad.sum() - bad2.sum() >= MIN_HELP * bad.sum():
                depth = -min(m.z for m in extra)
                tp.moves = extra + tp.moves
                lift_rapids(tp, project)
                hm.z[:] = z
                bad, w_part, w_waste = bad2, w_part2, w_waste2
                if not bad.any():
                    holder_is_clear(tp)
                tp.warnings.append(
                    f"Spännhylsan (colleten) skulle ta i materialet utanför delen. Det fräses "
                    f"därför ner {depth:.1f} mm först, i början av den här bearbetningen.")
                if w_waste > 0.05:
                    tp.warnings.append(
                        f"Spännhylsan (colleten) tar ändå i material utanför delen, upp till "
                        f"{w_waste:.1f} mm, där det inte går att fräsa ner (t.ex. vid ett "
                        "spännjärn eller en annan form). Dra ut fräsen mer.")
    if area is not None and w_part > 0.05:
        tp.warnings.append(
            f"Spännhylsan (colleten) tar i själva delen, upp till {w_part:.1f} mm. Det går inte "
            "att fräsa bort: dra ut fräsen mer eller välj en längre fräs.")


def clear_all(toolpaths: list, project, drawing, model) -> None:
    """Frigång för colleten i alla banor (ändrar dem på plats). Körs före matning
    efter ingrepp. Runt om görs vy för vy i ``toolpath._generate_rotary``."""
    areas: dict = {}
    for face in (1, 2):
        mine = [tp for tp in toolpaths if getattr(tp.operation, "face", 1) == face and tp.moves]
        deep = [k for k, tp in enumerate(mine) if is_deep(tp) and not getattr(tp, "dowel", False)]
        if not deep:
            continue
        sm = Stockmap(project.stock)
        for k, tp in enumerate(mine[:deep[-1] + 1]):
            progress.check()
            if k in deep:
                if face not in areas:
                    areas[face] = part_area(project, drawing, model, face)
                clear_one(tp, tp.operation, sm, project, areas[face])
            else:
                sm.cut(tp.tool, *_segments(tp.moves))
