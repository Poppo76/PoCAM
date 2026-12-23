"""Läs färdig G-kod (från POcam eller andra program som Fusion 360, Estlcam,
Carbide Create, Easel, FreeCAD) för att visa, simulera och skicka den.

``parse`` läser koden som GRBL gör: G0/G1/G2/G3 (även spiral med Z), G17,
G20/G21 (tum/mm), G90/G91 (absolut/relativ), F, S, T och M6. Bågar delas i
korta raka bitar (högst 0,01 mm fel). Borrcyklerna G81, G82, G83 och G73,
som GRBL saknar men som Mach3- och LinuxCNC-postprocessorer skriver, blir
vanliga rörelser.

``to_grbl`` gör om en fil så att GRBL 1.1 kan köra den: M6 blir en paus (M0)
med texten "Byt till verktyg T2", borrcyklerna skrivs ut som G0/G1, och
koder som GRBL inte känner till (G43 m.fl.) tas bort med en kommentar.

Koordinaterna i resultatet är arbetskoordinater (filens egen nollpunkt), i mm.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .toolpath import FEED, PLUNGE, RAPID, Move

WORD_RE = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
CYCLES = ("81", "82", "83", "73")
# Koder som GRBL 1.1 inte förstår men som är ofarliga att hoppa över
GRBL_SKIP_G = {"43", "43.1", "49", "40", "41", "42", "64", "61", "61.1", "15", "16",
               "50", "69", "68", "51", "98", "99"}
GRBL_SKIP_M = {"7", "48", "49"}
ARC_TOL = 0.01                     # mm, största fel när en båge delas


@dataclass
class ToolRun:
    """Banan med ett verktyg (T-nummer). T0 = inget verktyg angivet."""
    tool_no: int
    moves: list = field(default_factory=list)
    rpm: float = 0.0


@dataclass
class ParsedGcode:
    runs: list = field(default_factory=list)          # ToolRun
    warnings: list = field(default_factory=list)
    lines: int = 0
    inch: bool = False
    cycles: int = 0                                   # antal borrcykler (G81–G83, G73)
    tool_dia: dict = field(default_factory=dict)      # T-nummer -> diameter ur kommentarerna

    def all_moves(self) -> list:
        return [m for r in self.runs for m in r.moves]

    def bounds(self, feed_only: bool = True):
        """(xmin, ymin, zmin, xmax, ymax, zmax) för fräsande rörelser (eller alla)."""
        pts = []
        for r in self.runs:
            prev = None
            for m in r.moves:
                if not feed_only or m.kind != RAPID:
                    if prev is not None and feed_only:
                        pts.append((prev.x, prev.y, prev.z))
                    pts.append((m.x, m.y, m.z))
                prev = m
        if not pts:
            return None
        xs, ys, zs = zip(*pts)
        return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))

    def tool_numbers(self) -> list[int]:
        return list(dict.fromkeys(r.tool_no for r in self.runs if r.moves))


def _strip(line: str) -> str:
    line = re.sub(r"\([^)]*\)", "", line)
    return line.split(";", 1)[0].strip().upper()


def _words(line: str) -> list[tuple[str, str]]:
    return [(a, v) for a, v in WORD_RE.findall(line)]


def _gnum(v: str) -> str:
    """'01' -> '1', '00' -> '0', '17.0' -> '17', '91.1' -> '91.1'."""
    try:
        f = float(v)
    except ValueError:
        return v
    return str(int(f)) if f == int(f) else f"{f:g}"


def arc_points(x0, y0, z0, x1, y1, z1, cx, cy, cw: bool, tol: float = ARC_TOL):
    """Punkter längs en båge (utan startpunkten). Samma start och slut = hel cirkel."""
    r = math.hypot(x0 - cx, y0 - cy)
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    if cw:
        sweep = a0 - a1
    else:
        sweep = a1 - a0
    sweep %= 2 * math.pi
    if sweep < 1e-9:
        sweep = 2 * math.pi                     # hel cirkel
    if r < 1e-9:
        return [(x1, y1, z1)]
    step = 2 * math.acos(max(-1.0, min(1.0, 1 - tol / r))) if r > tol else math.pi / 4
    step = max(min(step, math.radians(10)), 1e-3)
    n = max(1, int(math.ceil(sweep / step)))
    out = []
    for i in range(1, n + 1):
        t = i / n
        a = a0 - sweep * t if cw else a0 + sweep * t
        out.append((cx + r * math.cos(a), cy + r * math.sin(a), z0 + (z1 - z0) * t))
    out[-1] = (x1, y1, z1)
    return out


def _r_center(x0, y0, x1, y1, r, cw):
    """Bågens mitt från radien R (negativ R = den långa bågen), som GRBL."""
    dx, dy = x1 - x0, y1 - y0
    d = math.hypot(dx, dy)
    if d < 1e-9 or abs(r) * 2 < d - 1e-6:
        return None
    h = math.sqrt(max(0.0, r * r - d * d / 4))
    s = -1.0 if cw else 1.0           # G3: mitten till vänster om färdriktningen
    if r < 0:
        s = -s
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    return mx + s * h * (-dy) / d, my + s * h * dx / d


class _State:
    def __init__(self):
        self.x = self.y = 0.0
        self.z = 0.0
        self.z_known = False
        self.motion = "0"
        self.absolute = True
        self.inch = False
        self.plane = "17"
        self.feed = 0.0
        self.rpm = 0.0
        self.tool = 0
        self.next_tool = 0
        self.retract_r = None       # R i borrcykel
        self.peck_q = 0.0
        self.old_z_mode = "98"      # G98: tillbaka till startnivån, G99: till R


def parse(text: str) -> ParsedGcode:
    res = ParsedGcode()
    st = _State()
    run = ToolRun(0)
    res.runs.append(run)
    warned: set[str] = set()

    def warn(key: str, msg: str):
        if key not in warned:
            warned.add(key)
            res.warnings.append(msg)

    def add(kind, x, y, z):
        f = st.feed * (25.4 if st.inch else 1.0)
        run.moves.append(Move(kind, x, y, z, f))

    def unit(v: float) -> float:
        return v * 25.4 if st.inch else v

    for n, raw in enumerate(text.splitlines(), 1):
        # Fusion 360 m.fl. skriver verktygen som kommentarer: (T1 D=3.175 CR=0 ...)
        for c in re.findall(r"\(([^)]*)\)", raw):
            m = re.search(r"\bT(\d+)\b.*?\bD\s*=?\s*(\d+\.?\d*)", c.upper())
            if m and float(m.group(2)) > 0:
                res.tool_dia.setdefault(int(m.group(1)), float(m.group(2)))
        line = _strip(raw)
        if not line or line.startswith("%"):
            continue
        res.lines += 1
        if line.startswith("$"):
            continue                     # GRBL-inställningar och $H, $X
        words = _words(line)
        gs = [_gnum(v) for a, v in words if a == "G"]
        ms = [_gnum(v) for a, v in words if a == "M"]
        vals = {a: float(v) for a, v in words if a not in "GMN"}
        for g in gs:
            if g in ("0", "1", "2", "3") or g in CYCLES:
                st.motion = g
            elif g == "80":
                st.motion = "80"
            elif g == "90":
                st.absolute = True
            elif g == "91":
                st.absolute = False
            elif g == "20":
                st.inch = True
                res.inch = True
            elif g == "21":
                st.inch = False
            elif g in ("17", "18", "19"):
                st.plane = g
                if g != "17":
                    warn("plane", f"Rad {n}: G{g} (bågar i ett annat plan än XY) visas som raka linjer.")
            elif g in ("98", "99"):
                st.old_z_mode = g
            elif g in ("28", "30", "53"):
                warn("g" + g, f"Rad {n}: G{g} (maskinkoordinater/hemläge) visas inte i simuleringen.")
                vals = {k: v for k, v in vals.items() if k not in "XYZ"}
            elif g == "10":
                # Nollpunkten ändras, maskinen rör sig inte. L20: läget där fräsen
                # står får de angivna koordinaterna (t.ex. efter mätning av Z).
                if vals.get("L") == 20:
                    st.x = unit(vals["X"]) if "X" in vals else st.x
                    st.y = unit(vals["Y"]) if "Y" in vals else st.y
                    st.z = unit(vals["Z"]) if "Z" in vals else st.z
                vals = {k: v for k, v in vals.items() if k not in "XYZ"}
            elif g == "92":
                warn("g92", f"Rad {n}: G92 flyttar nollpunkten. Simuleringen kan hamna fel.")
                vals = {}
            elif g == "38.2" or g.startswith("38"):
                warn("probe", "Filen mäter med sond (G38). Mätningen visas inte i simuleringen.")
                vals = {k: v for k, v in vals.items() if k not in "XYZ"}
            elif g in ("91.1",):
                warn("ijabs", "G91.1 (relativa I/J) är standard i GRBL.")
            elif g == "90.1":
                warn("ijabs", f"Rad {n}: G90.1 (absoluta I/J) stöds inte av GRBL.")
        if "F" in vals:
            st.feed = vals["F"]
        if "S" in vals:
            st.rpm = vals["S"]
            run.rpm = max(run.rpm, st.rpm)
        if "T" in vals:
            st.next_tool = int(vals["T"])
            if not any(m in ("6",) for m in ms) and st.tool == 0 and not run.moves:
                st.tool = st.next_tool       # T utan M6 i början: det verktyget används
                run.tool_no = st.tool
        if "6" in ms:
            st.tool = st.next_tool
            if run.moves:
                run = ToolRun(st.tool, rpm=st.rpm)
                res.runs.append(run)
            else:
                run.tool_no = st.tool
        has_xyz = any(k in vals for k in "XYZ")
        if not has_xyz and not (st.motion in CYCLES and any(g in CYCLES for g in gs)):
            continue
        if st.motion not in ("0", "1", "2", "3") and st.motion not in CYCLES:
            continue

        def target():
            if st.absolute:
                x = unit(vals["X"]) if "X" in vals else st.x
                y = unit(vals["Y"]) if "Y" in vals else st.y
                z = unit(vals["Z"]) if "Z" in vals else st.z
            else:
                x = st.x + unit(vals.get("X", 0.0))
                y = st.y + unit(vals.get("Y", 0.0))
                z = st.z + unit(vals.get("Z", 0.0))
            return x, y, z

        if st.motion in CYCLES:
            res.cycles += 1
            x, y, _ = target()
            zb = unit(vals["Z"]) if "Z" in vals else getattr(st, "cycle_z", st.z)
            if not st.absolute and "Z" in vals:
                zb = st.z + unit(vals["Z"])
            st.cycle_z = zb
            if "R" in vals:
                st.retract_r = unit(vals["R"]) if st.absolute else st.z + unit(vals["R"])
            if "Q" in vals:
                st.peck_q = abs(unit(vals["Q"]))
            r = st.retract_r if st.retract_r is not None else st.z
            z_start = st.z
            if st.z < r - 1e-9:
                # Fräsen står under R: upp först, sedan i sidled (som LinuxCNC och Mach3)
                add(RAPID, st.x, st.y, r)
                add(RAPID, x, y, r)
            else:
                add(RAPID, x, y, st.z)
            add(RAPID, x, y, max(r, zb))
            if st.motion in ("83", "73") and st.peck_q > 0:
                depth = r
                while depth > zb + 1e-9:
                    depth = max(zb, depth - st.peck_q)
                    add(PLUNGE, x, y, depth)
                    if depth > zb:
                        back = r if st.motion == "83" else min(r, depth + 0.5)
                        add(RAPID, x, y, back)
                        add(RAPID, x, y, min(r, depth + 0.5))
            else:
                add(PLUNGE, x, y, zb)
            end_z = z_start if st.old_z_mode == "98" and z_start > r else r
            add(RAPID, x, y, end_z)
            st.x, st.y, st.z = x, y, end_z
            st.z_known = True
            continue

        x, y, z = target()
        if st.motion == "0":
            add(RAPID, x, y, z)
        elif st.motion == "1":
            kind = PLUNGE if abs(x - st.x) < 1e-9 and abs(y - st.y) < 1e-9 and z < st.z else FEED
            add(kind, x, y, z)
            if st.feed <= 0:
                warn("nofeed", f"Rad {n}: G1 utan matning (F). GRBL ger fel 22.")
        elif st.motion in ("2", "3"):
            cw = st.motion == "2"
            if st.plane != "17":
                add(FEED, x, y, z)
            else:
                if "R" in vals:
                    c = _r_center(st.x, st.y, x, y, unit(vals["R"]), cw)
                else:
                    c = (st.x + unit(vals.get("I", 0.0)), st.y + unit(vals.get("J", 0.0)))
                if c is None:
                    warn("badarc", f"Rad {n}: bågen går inte att räkna ut (fel radie). Den visas rak.")
                    add(FEED, x, y, z)
                else:
                    for px, py, pz in arc_points(st.x, st.y, st.z, x, y, z, c[0], c[1], cw):
                        add(FEED, px, py, pz)
        st.x, st.y, st.z = x, y, z
        if "Z" in vals:
            st.z_known = True
    res.runs = [r for r in res.runs if r.moves] or [ToolRun(0)]
    if res.cycles:
        res.warnings.append(f"{res.cycles} borrcykler (G81/G83) görs om till vanliga rörelser "
                            "när filen skickas (GRBL saknar borrcykler).")
    return res


# --------------------------------------------------------------- till GRBL
def _fmt(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _rapid_height(text: str) -> float:
    """Den högsta Z som filen åker till med G0 (säker höjd), i filens enhet."""
    best = None
    motion = None
    for raw in text.splitlines():
        ln = _strip(raw)
        for a, v in _words(ln):
            if a == "G" and _gnum(v) in ("0", "1", "2", "3"):
                motion = _gnum(v)
        m = re.search(r"Z\s*([-+]?(?:\d+\.?\d*|\.\d+))", ln)
        if m and motion == "0" and not re.search(r"G(28|30|53|91)(?![0-9])", ln):
            z = float(m.group(1))
            best = z if best is None else max(best, z)
    return best if best is not None and best > 0 else 5.0


@dataclass
class GrblPart:
    """En del av filen som körs med ett verktyg."""
    tool_no: int
    text: str


def to_grbl(text: str) -> tuple[str, list[str]]:
    """Gör om G-kod så att GRBL 1.1 kan köra den. Returnerar (text, ändringar).
    Verktygsbyten (M6) blir en paus (M0) med text."""
    parts, notes = grbl_parts(text, split=False)
    return parts[0].text, notes


def grbl_parts(text: str, split: bool = True) -> tuple[list[GrblPart], list[str]]:
    """Gör om G-kod så att GRBL 1.1 kan köra den, delad i en del per verktyg
    (``split``). Varje del börjar med enheter, läge, säker höjd och spindeln,
    så att den går att starta för sig efter verktygsbytet (Z mäts om)."""
    safe_z = _rapid_height(text)
    parts: list[GrblPart] = []
    cur_tool = 0
    out: list[str] = []
    notes: list[str] = []
    absolute = True
    inch = False
    z = None
    retract = None
    peck = 0.0
    cyc = None
    old_z = "98"
    cycle_z = None
    feed = 0.0
    next_tool = None
    moved = False                  # har maskinen rört sig än (första M6 behöver ingen paus)
    spindle = None                 # "M3"/"M4" när spindeln går
    rpm = None
    changed: dict[str, int] = {}

    def note(key):
        changed[key] = changed.get(key, 0) + 1

    def supported(ln: str) -> str:
        """Raden utan koder som GRBL inte känner till (och utan T)."""
        removed = [f"{a}{v}" for a, v in WORD_RE.findall(ln)
                   if (a == "G" and _gnum(v) in GRBL_SKIP_G)
                   or (a == "M" and _gnum(v) in GRBL_SKIP_M)]
        new = ln
        for w in removed:
            new = re.sub(r"(?<![A-Z0-9.])" + re.escape(w[0]) + r"\s*" + re.escape(w[1:])
                         + r"(?![0-9.])", "", new)
        # Ord som hör till de borttagna koderna (H till G43, D till G41)
        if any(w.startswith("G43") for w in removed):
            new = re.sub(r"H\s*\d+", "", new)
        if any(w[:3] in ("G41", "G42") for w in removed):
            new = re.sub(r"D\s*\d+", "", new)
        if removed:
            note("skip")
        new = re.sub(r"T\s*\d+", "", new)      # GRBL ignorerar T, men ta bort för säkerhets skull
        return re.sub(r"\s+", " ", new).strip()

    for raw in text.splitlines():
        line = _strip(raw)
        if not line or line.startswith("%"):
            if line.startswith("%"):
                continue
            out.append(raw)
            continue
        words = _words(line)
        gs = [_gnum(v) for a, v in words if a == "G"]
        ms = [_gnum(v) for a, v in words if a == "M"]
        vals = {a: float(v) for a, v in words if a not in "GMN"}
        if "S" in vals:
            rpm = vals["S"]
        for m in ms:
            if m in ("3", "4"):
                spindle = "M" + m
            elif m in ("5", "2", "30"):
                spindle = None
        if any(k in vals for k in "XYZ") and not any(g in ("10", "28", "30", "53", "92") for g in gs):
            moved = True
        for g in gs:
            if g == "90":
                absolute = True
            elif g == "91":
                absolute = False
            elif g == "20":
                inch = True
            elif g == "21":
                inch = False
            elif g in ("98", "99"):
                old_z = g
            elif g in CYCLES:
                cyc = g
            elif g in ("0", "1", "2", "3", "80"):
                cyc = None
        if "F" in vals:
            feed = vals["F"]
        if "T" in vals:
            next_tool = int(vals["T"])
        # Borrcykel: skriv ut rörelserna
        in_cycle = cyc is not None and (any(g in CYCLES for g in gs) or
                                        (not gs and any(k in vals for k in "XY")))
        if in_cycle:
            if not absolute:
                out.append(raw)
                note("relcycle")
                continue
            if "R" in vals:
                retract = vals["R"]
            if "Q" in vals:
                peck = abs(vals["Q"])
            if "Z" in vals:
                cycle_z = vals["Z"]
            x = vals.get("X")
            y = vals.get("Y")
            z0 = z if z is not None else (retract if retract is not None else 0.0)
            r = retract if retract is not None else z0
            zb = cycle_z if cycle_z is not None else r
            f = vals.get("F", feed)
            xy = "".join(f"{a}{_fmt(v)}" for a, v in (("X", x), ("Y", y)) if v is not None)
            out.append(f"({'G' + cyc} {xy} Z{_fmt(zb)} R{_fmt(r)} som vanliga rörelser)")
            if z is not None and z < r - 1e-9:
                out.append(f"G0 Z{_fmt(r)}")       # upp ur materialet före förflyttningen
            if xy:
                out.append(f"G0 {xy}")
            out.append(f"G0 Z{_fmt(max(r, zb))}")
            if cyc in ("83", "73") and peck > 0:
                depth = r
                while depth > zb + 1e-9:
                    depth = max(zb, depth - peck)
                    out.append(f"G1 Z{_fmt(depth)} F{_fmt(f)}")
                    if depth > zb:
                        if cyc == "83":
                            out.append(f"G0 Z{_fmt(r)}")
                        back = min(r, depth + (0.02 if inch else 0.5))
                        out.append(f"G0 Z{_fmt(back)}" if cyc == "83" else f"G0 Z{_fmt(back)}")
            else:
                out.append(f"G1 Z{_fmt(zb)} F{_fmt(f)}")
                if cyc == "82" and vals.get("P"):
                    out.append(f"G4 P{_fmt(vals['P'])}")
            end_z = z0 if old_z == "98" and z0 > r else r
            out.append(f"G0 Z{_fmt(end_z)}")
            z = end_z
            note("cycle")
            continue
        if "6" in ms:
            t = f"T{next_tool}" if next_tool is not None else "nästa verktyg"
            rest = re.sub(r"M0*6(?![0-9.])|T\s*\d+", "", line).strip()
            if not moved:
                # Första verktyget: det sitter redan i när filen startas
                out.append(f"(Verktyg {t}: ska sitta i när filen startas)")
                cur_tool = next_tool or 0
            elif split:
                if absolute:
                    out.append(f"G0 Z{_fmt(safe_z)}")
                out.append("M5")
                parts.append(GrblPart(cur_tool, "\n".join(out) + "\n"))
                cur_tool = next_tool or 0
                head = [f"(Verktyg {t}. Mät Z med touch plate innan du startar.)",
                        "G20" if inch else "G21", "G90" if absolute else "G91", "G17"]
                if absolute:
                    head.append(f"G0 Z{_fmt(safe_z)}")
                if feed:
                    head.append(f"F{_fmt(feed)}")
                if spindle:
                    head.append(f"{spindle} S{_fmt(rpm)}" if rpm else spindle)
                    head.append("G4 P2")      # låt spindeln komma upp i varv
                out = head
                note("m6")
            else:
                out.append("M5")
                out.append(f"(Byt till verktyg {t}. Mät Z igen och tryck Fortsätt.)")
                out.append("M0")
                if spindle:
                    out.append(f"{spindle} S{_fmt(rpm or 0)}" if rpm else spindle)
                note("m6")
            rest = supported(rest)
            if re.search(r"[A-Z]", rest):
                out.append(rest)
            continue
        # Ta bort koder som GRBL inte känner till
        new = supported(line)
        if not re.search(r"[A-Z]", new):
            if line.strip():
                out.append(f"({line} borttagen)")
            continue
        if "Z" in vals and any(g in ("28", "30", "53") for g in gs):
            z = None                     # maskinkoordinater: höjden är okänd
        elif "Z" in vals and absolute and not ("10" in gs and vals.get("L") != 20):
            z = vals["Z"]
        out.append(new if new != line else raw)
    if changed.get("cycle"):
        notes.append(f"{changed['cycle']} borrcykler skrevs ut som G0/G1.")
    if changed.get("m6"):
        n6 = changed["m6"]
        if split:
            notes.append("1 verktygsbyte (M6): filen delas i en del per verktyg." if n6 == 1 else
                         f"{n6} verktygsbyten (M6): filen delas i en del per verktyg.")
        else:
            notes.append("1 verktygsbyte (M6) blev en paus (M0) med text." if n6 == 1 else
                         f"{n6} verktygsbyten (M6) blev pauser (M0) med text.")
    if changed.get("skip"):
        notes.append(f"{changed['skip']} rader hade koder som GRBL inte har (t.ex. G43, G64); "
                     "de togs bort.")
    if changed.get("relcycle"):
        notes.append("Borrcykler i relativt läge (G91) kunde inte göras om.")
    parts.append(GrblPart(cur_tool, "\n".join(out) + "\n"))
    return parts, notes
