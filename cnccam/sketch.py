"""Egna objekt på materialet: texter och enkla figurer (linje, rektangel, cirkel).

De sparas i projektet (``Project.texts``) som små ordböcker med en ``kind``:

* ``text``: text, font, height, bold, x, y (nedre vänstra hörnet)
* ``rect``: x, y (nedre vänstra hörnet), w, h och r (hörnradie, 0 = skarpa hörn)
* ``circle``: x, y (nedre vänstra hörnet av den omskrivna kvadraten), d (diameter)
* ``line``: x, y (start), dx, dy (till slutet)
* ``poly``: x, y och ``rings`` (listor med punkter räknade från x, y): en eller
  flera slutna former, t.ex. en ficka som man klickat fram i 3D-modellen.
  ``circle`` = [cx, cy, r] (från x, y) om formen är ett runt hål, ``name`` = namnet.

Alla kan ha ``angle`` (grader moturs runt objektets mitt). Varje objekt kan
flyttas för sig genom att ändra x och y.
"""
from __future__ import annotations

import math

import numpy as np

from .geometry import Shape, rotate_shapes

LAYER = "RITAT"
KIND_NAMES = {"text": "Text", "line": "Linje", "rect": "Rektangel", "circle": "Cirkel",
              "poly": "Form ur 3D-modellen"}
LAYER_PICK = "STL klick"


def kind(t: dict) -> str:
    return t.get("kind", "text") or "text"


def _center(shapes):
    b = [s.bounds() for s in shapes]
    return ((min(v[0] for v in b) + max(v[2] for v in b)) / 2,
            (min(v[1] for v in b) + max(v[3] for v in b)) / 2)


def _rect_points(x, y, w, h, r):
    r = max(0.0, min(r, w / 2, h / 2))
    if r <= 1e-6:
        return np.array([(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)], float)
    pts = []
    n = 12
    for cx, cy, a0 in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0),
                       (x + r, y + h - r, 90), (x + r, y + r, 180)):
        for k in range(n + 1):
            a = math.radians(a0 + 90 * k / n)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    pts.append(pts[0])
    return np.array(pts, float)


def item_shapes(t: dict, rotate: bool = True) -> list[Shape]:
    """Formerna för ett objekt (en text kan ge många former)."""
    k = kind(t)
    x, y = float(t.get("x", 5)), float(t.get("y", 5))
    if k == "text":
        from .text import text_shapes
        sh = text_shapes(t.get("text", ""), t.get("font", "Sans Serif"),
                         float(t.get("height", 10)), x, y, bool(t.get("bold", False)))
    elif k == "rect":
        w, h = max(float(t.get("w", 10)), 0.01), max(float(t.get("h", 10)), 0.01)
        sh = [Shape(_rect_points(x, y, w, h, float(t.get("r", 0.0) or 0.0)), True, layer=LAYER)]
    elif k == "circle":
        d = max(float(t.get("d", 10)), 0.01)
        r = d / 2
        cx, cy = x + r, y + r
        n = max(36, min(360, int(math.pi * d / 0.2)))
        a = np.linspace(0, 2 * math.pi, n + 1)
        sh = [Shape(np.column_stack([cx + r * np.cos(a), cy + r * np.sin(a)]), True,
                    circle=(cx, cy, r), layer=LAYER)]
    elif k == "line":
        dx, dy = float(t.get("dx", 10)), float(t.get("dy", 0))
        sh = [Shape(np.array([(x, y), (x + dx, y + dy)], float), False, layer=LAYER)]
    elif k == "poly":
        sh = []
        circ = t.get("circle")
        for ring in t.get("rings", []):
            pts = np.asarray(ring, float)
            if len(pts) >= 3:
                sh.append(Shape(pts + (x, y), True, layer=LAYER_PICK))
        if circ and len(sh) == 1:
            sh[0].circle = (x + float(circ[0]), y + float(circ[1]), float(circ[2]))
    else:
        sh = []
    ang = float(t.get("angle", 0.0) or 0.0)
    if rotate and ang % 360 and sh:
        keep = sh[0].circle if k == "circle" else None
        cx, cy = _center(sh)
        rotate_shapes(sh, ang, cx, cy)
        if keep is not None:
            sh[0].circle = keep          # en cirkel vriden runt sin mitt är densamma
    return sh


def figure_from_drag(k: str, x0: float, y0: float, x1: float, y1: float) -> dict | None:
    """Ett nytt objekt från en dragning i ritningen (från (x0, y0) till (x1, y1))."""
    r2 = lambda v: round(float(v), 2)
    if k == "rect":
        w, h = abs(x1 - x0), abs(y1 - y0)
        if w < 0.2 or h < 0.2:
            return None
        return {"kind": "rect", "x": r2(min(x0, x1)), "y": r2(min(y0, y1)), "w": r2(w), "h": r2(h),
                "r": 0.0}
    if k == "circle":
        r = math.hypot(x1 - x0, y1 - y0)
        if r < 0.1:
            return None
        return {"kind": "circle", "x": r2(x0 - r), "y": r2(y0 - r), "d": r2(2 * r)}
    if k == "line":
        if math.hypot(x1 - x0, y1 - y0) < 0.2:
            return None
        return {"kind": "line", "x": r2(x0), "y": r2(y0), "dx": r2(x1 - x0), "dy": r2(y1 - y0)}
    return None


def describe(t: dict) -> str:
    k = kind(t)
    if k == "rect":
        return f"Rektangel {t.get('w', 0):g} × {t.get('h', 0):g} mm"
    if k == "circle":
        return f"Cirkel Ø {t.get('d', 0):g} mm"
    if k == "line":
        return f"Linje {math.hypot(t.get('dx', 0), t.get('dy', 0)):.1f} mm"
    if k == "poly":
        return t.get("name") or "Form ur 3D-modellen"
    return f"Text \"{t.get('text', '')}\""


def poly_item(polys, name: str = "", circle=None) -> dict:
    """Ett ``poly``-objekt av shapely-polygoner (yttre kant och hål)."""
    rings = []
    for p in polys:
        for r in [p.exterior, *p.interiors]:
            rings.append(np.asarray(r.coords)[:, :2])
    if not rings:
        return {}
    allp = np.vstack(rings)
    x0, y0 = float(allp[:, 0].min()), float(allp[:, 1].min())
    t = {"kind": "poly", "x": round(x0, 4), "y": round(y0, 4), "name": name,
         "rings": [[[round(float(a) - x0, 4), round(float(b) - y0, 4)] for a, b in r]
                   for r in rings]}
    if circle is not None:
        t["circle"] = [round(circle[0] - x0, 4), round(circle[1] - y0, 4), round(circle[2], 4)]
    return t
