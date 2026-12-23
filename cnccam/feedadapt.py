"""Matning efter ingrepp: varje bit av banan får sin egen matning.

Matningen för ett verktyg (F) räknas från spånbelastningen och gäller för ett
vanligt skär. Längs en bana varierar ändå hur mycket av fräsens omkrets som
skär (ingreppet):

* **Litet sidsteg** (adaptiv rensning, trokoider, ringar med litet sidsteg,
  sista varvet längs väggen): spånan blir tunnare än matning per skär, så
  fräsen gnider i stället för att skära. Den blir varm, bränner trä och
  smälter plast. Här höjs matningen så att spånan blir lika tjock som avsett
  (spånförtunning, se nedan), dock högst ``feed_boost`` gånger.
* **Fullt spår** mitt i en lättare bana (första varvet i en ficka, inre hörn
  i ringar): båda sidor av fräsen skär och kraften blir ungefär dubbelt så
  stor som vid halvt ingrepp. På en 3018 böjer sig ramen och fräsen, så här
  sänks matningen till ``slot_feed`` gånger F. Går nästan hela bearbetningen i
  fullt spår (en profil) är F redan valt för det och sänks inte.

Ingreppet mäts med en höjdkarta av materialet (samma som simuleringen): för
varje punkt längs banan kollas hur stor del av fräsens främre halva som har
material framför sig. Höjdkartan fräses ner i takt med banan, och tidigare
bearbetningar räknas in, så en finfräsning efter grovfräsning ses som ett
lätt skär.

Spånförtunning (radiellt ingrepp ae, fräsdiameter D, a = ae/D):

    största spåntjocklek = 2 · fz · √(a · (1 − a))       (a ≤ 0,5)

Matningen multipliceras med 1 / (2 · √(a · (1 − a))): 10 % sidsteg ger 1,67×,
20 % ger 1,25×, 40 % ger 1,02×.

Bara planfräsar mäts. Kulfräsar och V-fräsar (3D fin, V-carve, fasning) har
andra regler för spåntjocklek och behåller sin matning, men fräser ändå ner
höjdkartan så att bearbetningar efter dem ses rätt. Nedmatning, ramper och
snabbförflyttningar ändras inte (ramper kan bara sänkas, aldrig höjas).
"""
from __future__ import annotations

import hashlib
import math
from collections import OrderedDict

import numpy as np

from .project import Stock
from . import progress
from .tools import FLAT, BALL, VBIT
from .toolpath import FEED, RAPID, Move, Toolpath

N_ARC = 37               # punkter på fräsens främre halva (5° mellan)
SLOT_START = 0.75        # sänkningen börjar vid så här stort ingrepp (andel av D)
SLOT_FULL = 0.95         # ... och är full härifrån
MATERIAL_TOL = 0.03      # mm: material måste stå så här mycket över fräsens botten
MIN_RUN = 3.0            # mm: kortare höjningar än så görs inte (GRBL ska inte hacka)
FEED_STEP = 10.0         # mm/min: matningen avrundas så här
# Faktorn avrundas nedåt till ett av stegen (färre F-byten, så bågarna G2/G3 hålls ihop)
LEVELS = (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8,
          1.9, 2.0)


def feed_factor(a, boost_max: float = 1.5, slot_feed: float = 0.8) -> np.ndarray:
    """Matningsfaktor för radiellt ingrepp ``a`` = ae/D (0 = luft, 1 = fullt spår)."""
    a = np.clip(np.asarray(a, float), 0.0, 1.0)
    k = np.ones_like(a)
    thin = a < 0.5
    kr = 2.0 * np.sqrt(a[thin] * (1.0 - a[thin]))
    k[thin] = np.minimum(1.0 / np.maximum(kr, 1e-9), boost_max)
    heavy = a > SLOT_START
    w = np.clip((a[heavy] - SLOT_START) / (SLOT_FULL - SLOT_START), 0.0, 1.0)
    k[heavy] = 1.0 - (1.0 - slot_feed) * w
    return k


class _Stock:
    """Höjdkarta som fräses ner av banorna, med uppslag av punkter."""

    def __init__(self, stock: Stock, res: float):
        from .simulation import HeightMap
        cells = stock.width * stock.height / (res * res)
        if cells > 4_000_000:
            res = math.sqrt(stock.width * stock.height / 4_000_000)
        self.hm = HeightMap(stock, res)
        self.dx = stock.width / self.hm.nx
        self.dy = stock.height / self.hm.ny

    def height(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        i = np.floor(x / self.dx).astype(int)
        j = np.floor(y / self.dy).astype(int)
        ok = (i >= 0) & (i < self.hm.nx) & (j >= 0) & (j < self.hm.ny)
        h = np.full(x.shape, -np.inf)
        h[ok] = self.hm.z[j[ok], i[ok]]
        return h

    def cut(self, tool, a: Move, b: Move):
        self.cut_many(tool, [a], [b])

    def cut_many(self, tool, A: list[Move], B: list[Move]):
        """Fräs ner flera rörelser i följd (som HeightMap.apply, men alla på en gång)."""
        hm = self.hm
        r = tool.diameter / 2
        a = np.array([(m.x, m.y, m.z) for m in A], float)
        b = np.array([(m.x, m.y, m.z) for m in B], float)
        if min(a[:, 2].min(), b[:, 2].min()) >= 0:
            return
        x0, x1 = min(a[:, 0].min(), b[:, 0].min()), max(a[:, 0].max(), b[:, 0].max())
        y0, y1 = min(a[:, 1].min(), b[:, 1].min()), max(a[:, 1].max(), b[:, 1].max())
        i0, i1, j0, j1 = hm._window(x0, y0, x1, y1, r)
        if i0 >= i1 or j0 >= j1:
            return
        X = hm.xs[i0:i1][None, :, None]
        Y = hm.ys[j0:j1][:, None, None]
        ax, ay, az = a[:, 0], a[:, 1], a[:, 2]
        vx, vy, vz = b[:, 0] - ax, b[:, 1] - ay, b[:, 2] - az
        L2 = vx * vx + vy * vy
        with np.errstate(invalid="ignore", divide="ignore"):
            t = np.where(L2 > 1e-12, ((X - ax) * vx + (Y - ay) * vy) / np.where(L2 > 1e-12, L2, 1.0), 0.0)
        t = np.clip(t, 0.0, 1.0)
        d = np.hypot(X - (ax + t * vx), Y - (ay + t * vy))
        zc = np.where(L2 > 1e-12, az + t * vz, np.minimum(az, b[:, 2]))
        if tool.type == BALL:
            prof = r - np.sqrt(np.maximum(r * r - d * d, 0.0))
        elif tool.type == VBIT:
            half = math.radians(max(tool.angle, 1.0) / 2)
            prof = np.maximum(d - tool.tip / 2, 0.0) / math.tan(half)
        else:
            prof = 0.0
        cut = np.where(d <= r, np.maximum(zc + prof, hm.bottom), np.inf).min(axis=2)
        win = hm.z[j0:j1, i0:i1]
        np.minimum(win, cut.astype(np.float32), out=win)


def engagement(st: _Stock, px, py, pz, ux, uy, r: float) -> np.ndarray:
    """Radiellt ingrepp ae/D i punkterna (px, py) på höjd pz med riktning (ux, uy)."""
    th = np.linspace(-math.pi / 2, math.pi / 2, N_ARC)
    c, s = np.cos(th), np.sin(th)
    # Främre halvan: framåt (u) och åt sidorna (normalen n = (-uy, ux))
    qx = px[:, None] + r * (c[None, :] * ux[:, None] - s[None, :] * uy[:, None])
    qy = py[:, None] + r * (c[None, :] * uy[:, None] + s[None, :] * ux[:, None])
    h = st.height(qx.ravel(), qy.ravel()).reshape(qx.shape)
    hit = h > (pz[:, None] + MATERIAL_TOL)
    phi = math.pi * hit.sum(axis=1) / N_ARC          # ingreppsvinkel, 0..π
    return (1.0 - np.cos(phi)) / 2.0


def _sample_ds(tool) -> float:
    return min(1.0, max(0.2, tool.radius / 3))


def _measure(mv, batch, st, r, ds, out):
    pts, owners = [], []
    for i in batch:
        a, b = mv[i - 1], mv[i]
        if b.kind != FEED:
            continue
        dx, dy = b.x - a.x, b.y - a.y
        L = math.hypot(dx, dy)
        if L <= 1e-6:
            continue
        n = max(1, int(round(L / ds)))
        t = (np.arange(n) + 0.5) / n
        pts.append(np.column_stack([a.x + t * dx, a.y + t * dy, a.z + t * (b.z - a.z),
                                    np.full(n, dx / L), np.full(n, dy / L)]))
        owners.append((i, t, L, abs(b.z - a.z) > 1e-6))
    if not pts:
        return
    P = np.concatenate(pts)
    # Ett halvt rutsteg innanför kanten: rutor som bara delvis är fräsade räknas
    # annars som hela, och ingreppet blir lite för stort
    ae = engagement(st, P[:, 0], P[:, 1], P[:, 2], P[:, 3], P[:, 4], r - 0.5 * st.dx)
    k = 0
    for i, t, L, ramp in owners:
        out[i] = (t, ae[k:k + len(t)], L, ramp)
        k += len(t)


def _evaluate(tp: Toolpath, st: _Stock, boost_max, slot_feed, prog=(0, 1)):
    """Gå igenom banan, mät ingreppet före varje rörelse och fräs sedan ner den.

    Returnerar {rörelseindex: (t-värden, faktorer)} för de rörelser som får ny matning."""
    tool = tp.tool
    mv = tp.moves
    measure = tool.type == FLAT
    r = tool.radius
    ds = _sample_ds(tool)
    out = {}
    # Rörelserna tas i små grupper (högst en fräsradie lång): alla punkter i
    # gruppen mäts mot materialet före gruppen, sedan fräses gruppen ner på en
    # gång. Det är mycket snabbare än en rörelse i taget och kan bara ge lite för
    # högt ingrepp i skarpa svängar, alltså lägre (säkrare) matning.
    batch: list[int] = []
    blen = 0.0
    i = 1
    n_mv = len(mv)
    while i <= n_mv:
        b = mv[i] if i < n_mv else None
        if b is not None and b.kind != RAPID and blen < r:
            a = mv[i - 1]
            batch.append(i)
            blen += math.hypot(b.x - a.x, b.y - a.y)
            i += 1
            continue
        if batch:
            progress.step((prog[0] + i / n_mv) / prog[1])
            if measure:
                _measure(mv, batch, st, r, ds, out)
            st.cut_many(tool, [mv[j - 1] for j in batch], [mv[j] for j in batch])
            batch, blen = [], 0.0
        if b is not None and b.kind == RAPID:
            i += 1
        elif b is None:
            break
    if not out:
        return out
    # Går nästan hela bearbetningen i fullt spår (en profil) är F redan en
    # spårmatning: sänk inte. Annars är fullt spår en kraftspik som sänks.
    a_all = np.concatenate([e[1] for e in out.values()])
    w_all = np.concatenate([np.full(len(e[1]), e[2] / len(e[1])) for e in out.values()])
    order = np.argsort(a_all)
    cw = np.cumsum(w_all[order])
    median = a_all[order][np.searchsorted(cw, cw[-1] / 2)]
    slot = 1.0 if median > SLOT_START else slot_feed
    keys = list(out)
    ks = feed_factor(np.concatenate([out[i][1] for i in keys]), boost_max, slot)
    pos = 0
    for i in keys:
        t, ae, L, ramp = out[i]
        k = ks[pos:pos + len(t)]
        pos += len(t)
        if ramp:
            k = np.minimum(k, 1.0)                  # ramp: aldrig snabbare
        out[i] = (t, k, L)
    return out


def _smooth(mv, ev, ds):
    """Ta bort korta höjningar: varje punkt får det minsta värdet inom ±MIN_RUN/2
    längs banan (inom samma följd av matningsrörelser)."""
    from scipy.ndimage import minimum_filter1d
    idx = sorted(ev)
    chains, cur = [], []
    for i in idx:
        if cur and i != cur[-1] + 1:
            chains.append(cur)
            cur = []
        cur.append(i)
    if cur:
        chains.append(cur)
    for ch in chains:
        pos, ks, owner = [], [], []
        s0 = 0.0
        for i in ch:
            t, k, L = ev[i]
            pos.append(s0 + t * L)
            ks.append(k)
            owner.append(np.full(len(t), i))
            s0 += L
        pos = np.concatenate(pos)
        ks = np.concatenate(ks)
        owner = np.concatenate(owner)
        h = ds / 2
        grid = np.arange(0.0, s0 + h, h)
        near = np.clip(np.searchsorted(pos, grid), 0, len(pos) - 1)
        left = np.clip(near - 1, 0, len(pos) - 1)
        near = np.where(np.abs(pos[left] - grid) < np.abs(pos[near] - grid), left, near)
        kg = minimum_filter1d(ks[near], size=max(1, int(round(max(MIN_RUN, 2 * ds) / h)) | 1), mode="nearest")
        gi = np.clip(np.round(pos / h).astype(int), 0, len(grid) - 1)
        ksm = _quantize(np.minimum(ks, kg[gi]))
        for i in ch:
            sel = owner == i
            t, _, L = ev[i]
            ev[i] = (t, ksm[sel], L)


def _quantize(k: np.ndarray) -> np.ndarray:
    lv = np.asarray(LEVELS)
    i = np.searchsorted(lv, k + 1e-9, side="right") - 1
    return lv[np.clip(i, 0, len(lv) - 1)]


def _rebuild(mv, ev, fmax):
    """Nya rörelser: dela en rörelse där matningen ändras."""
    out = [mv[0]] if mv else []
    for i in range(1, len(mv)):
        b = mv[i]
        if i not in ev:
            out.append(b)
            continue
        a = mv[i - 1]
        t, k, _ = ev[i]
        # Avrunda till jämna steg (färre F-byten), men lämna matningen helt orörd
        # där faktorn är 1. Låga matningar avrundas till hela mm/min: förr blev
        # 15 mm/min 20, och allt under 10 blev 10.
        f = b.f * k
        step = np.where(f < 10 * FEED_STEP, 1.0, FEED_STEP)
        f = np.where(np.abs(k - 1.0) < 1e-9, b.f, np.maximum(np.round(f / step), 1.0) * step)
        f = np.minimum(f, max(fmax, 1.0))
        # Dela mellan två punkter med olika matning
        cuts = [j for j in range(1, len(f)) if f[j] != f[j - 1]]
        starts = [0] + cuts
        ends = cuts + [len(f)]
        for s, e in zip(starts, ends):
            te = 1.0 if e == len(f) else (t[e - 1] + t[e]) / 2
            out.append(Move(FEED, a.x + te * (b.x - a.x), a.y + te * (b.y - a.y),
                            a.z + te * (b.z - a.z), float(f[s])))
    return out


_CACHE: "OrderedDict[str, tuple]" = OrderedDict()
_CACHE_SIZE = 24
_CACHE_BYTES = 150_000_000     # höjdkartorna kan vara 16 MB styck


def adapt_feeds(toolpaths: list[Toolpath], project) -> None:
    """Sätt matning efter ingrepp på banorna (ändrar dem på plats).

    Banorna fräser ner en gemensam höjdkarta i ordning. Sida 2 (tvåsidigt) och
    varje vy i Runt om får en egen, orörd höjdkarta: det ger lite för högt
    ingrepp där materialet redan är borta, alltså en lägre (säkrare) matning."""
    m = project.machine
    if not getattr(m, "feed_adapt", True):
        return
    boost = max(1.0, float(getattr(m, "feed_boost", 1.5)))
    slot = min(1.0, max(0.3, float(getattr(m, "slot_feed", 0.8))))
    fmax = 0.95 * min(m.rapid_rate, getattr(m, "rapid_y", m.rapid_rate))
    flat = [tp.tool.diameter for tp in toolpaths if tp.tool.type == FLAT and tp.moves]
    if not flat:
        return
    res = min(0.1, max(0.04, min(flat) / 32))
    s = project.stock
    maps: dict = {}
    chain: dict = {}          # nyckel för allt som fräst respektive höjdkarta hittills
    n_total = max(1, len(toolpaths))
    for n_done, tp in enumerate(toolpaths):
        if getattr(tp, "feed_adapted", False) or not tp.moves:
            continue
        mkey = (getattr(tp.operation, "face", 1), getattr(tp, "side", 1))
        on = getattr(tp.operation, "adapt_feed", True)
        h = hashlib.sha1(repr((chain.get(mkey), s.width, s.height, s.thickness, res, boost,
                               slot, fmax, on, tp.tool.type, tp.tool.diameter, tp.tool.angle,
                               tp.tool.tip)).encode())
        h.update(np.array([(m.x, m.y, m.z, m.f) for m in tp.moves], float).tobytes())
        h.update("".join(m.kind[0] for m in tp.moves).encode())
        key = h.hexdigest()
        chain[mkey] = key
        hit = _CACHE.get(key)
        if hit is not None:
            # Samma bana efter samma tidigare banor som förra gången (vanligt i
            # programmet: man ändrar en bearbetning och resten räknas om)
            moves, rng, zmap = hit
            _CACHE.move_to_end(key)
            tp.moves = list(moves)
            if rng is not None:
                tp.feed_range = rng
            tp.feed_adapted = True
            st = maps.setdefault(mkey, _Stock(s, res))
            st.hm.z = zmap.copy()
            continue
        st = maps.setdefault(mkey, _Stock(s, res))
        if not on:
            # Ingen ändring, men materialet fräses ändå bort
            mv = tp.moves
            for i in range(1, len(mv), 64):
                pairs = [(mv[j - 1], mv[j]) for j in range(i, min(i + 64, len(mv)))
                         if mv[j].kind != RAPID]
                if pairs:
                    st.cut_many(tp.tool, [p[0] for p in pairs], [p[1] for p in pairs])
        else:
            ev = _evaluate(tp, st, boost, slot, (n_done, n_total))
            if ev:
                _smooth(tp.moves, ev, _sample_ds(tp.tool))
                allk = np.concatenate([e[1] for e in ev.values()])
                tp.feed_range = (float(allk.min()), float(allk.max()))
                tp.moves = _rebuild(tp.moves, ev, fmax)
        tp.feed_adapted = True
        _CACHE[key] = (list(tp.moves), getattr(tp, "feed_range", None), st.hm.z.copy())
        while len(_CACHE) > 1 and (len(_CACHE) > _CACHE_SIZE or sum(
                e[2].nbytes for e in _CACHE.values()) > _CACHE_BYTES):
            _CACHE.popitem(last=False)
