"""Material med färdiga skärdata för en 3018 (cirka 10 000 varv, svag spindel).

Matningen räknas ut från spånbelastning per skär:
    matning = spånbelastning × antal skär × varvtal
och begränsas sedan till vad en 3018 klarar.
"""
from __future__ import annotations

from dataclasses import dataclass

from .tools import Tool, VBIT, BALL


@dataclass(frozen=True)
class Material:
    key: str
    name: str
    description: str
    chipload: float          # mm per skär och varv, för en 3.175 mm fräs
    depth_factor: float      # skärdjup per varv som andel av fräsens diameter
    max_feed: float          # mm/min, gräns för 3018
    plunge_factor: float     # matning nedåt som andel av matningen
    rpm: int = 10000
    color: str = "#d9b98a"


MATERIALS = {
    "wood": Material("wood", "Trä / MDF", "Furu, björk, MDF och liknande", 0.035, 0.3, 900, 0.4,
                     color="#d9b98a"),
    "plywood": Material("plywood", "Plywood", "Limmat trä i skikt", 0.03, 0.25, 800, 0.35,
                        color="#e2c79a"),
    "plastic": Material("plastic", "Plast / akryl", "Akryl (plexiglas), PVC, POM", 0.03, 0.2, 700, 0.35,
                        color="#b9d8ea"),
    "foam": Material("foam", "Cellplast / skum", "Frigolit, modellskum", 0.08, 0.8, 1500, 0.5,
                     color="#f0eee6"),
    "pcb": Material("pcb", "Kretskort (PCB)", "Kopparlaminat för elektronik", 0.015, 0.05, 400, 0.3,
                    color="#c98b4a"),
    "aluminium": Material("aluminium", "Aluminium", "Mjuk aluminium – kör försiktigt!", 0.008, 0.05,
                          300, 0.25, color="#c4c8cc"),
}
DEFAULT_MATERIAL = "wood"
# De inbyggda materialen. MATERIALS är det aktuella biblioteket: de inbyggda plus
# användarens egna (se library.py), och kan ändras medan programmet körs.
BUILTIN_MATERIALS = dict(MATERIALS)


def get_material(key: str | None) -> Material:
    """Materialet med nyckeln, eller standardmaterialet om det inte finns (t.ex. ett
    eget material från en annan dator)."""
    return MATERIALS.get(key) or MATERIALS.get(DEFAULT_MATERIAL) or \
        BUILTIN_MATERIALS[DEFAULT_MATERIAL]


def cutting_data(tool: Tool, material: Material, machine=None) -> dict:
    """Matning, varvtal och skärdjup för ett verktyg i ett material.

    Med en maskinprofil används maskinens maxvarv, och gränserna för matning
    och skärdjup skalas efter hur stark maskinen är.
    """
    d = max(tool.diameter, 0.1)
    rpm = material.rpm if machine is None else machine.max_rpm
    feed_factor = getattr(machine, "feed_factor", 1.0)
    depth_factor = getattr(machine, "depth_factor", 1.0)
    # Mindre fräsar tål mindre spånbelastning
    chip = material.chipload * min(1.0, (d / 3.175) ** 0.7)
    feed = chip * max(tool.flutes, 1) * rpm
    feed = max(30.0, min(feed, material.max_feed * feed_factor))
    stepdown = max(0.05, round(d * material.depth_factor * depth_factor, 2))
    if tool.type == VBIT:
        stepdown = min(stepdown, 0.5)
        feed = min(feed, material.max_feed * feed_factor * 0.8)
    stepover = 0.15 if tool.type == BALL else 0.4
    # En V-fräs har spets och tål att gå ner fortare än en planfräs
    pf = material.plunge_factor * (1.7 if tool.type == VBIT else 1.0)
    plunge = max(20.0, feed * pf)
    # Nedmatningen kan aldrig bli snabbare än Z-axelns maxfart (GRBL $112)
    z_max = getattr(machine, "rapid_z", None)
    if z_max:
        plunge = min(plunge, z_max * 0.9)
    return {
        "feed": round(feed / 10) * 10,
        "plunge": max(10, int(plunge // 10) * 10),
        "rpm": rpm,
        "stepdown": stepdown,
        "stepover": stepover,
    }
