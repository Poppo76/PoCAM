"""Kontroll före körning (2.5).

Innan G-koden sparas eller skickas går programmet igenom banorna och letar
efter sådant som kan förstöra delen, fräsen eller maskinen:

* banan når utanför maskinens arbetsområde (X, Y och Z)
* fräsen eller chucken går in i eller för nära ett spännjärn
* fräsen går djupt ner i offerskivan
* en del skärs loss helt utan hållflikar (den kan flyga iväg)
* matning eller varvtal som maskinen inte klarar
* varningar från banberäkningen (t.ex. för kort skär)

Varje fynd har en nivå: "error" (stoppa, något krockar eller går utanför),
"warning" (kontrollera) eller "info" (bra att veta).

Var nollpunkten ligger på maskinen vet programmet inte av sig själv. Utan den
kontrolleras bara att jobbet ryms i arbetsområdet. Anger man den (projektets
``origin_on_machine`` = [X, Y] mm från maskinens främre vänstra ändläge)
kontrolleras också att varje rörelse ryms åt alla håll.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

ERROR = "error"
WARNING = "warning"
INFO = "info"
LEVEL_ORDER = {ERROR: 0, WARNING: 1, INFO: 2}


@dataclass
class Finding:
    level: str
    title: str
    text: str = ""


def _f(v: float) -> str:
    s = f"{v:.1f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def job_extents(toolpaths, project):
    """(xmin, xmax, ymin, ymax, zmin, zmax) i G-kodens koordinater (från nollpunkten),
    med fräsens radie i XY. None om det inte finns några rörelser."""
    ox, oy, oz = project.stock.origin()
    boxes = []
    for tp in toolpaths:
        if not tp.moves:
            continue
        A = np.array([(m.x, m.y, m.z) for m in tp.moves], float)
        r = max(float(getattr(tp.tool, "diameter", 0.0)), 0.0) / 2
        boxes.append((A[:, 0].min() - r, A[:, 0].max() + r, A[:, 1].min() - r,
                      A[:, 1].max() + r, A[:, 2].min(), A[:, 2].max()))
    if not boxes:
        return None
    B = np.array(boxes)
    return (B[:, 0].min() - ox, B[:, 1].max() - ox, B[:, 2].min() - oy, B[:, 3].max() - oy,
            B[:, 4].min() - oz, B[:, 5].max() - oz)


def _area(toolpaths, project, out: list):
    m = project.machine
    ext = job_extents(toolpaths, project)
    if ext is None:
        return
    x0, x1, y0, y1, z0, z1 = ext
    w, h = x1 - x0, y1 - y0
    ok = True
    if w > m.work_x + 1e-6 or h > m.work_y + 1e-6:
        ok = False
        out.append(Finding(ERROR, "Jobbet är större än maskinens arbetsområde",
                           f"Fräsen rör sig över {_f(w)} × {_f(h)} mm, men maskinen når bara "
                           f"{_f(m.work_x)} × {_f(m.work_y)} mm (ändra under CNC-fräs om "
                           "måtten är fel). Dela upp jobbet eller använd mindre material."))
    pos = getattr(project, "origin_on_machine", None)
    if pos:
        px, py = float(pos[0]), float(pos[1])
        sides = []
        if px + x0 < -1e-6:
            sides.append(f"{_f(-(px + x0))} mm för långt åt vänster")
        if px + x1 > m.work_x + 1e-6:
            sides.append(f"{_f(px + x1 - m.work_x)} mm för långt åt höger")
        if py + y0 < -1e-6:
            sides.append(f"{_f(-(py + y0))} mm för långt fram")
        if py + y1 > m.work_y + 1e-6:
            sides.append(f"{_f(py + y1 - m.work_y)} mm för långt bak")
        if sides:
            ok = False
            out.append(Finding(ERROR, "Banan går utanför maskinens arbetsområde",
                               "Med nollpunkten där du angett går fräsen " + ", ".join(sides) +
                               ". Flytta materialet eller nollpunkten, annars kör maskinen "
                               "i ändlägena."))
    if z1 - z0 > m.work_z + 1e-6:
        ok = False
        out.append(Finding(WARNING, "Z-axeln räcker kanske inte",
                           f"Från högsta till lägsta punkt är det {_f(z1 - z0)} mm, men Z-axeln "
                           f"rör sig bara {_f(m.work_z)} mm. Kontrollera att fräsen når ner "
                           "och kan lyfta tillräckligt."))
    if ok:
        where = "" if pos else " Ange var nollpunkten ligger på maskinen för en noggrannare kontroll."
        out.append(Finding(INFO, "Ryms i arbetsområdet",
                           f"Fräsen rör sig över {_f(w)} × {_f(h)} mm (X {_f(x0)} till {_f(x1)}, "
                           f"Y {_f(y0)} till {_f(y1)} från nollpunkten).{where}"))


def _clamps(toolpaths, project, out: list):
    from .clamps import clamp_list, collisions
    if not clamp_list(project):
        return
    hits, near = {}, {}
    for tp in toolpaths:
        if getattr(tp.operation, "face", 1) == 2:
            continue           # spännjärnen sitter någon annanstans på sida 2
        for k, kind in collisions(tp, project):
            (hits if kind == "hit" else near).setdefault(k, []).append(tp.operation.display_name())
    for k, ops in sorted(hits.items()):
        out.append(Finding(ERROR, f"Krock med spännjärn {k}",
                           f"{', '.join(dict.fromkeys(ops))} går in i spännjärnet. Flytta "
                           "spännjärnet eller ändra bearbetningen."))
    for k, ops in sorted(near.items()):
        if k in hits:
            continue
        out.append(Finding(WARNING, f"Nära spännjärn {k}",
                           f"{', '.join(dict.fromkeys(ops))} går närmare än "
                           f"{_f(getattr(project, 'clamp_margin', 3.0))} mm."))
    if not hits and not near:
        out.append(Finding(INFO, "Inga krockar med spännjärnen", ""))


def _through(toolpaths, project, out: list):
    from .project import PROFILE
    t = project.stock.thickness
    for tp in toolpaths:
        op = tp.operation
        if op.kind != PROFILE or not tp.moves:
            continue
        if op.depth >= t - 0.01 and op.tabs <= 0 and not getattr(op, "tab_spacing", 0):
            out.append(Finding(WARNING, f"{op.display_name()}: delen skärs loss utan hållflikar",
                               "Profilen går igenom hela materialet. Utan hållflikar kan delen "
                               "lossna, slå i fräsen och flyga iväg. Lägg till hållflikar "
                               "(t.ex. 4 st) eller skruva/tejpa fast delen."))
    deepest = None
    for tp in toolpaths:
        if not tp.moves:
            continue
        z = min(m.z for m in tp.moves)
        dowel = "styrhål" in (tp.operation.name or "").lower()
        if not dowel and (deepest is None or z < deepest[0]):
            deepest = (z, tp.operation.display_name())
    if deepest is not None and -deepest[0] > t + 1.0 + 1e-6:
        out.append(Finding(WARNING, "Djupt ner i offerskivan",
                           f"{deepest[1]} går {_f(-deepest[0] - t)} mm ner i offerskivan "
                           "under materialet."))


def _speeds(toolpaths, project, out: list):
    m = project.machine
    fmax = max(m.rapid_rate, m.rapid_y)
    seen = set()
    for tp in toolpaths:
        op = tp.operation
        if op.id in seen or not tp.moves:
            continue
        seen.add(op.id)
        feeds = [mv.f for mv in tp.moves if mv.kind != "rapid" and mv.f]
        if feeds and max(feeds) > fmax + 1e-6:
            out.append(Finding(WARNING, f"{op.display_name()}: matningen är för hög",
                               f"{_f(max(feeds))} mm/min, men maskinen går högst {_f(fmax)} "
                               "mm/min ($110/$111). GRBL kör långsammare, så tiden blir längre "
                               "än beräknat."))
        if tp.rpm and tp.rpm > m.max_rpm:
            out.append(Finding(INFO, f"{op.display_name()}: varvtalet är högre än spindelns max",
                               f"{tp.rpm} varv/min, men spindeln går högst {m.max_rpm}."))


def _tp_warnings(toolpaths, out: list):
    seen = set()
    for tp in toolpaths:
        for w in tp.warnings:
            key = (tp.operation.display_name(), w)
            if key in seen:
                continue
            seen.add(key)
            if "KROCK" in w or "Spännjärn" in w:
                continue          # spännjärnen kontrolleras ovan
            out.append(Finding(WARNING, tp.operation.display_name(), w))


def _material(toolpaths, project, out: list):
    from .materials import cutting_data, get_material
    mat = get_material(project.material)
    seen = set()
    for tp in toolpaths:
        if tp.tool.id in seen or not tp.moves:
            continue
        seen.add(tp.tool.id)
        for n in cutting_data(tp.tool, mat, project.machine)["notes"]:
            if "skär" in n and "ger bättre" in n:
                out.append(Finding(INFO, tp.tool.name, n))


def preflight(toolpaths, project) -> list[Finding]:
    """Alla fynd, de allvarligaste först."""
    tps = [tp for tp in toolpaths if tp.moves]
    out: list[Finding] = []
    if not tps:
        return [Finding(WARNING, "Inga verktygsbanor", "Lägg till en bearbetning och tryck Generera.")]
    _area(tps, project, out)
    _clamps(tps, project, out)
    _through(tps, project, out)
    _speeds(tps, project, out)
    _tp_warnings(tps, out)
    _material(tps, project, out)
    out.sort(key=lambda f: LEVEL_ORDER.get(f.level, 3))
    return out


def worst(findings) -> str | None:
    """Den allvarligaste nivån bland fynden (None om inga)."""
    if not findings:
        return None
    return min((f.level for f in findings), key=lambda lv: LEVEL_ORDER.get(lv, 3))
