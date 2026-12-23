"""Spännjärn som hinder.

Spännjärnen ritas ut i ritningen som rektanglar ovanifrån, med en höjd över
materialets ovansida. Programmet

* håller fickorna borta från dem i sidled (``clamp_margin`` + fräsens radie),
* lyfter förflyttningar (G0) över dem: en förflyttning som annars skulle gå
  genom eller för nära ett spännjärn går upp till spännjärnets höjd +
  ``clamp_z_margin`` först, i sidled där uppe och sedan ner igen,
* lyfter fräsningen över dem (2.3.4): där en bana (profil, 3D, borrning …)
  skulle gå in i ett spännjärn går fräsen upp över spännjärnet, i sidled där
  uppe och ner igen på andra sidan. Den biten fräses inte, och banan får en
  varning om det,
* varnar när en bana ändå går in i eller för nära ett spännjärn.

Det räknas för hela verktygshuvudet, inte bara fräsen: går fräsen så djupt att
skaftet eller spännhylsan (muttern) kommer ner i spännjärnets höjd räknas
deras radie i stället för fräsens (``reach``).

Ett spännjärn är en dict {"x", "y", "w", "h", "z"}: nedre vänstra hörnet
(x, y) och storleken (w × h) i materialets koordinater (nedre vänstra hörnet
av materialet = 0, 0) och höjden z över materialets ovansida.
"""
from __future__ import annotations

import math

import numpy as np
import shapely
from shapely.geometry import box
from shapely.ops import unary_union

from .fileio import backup_broken, write_text
from .tools import holder_radius

EDGE_TOL = 1e-3          # en bana precis på avståndet (mm) räknas inte som för nära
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


def reach(tool, z: float, c: dict) -> float:
    """Hur långt från fräsens mitt verktyget når i sidled i spännjärnets höjd,
    när spetsen är på höjden ``z``: fräsens radie, eller skaftets/spännhylsans
    om de kommer ner under spännjärnets ovansida."""
    if tool is None:
        return 0.0
    if not hasattr(tool, "stickout_len"):
        return float(tool)                       # bara en radie
    r = tool.diameter / 2
    if z + tool.stickout_len() < c["z"]:
        return max(r, holder_radius(tool))       # spännhylsan är nere i spännjärnets höjd
    if z + tool.flute_len() < c["z"]:
        return max(r, tool.shank_d() / 2)        # skaftet
    return r


def _reach_arr(tool, z: np.ndarray, c: dict) -> np.ndarray:
    """``reach`` för många höjder på en gång."""
    if not hasattr(tool, "stickout_len"):
        return np.full(len(z), float(tool or 0.0))
    r = tool.diameter / 2
    out = np.full(len(z), r)
    out = np.where(z + tool.flute_len() < c["z"], max(r, tool.shank_d() / 2), out)
    return np.where(z + tool.stickout_len() < c["z"], max(r, holder_radius(tool)), out)


def keepout(project, extra: float = 0.0, tool=None, depth: float | None = None):
    """Ytan som materialet får fräsas fram till: spännjärnen + avståndet i sidled.

    Används för fickor: fickan minus den här ytan, och sedan fräsens radie inåt
    som vanligt, ger att fräsens kant håller avståndet. Med ``tool`` och
    ``depth``: kommer spännhylsan (eller skaftet) ner i spännjärnets höjd på
    det djupet växer ytan med så mycket som den är bredare än fräsen.
    None om inga spännjärn."""
    cl = clamp_list(project)
    if not cl:
        return None
    m = max(float(getattr(project, "clamp_margin", 3.0)), 0.0) + extra
    boxes = []
    for c in cl:
        g = m
        if tool is not None and depth is not None and hasattr(tool, "stickout_len"):
            g += max(reach(tool, -abs(depth), c) - tool.diameter / 2, 0.0)
        boxes.append(clamp_box(c, g).buffer(0))
    return unary_union(boxes)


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
        hit[idx] = d < reach - EDGE_TOL
    return hit


def safe_rapid(project, a, b, r) -> list[tuple[float, float, float]]:
    """Förflyttning från a till b (x, y, z): punkterna att gå via så att den inte
    går genom något spännjärn. Tom lista = det går bra rakt.

    ``r`` är verktyget (då räknas spännhylsan med) eller bara fräsens radie."""
    cl = clamp_list(project)
    if not cl or a is None or b is None or None in a or None in b:
        return []
    if abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9:
        return []
    zm = max(float(getattr(project, "clamp_z_margin", 3.0)), 0.0)
    m_xy = max(float(getattr(project, "clamp_margin", 3.0)), 0.0)
    P = np.array([a[:2]], float)
    Q = np.array([b[:2]], float)
    zlow = min(a[2], b[2])
    top = None
    for c in cl:
        if zlow < c["z"] + zm - 1e-6 and _seg_hits(P, Q, c, reach(r, zlow, c) + m_xy)[0]:
            top = max(top or -1e9, c["z"] + zm)
    if top is None:
        return []
    return [(a[0], a[1], top), (b[0], b[1], top)]


def near_clamp(project, x: float, y: float, z: float, tool) -> bool:
    """Kommer verktyget för nära något spännjärn om det står i (x, y) på höjden z?"""
    zm = max(float(getattr(project, "clamp_z_margin", 3.0)), 0.0)
    m_xy = max(float(getattr(project, "clamp_margin", 3.0)), 0.0)
    P = np.array([[x, y]], float)
    return any(z < c["z"] + zm - 1e-6 and
               bool(_seg_hits(P, P, c, reach(tool, z, c) + m_xy)[0])
               for c in clamp_list(project))


def lift_rapids(tp, project) -> int:
    """Lyft förflyttningar i en bana över spännjärnen. Returnerar antalet."""
    from .toolpath import Move, RAPID
    if not clamp_list(project) or not tp.moves:
        return 0
    out = [tp.moves[0]]
    n = 0
    for m in tp.moves[1:]:
        p = out[-1]
        if m.kind == RAPID:
            via = safe_rapid(project, (p.x, p.y, p.z), (m.x, m.y, m.z), tp.tool)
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
    m_xy = max(float(getattr(project, "clamp_margin", 3.0)), 0.0)
    zm = max(float(getattr(project, "clamp_z_margin", 3.0)), 0.0)
    A = np.array([(m.x, m.y, m.z) for m in tp.moves], float)
    P, Q = A[:-1, :2], A[1:, :2]
    zlow = np.minimum(A[:-1, 2], A[1:, 2])
    out = []
    for k, c in enumerate(cl, 1):
        low = zlow < c["z"] - 1e-6            # fräsen (eller hylsan) är nere i spännjärnets höjd
        rr = _reach_arr(tp.tool, zlow, c)
        hit = _hits_var(P, Q, c, rr) & low
        if hit.any():
            out.append((k, "hit"))
            continue
        near = _hits_var(P, Q, c, rr + m_xy) & (zlow < c["z"] + zm - 1e-6)
        if near.any():
            out.append((k, "near"))
    return out


def _hits_var(P, Q, c, rr: np.ndarray) -> np.ndarray:
    """Som ``_seg_hits`` men med olika räckvidd per sträcka."""
    hit = np.zeros(len(P), bool)
    for v in np.unique(rr):
        sel = rr == v
        hit[sel] = _seg_hits(P[sel], Q[sel], c, float(v))
    return hit


def _clip(p, q, x0, y0, x1, y1):
    """Den del (t0, t1) av sträckan p -> q som ligger i rektangeln, eller None."""
    t0, t1 = 0.0, 1.0
    d = (q[0] - p[0], q[1] - p[1])
    for k, lo, hi in ((0, x0, x1), (1, y0, y1)):
        if abs(d[k]) < 1e-12:
            if p[k] < lo or p[k] > hi:
                return None
            continue
        a, b = (lo - p[k]) / d[k], (hi - p[k]) / d[k]
        if a > b:
            a, b = b, a
        t0, t1 = max(t0, a), min(t1, b)
        if t0 > t1:
            return None
    return t0, t1


def _clip_circle(p, q, cx, cy, r):
    dx, dy = q[0] - p[0], q[1] - p[1]
    fx, fy = p[0] - cx, p[1] - cy
    a = dx * dx + dy * dy
    c = fx * fx + fy * fy - r * r
    if a < 1e-18:
        return (0.0, 1.0) if c <= 0 else None
    b = 2 * (fx * dx + fy * dy)
    disc = b * b - 4 * a * c
    if disc < 0:
        return None
    sq = math.sqrt(disc)
    t0, t1 = max((-b - sq) / (2 * a), 0.0), min((-b + sq) / (2 * a), 1.0)
    return (t0, t1) if t0 <= t1 else None


def _clip_round(p, q, c, g):
    """Den del (t0, t1) av sträckan p -> q som är närmare än ``g`` spännjärnet
    (rektangeln med rundade hörn), eller None."""
    x0, y0, x1, y1 = c["x"], c["y"], c["x"] + c["w"], c["y"] + c["h"]
    parts = [_clip(p, q, x0 - g, y0, x1 + g, y1), _clip(p, q, x0, y0 - g, x1, y1 + g)]
    parts += [_clip_circle(p, q, cx, cy, g) for cx in (x0, x1) for cy in (y0, y1)]
    parts = [t for t in parts if t is not None]
    if not parts:
        return None
    # Ytan är konvex, så delarna bildar en sammanhängande bit
    return min(t[0] for t in parts), max(t[1] for t in parts)


def avoid(tp, project) -> dict[int, int]:
    """Lyft banan över spännjärnen där den annars skulle gå in i dem.

    Där en rörelse (fräsning eller förflyttning) kommer närmare ett spännjärn
    än verktygets räckvidd (fräsen, eller spännhylsan om den är nere i
    spännjärnets höjd) + avståndet i sidled, går fräsen upp över alla
    spännjärn vid kanten av den ytan, i sidled där uppe och ner igen där banan
    kommer ut. Returnerar {spännjärnets nummer 1..: antal ställen där
    fräsning hoppades över}."""
    from .toolpath import Move, RAPID, PLUNGE
    cl = clamp_list(project)
    mv = tp.moves
    if not cl or len(mv) < 2:
        return {}
    tool = tp.tool
    m_xy = max(float(getattr(project, "clamp_margin", 3.0)), 0.0)
    zm = max(float(getattr(project, "clamp_z_margin", 3.0)), 0.0)
    lift_z = clear_height(project)
    mach = getattr(project, "machine", None)
    fast_gap = float(getattr(mach, "clearance", 1.0)) if mach is not None else 1.0
    A = np.array([(m.x, m.y, m.z) for m in mv], float)
    P, Q = A[:-1, :2], A[1:, :2]
    zlow = np.minimum(A[:-1, 2], A[1:, 2])
    # Rektanglarna (spännjärn + räckvidd + avstånd) per sträcka
    boxes = []                       # per spännjärn: (x0, y0, x1, y1) per sträcka
    cand = np.zeros(len(P), bool)
    for c in cl:
        g = _reach_arr(tool, zlow, c) + m_xy - EDGE_TOL / 2
        low = zlow < c["z"] + zm - 1e-6
        bx = (c["x"] - g, c["y"] - g, c["x"] + c["w"] + g, c["y"] + c["h"] + g, g)
        lo, hi = np.minimum(P, Q), np.maximum(P, Q)
        inb = (hi[:, 0] >= bx[0]) & (lo[:, 0] <= bx[2]) & (hi[:, 1] >= bx[1]) & (lo[:, 1] <= bx[3])
        boxes.append((bx, low & inb))
        cand |= low & inb
    if not cand.any():
        return {}

    def point(p, q, t):
        return (p.x + t * (q.x - p.x), p.y + t * (q.y - p.y), p.z + t * (q.z - p.z))

    out = [mv[0]]
    lifted = False
    m0 = mv[0]
    for c in cl:
        if m0.z < c["z"] + zm - 1e-6 and _clip_round(
                (m0.x, m0.y), (m0.x, m0.y), c, reach(tool, m0.z, c) + m_xy - EDGE_TOL / 2):
            out = [Move(RAPID, m0.x, m0.y, max(lift_z, m0.z))]    # börjar vid ett spännjärn
            lifted = True
            break
    skipped: dict[int, int] = {}
    counted = set()

    def come_down(x, y, z, kind, f):
        out.append(Move(RAPID, x, y, lift_z))
        fast = max(z, 0.0) + fast_gap      # snabbt ner till strax ovanför materialet
        if kind == RAPID or z >= fast - 1e-9:
            out.append(Move(RAPID, x, y, z))
        else:
            out.append(Move(RAPID, x, y, fast))
            out.append(Move(PLUNGE, x, y, z, float(getattr(tool, "plunge", 0.0)) or f))

    for i in range(len(P)):
        p, q = mv[i], mv[i + 1]
        spans = []
        if cand[i]:
            for k, (bx, sel) in enumerate(boxes, 1):
                if sel[i]:
                    t = _clip_round((p.x, p.y), (q.x, q.y), cl[k - 1], bx[4][i])
                    seg = math.hypot(q.x - p.x, q.y - p.y)
                    if t is not None and (seg < 1e-9 or (t[1] - t[0]) * seg > 1e-4):
                        spans.append((t[0], t[1], k))
        if (spans and q.kind == RAPID and not lifted and min(t[0] for t in spans) > 1e-9
                and max(t[1] for t in spans) < 1 - 1e-9):
            spans = []        # förflyttning förbi ett spännjärn: lift_rapids lyfter den hel
        if not spans:
            if lifted:
                if q.kind == RAPID:
                    out.append(Move(RAPID, p.x, p.y, lift_z))   # vidare därifrån som vanligt
                else:
                    come_down(p.x, p.y, p.z, q.kind, q.f)
                lifted = False
            out.append(q)
            continue
        # Slå ihop överlappande delar
        spans.sort()
        merged = []
        for t0, t1, k in spans:
            if merged and t0 <= merged[-1][1] + 1e-9:
                merged[-1][1] = max(merged[-1][1], t1)
                merged[-1][2].add(k)
            else:
                merged.append([t0, t1, {k}])
        last = None               # där förra spännjärnet i samma rörelse tog slut
        for t0, t1, ks in merged:
            if t0 > 1e-9:
                if lifted:
                    # Mellan två spännjärn i samma rörelse: ner där det förra slutar.
                    # Förr gick fräsen ner i rörelsens början, dvs. bakåt tvärs
                    # igenom det spännjärn den just lyfts över.
                    come_down(*(last or (p.x, p.y, p.z)), q.kind, q.f)
                    lifted = False
                out.append(Move(q.kind, *point(p, q, t0), q.f))
            if not lifted:
                x, y, z = out[-1].x, out[-1].y, out[-1].z
                if z < lift_z:
                    out.append(Move(RAPID, x, y, lift_z))
                lifted = True
            if q.kind != RAPID:
                for k in ks:
                    if (k, id(q)) not in counted:
                        counted.add((k, id(q)))
                        skipped[k] = skipped.get(k, 0) + 1
            last = point(p, q, t1)
        if merged[-1][1] < 1 - 1e-9:
            come_down(*last, q.kind, q.f)
            lifted = False
            out.append(q)
        # annars slutar rörelsen inuti: fräsen är kvar där uppe
    if lifted:
        end = mv[-1]
        out.append(Move(RAPID, end.x, end.y, max(lift_z, end.z)))
    # Rensa rörelser som inte flyttar verktyget
    clean = [out[0]]
    for m in out[1:]:
        c = clean[-1]
        if abs(m.x - c.x) < 1e-9 and abs(m.y - c.y) < 1e-9 and abs(m.z - c.z) < 1e-9:
            continue
        clean.append(m)
    tp.moves = clean
    return skipped


def check(tp, project) -> None:
    """Lyft förflyttningarna och lägg varningar på banan för krockar."""
    if not clamp_list(project):
        return
    if getattr(tp.operation, "face", 1) != 2:
        # Sida 2 (tvåsidig): spännjärnen sitter då någon annanstans, bara varna
        for k, n in sorted(avoid(tp, project).items()):
            tp.warnings.append(f"Spännjärn {k} är i vägen: fräsen lyfts över det och "
                               "fräser inte där (närmare än avståndet i sidled). Flytta "
                               "spännjärnet om allt ska fräsas.")
    lift_rapids(tp, project)
    m_xy = float(getattr(project, "clamp_margin", 3.0))
    for k, kind in collisions(tp, project):
        if kind == "hit":
            tp.warnings.append(f"KROCK: banan går in i spännjärn {k}. Flytta spännjärnet "
                               "eller ändra bearbetningen.")
        else:
            tp.warnings.append(f"Banan går närmare spännjärn {k} än {m_xy:g} mm.")


# ------------------------------------------------------------------ klamptyper (2.3.5)
#
# Ett bibliotek med klamptyper (som verktygsbiblioteket): en typ har namn,
# bredd (X), djup (Y) och höjd över materialet. Man väljer en typ och placerar
# den i ritningen; spännjärnet får typens mått och typens nyckel ("type") och
# namn ("name"). Ändras typen i biblioteket följer spännjärnen av den typen med.
# Biblioteket sparas i ~/.cnccam/clamps.json (inbyggda typer finns alltid kvar;
# ändrar man en inbyggd sparas ändringen som en egen version med samma nyckel).

from dataclasses import asdict, dataclass, fields as _fields   # noqa: E402
import json as _json                                             # noqa: E402
from pathlib import Path as _Path                                # noqa: E402


@dataclass
class ClampType:
    key: str
    name: str
    w: float = 30.0          # bredd (X), mm
    h: float = 12.0          # djup (Y), mm
    z: float = DEFAULT_HEIGHT  # höjd över materialets ovansida, mm
    description: str = ""


BUILTIN_CLAMP_TYPES: dict[str, ClampType] = {t.key: t for t in (
    ClampType("k3018", "3018-klammer", 30.0, 12.0, 12.0,
              "Aluminiumklammern som följer med de flesta 3018-maskiner"),
    ClampType("lang", "Långt spännjärn", 50.0, 15.0, 15.0,
              "Spännjärn med skruv och mutter, t.ex. från en spännjärnssats"),
    ClampType("lag", "Låg klammer / skruvhuvud", 15.0, 15.0, 6.0,
              "Skruv med bricka eller en låg tvinge-klammer"),
    ClampType("kaft", "Skruvstyckets käft", 80.0, 12.0, 10.0,
              "Käften på ett litet maskinskruvstycke (höjd över materialet)"),
)}

CLAMP_TYPES: dict[str, ClampType] = dict(BUILTIN_CLAMP_TYPES)


def clamp_types_path() -> _Path:
    return _Path.home() / ".cnccam" / "clamps.json"


def _type_from_dict(d: dict) -> ClampType:
    known = {f.name for f in _fields(ClampType)}
    t = ClampType(**{k: v for k, v in d.items() if k in known})
    t.w, t.h, t.z = float(t.w), float(t.h), float(t.z)
    return t


def load_clamp_types(path: _Path | None = None) -> dict[str, ClampType]:
    """Läs användarens klamptyper och lägg dem i CLAMP_TYPES (på plats)."""
    path = path or clamp_types_path()
    user: dict[str, ClampType] = {}
    order: list[str] = []
    if path.exists():
        try:
            data = _json.loads(path.read_text(encoding="utf-8"))
            for d in data.get("types", []):
                t = _type_from_dict(d)
                if t.w > 0 and t.h > 0:
                    user[t.key] = t
            order = [k for k in data.get("order", []) if isinstance(k, str)]
        except (OSError, ValueError, TypeError, AttributeError):
            backup_broken(path)          # skrivs annars över nästa gång man sparar
            user, order = {}, []
    items = dict(BUILTIN_CLAMP_TYPES)
    items.update(user)
    CLAMP_TYPES.clear()
    CLAMP_TYPES.update(_ordered(items, order))
    return CLAMP_TYPES


def _ordered(items: dict, order: list[str]) -> dict:
    return dict(sorted(items.items(), key=lambda kv: order.index(kv[0])
                       if kv[0] in order else len(order)))


def save_clamp_types(types: dict[str, ClampType], path: _Path | None = None) -> None:
    """Spara egna och ändrade inbyggda typer (och ordningen). Uppdaterar CLAMP_TYPES.
    En inbyggd typ som tagits bort kommer tillbaka (den kan bara återställas)."""
    path = path or clamp_types_path()
    keep = [asdict(t) for k, t in types.items()
            if k not in BUILTIN_CLAMP_TYPES or BUILTIN_CLAMP_TYPES[k] != t]
    order = list(types)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text(path, _json.dumps({"types": keep, "order": order}, indent=2, ensure_ascii=False))
    items = dict(BUILTIN_CLAMP_TYPES)
    items.update({d["key"]: _type_from_dict(d) for d in keep})
    CLAMP_TYPES.clear()
    CLAMP_TYPES.update(_ordered(items, order))


def new_type_key(name: str, taken) -> str:
    from .library import new_key
    return new_key(name, taken)


def type_label(t: ClampType) -> str:
    return f"{t.name}  ({t.w:g} × {t.h:g} × {t.z:g} mm)"


def place_clamp(t: ClampType, cx: float, cy: float, rotated: bool = False) -> dict:
    """Ett spännjärn av typen ``t`` med mitten i (cx, cy). ``rotated``: vridet 90°
    (bredd och djup byter plats)."""
    w, h = (t.h, t.w) if rotated else (t.w, t.h)
    return {"x": round(cx - w / 2, 3), "y": round(cy - h / 2, 3), "w": float(w),
            "h": float(h), "z": float(t.z), "type": t.key, "name": t.name}


def rotate_clamp(c: dict) -> dict:
    """Vrid spännjärnet 90° runt sin mitt (bredd och djup byter plats)."""
    c = dict(c)
    cx, cy = c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
    c["w"], c["h"] = c["h"], c["w"]
    c["x"], c["y"] = round(cx - c["w"] / 2, 3), round(cy - c["h"] / 2, 3)
    return c


def move_clamp(c: dict, dx: float, dy: float) -> dict:
    c = dict(c)
    c["x"] = round(float(c["x"]) + dx, 3)
    c["y"] = round(float(c["y"]) + dy, 3)
    return c


def matches_type(c: dict, t: ClampType | None) -> bool:
    """Har spännjärnet typens mått (rakt eller vridet 90°)?"""
    if t is None:
        return False
    close = lambda a, b: abs(float(a) - float(b)) < 1e-6   # noqa: E731
    same = close(c["w"], t.w) and close(c["h"], t.h)
    turned = close(c["w"], t.h) and close(c["h"], t.w)
    return (same or turned) and close(c.get("z", DEFAULT_HEIGHT), t.z)


def is_rotated(c: dict, t: ClampType) -> bool:
    """Står spännjärnet vridet 90° jämfört med typen?"""
    return abs(t.w - t.h) > 1e-6 and abs(float(c["w"]) - t.h) < 1e-6 \
        and abs(float(c["h"]) - t.w) < 1e-6


def apply_type_changes(clamps: list[dict], old: dict[str, ClampType],
                       new: dict[str, ClampType]) -> int:
    """När typer ändrats i biblioteket: spännjärnen av en ändrad typ får de nya
    måtten (med samma mitt och samma vridning). Spännjärn vars mått ändrats för
    hand (inte längre typens) lämnas som de är. Ger antalet som ändrades."""
    n = 0
    for i, c in enumerate(clamps):
        k = c.get("type")
        if not k or k not in old:
            continue
        o, t = old[k], new.get(k)
        if t is None or not matches_type(c, o):
            if t is None and matches_type(c, o):
                c.pop("type", None)        # typen togs bort: spännjärnet blir eget
            continue
        if t == o:
            continue
        rot = is_rotated(c, o)
        cx, cy = c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
        clamps[i] = place_clamp(t, cx, cy, rot)
        n += 1
    return n


def clamp_name(c: dict, index: int) -> str:
    """Namn att visa: ``Spännjärn 2 (3018-klammer)``."""
    t = CLAMP_TYPES.get(c.get("type") or "")
    name = c.get("name") or (t.name if t else "")
    return f"Spännjärn {index + 1}" + (f" ({name})" if name else "")
