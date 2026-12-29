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
    # Smart matning (2.5). Lägsta varvtal som andel av maskinens maxvarv. Material som
    # smälter (plast) eller kladdar (aluminium) vill ha en riktig spåna: när en 3018
    # inte kan mata fort nog sänks varvtalet ner hit i stället för att spånan blir
    # för tunn och fräsen gnider. 1.0 = varvtalet sänks aldrig (trä, skum).
    min_rpm_frac: float = 1.0
    # Bästa antal skär (0 = spelar ingen roll). Ett skär ger stora spånor och bra
    # spånutkast i plast och aluminium.
    best_flutes: int = 0
    # Kort råd som visas i materialguiden
    tips: str = ""


MATERIALS = {
    "wood": Material("wood", "Trä / MDF", "Furu, björk, MDF och liknande", 0.035, 0.3, 900, 0.4,
                     color="#d9b98a",
                     tips="Fullt varv. MDF dammar mycket: använd dammsugare."),
    "hardwood": Material("hardwood", "Hårt trä", "Ek, bok, ask, valnöt", 0.025, 0.2, 700, 0.3,
                         color="#b58652",
                         tips="Lite mindre skärdjup än furu. Brända kanter: höj matningen."),
    "plywood": Material("plywood", "Plywood", "Limmat trä i skikt", 0.03, 0.25, 800, 0.35,
                        color="#e2c79a",
                        tips="Limmet sliter på fräsen. Nedfräs (down-cut) ger rena kanter upptill."),
    "plastic": Material("plastic", "Plast / akryl", "Akryl (plexiglas), PVC, POM", 0.03, 0.2, 700, 0.35,
                        color="#b9d8ea", min_rpm_frac=0.6, best_flutes=1,
                        tips="Smälter om spånan blir för tunn: varvtalet sänks då automatiskt. "
                             "Ett skär är bäst. Blås bort spånorna."),
    "hdpe": Material("hdpe", "Mjuk plast", "HDPE, PE, PP (skärbrädor, lådor)", 0.05, 0.3, 1000, 0.4,
                     color="#eef3f6", min_rpm_frac=0.5, best_flutes=1,
                     tips="Seg och smälter lätt: stora spånor, ett skär och lägre varv."),
    "foam": Material("foam", "Cellplast / skum", "Frigolit, modellskum", 0.08, 0.8, 1500, 0.5,
                     color="#f0eee6", tips="Fort och djupt går bra."),
    "pcb": Material("pcb", "Kretskort (PCB)", "Kopparlaminat för elektronik", 0.015, 0.05, 400, 0.3,
                    color="#c98b4a",
                    tips="Glasfiberdamm är skadligt: dammsug och andas inte in det."),
    "aluminium": Material("aluminium", "Aluminium", "Mjuk aluminium – kör försiktigt!", 0.008, 0.05,
                          300, 0.25, color="#c4c8cc", min_rpm_frac=0.7, best_flutes=1,
                          tips="Ett skär, små skärdjup och lite sprit eller WD-40 som kylning. "
                               "Spänn fast ordentligt."),
    "brass": Material("brass", "Mässing", "Mässing och brons (gravyr, små detaljer)", 0.008, 0.04,
                      250, 0.2, color="#d4b45a", min_rpm_frac=0.7,
                      tips="Små skärdjup. Mässing kladdar inte som aluminium, så 2 skär går bra."),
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

    Smart matning (2.5): en 3018 kan sällan mata så fort som full spånbelastning vid
    fullt varv kräver. Då blir spånan för tunn, och i plast och aluminium gnider
    fräsen i stället för att skära (smälter, kladdar, blir varm). För sådana material
    (``min_rpm_frac`` < 1) sänks varvtalet så att spånan blir rätt, ner till
    materialets lägsta varvtal. Svaret har också ``notes``: korta råd för fräsen.
    """
    d = max(tool.diameter, 0.1)
    max_rpm = material.rpm if machine is None else machine.max_rpm
    feed_factor = getattr(machine, "feed_factor", 1.0)
    depth_factor = getattr(machine, "depth_factor", 1.0)
    flutes = max(tool.flutes, 1)
    # Mindre fräsar tål mindre spånbelastning
    chip = material.chipload * min(1.0, (d / 3.175) ** 0.7)
    max_feed = material.max_feed * feed_factor
    if tool.type == VBIT:
        max_feed *= 0.8
    rpm = max_rpm
    want = chip * flutes * rpm
    notes = []
    if want > max_feed and material.min_rpm_frac < 1.0:
        low = max_rpm * material.min_rpm_frac
        rpm = max(low, max_feed / (chip * flutes))
        rpm = int(round(rpm / 100.0) * 100)
        notes.append(f"Varvtalet sänks till {rpm} varv/min så att spånan blir "
                     f"{chip:.3f} mm (annars gnider fräsen).")
    feed = chip * flutes * rpm
    feed = max(30.0, min(feed, max_feed))
    stepdown = max(0.05, round(d * material.depth_factor * depth_factor, 2))
    if tool.type == VBIT:
        stepdown = min(stepdown, 0.5)
    stepover = 0.15 if tool.type == BALL else 0.4
    # En V-fräs har spets och tål att gå ner fortare än en planfräs
    pf = material.plunge_factor * (1.7 if tool.type == VBIT else 1.0)
    plunge = max(20.0, feed * pf)
    # Nedmatningen kan aldrig bli snabbare än Z-axelns maxfart (GRBL $112)
    z_max = getattr(machine, "rapid_z", None)
    if z_max:
        plunge = min(plunge, z_max * 0.9)
    real_chip = feed / (flutes * max(rpm, 1))
    if real_chip < chip * 0.5 and material.min_rpm_frac < 1.0:
        notes.append(f"Spånan blir bara {real_chip:.3f} mm. Sänk varvtalet om "
                     "spindeln klarar det, eller använd en fräs med färre skär.")
    if material.best_flutes and flutes > material.best_flutes and tool.type != VBIT:
        notes.append(f"{material.name}: en fräs med {material.best_flutes} skär "
                     f"ger bättre spånutkast än {flutes} skär.")
    return {
        "feed": round(feed / 10) * 10,
        "plunge": max(10, int(plunge // 10) * 10),
        "rpm": int(rpm),
        "stepdown": stepdown,
        "stepover": stepover,
        "chipload": round(real_chip, 4),
        "notes": notes,
    }


def material_guide(tools, material: Material, machine=None) -> list[dict]:
    """Skärdata för alla verktyg i ett material (materialguiden): en rad per
    verktyg med namn, matning, nedmatning, varvtal, skärdjup, sidsteg och råd."""
    rows = []
    for t in tools:
        data = cutting_data(t, material, machine)
        rows.append(dict(data, tool=t))
    return rows
