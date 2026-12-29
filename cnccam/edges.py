"""Rena kanter: mjuk in- och utkörning (båge) och hörnfrigång (dogbone/T-bone).

Mjuk in- och utkörning
    När fräsen går rakt ner på konturen står den still ett ögonblick mot
    väggen och lämnar ett märke. Med in- och utkörning går fräsen ner en bit
    ut i spillmaterialet och glider sedan in mot konturen i en kvartsbåge som
    möter väggen tangentiellt. När varvet är klart glider den ut i en båge
    igen. Väggen får aldrig en nedgång eller ett stopp.

Hörnfrigång
    En rund fräs kan aldrig göra ett skarpt innerhörn: det blir en radie lika
    stor som fräsens. Ska en annan del (t.ex. en sponthylla eller en tapp)
    passa i hörnet fräses en liten urgröpning i hörnet:

    * Dogbone: fräsen går diagonalt in i hörnet tills den når hörnets spets.
    * T-bone: fräsen går rakt ut i änden (längs den längre sidan), så att
      långsidorna förblir raka och urgröpningen döljs av delen som sätts i.

Allt är ren geometri (numpy + Shapely); rörelserna byggs i toolpath.py.
"""
from __future__ import annotations

import math

import numpy as np
from shapely.geometry import LineString, Point

RELIEF_NAMES = {"off": "Av",
                "dogbone": "Dogbone (diagonalt in i hörnet)",
                "tbone": "T-bone (rakt ut i änden)"}
# Hörn som är trubbigare än så här lämnar så lite material (< 0,13 × fräsradien)
# att de inte behöver frigång. Det håller också fasetterna på cirklar och bågar borta.
MAX_CORNER_ANGLE = 135.0


# ---------------------------------------------------------------------- hörnfrigång

def _rings_of(geom):
    from .toolpath import polygons_of
    for p in polygons_of(geom):
        yield p.exterior
        yield from p.interiors


def corner_reliefs(cut_region, r: float, mode: str, cut_inside: bool = True,
                   max_angle: float = MAX_CORNER_ANGLE) -> list[tuple[np.ndarray, np.ndarray]]:
    """Hörn som fräsen inte når, som par (P, C).

    ``cut_region`` är formen (Shapely-yta). ``cut_inside`` = True: fräsen
    arbetar inuti formen (ficka, profil på insidan); False: utanför den
    (profil på utsidan, då gäller delens inåtgående hörn).

    P är där fräsens mitt står i hörnet när den följer konturen (på avståndet
    ``r`` från båda väggarna), C dit den ska gå för att nå ända in i hörnet.
    """
    if mode not in ("dogbone", "tbone") or r <= 0 or cut_region is None:
        return []
    out = []
    for ring in _rings_of(cut_region):
        c = np.asarray(ring.coords)[:, :2]
        if len(c) > 1 and np.allclose(c[0], c[-1]):
            c = c[:-1]
        n = len(c)
        if n < 3:
            continue
        for i in range(n):
            V = c[i]
            a = c[i - 1] - V
            b = c[(i + 1) % n] - V
            la, lb = float(np.hypot(*a)), float(np.hypot(*b))
            if la < 1e-6 or lb < 1e-6:
                continue
            a, b = a / la, b / lb
            theta = math.degrees(math.acos(float(np.clip(np.dot(a, b), -1.0, 1.0))))
            if theta > max_angle or theta < 1.0:
                continue
            u = a + b
            u = u / float(np.hypot(*u))
            probe = V + u * min(0.01, 0.1 * min(la, lb))
            if cut_region.contains(Point(probe)) != cut_inside:
                continue           # hörnet pekar åt fel håll (fräsen når det redan)
            half = math.radians(theta) / 2
            P = V + u * (r / math.sin(half))
            if mode == "tbone":
                # Ut i änden: mitten på linjen för den kortare sidan, ett fräsradie från
                # hörnet. Urgröpningen förlänger då den längre sidan.
                C = V + (a if la < lb else b) * r
            else:
                C = V + u * r
            out.append((P, C))
    return out


def insert_reliefs(ring: np.ndarray, reliefs, tol: float = 0.02) -> tuple[np.ndarray, int]:
    """Lägg in en tur P -> C -> P i ringen där den passerar ett hörn P.

    Returnerar (ny ring, antal hörn som fick frigång)."""
    if not reliefs or len(ring) < 3:
        return ring, 0
    closed = np.allclose(ring[0], ring[-1])
    pts = ring[:-1] if closed else ring
    Ps = np.array([p for p, _ in reliefs], float)
    out = []
    used = 0
    for q in pts:
        out.append(q)
        d = np.hypot(Ps[:, 0] - q[0], Ps[:, 1] - q[1])
        k = int(np.argmin(d))
        if d[k] <= tol:
            out.append(np.asarray(reliefs[k][1], float))
            out.append(q)
            used += 1
    res = np.asarray(out, float)
    if closed:
        res = np.vstack([res, res[:1]])
    return res, used


# ---------------------------------------------------------------------- in- och utkörning

MAX_STARTS = 24          # så många raka bitar provas innan bågen utelämnas


def _starts_on_long_segments(ring: np.ndarray, x: float, y: float, avoid=(),
                             avoid_r: float = 0.0):
    """Ringen roterad så att den börjar mitt på en rak bit, den närmast (x, y) först.

    Bågen ska möta en rak vägg (inte ett hörn). Bland sträckorna som är minst
    halva den längsta kommer den vars mitt ligger närmast (x, y) först. Sträckor nära
    punkterna i ``avoid`` (hållflikar) hoppas över."""
    pts = ring[:-1] if np.allclose(ring[0], ring[-1]) else ring
    n = len(pts)
    if n < 2:
        return
    nxt = np.roll(pts, -1, axis=0)
    seg = np.hypot(*(nxt - pts).T)
    mid = (pts + nxt) / 2
    ok = seg >= 0.5 * seg.max()
    for ax, ay in avoid:
        ok &= np.hypot(mid[:, 0] - ax, mid[:, 1] - ay) > avoid_r
    if not ok.any():
        ok = seg >= 0.2 * seg.max()
        for ax, ay in avoid:
            ok &= np.hypot(mid[:, 0] - ax, mid[:, 1] - ay) > avoid_r
        if not ok.any():
            return
    d = np.hypot(mid[:, 0] - x, mid[:, 1] - y)
    d[~ok] = np.inf
    for i in np.argsort(d, kind="stable")[:min(int(ok.sum()), MAX_STARTS)]:
        M = mid[i]
        yield np.vstack([M, pts[i + 1:], pts[:i + 1], M])


def _arc(C, R, start_vec, end_vec, n: int) -> np.ndarray:
    """Kvartsbåge runt C från C+R*start_vec till C+R*end_vec (start_vec ⟂ end_vec)."""
    ang = np.linspace(0.0, math.pi / 2, n + 1)
    return np.array([C + R * (start_vec * math.cos(t) + end_vec * math.sin(t)) for t in ang])


def lead_arcs(ring: np.ndarray, R: float, waste, fits, x: float = 0.0, y: float = 0.0,
              avoid=(), avoid_r: float = 0.0, n: int = 12):
    """Bågar in och ut för en sluten ring (fräsens mittlinje).

    ``waste(punkt) -> bool`` säger om en punkt ligger på spillsidan,
    ``fits(LineString) -> bool`` om fräsen får gå där (utan att skära i delen).
    Bågradien prövas med R, R/2 och R/4, först på den närmaste raka biten och
    sedan på de andra (t.ex. när den närmaste ligger för nära materialets kant).

    Returnerar (ring som börjar och slutar där bågarna möter den, båge in,
    båge ut) eller None om ingen båge får plats.
    """
    if R <= 0:
        return None
    for r2 in _starts_on_long_segments(ring, x, y, avoid, avoid_r):
        lead = _lead_at_start(r2, R, waste, fits, n)
        if lead is not None:
            return lead
    return None


def _lead_at_start(r2: np.ndarray, R: float, waste, fits, n: int):
    """Bågarna där ringen ``r2`` börjar, eller None om de inte får plats där."""
    M = r2[0]
    k = 1
    while k < len(r2) and np.hypot(*(r2[k] - M)) < 1e-9:
        k += 1
    if k >= len(r2):
        return None
    t = r2[k] - M
    t = t / float(np.hypot(*t))
    nrm = np.array([-t[1], t[0]])
    eps = 0.02
    if not waste(M + nrm * eps):
        nrm = -nrm
        if not waste(M + nrm * eps):
            return None
    for rad in (R, R / 2, R / 4):
        if rad < 0.2:
            break
        C = M + nrm * rad
        # In: från C - t·R (bakom startpunkten, ute i spillet) till M, rörelse längs t
        arc_in = _arc(C, rad, -t, -nrm, n)
        # Ut: från M fortsätter längs t och viker ut i spillet
        arc_out = _arc(C, rad, -nrm, t, n)
        if fits(LineString(arc_in)) and fits(LineString(arc_out)):
            return r2, arc_in, arc_out
    return None


def lead_guards(side_outside: bool, part_poly, center_poly, r: float, bounds=None,
                cut_r: float | None = None):
    """Funktionerna ``waste`` och ``fits`` för lead_arcs.

    Utsida: spillet är utanför den förskjutna konturen och bågen får inte komma
    närmare delen än ``r``. Den får inte heller gå utanför materialet ``bounds``
    (x0, y0, x1, y1), räknat med fräsens radie ``cut_r``: där kan ett spännjärn
    sitta. Insida: spillet är inuti den förskjutna ytan
    (där fräsens mitt får vara) och bågen måste ligga där."""
    if side_outside:
        def waste(p):
            return part_poly.distance(Point(p)) > r

        def fits(line):
            if bounds is not None:
                x0, y0, x1, y1 = line.bounds
                m = (r if cut_r is None else cut_r) - 1e-6
                if (x0 - m < bounds[0] or y0 - m < bounds[1]
                        or x1 + m > bounds[2] or y1 + m > bounds[3]):
                    return False
            return part_poly.distance(line) >= r - 0.01
    else:
        zone = center_poly.buffer(0.01)

        def waste(p):
            return center_poly.contains(Point(p))

        def fits(line):
            # Bågens fria ände (där fräsen går ner) ska ligga en bit från väggen. I ett
            # hål knappt större än fräsen gör den inte det, och då hjälper ingen båge.
            free = max(center_poly.exterior.distance(Point(c))
                       for c in (line.coords[0], line.coords[-1]))
            return free >= 0.15 and zone.covers(line)
    return waste, fits
