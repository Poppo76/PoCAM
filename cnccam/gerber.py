"""Läser Gerber (RS-274X) och Excellon (borrfiler) från t.ex. KiCad.

Kopparlagret blir polygoner med Shapely: runda och rektangulära ytor (pads),
ledare (linjer och bågar med en viss bredd), fyllda ytor (regioner, G36/G37) och
KiCads makron (t.ex. RoundRect). Mörk polaritet (LPD) läggs till, ljus (LPC) tas
bort, i den ordning de står i filen.

Ingen kod från filen körs: makronas uttryck (t.ex. ``$1+$1``) räknas med en egen
liten räknare som bara kan + - x / och parenteser.

Koordinaterna blir mm, i filens eget system (Y uppåt).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely import affinity
from shapely.ops import unary_union

ARC_STEP_DEG = 5.0       # bågar delas i bitar på högst så här många grader
QUAD = 16                # cirklar: punkter per kvartsvarv


class GerberError(Exception):
    pass


# ---------------------------------------------------------------- uttryck i makron

_TOKEN = re.compile(r"\s*(?:(\d+\.?\d*|\.\d+)|(\$\d+)|([-+xX/()]))")


def eval_expr(text: str, var: dict[int, float]) -> float:
    """Räkna ut ett makrouttryck: tal, $n, + - x (gånger) / och parenteser."""
    toks = []
    pos = 0
    text = text.strip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise GerberError(f"Okänt uttryck i makro: {text!r}")
        num, v, op = m.groups()
        if num is not None:
            toks.append(("n", float(num)))
        elif v is not None:
            toks.append(("n", float(var.get(int(v[1:]), 0.0))))
        else:
            toks.append(("o", op.lower()))
        pos = m.end()
    i = 0

    def peek():
        return toks[i] if i < len(toks) else (None, None)

    def atom():
        nonlocal i
        k, v = peek()
        if k == "n":
            i += 1
            return v
        if v == "(":
            i += 1
            r = expr()
            if peek()[1] != ")":
                raise GerberError(f"Parentes saknas i {text!r}")
            i += 1
            return r
        if v in ("-", "+"):
            i += 1
            a = atom()
            return -a if v == "-" else a
        raise GerberError(f"Fel i uttryck {text!r}")

    def term():
        nonlocal i
        r = atom()
        while peek()[1] in ("x", "/"):
            op = peek()[1]
            i += 1
            a = atom()
            r = r * a if op == "x" else (r / a if a else 0.0)
        return r

    def expr():
        nonlocal i
        r = term()
        while peek()[1] in ("+", "-"):
            op = peek()[1]
            i += 1
            a = term()
            r = r + a if op == "+" else r - a
        return r

    if not toks:
        return 0.0
    r = expr()
    if i != len(toks):
        raise GerberError(f"Fel i uttryck {text!r}")
    return r


# ---------------------------------------------------------------- former

def _circle(x, y, d):
    return Point(x, y).buffer(max(d, 1e-6) / 2, quad_segs=QUAD)


def _rot(g, deg):
    return affinity.rotate(g, deg, origin=(0, 0)) if deg else g


@dataclass
class Macro:
    name: str
    body: list[str]

    def shape(self, params: list[float]):
        var = {k + 1: v for k, v in enumerate(params)}
        geom = None
        for stmt in self.body:
            stmt = stmt.strip()
            if not stmt or stmt == "0" or stmt.startswith("0 "):
                continue            # kommentar
            if stmt.startswith("$") and "=" in stmt:
                k, e = stmt.split("=", 1)
                var[int(k[1:])] = eval_expr(e, var)
                continue
            parts = [p for p in stmt.split(",")]
            try:
                code = int(parts[0])
            except ValueError:
                continue
            if code == 0:
                continue
            a = [eval_expr(p, var) for p in parts[1:]]
            g, exposure = None, 1
            if code == 1:                       # cirkel: exp, d, x, y[, rot]
                exposure = int(a[0])
                g = _rot(_circle(a[2], a[3], a[1]), a[4] if len(a) > 4 else 0)
            elif code in (2, 20):               # linje: exp, bredd, x1, y1, x2, y2, rot
                exposure, w, x1, y1, x2, y2 = int(a[0]), a[1], a[2], a[3], a[4], a[5]
                L = math.hypot(x2 - x1, y2 - y1)
                if L > 1e-9 and w > 0:
                    ux, uy = (x2 - x1) / L * w / 2, (y2 - y1) / L * w / 2
                    g = Polygon([(x1 - uy, y1 + ux), (x2 - uy, y2 + ux), (x2 + uy, y2 - ux),
                                 (x1 + uy, y1 - ux)])
                    g = _rot(g, a[6] if len(a) > 6 else 0)
            elif code == 21:                    # rektangel kring mitt: exp, b, h, x, y, rot
                exposure = int(a[0])
                g = _rot(box(a[3] - a[1] / 2, a[4] - a[2] / 2, a[3] + a[1] / 2, a[4] + a[2] / 2),
                         a[5] if len(a) > 5 else 0)
            elif code == 22:                    # äldre: nedre vänstra hörnet
                exposure = int(a[0])
                g = _rot(box(a[3], a[4], a[3] + a[1], a[4] + a[2]), a[5] if len(a) > 5 else 0)
            elif code == 4:                     # kontur: exp, n, x0, y0, ... , rot
                exposure, n = int(a[0]), int(a[1])
                pts = [(a[2 + 2 * k], a[3 + 2 * k]) for k in range(n + 1)]
                rot = a[4 + 2 * n] if len(a) > 4 + 2 * n else 0
                if len(pts) >= 3:
                    g = _rot(Polygon(pts).buffer(0), rot)
            elif code == 5:                     # regelbunden månghörning: exp, n, x, y, d, rot
                exposure, n, x, y, d = int(a[0]), int(a[1]), a[2], a[3], a[4]
                rot = a[5] if len(a) > 5 else 0
                pts = [(x + d / 2 * math.cos(2 * math.pi * k / n),
                        y + d / 2 * math.sin(2 * math.pi * k / n)) for k in range(n)]
                g = _rot(Polygon(pts), rot)
            elif code == 6:                     # moiré (gammalt): ringar, ungefär
                x, y, d = a[0], a[1], a[2]
                g = _rot(_circle(x, y, d), a[8] if len(a) > 8 else 0)
            elif code == 7:                     # termisk: x, y, ytter, inner, gap, rot
                x, y, do, di, gap = a[0], a[1], a[2], a[3], a[4]
                ring = _circle(x, y, do).difference(_circle(x, y, di))
                cut = unary_union([box(x - do, y - gap / 2, x + do, y + gap / 2),
                                   box(x - gap / 2, y - do, x + gap / 2, y + do)])
                g = _rot(ring.difference(cut), a[5] if len(a) > 5 else 0)
            else:
                continue
            if g is None or g.is_empty:
                continue
            if geom is None:
                geom = g if exposure else Polygon()
            else:
                geom = geom.union(g) if exposure else geom.difference(g)
        return geom if geom is not None else Polygon()


@dataclass
class Aperture:
    kind: str                 # "C", "R", "O", "P" eller makronamn
    params: list[float]
    macro: Macro | None = None
    _shape: object = None

    def shape(self):
        """Formen kring (0, 0)."""
        if self._shape is not None:
            return self._shape
        p = self.params
        if self.kind == "C":
            g = _circle(0, 0, p[0])
        elif self.kind == "R":
            g = box(-p[0] / 2, -p[1] / 2, p[0] / 2, p[1] / 2)
        elif self.kind == "O":
            w, h = p[0], p[1]
            if abs(w - h) < 1e-9:
                g = _circle(0, 0, w)
            elif w > h:
                g = LineString([(-(w - h) / 2, 0), ((w - h) / 2, 0)]).buffer(h / 2, quad_segs=QUAD)
            else:
                g = LineString([(0, -(h - w) / 2), (0, (h - w) / 2)]).buffer(w / 2, quad_segs=QUAD)
        elif self.kind == "P":
            d, n = p[0], int(p[1])
            rot = p[2] if len(p) > 2 else 0.0
            g = Polygon([(d / 2 * math.cos(2 * math.pi * k / n + math.radians(rot)),
                          d / 2 * math.sin(2 * math.pi * k / n + math.radians(rot)))
                         for k in range(n)])
        elif self.macro is not None:
            g = self.macro.shape(p)
        else:
            g = Polygon()
        # Hål i aperturen (C/R/O/P: tredje/fjärde värdet) gäller bara blinkningar
        if self.kind in ("C", "R", "O") and len(p) > (1 if self.kind == "C" else 2):
            hole = p[1] if self.kind == "C" else p[2]
            if hole > 0:
                g = g.difference(_circle(0, 0, hole))
        self._shape = g
        return g

    def width(self) -> float:
        """Bredd när aperturen drar en linje (C: diametern)."""
        if self.kind == "C":
            return self.params[0]
        if self.kind in ("R", "O"):
            return min(self.params[0], self.params[1])
        b = self.shape().bounds
        return min(b[2] - b[0], b[3] - b[1]) if b else 0.0


# ---------------------------------------------------------------- läsare

@dataclass
class GerberLayer:
    geometry: object                       # Shapely (Multi)Polygon, mörka ytor
    function: str = ""                     # t.ex. "Copper,L1,Top" eller "Profile"
    strokes: list = field(default_factory=list)   # (LineString, bredd) för konturlager
    warnings: list = field(default_factory=list)


def _arc_points(x0, y0, x1, y1, cx, cy, cw: bool) -> list[tuple[float, float]]:
    r0 = math.hypot(x0 - cx, y0 - cy)
    r1 = math.hypot(x1 - cx, y1 - cy)
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    if cw:
        sweep = a0 - a1
        if sweep <= 1e-9:
            sweep += 2 * math.pi
        sweep = -sweep
    else:
        sweep = a1 - a0
        if sweep <= 1e-9:
            sweep += 2 * math.pi
    n = max(2, int(math.ceil(abs(math.degrees(sweep)) / ARC_STEP_DEG)))
    pts = []
    for k in range(1, n + 1):
        t = k / n
        r = r0 + (r1 - r0) * t
        a = a0 + sweep * t
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    pts[-1] = (x1, y1)
    return pts


_WORD = re.compile(r"([GDXYIJM])([+-]?[\d.]+)")


def read_gerber(path: str | Path, keep_strokes: bool = False) -> GerberLayer:
    text = Path(path).read_text(encoding="latin-1", errors="replace")
    return parse_gerber(text, keep_strokes)


def parse_gerber(text: str, keep_strokes: bool = False) -> GerberLayer:
    units = 1.0                     # mm
    fmt = (4, 6)                    # heltal, decimaler
    trailing = False                # nollor utelämnade i slutet (gammalt)
    incremental = False
    apertures: dict[int, Aperture] = {}
    macros: dict[str, Macro] = {}
    cur_ap: Aperture | None = None
    interp = 1                      # 1 = linje, 2 = medurs, 3 = moturs
    multi_quadrant = True
    dark = True
    region = False
    contour: list[tuple[float, float]] = []
    contours: list[list[tuple[float, float]]] = []
    x = y = 0.0
    function = ""
    warnings: list[str] = []
    strokes: list = []

    # Lager i ordning: [(mörk?, [former])], slås ihop i slutet
    groups: list[tuple[bool, list]] = []

    def add(g):
        if g is None or g.is_empty:
            return
        if not groups or groups[-1][0] != dark:
            groups.append((dark, []))
        groups[-1][1].append(g)

    def coord(s: str, axis_digits) -> float:
        if "." in s:
            return float(s) * units
        neg = s.startswith("-")
        s = s.lstrip("+-")
        i, d = axis_digits
        if trailing:
            s = s.ljust(i + d, "0")
        v = int(s) / 10 ** d if s else 0.0
        return (-v if neg else v) * units

    def close_contour():
        nonlocal contour
        if len(contour) >= 3:
            contours.append(contour)
        contour = []

    # Dela upp i block: %...% (utökade kommandon) och vanliga block som slutar med *
    pos = 0
    n = len(text)
    blocks: list[tuple[str, str]] = []
    while pos < n:
        c = text[pos]
        if c == "%":
            end = text.find("%", pos + 1)
            if end < 0:
                break
            blocks.append(("ext", text[pos + 1:end]))
            pos = end + 1
        elif c in " \r\n\t":
            pos += 1
        else:
            end = text.find("*", pos)
            if end < 0:
                break
            blocks.append(("data", text[pos:end]))
            pos = end + 1

    for kind, body in blocks:
        if kind == "ext":
            body = body.replace("\r", "").replace("\n", "")
            if body.startswith("AM"):
                parts = body.split("*")
                name = parts[0][2:]
                macros[name] = Macro(name, [p for p in parts[1:] if p.strip()])
                continue
            for cmd in body.split("*"):
                cmd = cmd.strip()
                if not cmd:
                    continue
                if cmd.startswith("FS"):
                    m = re.match(r"FS([LTD]?)([AI])X(\d)(\d)Y(\d)(\d)", cmd)
                    if m:
                        trailing = m.group(1) == "T"
                        incremental = m.group(2) == "I"
                        fmt = (int(m.group(3)), int(m.group(4)))
                elif cmd.startswith("MO"):
                    units = 25.4 if cmd[2:4] == "IN" else 1.0
                elif cmd.startswith("AD"):
                    m = re.match(r"ADD(\d+)([A-Za-z_.$][\w.$\-]*)(?:,(.*))?$", cmd)
                    if not m:
                        warnings.append(f"Okänd apertur: {cmd[:40]}")
                        continue
                    code, typ, args = int(m.group(1)), m.group(2), m.group(3)
                    params = [float(v) for v in args.split("X")] if args else []
                    if typ in ("C", "R", "O", "P"):
                        sc = params[:] if typ != "P" else [params[0]] + params[1:]
                        if typ == "P":
                            sc[0] *= units
                            if len(sc) > 3:
                                sc[3] *= units
                        else:
                            sc = [v * units for v in sc]
                        apertures[code] = Aperture(typ, sc)
                    elif typ in macros:
                        # Makron räknas i filens enheter och skalas sedan
                        ap = Aperture(typ, params, macros[typ])
                        if units != 1.0:
                            g = affinity.scale(ap.shape(), units, units, origin=(0, 0))
                            ap._shape = g
                        apertures[code] = ap
                    else:
                        warnings.append(f"Okänt makro {typ}")
                elif cmd.startswith("LP"):
                    dark = cmd[2:3] != "C"
                elif cmd.startswith("TF.FileFunction"):
                    function = cmd.split(",", 1)[1] if "," in cmd else ""
                elif cmd.startswith("SR") and cmd not in ("SR", "SRX1Y1I0J0"):
                    warnings.append("Steg och upprepa (%SR) stöds inte och hoppas över.")
                elif cmd.startswith("AB"):
                    warnings.append("Blockaperturer (%AB) stöds inte.")
            continue
        # ---- vanliga block
        b = body.strip()
        if not b or b.startswith("G04") or b.startswith("G4 "):
            continue
        if b in ("M02", "M00", "M2", "M0"):
            break
        words = _WORD.findall(b)
        if not words:
            continue
        nx, ny, ii, jj = x, y, 0.0, 0.0
        has_xy = False
        dcode = None
        for letter, val in words:
            if letter == "G":
                g = int(float(val))
                if g in (1, 2, 3):
                    interp = g
                elif g == 36:
                    region = True
                    contour = []
                    contours = []
                elif g == 37:
                    close_contour()
                    polys = []
                    for c in contours:
                        p = Polygon(c)
                        if not p.is_valid:
                            p = p.buffer(0)
                        polys.append(p)
                    # Varje kontur är en egen fylld yta (hål görs med inskärningar eller LPC)
                    add(unary_union(polys) if polys else None)
                    region = False
                    contours = []
                elif g == 74:
                    multi_quadrant = False
                elif g == 75:
                    multi_quadrant = True
                elif g == 70:
                    units = 25.4
                elif g == 71:
                    units = 1.0
                elif g == 91:
                    incremental = True
                elif g == 90:
                    incremental = False
            elif letter == "X":
                v = coord(val, fmt)
                nx = x + v if incremental else v
                has_xy = True
            elif letter == "Y":
                v = coord(val, fmt)
                ny = y + v if incremental else v
                has_xy = True
            elif letter == "I":
                ii = coord(val, fmt)
            elif letter == "J":
                jj = coord(val, fmt)
            elif letter == "D":
                d = int(float(val))
                if d >= 10:
                    cur_ap = apertures.get(d)
                    if cur_ap is None:
                        warnings.append(f"Aperturen D{d} saknas")
                else:
                    dcode = d
        if dcode is None:
            if not has_xy:
                continue
            dcode = 1                   # modalt (gammalt): rita som förra gången
        if dcode == 2:                  # flytta
            if region:
                close_contour()
                contour = [(nx, ny)]
            x, y = nx, ny
            continue
        if dcode == 3:                  # blinka (pad)
            if cur_ap is not None:
                add(affinity.translate(cur_ap.shape(), nx, ny))
            x, y = nx, ny
            continue
        # D01: rita linje/båge
        if interp == 1:
            pts = [(nx, ny)]
        else:
            if multi_quadrant:
                cx, cy = x + ii, y + jj
            else:
                # Enkel kvadrant: tecknen på I/J är utelämnade, välj den mitt som
                # ger en båge under 90° med lika radie
                best = None
                for sx in (1, -1):
                    for sy in (1, -1):
                        cx0, cy0 = x + sx * abs(ii), y + sy * abs(jj)
                        r0 = math.hypot(x - cx0, y - cy0)
                        r1 = math.hypot(nx - cx0, ny - cy0)
                        a = _arc_points(x, y, nx, ny, cx0, cy0, interp == 2)
                        span = abs(r0 - r1) + (0 if len(a) <= 20 else 10)
                        if best is None or span < best[0]:
                            best = (span, cx0, cy0)
                cx, cy = best[1], best[2]
            if abs(nx - x) < 1e-9 and abs(ny - y) < 1e-9 and multi_quadrant:
                # Hel cirkel
                pts = _arc_points(x, y, x, y, cx, cy, interp == 2)
            else:
                pts = _arc_points(x, y, nx, ny, cx, cy, interp == 2)
        if region:
            if not contour:
                contour = [(x, y)]
            contour.extend(pts)
        elif cur_ap is not None:
            line = LineString([(x, y)] + pts) if (x, y) != pts[-1] or len(pts) > 1 else None
            if line is not None and line.length > 1e-9:
                if keep_strokes:
                    strokes.append((line, cur_ap.width()))
                if cur_ap.kind == "C" or cur_ap.macro is not None or cur_ap.kind in ("O", "P"):
                    add(line.buffer(cur_ap.width() / 2, quad_segs=QUAD))
                else:
                    # Rektangel som dras: hölje av rektangeln i start- och slutläget
                    s = cur_ap.shape()
                    add(unary_union([affinity.translate(s, px, py).convex_hull.union(
                        affinity.translate(s, qx, qy)).convex_hull
                        for (px, py), (qx, qy) in zip(line.coords, list(line.coords)[1:])]))
            elif line is not None and line.length <= 1e-9:
                add(affinity.translate(cur_ap.shape(), nx, ny))
        x, y = nx, ny

    geom = Polygon()
    for is_dark, gs in groups:
        u = unary_union(gs)
        geom = geom.union(u) if is_dark else geom.difference(u)
    if not geom.is_valid:
        geom = geom.buffer(0)
    return GerberLayer(geom, function, strokes, warnings)


# ---------------------------------------------------------------- Excellon

@dataclass
class Drill:
    holes: list = field(default_factory=list)      # (x, y, diameter)
    slots: list = field(default_factory=list)      # (x1, y1, x2, y2, diameter)
    warnings: list = field(default_factory=list)

    def sizes(self) -> dict[float, int]:
        out: dict[float, int] = {}
        for *_, d in self.holes + self.slots:
            k = round(d, 3)
            out[k] = out.get(k, 0) + 1
        return dict(sorted(out.items()))


def read_excellon(path: str | Path) -> Drill:
    return parse_excellon(Path(path).read_text(encoding="latin-1", errors="replace"))


def parse_excellon(text: str) -> Drill:
    units = 1.0
    zeros = "LZ"           # LZ: inledande nollor finns, TZ: avslutande finns
    digits = (3, 3)
    tools: dict[int, float] = {}
    tool = None
    x = y = 0.0
    out = Drill()
    header = False
    route_start = None
    route_mode = False
    incremental = False

    def num(s: str, axis: bool = True) -> float:
        if "." in s:
            return float(s) * units
        neg = s.startswith("-")
        s = s.lstrip("+-")
        i, d = digits
        if zeros == "TZ":           # avslutande nollor finns, inledande saknas
            v = int(s) / 10 ** d if s else 0.0
        else:                       # inledande nollor finns, avslutande saknas
            s = s.ljust(i + d, "0")
            v = int(s) / 10 ** d
        return (-v if neg else v) * units

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        if line == "M48":
            header = True
            continue
        if line in ("%", "M95"):
            header = False
            continue
        if line.startswith("METRIC") or line.startswith("INCH") or line.startswith("M71") \
                or line.startswith("M72"):
            if line.startswith("INCH") or line.startswith("M72"):
                units = 25.4
                digits = (2, 4)
            else:
                units = 1.0
                digits = (3, 3)
            if ",TZ" in line:
                zeros = "TZ"
            elif ",LZ" in line:
                zeros = "LZ"
            m = re.search(r",(0+)\.(0+)", line)
            if m:
                digits = (len(m.group(1)), len(m.group(2)))
            continue
        m = re.match(r"T(\d+)(?:F[\d.]+|S[\d.]+|B[\d.]+|H[\d.]+|Z[\d.+-]+)*C([\d.]+)", line)
        if m:
            tools[int(m.group(1))] = float(m.group(2)) * units
            continue
        if header:
            continue
        m = re.fullmatch(r"T(\d+)", line)
        if m:
            tool = int(m.group(1))
            if tool == 0:
                tool = None
            continue
        if line.startswith("G90"):
            incremental = False
            continue
        if line.startswith("G91"):
            incremental = True
            continue
        if line.startswith("G05") or line.startswith("G5") and len(line) <= 3:
            route_mode = False
            continue
        if line in ("M30", "M00"):
            break
        if line.startswith("M15"):
            route_start = (x, y)
            continue
        if line.startswith("M16") or line.startswith("M17"):
            route_start = None
            continue
        if line.startswith("G00"):
            route_mode = True
            line = line[3:]
        elif line.startswith("G01") and route_mode:
            line = line[3:]
            if route_start is not None and tool in tools:
                xx, yy = _xy(line, x, y, num, incremental)
                out.slots.append((x, y, xx, yy, tools[tool]))
                x, y = xx, yy
                route_start = (x, y)
            continue
        if "G85" in line:
            a, b = line.split("G85", 1)
            x1, y1 = _xy(a, x, y, num, incremental)
            x2, y2 = _xy(b, x1, y1, num, incremental)
            if tool in tools:
                out.slots.append((x1, y1, x2, y2, tools[tool]))
            x, y = x2, y2
            continue
        if line[:1] in ("X", "Y"):
            x, y = _xy(line, x, y, num, incremental)
            if route_mode:
                continue
            if tool in tools:
                out.holes.append((x, y, tools[tool]))
            elif tool is not None:
                out.warnings.append(f"Verktyget T{tool} saknar diameter")
    return out


def _xy(s: str, x, y, num, incremental):
    mx = re.search(r"X([+-]?[\d.]+)", s)
    my = re.search(r"Y([+-]?[\d.]+)", s)
    nx = num(mx.group(1)) if mx else None
    ny = num(my.group(1)) if my else None
    if incremental:
        return x + (nx or 0.0), y + (ny or 0.0)
    return (nx if nx is not None else x), (ny if ny is not None else y)


def polygons(geom) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    return [g for g in getattr(geom, "geoms", []) if isinstance(g, Polygon)]
