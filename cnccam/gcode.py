"""G-kod för GRBL 1.1 (3018 och liknande maskiner).

GRBL saknar borrcykler (G81/G83) och verktygsväxlare, så borrning skrivs
som vanliga G0/G1-rörelser och ett verktygsbyte blir en ny fil.
"""
from __future__ import annotations

import datetime
import math
from pathlib import Path

import numpy as np

from .project import Project
from .toolpath import Toolpath, Move, RAPID, FEED


def _fmt(v: float) -> str:
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def spindle_s(rpm: int, project: Project) -> int:
    """Räkna om varvtal till GRBL:s S-värde ($30)."""
    m = project.machine
    if m.max_rpm <= 0:
        return int(round(m.s_max))       # okänt maxvarv: full spindel
    rpm = min(rpm, m.max_rpm)
    return int(round(rpm / m.max_rpm * m.s_max))


ARC_TOL = 0.005       # mm: hur nära bågen de ursprungliga punkterna måste ligga
SAGITTA_TOL = 0.05    # mm: största avvikelse mellan båge och de raka bitarna den ersätter
LINE_TOL = 0.002      # mm: punkter närmare än så från en rak linje tas bort
MAX_LINE = 70         # GRBL tar högst 80 tecken per rad


def ascii_text(text: str) -> str:
    """Kommentarer: bara ASCII och inga parenteser (vissa sändare klarar inte å, ä, ö, Ø)."""
    table = str.maketrans({"å": "a", "ä": "a", "ö": "o", "Å": "A", "Ä": "A", "Ö": "O",
                           "Ø": "D", "ø": "d", "×": "x", "°": "deg", "–": "-", "—": "-",
                           "(": "[", ")": "]", "é": "e", "ü": "u"})
    t = text.translate(table)
    t = "".join(c if 32 <= ord(c) < 127 else "?" for c in t)
    return t[:MAX_LINE - 4]


def _comment(text: str) -> str:
    return f"( {ascii_text(text)} )"


def _circle(p1, p2, p3):
    """Medelpunkt och radie för cirkeln genom tre punkter (XY), eller None om de ligger på linje."""
    (x1, y1), (x2, y2), (x3, y3) = p1, p2, p3
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-9:
        return None
    ux = ((x1 * x1 + y1 * y1) * (y2 - y3) + (x2 * x2 + y2 * y2) * (y3 - y1) +
          (x3 * x3 + y3 * y3) * (y1 - y2)) / d
    uy = ((x1 * x1 + y1 * y1) * (x3 - x2) + (x2 * x2 + y2 * y2) * (x1 - x3) +
          (x3 * x3 + y3 * y3) * (x2 - x1)) / d
    return ux, uy, math.hypot(x1 - ux, y1 - uy)


def _arc_ok(P, i, j, tol):
    """Ligger punkterna P[i..j] på en båge (med Z jämnt fördelat längs bågen)?
    Returnerar (cx, cy, ccw) eller None."""
    m = (i + j) // 2
    c = _circle(P[i][:2], P[m][:2], P[j][:2])
    if c is None:
        return None
    cx, cy, r = c
    if r < 0.05 or r > 2000:
        return None
    seg = P[i:j + 1]
    xs = np.array([q[0] for q in seg]) - cx
    ys = np.array([q[1] for q in seg]) - cy
    if np.max(np.abs(np.hypot(xs, ys) - r)) > tol:
        return None
    ang = np.unwrap(np.arctan2(ys, xs))
    da = np.diff(ang)
    if not (np.all(da > 1e-9) or np.all(da < -1e-9)):
        return None
    sweep = abs(ang[-1] - ang[0])
    if sweep > 2 * math.pi - 0.05 or np.max(np.abs(da)) > math.pi / 6:
        return None
    # Bågen mellan två punkter får inte bukta ut för mycket jämfört med den raka
    # linjen, så att t.ex. en sexkant inte blir en cirkel
    if r * (1 - math.cos(np.max(np.abs(da)) / 2)) > SAGITTA_TOL:
        return None
    zs = np.array([q[2] for q in seg])
    if np.ptp(zs) > 1e-9:
        s_ = np.abs(ang - ang[0])
        zfit = zs[0] + (zs[-1] - zs[0]) * s_ / max(sweep, 1e-12)
        if np.max(np.abs(zfit - zs)) > tol:
            return None
    return cx, cy, da[0] > 0


def _fit(points, tol=ARC_TOL):
    """Dela en följd av G1-punkter i raka linjer och bågar.
    points[0] är startläget. Ger [("L", p) | ("A", p, cx, cy, ccw)]."""
    P = points
    n = len(P) - 1
    out = []
    i = 0
    while i < n:
        best = None
        j = i + 3
        while j <= n and j - i <= 400:
            r = _arc_ok(P, i, j, tol)
            if r is None:
                break
            best = (j, r)
            j += 1
        if best is not None:
            j, (cx, cy, ccw) = best
            out.append(("A", P[j], cx, cy, ccw))
            i = j
        else:
            out.append(("L", P[i + 1]))
            i += 1
    # Ta bort mellanpunkter på raka linjer. Alla punkter som tas bort måste ligga
    # nära den nya linjen, inte bara den senaste (annars kan en svagt böjd bana,
    # t.ex. en flack kupol eller en stor radie, bli en rak linje som avviker
    # flera tiondelar).
    merged = []
    run_start = tuple(P[0])      # där den pågående raka linjen börjar
    removed: list = []           # punkter som tagits bort ur den pågående linjen
    for item in out:
        if item[0] != "L":
            merged.append(item)
            run_start, removed = tuple(item[1]), []
            continue
        if merged and merged[-1][0] == "L" and len(removed) < 200:
            b = tuple(merged[-1][1])
            cand = removed + [b]
            if _all_near_segment(cand, run_start, tuple(item[1]), LINE_TOL):
                merged[-1] = item
                removed = cand
                continue
            run_start = b
        elif merged:
            run_start = tuple(merged[-1][1])
        removed = []
        merged.append(item)
    return merged


def _all_near_segment(points, a, c, tol) -> bool:
    """Ligger alla punkter närmare än tol från sträckan a-c (och mellan a och c)?"""
    ax, ay, az = a
    ux, uy, uz = c[0] - ax, c[1] - ay, c[2] - az
    L2 = ux * ux + uy * uy + uz * uz
    if L2 < 1e-18:
        return False
    tol2 = tol * tol
    for p in points:
        vx, vy, vz = p[0] - ax, p[1] - ay, p[2] - az
        t = (vx * ux + vy * uy + vz * uz) / L2
        if t < 0.0 or t > 1.0:
            return False
        dx, dy, dz = vx - t * ux, vy - t * uy, vz - t * uz
        if dx * dx + dy * dy + dz * dz > tol2:
            return False
    return True


def tool_number(tool, order: list) -> int:
    """T-nummer: verktygets eget nummer, annars i vilken ordning det används."""
    if getattr(tool, "number", 0):
        return int(tool.number)
    return order.index(tool.id) + 1 if tool.id in order else 1


def toolchange_block(tool, number: int, project: Project, mode: str) -> list[str]:
    """G-kod för ett verktygsbyte mitt i filen.

    GRBL 1.1 har ingen verktygsväxlare och förstår inte M6. Därför:
    * "probe": stoppa spindeln, åk till bytesplatsen, pausa (M0). Efter bytet
      mäts den nya fräsen med Z-proben (G38.2) och Z nollställs (G10 L20).
    * "m6": skriv T/M6 som sändaren (UGS, bCNC, gSender, Candle) fångar upp och
      hanterar själv. Skicka inte den filen direkt till GRBL utan en sådan sändare.
    """
    m = project.machine
    ox, oy, oz = project.stock.origin()
    top = -oz                       # materialets ovansida i arbetskoordinater
    # Bytet görs högt upp, så att det finns plats för touch plate under fräsen
    # (säker höjd 5 mm räcker inte för en 15 mm platta)
    # Med spännjärn: sidledes över dem (de kan vara högre än byteshöjden) och ner
    # till byteshöjden först på plats, om inget spännjärn står just där.
    from .clamps import near_clamp
    low = change_height(m)
    high = travel_height(project)
    change, travel = _fmt(top + low), _fmt(top + high)

    def go(x, y):
        moves = [f"G0 X{_fmt(x - ox)} Y{_fmt(y - oy)}"]
        if high > low + 1e-6 and not near_clamp(project, x, y, low, tool):
            moves.append(f"G0 Z{change}")
        return moves

    out = ["M5", f"G0 Z{travel}", *go(m.change_x, m.change_y),
           _comment(f"Byt till T{number}: {tool.name}")]
    if mode == "m6":
        out.append(f"T{number} M6")
        if high > low + 1e-6:
            out.append(f"G0 Z{travel}")
        return out
    plate_top = top + m.probe_plate
    ref = project.probe_reference()
    if ref is not None:
        # Höjdkarta: alla höjder räknas från kartans första punkt, så Z måste
        # mätas om just där. Annars blir djupet fel med ytans höjdskillnad.
        out += [_comment("Satt i fräsen. Tryck Start"),
                "M0",
                *([f"G0 Z{travel}"] if high > low + 1e-6 else []),
                *go(ref[0], ref[1]),
                _comment("Hojdkartans nollpunkt: Z mats har")]
    out += [_comment("Satt i fräsen med spetsen några mm över plattan") if ref is None
            else _comment("Spetsen ska vara några mm över plattan"),
            _comment("Lägg touch plate under och fäst klämman. Tryck Start"),
            "M0",
            # Relativ sökning nedåt i två steg (som Mät Z med touch plate)
            *m.probe_lines(),
            f"G10 L20 P1 Z{_fmt(plate_top)}",
            # Upp från plattan. Förr kom G0 till säker höjd här, vilket är UNDER
            # plattans ovansida (5 < 15 mm): fräsen kördes ner i plattan.
            f"G0 Z{_fmt(max(plate_top + 5, top + change_height(m)))}",
            _comment("Ta bort touch plate och klämman, tryck Start"),
            "M0"]
    if high > low + 1e-6:
        out.append(f"G0 Z{travel}")          # över spännjärnen innan nästa bana
    return out


def travel_height(project) -> float:
    """Höjd över materialet för förflyttningar vid ett verktygsbyte: byteshöjden,
    eller högre om spännjärnen är högre."""
    from .clamps import clear_height
    return max(change_height(project.machine), clear_height(project) or 0.0)


def change_height(m) -> float:
    """Höjd över materialet för verktygsbyte: plats för touch plate och fingrar."""
    return max(m.safe_z, getattr(m, "probe_plate", 0.0) + 10.0)


class Backlash:
    """Kompensation för glapp i X och Y (GRBL 1.1 har ingen egen).

    När en axel byter riktning står fräsen still tills glappet är upptaget, så
    runda hål får platta partier där X eller Y vänder (vid 0°, 90°, 180°, 270°).
    Här läggs i stället en kort extra rörelse på glappets längd in i
    vändpunkten, och resten av banan förskjuts ett halvt glapp i rörelsens
    riktning. Bågarna delas då vid vändpunkterna, vilket är rätt."""

    def __init__(self, bx: float, by: float):
        self.b = (max(bx, 0.0), max(by, 0.0))
        self.s = [0, 0]          # senaste riktning per axel (-1, 0, +1)
        self.p = None            # senaste verkliga position (x, y, z)

    @property
    def active(self) -> bool:
        return self.b[0] > 0 or self.b[1] > 0

    def _off(self, i):
        return self.s[i] * self.b[i] / 2

    def apply(self, moves: list[Move]) -> list[Move]:
        if not self.active:
            return moves
        out = []
        for m in moves:
            if self.p is not None:
                d = (m.x - self.p[0], m.y - self.p[1])
                turn = False
                for i in (0, 1):
                    if self.b[i] > 0 and abs(d[i]) > 1e-6:
                        sg = 1 if d[i] > 0 else -1
                        if sg != self.s[i]:
                            self.s[i] = sg
                            turn = True
                if turn:
                    kind = RAPID if m.kind == RAPID else FEED
                    out.append(Move(kind, self.p[0] + self._off(0), self.p[1] + self._off(1),
                                    self.p[2], m.f))
            out.append(Move(m.kind, m.x + self._off(0), m.y + self._off(1), m.z, m.f))
            self.p = (m.x, m.y, m.z)
        return out


def write_gcode(toolpaths: list[Toolpath], project: Project, title: str = "",
                arcs: bool = True, toolchange: str | None = None) -> str:
    """G-kod för GRBL 1.1.

    * Raka linjer i följd slås ihop och cirkelbågar skrivs som G2/G3, vilket ger
      kortare filer och jämnare gång (GRBL:s planerare hinner med bättre).
    * Bara ändrade koordinater skrivs (modal G-kod), max 3 decimaler.
    * Kommentarer i ren ASCII och korta rader (GRBL tar högst 80 tecken).
    """
    if not toolpaths:
        return ""
    m = project.machine
    tool = toolpaths[0].tool
    out: list[str] = []
    out.append(_comment(title or "POcam"))
    out.append(_comment(f"Skapad {datetime.datetime.now():%Y-%m-%d %H:%M}"))
    out.append(_comment(f"Verktyg: {tool.name}, D{_fmt(tool.diameter)} mm"))
    out.append(_comment(f"Material: {_fmt(project.stock.width)} x {_fmt(project.stock.height)} x "
                        f"{_fmt(project.stock.thickness)} mm"))
    out.append(_comment(f"Nollpunkt: {project.stock.origin_xy_text()}"))
    out.append(_comment(f"Nollpunkt: {project.stock.origin_z_text()}"))
    if getattr(project.model_placement, "rotary", False):
        out.append(_comment("Runt om: kor vy 1, 2 ... i ordning. Mellan vyerna: vrid stangen "
                            "ett kvarts varv mot dig, nolla X mot anden, Y mot framkanten och "
                            "Z pa ovansidan"))
    out.append(_comment(f"Spindel: S{m.s_max} = {m.max_rpm} varv. Kontrollera GRBL $30"))
    pm = getattr(project, "probe_map", None)
    if pm and pm.get("z") is not None and getattr(project, "probe_apply", True):
        out.append(_comment("Z foljer hojdkartan fran sonden. Nollstall inte Z igen!"))
    # Flytta alla koordinater så att de räknas från vald nollpunkt
    ox, oy, oz = project.stock.origin()
    out.append("G21 G90 G17 G94 G54")      # mm, absolut, XY-plan, mm/min, arbetskoordinater
    # Spännjärn: första förflyttningen (från okänt läge) går över dem
    from .clamps import clear_height, safe_rapid
    start_z = max(m.safe_z, clear_height(project) or m.safe_z)
    if start_z > m.safe_z:
        out.append(_comment(f"Spannjarn: forsta forflyttningen pa Z{_fmt(start_z - oz)}"))
    out.append(f"G0 Z{_fmt(start_z - oz)}")

    current_s = None
    last = {"X": None, "Y": None, "Z": _fmt(start_z - oz), "f": None, "g": "G0"}
    pos = [None, None, start_z - oz]
    mode = toolchange or getattr(m, "toolchange", "files")
    order = []
    for tp in toolpaths:
        if tp.tool.id not in order:
            order.append(tp.tool.id)
    current_tool = toolpaths[0].tool.id
    after_change = False
    lash = Backlash(getattr(m, "backlash_x", 0.0), getattr(m, "backlash_y", 0.0))
    if lash.active:
        out.append(_comment(f"Glappkompensation X {_fmt(lash.b[0])} Y {_fmt(lash.b[1])} mm"))
    if mode == "m6":
        out.append(f"T{tool_number(toolpaths[0].tool, order)} M6")

    def emit(g, x, y, z, f=None, ij=None):
        coords = []
        for axis, val in (("X", x), ("Y", y), ("Z", z)):
            v = _fmt(val)
            if v != last[axis]:
                coords.append(f"{axis}{v}")
                last[axis] = v
        if not coords and ij is None:
            return
        words = ([g] if g != last["g"] or g in ("G2", "G3") else []) + coords
        if ij is not None:
            words += [f"I{_fmt(ij[0])}", f"J{_fmt(ij[1])}"]
        if g != "G0" and f is not None and f != last["f"]:
            words.append(f"F{_fmt(f)}")
            last["f"] = f
        last["g"] = g
        out.append(" ".join(words))
        pos[:] = [x, y, z]

    for tp in toolpaths:
        if tp.tool.id != current_tool:
            out += toolchange_block(tp.tool, tool_number(tp.tool, order), project, mode)
            current_tool = tp.tool.id
            current_s = None
            zc = (-oz) + travel_height(project)
            last.update(X=None, Y=None, Z=_fmt(zc), f=None, g=None)
            pos[:] = [None, None, zc]
            after_change = True
        out.append(_comment(f"Bearbetning: {tp.operation.display_name()}"))
        fr = getattr(tp, "feed_range", None)
        if fr is not None and (fr[0] < 0.999 or fr[1] > 1.001):
            out.append(_comment(f"Matning efter ingrepp: {fr[0] * 100:.0f}-{fr[1] * 100:.0f} % "
                                "av verktygets matning"))
        s = spindle_s(tp.rpm, project)
        if s != current_s:
            out.append(f"M3 S{s}")
            if m.spinup_seconds > 0:
                out.append(f"G4 P{_fmt(m.spinup_seconds)}")
            current_s = s
        mv = tp.moves
        use_arcs = arcs
        pm = getattr(project, "probe_map", None)
        if (pm and pm.get("z") is not None and getattr(project, "probe_apply", True)
                and getattr(tp.operation, "face", 1) == 1):
            from .probe import compensate
            mv = compensate(mv, pm)
            use_arcs = False      # Z följer ytan: raka korta bitar i stället för bågar
        mv = lash.apply(mv)
        k = 0
        while k < len(mv):
            a = mv[k]
            if a.kind == RAPID:
                if pos[0] is not None:
                    # Förflyttning mellan banor (eller till verktygsbytet): över spännjärnen
                    for x, y, z in safe_rapid(project, (pos[0] + ox, pos[1] + oy, pos[2] + oz),
                                              (a.x, a.y, a.z), tp.tool):
                        emit("G0", x - ox, y - oy, z - oz)
                if after_change and _fmt(a.z - oz) != last["Z"]:
                    # Efter bytet: först i sidled på bytehöjden, sedan ner
                    emit("G0", a.x - ox, a.y - oy, pos[2])
                emit("G0", a.x - ox, a.y - oy, a.z - oz)
                after_change = False
                k += 1
                continue
            after_change = False
            # En följd av G1 med samma matning: försök med bågar och sammanslagning
            e = k
            while e + 1 < len(mv) and mv[e + 1].kind != RAPID and mv[e + 1].f == a.f:
                e += 1
            pts = [tuple(pos)] + [(q.x - ox, q.y - oy, q.z - oz) for q in mv[k:e + 1]]
            if use_arcs and None not in pts[0] and len(pts) >= 4:
                for item in _fit(pts):
                    if item[0] == "L":
                        emit("G1", *item[1], f=a.f)
                    else:
                        _, (x, y, z), cx, cy, ccw = item
                        sx, sy = pos[0], pos[1]
                        emit("G3" if ccw else "G2", x, y, z, f=a.f, ij=(cx - sx, cy - sy))
            else:
                for q in pts[1:]:
                    emit("G1", *q, f=a.f)
            k = e + 1
    end_z = m.safe_z
    if pos[0] is not None and safe_rapid(project, (pos[0] + ox, pos[1] + oy, m.safe_z),
                                         (ox, oy, m.safe_z), toolpaths[-1].tool):
        end_z = clear_height(project)      # hemresan till X0 Y0 går över spännjärnen
    out.append(f"G0 Z{_fmt(end_z - oz)}")
    out.append("M5")
    out.append("G0 X0 Y0")
    out.append("M2")
    return "\n".join(out) + "\n"


def _single_face(project: Project) -> Project:
    import copy
    p = copy.copy(project)
    p.two_sided = False
    return p


def build_jobs(toolpaths: list[Toolpath], project: Project, path: str | Path,
               for_sender: bool = False) -> list[tuple[Path, str, list[Toolpath]]]:
    """Dela upp G-koden i jobb (filer): [(filnamn, G-kod, banor)].

    Med verktygsbyte "files" (standard) blir det ett jobb per verktyg, i ordning:
    del.nc -> del_1_Planfras_3.175.nc, del_2_V-fras_30.nc. Med "probe" eller
    "m6" blir det ett enda jobb med verktygsbytena inlagda. Vid sändning direkt
    till GRBL (``for_sender``) blir "m6" ett jobb per verktyg, eftersom GRBL
    inte förstår M6 – sändaren pausar mellan jobben i stället.
    """
    path = Path(path)
    used = [tp for tp in toolpaths if tp.moves]
    sides = sorted({tp.side for tp in used if getattr(tp, "side", None)})
    if len(sides) > 1:
        # Runt om: alla jobb för vy 1, sedan vy 2 osv. Mellan vyerna vrids stången.
        jobs = []
        for n in sides:
            sub = path.with_name(f"{path.stem}_vy{n}{path.suffix or '.nc'}")
            group = [tp for tp in used if getattr(tp, "side", None) == n]
            for tp in group:
                tp.side = None
            try:
                jobs += build_jobs(group, project, sub, for_sender)
            finally:
                for tp in group:
                    tp.side = n
        return jobs
    faces = sorted({getattr(tp.operation, "face", 1) for tp in used})
    if project.two_sided and faces == [1, 2]:
        # Tvåsidigt: först alla jobb för sida 1, sedan sida 2
        jobs = []
        for f in faces:
            sub = path.with_name(f"{path.stem}_sida{f}{path.suffix or '.nc'}")
            jobs += build_jobs([tp for tp in used if getattr(tp.operation, "face", 1) == f],
                               _single_face(project), sub, for_sender)
        return jobs
    mode = getattr(project.machine, "toolchange", "files")
    if mode == "probe" or (mode == "m6" and not for_sender):
        if not path.suffix:
            path = path.with_suffix(".nc")
        return [(path, write_gcode(used, project, path.stem), used)]
    groups: list[list[Toolpath]] = []
    for tp in used:
        if groups and groups[-1][0].tool.id == tp.tool.id:
            groups[-1].append(tp)
        else:
            groups.append([tp])
    jobs = []
    for i, group in enumerate(groups, 1):
        if len(groups) == 1:
            p = path
        else:
            safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in group[0].tool.name)
            p = path.with_name(f"{path.stem}_{i}_{safe}{path.suffix or '.nc'}")
        # T/M6 bara när en sändare sköter bytet. Skickas filerna direkt till GRBL
        # (for_sender) blir det en fil per fräs utan M6: GRBL svarar error:20 på M6.
        tc = "files" if mode == "m6" else None
        jobs.append((p, write_gcode(group, project, f"{path.stem} del {i} av {len(groups)}",
                                    toolchange=tc), group))
    return jobs


def export(toolpaths: list[Toolpath], project: Project, path: str | Path) -> list[Path]:
    """Skriv G-koden till fil(er), se ``build_jobs``."""
    files = []
    for p, text, _ in build_jobs(toolpaths, project, path):
        p.write_text(text, encoding="utf-8")
        files.append(p)
    return files
