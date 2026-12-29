"""Höjdkarta med sond (G38.2): mät ytan och kompensera Z i G-koden.

Används för kretskort och fin gravyr, där 0,1 mm djup måste bli jämnt fast
kopparplattan eller materialet inte ligger helt plant.

Så går det till:
1. ``probe_gcode`` skriver en mätfil. Den känner på ytan i ett rutnät. Den
   första punkten nollställer Z (G10 L20) så att Z = 0 är ytan där.
2. GRBL skriver ut ``[PRB:x,y,z:1]`` för varje mätning. Användaren klistrar
   in loggen från Candle/UGS och ``parse_probe_log`` plockar ut Z-värdena.
3. ``compensate`` lägger till höjdskillnaden (bilinjär interpolation) på alla
   rörelser och delar långa linjer så att Z följer ytan hela vägen.

Kontakten: klämman på fräsen och den andra kabeln på kopparytan (eller på en
aluminiumfolie på materialet). Ingen touch plate behövs för själva kartan, men
plattans tjocklek kan anges om man mäter ovanpå en platta.
"""
from __future__ import annotations

import math
import re

import numpy as np

from .toolpath import Move, RAPID, FEED, PLUNGE


def _fmt(v: float) -> str:
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def make_grid(x0: float, y0: float, x1: float, y1: float, spacing: float) -> dict:
    """Rutnät som täcker området, med högst ``spacing`` mm mellan punkterna."""
    spacing = max(spacing, 1.0)
    nx = max(2, int(math.ceil((x1 - x0) / spacing)) + 1)
    ny = max(2, int(math.ceil((y1 - y0) / spacing)) + 1)
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "nx": nx, "ny": ny, "z": None}


def grid_points(grid: dict) -> list[tuple[float, float]]:
    """Mätpunkterna i ordning (sicksack, så att maskinen åker kort)."""
    xs = np.linspace(grid["x0"], grid["x1"], grid["nx"])
    ys = np.linspace(grid["y0"], grid["y1"], grid["ny"])
    pts = []
    for j, y in enumerate(ys):
        row = xs if j % 2 == 0 else xs[::-1]
        pts += [(float(x), float(y)) for x in row]
    return pts


def probe_area(toolpaths, stock, margin: float = 1.0) -> tuple[float, float, float, float]:
    """Området där fräsen skär (sida 1), lite större, men inom materialet."""
    xs, ys = [], []
    for tp in toolpaths:
        if getattr(tp.operation, "face", 1) != 1:
            continue
        for m in tp.moves:
            if m.kind != RAPID and m.z < 0:
                xs.append(m.x)
                ys.append(m.y)
    if not xs:
        return (0.0, 0.0, stock.width, stock.height)
    return (max(0.0, min(xs) - margin), max(0.0, min(ys) - margin),
            min(stock.width, max(xs) + margin), min(stock.height, max(ys) + margin))


def probe_gcode(grid: dict, project, plate: float = 0.0, search: float = 2.0,
                clearance: float = 1.0) -> str:
    """G-kod som mäter ytan i rutnätet. Första punkten nollställer Z."""
    m = project.machine
    ox, oy, oz = project.stock.origin()
    top = -oz                          # ytan i arbetskoordinater
    feed = _fmt(m.probe_feed)
    pts = grid_points(grid)
    out = ["(Hojdkarta: matning av ytan med sond)",
           f"(Rutnat {grid['nx']} x {grid['ny']} = {len(pts)} punkter)",
           "(Klamman pa frasen, andra kabeln pa kopparytan eller folien)",
           "G21 G90 G94 G54", "M5",
           f"G0 Z{_fmt(m.safe_z - oz)}",
           f"G0 X{_fmt(pts[0][0] - ox)} Y{_fmt(pts[0][1] - oy)}",
           "(Kontrollera kablarna och tryck Start/Resume)",
           "M0",
           # Första mätningen: sök nedåt relativt, eftersom Z inte är nollställd än.
           # Två steg (snabbt, sedan långsamt) så att nollan hamnar på ytan och
           # inte där maskinen stannade efter inbromsningen.
           *m.probe_lines(),
           f"G10 L20 P1 Z{_fmt(top + plate)}",
           f"G0 Z{_fmt(top + plate + clearance)}"]
    for x, y in pts:
        out.append(f"G0 X{_fmt(x - ox)} Y{_fmt(y - oy)}")
        out.append(f"G38.2 Z{_fmt(top + plate - search)} F{feed}")
        out.append(f"G0 Z{_fmt(top + plate + clearance)}")
    out += [f"G0 Z{_fmt(m.safe_z - oz)}",
            "(Klart. Kopiera loggen med alla PRB-rader till programmet)",
            "(Ror inte Z-nollan innan du fraser)",
            "M2"]
    return "\n".join(out) + "\n"


PRB_RE = re.compile(r"\[PRB:\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*:\s*([01])\s*\]")


def parse_probe_log(text: str) -> list[float]:
    """Z-värden (maskinkoordinater) ur GRBL:s [PRB:x,y,z:1]-rader."""
    zs = []
    for m in PRB_RE.finditer(text):
        if m.group(4) == "1":
            zs.append(float(m.group(3)))
    return zs


def apply_log(grid: dict, text: str) -> dict:
    """Fyll i rutnätets höjder från loggen. Höjderna räknas från första punkten."""
    zs = parse_probe_log(text)
    n = grid["nx"] * grid["ny"]
    if len(zs) < n:
        raise ValueError(f"Loggen har {len(zs)} lyckade mätningar, men rutnätet har {n} punkter. "
                         "Kopiera hela loggen från mätfilen (alla rader med PRB).")
    zs = zs[-n:]                       # de sista n: själva rutnätet (efter nollningen)
    ref = zs[0]
    z = np.zeros((grid["ny"], grid["nx"]))
    for (i, (x, y)), v in zip(enumerate(grid_points(grid)), zs):
        j = i // grid["nx"]
        k = i % grid["nx"]
        if j % 2 == 1:
            k = grid["nx"] - 1 - k
        z[j, k] = v - ref
    g = dict(grid)
    g["z"] = z.round(4).tolist()
    return g


def dz_many(grid: dict, x, y) -> np.ndarray:
    """Ytans höjd i punkterna (x, y) jämfört med första punkten, bilinjärt."""
    z = np.asarray(grid["z"], float)
    nx, ny = grid["nx"], grid["ny"]
    fx = (np.asarray(x, float) - grid["x0"]) / max(grid["x1"] - grid["x0"], 1e-9) * (nx - 1)
    fy = (np.asarray(y, float) - grid["y0"]) / max(grid["y1"] - grid["y0"], 1e-9) * (ny - 1)
    fx = np.clip(fx, 0.0, nx - 1.0)
    fy = np.clip(fy, 0.0, ny - 1.0)
    i, j = np.minimum(fx.astype(int), nx - 2), np.minimum(fy.astype(int), ny - 2)
    tx, ty = fx - i, fy - j
    return ((z[j, i] * (1 - tx) + z[j, i + 1] * tx) * (1 - ty)
            + (z[j + 1, i] * (1 - tx) + z[j + 1, i + 1] * tx) * ty)


def dz_at(grid: dict, x: float, y: float) -> float:
    """Ytans höjd i en punkt, se ``dz_many``."""
    return float(dz_many(grid, [x], [y])[0])


def compensate(moves: list[Move], grid: dict, max_seg: float | None = None) -> list[Move]:
    """Lägg till ytans höjd på alla rörelser. Långa skär delas upp i korta bitar."""
    if not grid or grid.get("z") is None or not moves:
        return moves
    if max_seg is None:
        sx = (grid["x1"] - grid["x0"]) / max(grid["nx"] - 1, 1)
        sy = (grid["y1"] - grid["y0"]) / max(grid["ny"] - 1, 1)
        max_seg = max(0.5, min(sx, sy) / 4)
    out = [Move(moves[0].kind, moves[0].x, moves[0].y, moves[0].z, moves[0].f)]
    for a, b in zip(moves, moves[1:]):
        n = 1
        if b.kind in (FEED, PLUNGE):
            n = max(1, int(math.ceil(math.hypot(b.x - a.x, b.y - a.y) / max_seg)))
        for k in range(1, n + 1):
            t = k / n
            out.append(Move(b.kind, a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t,
                            a.z + (b.z - a.z) * t, b.f))
    # Alla punkter på en gång: många gånger snabbare än en i taget
    for m, dz in zip(out, dz_many(grid, [m.x for m in out], [m.y for m in out])):
        m.z += float(dz)
    return out


def summary(grid: dict) -> str:
    z = np.asarray(grid["z"], float)
    return (f"{grid['nx']} x {grid['ny']} punkter, höjdskillnad {z.min():+.3f} till "
            f"{z.max():+.3f} mm (totalt {z.max() - z.min():.3f} mm)")
