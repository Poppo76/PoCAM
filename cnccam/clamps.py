"""Spännjärn som hinder.

Spännjärnen ritas ut i ritningen som rektanglar ovanifrån, med en höjd över
materialets ovansida. Programmet

* håller fickorna borta från dem i sidled (``clamp_margin`` + fräsens radie),
* lyfter förflyttningar (G0) över dem: en förflyttning som annars skulle gå
  genom eller för nära ett spännjärn går upp till spännjärnets höjd +
  ``clamp_z_margin`` först, i sidled där uppe och sedan ner igen,
* varnar när en bana ändå går in i eller för nära ett spännjärn (t.ex. en
  profil som går runt hela materialet). Det räknas för hela fräsen: radien
  plus avståndet.

Ett spännjärn är en dict {"x", "y", "w", "h", "z"}: nedre vänstra hörnet
(x, y) och storleken (w × h) i materialets koordinater (nedre vänstra hörnet
av materialet = 0, 0) och höjden z över materialets ovansida.
"""
from __future__ import annotations

import numpy as np
import shapely
from shapely.geometry import box
from shapely.ops import unary_union

DEFAULT_HEIGHT = 12.0     # en vanlig 3018-klammer står ca 10-15 mm över materialet


def clamp_list(project) -> list[dict]:
    """Spännjärnen som gäller (inga för Runt om: stången sitter i chucken)."""
    if getattr(getattr(project, "model_placement", None), "rotary", False):
        return []
    out = []
    for c in getattr(project, "clamps", None) or []:
        try:
            w, h = float(c["w"]), float(c["h"])
            if w > 0 and h > 0:
                out.append({"x": float(c["x"]), "y": float(c["y"]), "w": w, "h": h,
                            "z": float(c.get("z", DEFAULT_HEIGHT))})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def make_clamp(x0: float, y0: float, x1: float, y1: float, z: float = DEFAULT_HEIGHT) -> dict | None:
    """Ett spännjärn från ett drag i ritningen (två hörn). None om det är för litet."""
    x, y = min(x0, x1), min(y0, y1)
    w, h = abs(x1 - x0), abs(y1 - y0)
    if w < 1.0 or h < 1.0:
        return None
    return {"x": round(x, 3), "y": round(y, 3), "w": round(w, 3), "h": round(h, 3),
            "z": float(z)}


def clamp_box(c: dict, grow: float = 0.0):
    return box(c["x"] - grow, c["y"] - grow, c["x"] + c["w"] + grow, c["y"] + c["h"] + grow)


def keepout(project, extra: float = 0.0):
    """Ytan som materialet får fräsas fram till: spännjärnen + avståndet i sidled.

    Används för fickor: fickan minus den här ytan, och sedan fräsens radie inåt
    som vanligt, ger att fräsens kant håller avståndet. None om inga spännjärn."""
    cl = clamp_list(project)
    if not cl:
        return None
    m = max(float(getattr(project, "clamp_margin", 3.0)), 0.0) + extra
    return unary_union([clamp_box(c, m).buffer(0) for c in cl])


def clear_height(project) -> float | None:
    """Lägsta säkra höjd (Z, över materialets ovansida) över alla spännjärn."""
    cl = clamp_list(project)
    if not cl:
        return None
    return max(c["z"] for c in cl) + max(float(getattr(project, "clamp_z_margin", 3.0)), 0.0)


def _seg_hits(P: np.ndarray, Q: np.ndarray, c: dict, reach: float) -> np.ndarray:
    """Vilka sträckor P[i] -> Q[i] (XY) som kommer närmare än ``reach`` till spännjärnet."""
    n = len(P)
    if n == 0:
        return np.zeros(0, bool)
    x0, y0 = c["x"] - reach, c["y"] - reach
    x1, y1 = c["x"] + c["w"] + reach, c["y"] + c["h"] + reach
    lo = np.minimum(P, Q)
    hi = np.maximum(P, Q)
    cand = (hi[:, 0] >= x0) & (lo[:, 0] <= x1) & (hi[:, 1] >= y0) & (lo[:, 1] <= y1)
    hit = np.zeros(n, bool)
    idx = np.nonzero(cand)[0]
    if len(idx):
        segs = np.stack([P[idx], Q[idx]], axis=1)
        same = np.all(np.abs(segs[:, 0] - segs[:, 1]) < 1e-9, axis=1)
        segs[same, 1] += 1e-6          # en punkt: gör en kort sträcka av den
        lines = shapely.linestrings(segs)
        d = shapely.distance(lines, clamp_box(c))
        hit[idx] = d < reach - 1e-6
    return hit


def safe_rapid(project, a, b, r: float) -> list[tuple[float, float, float]]:
    """Förflyttning från a till b (x, y, z): punkterna att gå via så att den inte
    går genom något spännjärn. Tom lista = det går bra rakt."""
    cl = clamp_list(project)
    if not cl or a is None or b is None or None in a or None in b:
        return []
    if abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9:
        return []
    zm = max(float(getattr(project, "clamp_z_margin", 3.0)), 0.0)
    reach = r + max(float(getattr(project, "clamp_margin", 3.0)), 0.0)
    P = np.array([a[:2]], float)
    Q = np.array([b[:2]], float)
    top = None
    for c in cl:
        if min(a[2], b[2]) < c["z"] + zm - 1e-6 and _seg_hits(P, Q, c, reach)[0]:
            top = max(top or -1e9, c["z"] + zm)
    if top is None:
        return []
    return [(a[0], a[1], top), (b[0], b[1], top)]


def lift_rapids(tp, project) -> int:
    """Lyft förflyttningar i en bana över spännjärnen. Returnerar antalet."""
    from .toolpath import Move, RAPID
    if not clamp_list(project) or not tp.moves:
        return 0
    r = tp.tool.diameter / 2
    out = [tp.moves[0]]
    n = 0
    for m in tp.moves[1:]:
        p = out[-1]
        if m.kind == RAPID:
            via = safe_rapid(project, (p.x, p.y, p.z), (m.x, m.y, m.z), r)
            if via:
                n += 1
                for x, y, z in via:
                    if abs(x - out[-1].x) > 1e-9 or abs(y - out[-1].y) > 1e-9 or \
                            abs(z - out[-1].z) > 1e-9:
                        out.append(Move(RAPID, x, y, z))
        out.append(m)
    tp.moves = out
    return n


def collisions(tp, project) -> list[tuple[int, str]]:
    """Spännjärn som banan krockar med eller går för nära: [(nummer 1.., "hit"/"near")]."""
    cl = clamp_list(project)
    if not cl or len(tp.moves) < 2:
        return []
    r = tp.tool.diameter / 2
    m_xy = max(float(getattr(project, "clamp_margin", 3.0)), 0.0)
    zm = max(float(getattr(project, "clamp_z_margin", 3.0)), 0.0)
    A = np.array([(m.x, m.y, m.z) for m in tp.moves], float)
    P, Q = A[:-1, :2], A[1:, :2]
    zlow = np.minimum(A[:-1, 2], A[1:, 2])
    out = []
    for k, c in enumerate(cl, 1):
        low = zlow < c["z"] - 1e-6            # fräsen (eller hylsan) är nere i spännjärnets höjd
        hit = _seg_hits(P, Q, c, r) & low
        if hit.any():
            out.append((k, "hit"))
            continue
        near = _seg_hits(P, Q, c, r + m_xy) & (zlow < c["z"] + zm - 1e-6)
        if near.any():
            out.append((k, "near"))
    return out


def check(tp, project) -> None:
    """Lyft förflyttningarna och lägg varningar på banan för krockar."""
    if not clamp_list(project):
        return
    lift_rapids(tp, project)
    m_xy = float(getattr(project, "clamp_margin", 3.0))
    for k, kind in collisions(tp, project):
        if kind == "hit":
            tp.warnings.append(f"KROCK: banan går in i spännjärn {k}. Flytta spännjärnet "
                               "eller ändra bearbetningen.")
        else:
            tp.warnings.append(f"Banan går närmare spännjärn {k} än {m_xy:g} mm.")
