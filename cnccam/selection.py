"""Hjälpfunktioner för att markera former efter typ.

- Yttre kontur: sluten form som inte ligger inuti någon annan sluten form
- Inre kontur: sluten form som ligger inuti en annan (hål, urtag)
- Cirkel, öppen linje, lager och "liknande" (samma typ och storlek)
"""
from __future__ import annotations

import math

from shapely.geometry import Polygon
from shapely.strtree import STRtree

from .geometry import Drawing, Shape


def _polys(drawing: Drawing) -> dict[int, Polygon]:
    out = {}
    for i, s in enumerate(drawing.shapes):
        if s.closed and len(s.points) >= 4:
            p = Polygon(s.points)
            if not p.is_valid:
                p = p.buffer(0)
            if not p.is_empty:
                out[i] = p
    return out


def nesting_depth(drawing: Drawing) -> dict[int, int]:
    """Hur många andra slutna former varje sluten form ligger inuti (0 = yttre)."""
    polys = _polys(drawing)
    ids = list(polys)
    if not ids:
        return {}
    geoms = [polys[i] for i in ids]
    tree = STRtree(geoms)
    depth = {}
    for i in ids:
        p = polys[i]
        n = 0
        for j in tree.query(p):
            other = ids[int(j)]
            if other != i and geoms[int(j)].area > p.area and geoms[int(j)].buffer(1e-6).contains(p):
                n += 1
        depth[i] = n
    return depth


def outer_contours(drawing: Drawing) -> list[int]:
    return sorted(i for i, d in nesting_depth(drawing).items() if d == 0)


def inner_contours(drawing: Drawing) -> list[int]:
    return sorted(i for i, d in nesting_depth(drawing).items() if d > 0)


def circles(drawing: Drawing) -> list[int]:
    return [i for i, s in enumerate(drawing.shapes) if s.circle]


def open_lines(drawing: Drawing) -> list[int]:
    return [i for i, s in enumerate(drawing.shapes) if not s.closed]


def layers(drawing: Drawing) -> list[str]:
    return sorted({s.layer for s in drawing.shapes})


def on_layer(drawing: Drawing, layer: str) -> list[int]:
    return [i for i, s in enumerate(drawing.shapes) if s.layer == layer]


def _perimeter(s: Shape) -> float:
    d = s.points[1:] - s.points[:-1]
    return float((d ** 2).sum(axis=1).__pow__(0.5).sum())


def similar(drawing: Drawing, ids: list[int], tol: float = 0.01) -> list[int]:
    """Former med samma typ och storlek (±1 %) som någon av de markerade."""
    refs = [drawing.shapes[i] for i in ids if 0 <= i < len(drawing.shapes)]
    out = []
    for i, s in enumerate(drawing.shapes):
        for r in refs:
            if (s.circle is None) != (r.circle is None) or s.closed != r.closed:
                continue
            if s.circle and r.circle:
                if math.isclose(s.circle[2], r.circle[2], rel_tol=tol, abs_tol=0.005):
                    out.append(i)
                    break
            elif math.isclose(_perimeter(s), _perimeter(r), rel_tol=tol):
                out.append(i)
                break
    return out


def describe(drawing: Drawing, ids: list[int]) -> str:
    """Kort beskrivning för statusraden."""
    if not ids:
        return ""
    if len(ids) == 1:
        s = drawing.shapes[ids[0]]
        x0, y0, x1, y1 = s.bounds()
        if s.circle:
            return f"Cirkel Ø{s.circle[2] * 2:.2f} mm, lager {s.layer}"
        kind = "Sluten kontur" if s.closed else "Öppen linje"
        return f"{kind} {x1 - x0:.1f} × {y1 - y0:.1f} mm, längd {_perimeter(s):.1f} mm, lager {s.layer}"
    n_c = sum(1 for i in ids if drawing.shapes[i].circle)
    return f"{len(ids)} former markerade" + (f" ({n_c} cirklar)" if n_c else "")
