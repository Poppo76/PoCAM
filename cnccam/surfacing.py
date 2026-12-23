"""Planfräsning av offerskivan (spoilboard) med ett klick (2.5).

Offerskivan på en 3018 är sällan helt plan mot fräsen. Då blir djupet olika
på olika ställen och tunna delar skärs inte igenom överallt. Lösningen är att
fräsa skivans ovansida plan med maskinen själv, så att den ligger exakt i
maskinens XY-plan.

Programmet gör en egen fil, oberoende av projektet:

* X0 Y0 = ytans främre vänstra hörn (där fräsen står när du nollar)
* Z0 = offerskivans ovansida där du nollar (högsta punkten om du vet var den är)

Fräsen går fram och tillbaka (sicksack) längs X eller Y med ett sidsteg på
en del av fräsens diameter, och sist ett varv runt kanten. Fräsens mitt går ut
till ytans kanter, så att hela ytan blir fräst även vid kanterna.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from .toolpath import Toolpath, Move, RAPID, FEED, PLUNGE, move_times
from .project import Operation, POCKET
from .tools import Tool, FLAT


@dataclass
class SurfaceJob:
    width: float = 280.0        # X, mm (ytan som ska planas)
    height: float = 160.0       # Y, mm
    depth: float = 0.3          # totalt djup, mm
    stepdown: float = 0.3       # djup per varv, mm
    tool_d: float = 22.0        # fräsens diameter, mm (planfräs/ytfräs)
    stepover: float = 0.7       # sidsteg som andel av diametern
    feed: float = 1200.0        # mm/min
    plunge: float = 150.0       # mm/min
    rpm: int = 12000
    direction: str = "x"        # "x" = rader längs X, "y" = rader längs Y
    finish_pass: bool = True    # ett varv runt kanten sist
    safe_z: float = 5.0         # mm ovanför ytan

    def tool(self) -> Tool:
        return Tool(f"Ytfräs {self.tool_d:g} mm", FLAT, self.tool_d, 2, self.rpm,
                    self.feed, self.plunge, self.stepdown, self.stepover)


def default_job(machine, tools=()) -> SurfaceJob:
    """Ett jobb för hela arbetsområdet minus 10 mm runt om, med den största
    planfräsen i biblioteket (helst en ytfräs, 10 mm eller större)."""
    flats = sorted((t for t in tools if t.type == FLAT), key=lambda t: -t.diameter)
    d = flats[0].diameter if flats else 22.0
    rpm = int(getattr(machine, "max_rpm", 10000))
    rapid_z = float(getattr(machine, "rapid_z", 300.0) or 300.0)
    # Breda fräsar: lägre matning (en 3018 orkar inte mer i MDF med en stor fräs)
    feed = 1200.0 if d >= 10 else 800.0
    feed = min(feed, float(getattr(machine, "rapid_rate", 1000.0)) * 0.8,
               float(getattr(machine, "rapid_y", 1000.0)) * 0.8)
    # Fräsens mitt går ut till ytans kanter: ytan + diametern ska rymmas i arbetsområdet
    w = math.floor(machine.work_x - d - 4)
    h = math.floor(machine.work_y - d - 4)
    return SurfaceJob(width=float(max(10, w)), height=float(max(10, h)),
                      tool_d=d, rpm=rpm, feed=round(feed / 10) * 10,
                      plunge=min(150.0, rapid_z * 0.5), stepover=0.7 if d >= 10 else 0.45,
                      safe_z=float(getattr(machine, "safe_z", 5.0)))


def _levels(job: SurfaceJob) -> list[float]:
    depth = max(job.depth, 0.01)
    step = max(min(job.stepdown, depth), 0.01)
    n = max(1, math.ceil(depth / step - 1e-9))
    return [-depth * (i + 1) / n for i in range(n)]


def surface_moves(job: SurfaceJob) -> list[Move]:
    """Rörelserna i G-kodens koordinater (X0 Y0 = främre vänstra hörnet, Z0 = ytan)."""
    W, H = max(job.width, 0.1), max(job.height, 0.1)
    step = max(job.tool_d * min(max(job.stepover, 0.05), 0.95), 0.1)
    along_x = job.direction != "y"
    across = H if along_x else W
    n = max(1, math.ceil(across / step - 1e-9))
    rows = [across * i / n for i in range(n + 1)]
    moves = [Move(RAPID, 0.0, 0.0, job.safe_z)]
    for z in _levels(job):
        # Börja i hörnet och gå ner (ytan är mjuk MDF: rakt ner går bra, sakta)
        moves.append(Move(RAPID, 0.0, 0.0, job.safe_z))
        moves.append(Move(RAPID, 0.0, 0.0, 1.0))
        moves.append(Move(PLUNGE, 0.0, 0.0, z, job.plunge))
        for i, r in enumerate(rows):
            a, b = (0.0, W) if i % 2 == 0 else (W, 0.0)
            if not along_x:
                a, b = (0.0, H) if i % 2 == 0 else (H, 0.0)
            if along_x:
                if i:
                    moves.append(Move(FEED, a, r, z, job.feed))
                moves.append(Move(FEED, b, r, z, job.feed))
            else:
                if i:
                    moves.append(Move(FEED, r, a, z, job.feed))
                moves.append(Move(FEED, r, b, z, job.feed))
        if job.finish_pass:
            last = moves[-1]
            # Varv runt kanten, från närmaste hörn
            ring = [(0.0, 0.0), (W, 0.0), (W, H), (0.0, H)]
            k = min(range(4), key=lambda j: math.dist(ring[j], (last.x, last.y)))
            ring = ring[k:] + ring[:k]
            for x, y in ring[1:] + ring[:1]:
                moves.append(Move(FEED, x, y, z, job.feed))
        moves.append(Move(RAPID, moves[-1].x, moves[-1].y, job.safe_z))
    return moves


def surface_toolpath(job: SurfaceJob) -> Toolpath:
    op = Operation(POCKET, "surface", name="Planfräsning av offerskivan", depth=job.depth,
                   stepdown=job.stepdown, feed=job.feed, plunge=job.plunge, rpm=job.rpm,
                   stepover=job.stepover)
    return Toolpath(op, job.tool(), job.rpm, surface_moves(job))


def _f(v: float) -> str:
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def surface_gcode(job: SurfaceJob, machine=None) -> str:
    """G-koden för GRBL. S räknas om mot maskinens $30 (s_max)."""
    max_rpm = int(getattr(machine, "max_rpm", job.rpm) or job.rpm)
    s_max = int(getattr(machine, "s_max", max_rpm) or max_rpm)
    s = int(round(min(job.rpm, max_rpm) / max(max_rpm, 1) * s_max))
    spin = float(getattr(machine, "spinup_seconds", 2.0) or 0.0)
    out = ["( POcam: planfrasning av offerskivan )",
           f"( Yta {_f(job.width)} x {_f(job.height)} mm, djup {_f(job.depth)} mm, "
           f"fras {_f(job.tool_d)} mm )",
           "( X0 Y0 = framre vanstra hornet, Z0 = offerskivans ovansida )",
           "G21 G90 G17 G94",
           f"G0 Z{_f(job.safe_z)}",
           f"M3 S{s}"]
    if spin > 0:
        out.append(f"G4 P{_f(spin)}")
    last_f = None
    prev = None
    for m in surface_moves(job):
        if prev is not None and (m.x, m.y, m.z) == (prev.x, prev.y, prev.z):
            continue
        if m.kind == RAPID:
            if prev is not None and m.z > prev.z:
                out.append(f"G0 Z{_f(m.z)}")
                if (m.x, m.y) != (prev.x, prev.y):
                    out.append(f"G0 X{_f(m.x)} Y{_f(m.y)}")
            else:
                if prev is None or (m.x, m.y) != (prev.x, prev.y):
                    out.append(f"G0 X{_f(m.x)} Y{_f(m.y)}")
                if prev is None or m.z != prev.z:
                    out.append(f"G0 Z{_f(m.z)}")
        else:
            words = ["G1"]
            if prev is None or m.x != prev.x:
                words.append(f"X{_f(m.x)}")
            if prev is None or m.y != prev.y:
                words.append(f"Y{_f(m.y)}")
            if prev is None or m.z != prev.z:
                words.append(f"Z{_f(m.z)}")
            if m.f != last_f:
                words.append(f"F{_f(m.f)}")
                last_f = m.f
            out.append(" ".join(words))
        prev = m
    out += [f"G0 Z{_f(job.safe_z)}", "M5", "G0 X0 Y0", "M2"]
    lines = [ln for i, ln in enumerate(out) if i == 0 or ln != out[i - 1]]
    return "\n".join(lines) + "\n"


def surface_seconds(job: SurfaceJob, machine=None) -> float:
    lim = machine.limits() if machine is not None and hasattr(machine, "limits") else None
    t = move_times(surface_moves(job), getattr(machine, "rapid_rate", 1000.0),
                   getattr(machine, "accel", 500.0), lim)
    return float(t.sum()) + float(getattr(machine, "spinup_seconds", 0.0) or 0.0)


def surface_problems(job: SurfaceJob, machine) -> list[str]:
    """Sådant som gör jobbet omöjligt eller farligt, på svenska."""
    out = []
    if job.width + job.tool_d > machine.work_x + 1e-6 or \
            job.height + job.tool_d > machine.work_y + 1e-6:
        out.append(f"Ytan plus fräsens diameter ({_f(job.width + job.tool_d)} × "
                   f"{_f(job.height + job.tool_d)} mm) är större än maskinens arbetsområde "
                   f"({_f(machine.work_x)} × {_f(machine.work_y)} mm). Fräsens mitt går ut "
                   "till kanterna, så minska ytan.")
    if job.depth > 1.5:
        out.append("Mer än 1,5 mm djupt: offerskivan blir tunn fort. Brukar 0,2–0,5 mm räcka?")
    if job.stepover > 0.9:
        out.append("Sidsteget är över 90 % av diametern: det blir åsar mellan raderna.")
    if job.feed > max(machine.rapid_rate, machine.rapid_y):
        out.append("Matningen är högre än maskinens maxfart ($110/$111). GRBL kör långsammare.")
    return out


def surface_job_files(job: SurfaceJob, machine, name: str = "planfrasning.nc"):
    """Som build_jobs: [(sökväg, G-kod, [Toolpath])], för att skicka till maskinen."""
    return [(Path(name), surface_gcode(job, machine), [surface_toolpath(job)])]
