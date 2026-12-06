"""Små testmodeller byggda för hand (inga extra bibliotek behövs).

Alla har ovansidan vid Z = 0 och Z negativt nedåt, som en placerad modell."""
import math

import numpy as np


def _quad(a, b, c, d):
    return [[a, b, c], [a, c, d]]


def terrace(xs, ys, H, bottom):
    """Ett block av rätblock: cell (i, j) mellan xs[i]..xs[i+1] och ys[j]..ys[j+1]
    har ovansidan på H[j][i]. Väggar mellan celler med olika höjd, ytterväggar
    och botten."""
    H = np.asarray(H, float)
    ny, nx = H.shape
    t = []
    for j in range(ny):
        for i in range(nx):
            x0, x1, y0, y1, z = xs[i], xs[i + 1], ys[j], ys[j + 1], H[j, i]
            t += _quad((x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z))
            t += _quad((x0, y0, bottom), (x0, y1, bottom), (x1, y1, bottom), (x1, y0, bottom))
            # vägg mot +X
            zn = H[j, i + 1] if i + 1 < nx else bottom
            if zn < z:
                t += _quad((x1, y0, zn), (x1, y1, zn), (x1, y1, z), (x1, y0, z))
            # vägg mot -X
            zn = H[j, i - 1] if i > 0 else bottom
            if zn < z:
                t += _quad((x0, y1, zn), (x0, y0, zn), (x0, y0, z), (x0, y1, z))
            zn = H[j + 1, i] if j + 1 < ny else bottom
            if zn < z:
                t += _quad((x1, y1, zn), (x0, y1, zn), (x0, y1, z), (x1, y1, z))
            zn = H[j - 1, i] if j > 0 else bottom
            if zn < z:
                t += _quad((x0, y0, zn), (x1, y0, zn), (x1, y0, z), (x0, y0, z))
    return np.array(t, float)


def hole_block(size, bottom, r, depth=None, n=64, cx=None, cy=None):
    """Ett fyrkantigt block (size × size) med ett runt hål i mitten.
    depth=None = genomgående, annars blint hål med plan botten."""
    cx = size / 2 if cx is None else cx
    cy = size / 2 if cy is None else cy
    angs = [math.radians(45 + 360 * k / n) for k in range(n)]
    circ, sq = [], []
    for a in angs:
        c, s = math.cos(a), math.sin(a)
        circ.append((cx + r * c, cy + r * s))
        # Strålen från mitten träffar kvadratens kant
        tx = (size - cx) / c if c > 1e-12 else (-cx / c if c < -1e-12 else math.inf)
        ty = (size - cy) / s if s > 1e-12 else (-cy / s if s < -1e-12 else math.inf)
        k = min(tx, ty)
        sq.append((cx + k * c, cy + k * s))
    t = []
    zb = bottom if depth is None else -depth
    for i in range(n):
        j = (i + 1) % n
        (a, b), (c, d) = circ[i], circ[j]
        (e, f), (g, h) = sq[i], sq[j]
        t += _quad((a, b, 0), (e, f, 0), (g, h, 0), (c, d, 0))          # ovansida
        t += _quad((a, b, zb), (c, d, zb), (c, d, 0), (a, b, 0))        # hålets vägg
        if depth is not None:
            t.append([(cx, cy, zb), (a, b, zb), (c, d, zb)])            # hålets botten
            t.append([(cx, cy, bottom), (c, d, bottom), (a, b, bottom)])
        else:
            t += _quad((a, b, bottom), (c, d, bottom), (g, h, bottom), (e, f, bottom))
        if depth is not None:
            t += _quad((a, b, bottom), (c, d, bottom), (g, h, bottom), (e, f, bottom))
    # Ytterväggar
    for (x0, y0), (x1, y1) in (((0, 0), (size, 0)), ((size, 0), (size, size)),
                               ((size, size), (0, size)), ((0, size), (0, 0))):
        t += _quad((x0, y0, bottom), (x1, y1, bottom), (x1, y1, 0), (x0, y0, 0))
    return np.array(t, float)
