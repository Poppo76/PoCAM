"""Snabb nedfräsning av höjdkartan: många rörelser åt gången (2.8).

``HeightMap.apply`` tar en rörelse i taget. En 3D-finfräsning har tiotusentals
korta rörelser, och då går nästan all tid åt till att starta varje liten
numpy-beräkning. Här räknas rörelser med lika stor ruta tillsammans i en enda
beräkning. Att fräsa är att ta det lägsta värdet, så ordningen spelar ingen
roll för materialet.

Ordningen spelar däremot roll för kontrollerna (krock, inskärning i modellen,
skaft och spännhylsa, spännjärn). Därför kollas varje bunt först med ett grovt
test som aldrig missar något. Kan något finnas där körs bunten om en rörelse i
taget med ``HeightMap.apply``, så att varningarna blir exakt desamma.
"""
from __future__ import annotations

import math

import numpy as np

from .toolpath import RAPID
from .tools import BALL, VBIT, holder_radius

CHUNK = 512               # högst så många rörelser per bunt
BATCH_CELLS = 120_000     # så många rutor räknas på en gång (ryms i processorns cache)
HOLDER_CHUNK = 64         # kortare bunter när skaft/hylsa kan ta i materialet
ROUND = 6                 # rutornas storlek avrundas uppåt, så att fler blir lika


class Packed:
    """Stegen som numpy-tabeller, och var en ny bunt måste börja."""

    def __init__(self, steps):
        n = len(steps)
        self.steps = steps
        self.n = n
        self.p = np.array([(s.x0, s.y0, s.z0, s.x1, s.y1, s.z1) for s in steps],
                          float).reshape(n, 6)
        self.rapid = np.array([s.kind == RAPID for s in steps], bool)
        self.zmin = np.minimum(self.p[:, 2], self.p[:, 5]) if n else np.zeros(0)
        # Rörelser helt ovanför materialet gör ingenting (och kan inte krocka i det)
        self.skip = self.zmin >= 0
        # Ny bunt vid verktygs-, bearbetnings- eller sidbyte
        key = [(id(s.tool), s.op_index, s.side) for s in steps]
        self.brk = np.array([i for i in range(1, n) if key[i] != key[i - 1]] + [n], int)

    def group_end(self, i: int) -> int:
        """Första steget efter ``i`` med annat verktyg, annan bearbetning eller sida."""
        return int(self.brk[np.searchsorted(self.brk, i, side="right")])


def lower(z: np.ndarray, dx: float, dy: float, p: np.ndarray, tool, bottom: float) -> tuple | None:
    """Fräs ner höjdkartan ``z`` [Y, X] med rörelserna ``p`` (n × 6) och ett verktyg.

    Rutornas mitt ligger på (i + 0,5) · dx. Ger samma resultat som att köra
    ``HeightMap.apply`` på varje rörelse. Returnerar området (i0, i1, j0, j1)
    som kan ha ändrats, eller None."""
    ny, nx = z.shape
    r = tool.diameter / 2
    i0 = np.maximum(0, ((np.minimum(p[:, 0], p[:, 3]) - r) / dx).astype(int))
    i1 = np.minimum(nx, ((np.maximum(p[:, 0], p[:, 3]) + r) / dx).astype(int) + 2)
    j0 = np.maximum(0, ((np.minimum(p[:, 1], p[:, 4]) - r) / dy).astype(int))
    j1 = np.minimum(ny, ((np.maximum(p[:, 1], p[:, 4]) + r) / dy).astype(int) + 2)
    ok = (i1 > i0) & (j1 > j0)
    if not ok.all():
        if not ok.any():
            return None
        p, i0, i1, j0, j1 = p[ok], i0[ok], i1[ok], j0[ok], j1[ok]
    area = int(i0.min()), int(i1.max()), int(j0.min()), int(j1.max())
    kx = np.minimum(nx, -(-(i1 - i0) // ROUND) * ROUND)
    ky = np.minimum(ny, -(-(j1 - j0) // ROUND) * ROUND)
    # Rutan får sticka in åt vänster/neråt vid kanten; bara rutor inom radien räknas
    i0 = np.minimum(i0, nx - kx)
    j0 = np.minimum(j0, ny - ky)
    code = kx * (ny + 1) + ky
    order = np.argsort(code, kind="stable")
    cuts = np.flatnonzero(np.diff(code[order])) + 1
    for grp in np.split(order, cuts):
        w, h = int(kx[grp[0]]), int(ky[grp[0]])
        size = max(1, BATCH_CELLS // (w * h))
        for a in range(0, len(grp), size):
            g = grp[a:a + size]
            cut = _cut(p[g], i0[g], j0[g], w, h, dx, dy, tool, bottom)
            for c, jj, ii in zip(cut, j0[g].tolist(), i0[g].tolist()):
                win = z[jj:jj + h, ii:ii + w]
                np.minimum(win, c, out=win)
    return area


def _cut(p, i0, j0, w, h, dx, dy, tool, bottom) -> np.ndarray:
    """Skärets höjd (n, h, w) för varje rörelse i sin ruta, +inf utanför radien."""
    r = tool.diameter / 2
    f = np.float32
    # Räkna från varje rörelses start: små tal, så att 32 bitar räcker
    X = (((i0[:, None] + np.arange(w)) + 0.5) * dx - p[:, :1]).astype(f)[:, None, :]
    Y = (((j0[:, None] + np.arange(h)) + 0.5) * dy - p[:, 1:2]).astype(f)[:, :, None]
    ax = p[:, 3] - p[:, 0]
    ay = p[:, 4] - p[:, 1]
    L2 = ax * ax + ay * ay
    flat = L2 <= 1e-12                         # rakt ner (eller stilla)
    inv = np.where(flat, 0.0, 1.0 / np.where(flat, 1.0, L2))
    z0, z1 = p[:, 2], p[:, 5]
    zs = np.where(flat, np.minimum(z0, z1), z0)
    dz = np.where(flat, 0.0, z1 - z0)

    def c(v):
        return v.astype(f)[:, None, None]
    tu = X * c(ax * inv) + Y * c(ay * inv)
    t = np.clip(tu, f(0), f(1))
    ex = X - t * c(ax)
    ey = Y - t * c(ay)
    ex *= ex
    ey *= ey
    d2 = np.add(ex, ey, out=ex)
    out = d2 > f(r * r)
    if tool.type == BALL:
        prof = f(r) - np.sqrt(np.maximum(f(r * r) - d2, f(0)))
        cut = prof
        cut += c(zs)
        if dz.any():
            cut += t * c(dz)
    elif tool.type == VBIT:
        k = 1.0 / math.tan(math.radians(max(tool.angle, 1.0) / 2))
        cut = np.maximum(np.sqrt(d2) - f(tool.tip / 2), f(0)) * f(k)
        cut += c(zs)
        if dz.any():
            cut += t * c(dz)
    else:
        slope = np.abs(dz) > 1e-9
        if slope.any():
            # Planfräs på en sluttande rörelse: lägsta läget där fräsen täcker rutan
            perp = X * X + Y * Y - tu * tu * c(L2)
            hh = np.sqrt(np.maximum(f(r * r) - perp, f(0)) * c(inv))
            tt = np.clip(np.where((dz < 0)[:, None, None], tu + hh, tu - hh), f(0), f(1))
            cut = c(zs) + tt * c(dz)
        else:
            cut = np.broadcast_to(c(zs), d2.shape).copy()
    np.maximum(cut, f(bottom), out=cut)
    cut[out] = np.inf
    return cut


HOLDER_CELL = 0.4         # mm: spännhylsan (ca 16 mm) kollas mot en grövre karta


def _near(Z, dx, dy, p, reach, base, tol, inner=0.0):
    """Hur långt upp i skaftet/hylsan materialet ``Z`` når för varje rörelse.

    Kollar rutor på avståndet ``inner`` … ``reach`` från rörelsen. Verktygets del
    börjar ``base`` ovanför spetsen. Returnerar (djup, x, y, höjd) per rörelse;
    djupet är -inf där inget tar i."""
    ny, nx = Z.shape
    n = len(p)
    out = np.full((n, 4), -np.inf)
    i0 = np.maximum(0, ((np.minimum(p[:, 0], p[:, 3]) - reach) / dx).astype(int))
    i1 = np.minimum(nx, ((np.maximum(p[:, 0], p[:, 3]) + reach) / dx).astype(int) + 2)
    j0 = np.maximum(0, ((np.minimum(p[:, 1], p[:, 4]) - reach) / dy).astype(int))
    j1 = np.minimum(ny, ((np.maximum(p[:, 1], p[:, 4]) + reach) / dy).astype(int) + 2)
    ok = np.flatnonzero((i1 > i0) & (j1 > j0))
    kx = np.minimum(nx, -(-(i1 - i0) // ROUND) * ROUND)
    ky = np.minimum(ny, -(-(j1 - j0) // ROUND) * ROUND)
    i0 = np.minimum(i0, nx - kx)
    j0 = np.minimum(j0, ny - ky)
    code = (kx * (ny + 1) + ky)[ok]
    f = np.float32
    for cv in np.unique(code):
        grp = ok[code == cv]
        w, h = int(kx[grp[0]]), int(ky[grp[0]])
        size = max(1, BATCH_CELLS // (w * h))
        for a in range(0, len(grp), size):
            g = grp[a:a + size]
            q = p[g]
            ii = i0[g][:, None] + np.arange(w)
            jj = j0[g][:, None] + np.arange(h)
            win = Z[jj[:, :, None], ii[:, None, :]]
            low = np.minimum(q[:, 2], q[:, 5]) + base + tol
            some = win.max(axis=(1, 2)) > low
            if not some.any():
                continue
            g, q, ii, jj, win = g[some], q[some], ii[some], jj[some], win[some]
            X = ((ii + 0.5) * dx - q[:, :1]).astype(f)[:, None, :]
            Y = ((jj + 0.5) * dy - q[:, 1:2]).astype(f)[:, :, None]
            v = (q[:, 3:] - q[:, :3])
            L2 = v[:, 0] ** 2 + v[:, 1] ** 2
            flat = L2 <= 1e-12
            inv = np.where(flat, 0.0, 1.0 / np.where(flat, 1.0, L2))

            def c(u):
                return u.astype(f)[:, None, None]
            t = np.clip(X * c(v[:, 0] * inv) + Y * c(v[:, 1] * inv), f(0), f(1))
            ex, ey = X - t * c(v[:, 0]), Y - t * c(v[:, 1])
            d2 = ex * ex + ey * ey
            zc = (c(np.where(flat, np.minimum(q[:, 2], q[:, 5]), q[:, 2]))
                  + t * c(np.where(flat, 0.0, v[:, 2])))
            over = win - zc - f(base)
            bad = (d2 > f(reach * reach)) | (over <= f(tol))
            if inner > 0:
                bad |= d2 <= f(inner * inner)
            over[bad] = -np.inf
            m = over.reshape(len(g), -1).argmax(axis=1)
            k = np.arange(len(g))
            jm, im = m // w, m % w
            out[g, 0] = over[k, jm, im]
            out[g, 1] = (ii[k, im] + 0.5) * dx
            out[g, 2] = (jj[k, jm] + 0.5) * dy
            out[g, 3] = win[k, jm, im]
    return out


def _coarse_max(hm, k: int, x0, y0, x1, y1):
    """Högsta materialet i varje k × k-ruta i området. (karta, i, j) där i, j är hörnet."""
    a0, b0 = max(0, int(x0 / hm.dx) // k), max(0, int(y0 / hm.dy) // k)
    a1 = min(hm.nx, (int(x1 / hm.dx) // k + 2) * k)
    b1 = min(hm.ny, (int(y1 / hm.dy) // k + 2) * k)
    if a1 <= a0 * k or b1 <= b0 * k:
        return None
    w = hm.z[b0 * k:b1, a0 * k:a1]
    m = np.maximum.reduceat(w, np.arange(0, w.shape[0], k), axis=0)
    return np.maximum.reduceat(m, np.arange(0, w.shape[1], k), axis=1), a0, b0


def _check_holder(hm, p: np.ndarray, tool, op: int) -> None:
    """Skaft och spännhylsa mot materialet som finns när bunten börjar.

    Samma kontroll som ``HeightMap._check_holder``, men för många rörelser på en
    gång. Hylsan är stor och kollas mot rutor på ca 0,4 mm (högsta värdet i varje)."""
    fl, so = tool.flute_len(), tool.stickout_len()
    zlow = np.minimum(p[:, 2], p[:, 5])
    tol = 0.05
    r = tool.diameter / 2
    rs = max(tool.shank_d() / 2, r)
    hits = np.full((len(p), 4), -np.inf)
    what = np.full(len(p), "hylsa", object)
    deep = np.flatnonzero(zlow + so < -tol)
    if len(deep):
        rh = holder_radius(tool)
        q = p[deep]
        k = max(1, int(round(HOLDER_CELL / max(hm.dx, hm.dy))))
        cm = _coarse_max(hm, k, q[:, [0, 3]].min() - rh, q[:, [1, 4]].min() - rh,
                         q[:, [0, 3]].max() + rh, q[:, [1, 4]].max() + rh)
        if cm is not None:
            Z, a0, b0 = cm
            off = np.array([a0 * k * hm.dx, b0 * k * hm.dy, 0.0] * 2)
            res = _near(Z, k * hm.dx, k * hm.dy, q - off, rh, so, tol)
            res[:, 1] += off[0]
            res[:, 2] += off[1]
            hits[deep] = res
    if rs > r + 1e-6:                          # lika smalt skaft som skär når aldrig först
        cell = max(hm.dx, hm.dy)
        rest = np.flatnonzero((zlow + fl < -tol) & ~np.isfinite(hits[:, 0]))
        if len(rest) and rs - 0.5 * cell > 0:
            hits[rest] = _near(hm.z, hm.dx, hm.dy, p[rest], rs - 0.5 * cell, fl, tol)
            what[rest] = "skaft"
    for i in np.flatnonzero(np.isfinite(hits[:, 0])):
        d, x, y, z = hits[i]
        hm._note(hm.holder, hm.holder_marks, op, d, x, y, z, what[i])


def _near_clamps(hm, pk: Packed, idx: np.ndarray) -> np.ndarray:
    """Stegen som kan ta i något spännjärn (räknat med verktygets största bredd)."""
    from .clamps import _seg_hits, reach
    tool = pk.steps[idx[0]].tool
    hit = np.zeros(len(idx), bool)
    for c in hm.clamps:
        low = pk.zmin[idx] < c["z"]
        if low.any():
            q = pk.p[idx[low]]
            hit[low] |= _seg_hits(q[:, :2], q[:, 3:5], c, reach(tool, float(q[:, [2, 5]].min()), c))
    return idx[hit]


def advance(hm, pk: Packed, a: int, b: int) -> None:
    """Kör stegen a … b på höjdkartan ``hm`` (samma resultat som ``apply`` på vart och ett)."""
    steps = pk.steps
    clamps = bool(hm.clamps)
    while a < b:
        e = min(b, a + CHUNK, pk.group_end(a))
        idx = np.arange(a, e)
        if clamps:
            # Verktyget nära ett spännjärn (även ovanför materialet): en i taget
            for i in _near_clamps(hm, pk, idx):
                hm._check_clamps(steps[i])
        live = idx[~pk.skip[a:e]]
        # Snabbförflyttningar nere i materialet ska se materialet som det är just då
        stops = live[pk.rapid[live]]
        lo = 0
        for s in stops:
            hi = int(np.searchsorted(live, s))
            _feed(hm, pk, live[lo:hi])
            hm.apply(steps[s], clamps=False)
            lo = hi + 1
        _feed(hm, pk, live[lo:])
        a = e


def _feed(hm, pk: Packed, idx: np.ndarray, holder: bool = True) -> None:
    """Fräsrörelser (inga snabbförflyttningar) med samma verktyg, i ordning."""
    if len(idx) == 0:
        return
    p = pk.p[idx]
    tool = pk.steps[idx[0]].tool
    if holder:
        # Kontrollen ser materialet som det är när bunten börjar: korta bunter
        # när verktyget går så djupt att skaftet eller hylsan kan ta i
        if float(p[:, [2, 5]].min()) + min(tool.flute_len(), tool.stickout_len()) < -0.05:
            for q in np.array_split(idx, -(-len(idx) // HOLDER_CHUNK)):
                _check_holder(hm, pk.p[q], tool, pk.steps[q[0]].op_index)
                _feed(hm, pk, q, holder=False)
            return
    if hm._gouge_z is None:
        lower(hm.z, hm.dx, hm.dy, p, tool, hm.bottom)
        return
    r = tool.diameter / 2
    i0, i1, j0, j1 = hm._window(p[:, [0, 3]].min(), p[:, [1, 4]].min(),
                                p[:, [0, 3]].max(), p[:, [1, 4]].max(), r)
    if i0 >= i1 or j0 >= j1:
        return
    win = hm.z[j0:j1, i0:i1]
    before = win.copy()
    lower(hm.z, hm.dx, hm.dy, p, tool, hm.bottom)
    if not ((win < hm._gouge_z[j0:j1, i0:i1]) & (win < before)).any():
        return
    win[:] = before                            # inskärning: ringa in var det händer
    if len(idx) > 16:
        for q in np.array_split(idx, 8):
            _feed(hm, pk, q, holder=False)
        return
    for i in idx:
        hm.apply(pk.steps[i], clamps=False, holder=False)
