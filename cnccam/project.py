"""Projektdata: material, maskininställningar och bearbetningar.

Ett projekt sparas som en .cncp-fil (JSON). Ritningen sparas som en
sökväg, så originalfilen måste finnas kvar.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path

from .fileio import write_text
from .model3d import ModelPlacement

PROFILE = "profile"
POCKET = "pocket"
DRILL = "drill"
ROUGH3D = "rough3d"
FINISH3D = "finish3d"
VCARVE = "vcarve"
CHAMFER = "chamfer"
ISOLATE = "isolate"
CLEAR_COPPER = "clearcopper"
OP_NAMES = {PROFILE: "Profil", POCKET: "Ficka", DRILL: "Borrning",
            ROUGH3D: "3D grovfräsning", FINISH3D: "3D finfräsning",
            VCARVE: "V-carve", CHAMFER: "Fasning", ISOLATE: "Isolering",
            CLEAR_COPPER: "Rensa koppar"}
DIRECTION_NAMES = {"x": "Längs X", "y": "Längs Y", "xy": "Korsvis (X och sedan Y)",
                   "xw": "Linjer + höjdkurvor på branta väggar (bäst)",
                   "xs": "Jämn yta: linjer, korsvis på sluttningar och höjdkurvor på branta väggar",
                   "w": "Bara höjdkurvor (waterline)",
                   "p": "Penselbana: bara inre hörn och dalar (efter en finfräsning)"}
OPS_3D = (ROUGH3D, FINISH3D)

OUTSIDE = "outside"
INSIDE = "inside"
ON = "on"
SIDE_NAMES = {OUTSIDE: "Utsida", INSIDE: "Insida", ON: "På linjen (gravyr)"}


ORIGIN_XY_NAMES = {
    "bl": "Nedre vänstra hörnet",
    "tl": "Övre vänstra hörnet",
    "br": "Nedre högra hörnet",
    "tr": "Övre högra hörnet",
    "l": "Mitt på vänstra kanten",
    "r": "Mitt på högra kanten",
    "b": "Mitt på nedre (främre) kanten",
    "t": "Mitt på övre (bakre) kanten",
    "c": "Mitten",
}
# Nollpunkten som andel av bredd/djup: (0, 0) = nedre vänstra, (1, 1) = övre högra
ORIGIN_XY_FRAC = {
    "bl": (0.0, 0.0), "b": (0.5, 0.0), "br": (1.0, 0.0),
    "l": (0.0, 0.5), "c": (0.5, 0.5), "r": (1.0, 0.5),
    "tl": (0.0, 1.0), "t": (0.5, 1.0), "tr": (1.0, 1.0),
}
ORIGIN_Z_NAMES = {
    "top": "Materialets ovansida",
    "bottom": "Materialets undersida (offerskivan)",
}


@dataclass
class Stock:
    """Materialet.

    Internt räknar programmet alltid med nedre vänstra hörnet som (0, 0) och
    ovansidan som Z = 0. Nollpunkten (origin_xy/origin_z) är den punkt du
    nollställer maskinen på; G-koden flyttas dit när den skrivs.
    """
    width: float = 100.0      # X, mm
    height: float = 80.0      # Y, mm
    thickness: float = 6.0    # Z, mm
    origin_xy: str = "bl"     # se ORIGIN_XY_NAMES
    origin_z: str = "top"     # se ORIGIN_Z_NAMES
    # Förskjutning från den valda punkten, mm (t.ex. 10 mm in från hörnet när
    # hörnet är skadat eller sitter under ett spännjärn)
    origin_dx: float = 0.0
    origin_dy: float = 0.0

    def origin(self) -> tuple[float, float, float]:
        """Nollpunkten i programmets interna koordinater."""
        fx, fy = ORIGIN_XY_FRAC.get(self.origin_xy, (0.0, 0.0))
        oz = -self.thickness if self.origin_z == "bottom" else 0.0
        return (fx * self.width + self.origin_dx, fy * self.height + self.origin_dy, oz)

    def origin_xy_text(self) -> str:
        t = f"X0 Y0 = {ORIGIN_XY_NAMES.get(self.origin_xy, '?').lower()}"
        if self.origin_dx or self.origin_dy:
            f = lambda v: f"{v:+.2f}".rstrip("0").rstrip(".")
            t += f" (förskjuten X{f(self.origin_dx)} Y{f(self.origin_dy)} mm)"
        return t

    def origin_z_text(self) -> str:
        return f"Z0 = {ORIGIN_Z_NAMES.get(self.origin_z, '?').lower()}"

    def origin_text(self) -> str:
        return f"{self.origin_xy_text()}, {self.origin_z_text()}"


@dataclass
class Machine:
    """Inställningar för en typisk 3018 med GRBL 1.1."""
    name: str = "Vanlig 3018 (775-motor, ca 10 000 varv)"
    profile: str = "generic"
    work_x: float = 300.0
    work_y: float = 180.0
    work_z: float = 45.0
    safe_z: float = 5.0          # höjd för snabbförflyttning ovanför materialet
    clearance: float = 1.0       # liten höjd ovanför redan fräst yta
    hop_z: float = 2.0           # lyfthöjd mellan former inom materialet (kortare lyft)
    accel: float = 500.0         # acceleration X mm/s² (GRBL $120), för tidsberäkning
    accel_y: float = 500.0       # GRBL $121
    accel_z: float = 100.0       # GRBL $122
    # Verktygsbyte: "files" = en fil per verktyg, "probe" = en fil med paus och
    # Z-probe (touch plate), "m6" = en fil med T/M6 för sändare som hanterar det
    toolchange: str = "files"
    change_x: float = 0.0        # var verktygsbytet/proben görs, i materialets koordinater
    change_y: float = 0.0        # (0, 0 = nedre vänstra hörnet)
    probe_plate: float = 15.0    # tjocklek på touch plate, mm
    probe_feed: float = 80.0     # mm/min, första (snabba) sökningen
    # Andra, långsamma sökningen. GRBL bromsar in efter kontakten och G10 L20
    # nollställer där maskinen STANNADE, inte där kontakten kom. Vid 80 mm/min
    # är det 0,01-0,02 mm för djupt; vid 15 mm/min under 0,001 mm.
    probe_feed_slow: float = 15.0
    probe_depth: float = 40.0    # hur långt ner proben söker, mm
    rapid_rate: float = 1000.0   # GRBL $110, maxfart X, mm/min
    rapid_y: float = 1000.0      # GRBL $111, maxfart Y
    rapid_z: float = 500.0       # GRBL $112, maxfart Z (begränsar även nedmatningen)
    max_rpm: int = 10000         # spindelns maxvarv
    s_max: int = 1000            # GRBL $30: S-värde som betyder fullt varv
    spinup_seconds: float = 2.0  # väntetid efter M3 innan fräsning
    feed_factor: float = 1.0     # hur mycket snabbare än en vanlig 3018 maskinen tål
    depth_factor: float = 1.0    # hur mycket djupare skär maskinen tål
    # Glapp (backlash) i X och Y, mm. GRBL 1.1 kan inte kompensera själv; med ett
    # värde här lägger G-koden till en liten extra rörelse när axeln byter riktning.
    backlash_x: float = 0.0
    backlash_y: float = 0.0
    # Matning efter ingrepp (se feedadapt.py): höj vid litet sidsteg, sänk i fullt spår
    feed_adapt: bool = True
    feed_boost: float = 1.5      # högst så här många gånger F vid litet sidsteg
    slot_feed: float = 0.8       # andel av F när fräsen går i fullt spår

    def probe_lines(self, compact: bool = False) -> list[str]:
        """Sök Z nedåt i två steg: snabbt tills kontakt, 1 mm upp, sedan långsamt.
        Slutar i G90. Nollställ (G10 L20) direkt efter."""
        def f(v):
            s = f"{v:.3f}".rstrip("0").rstrip(".")
            return "0" if s in ("-0", "") else s
        sp = "" if compact else " "
        slow = min(max(self.probe_feed_slow, 1.0), self.probe_feed)
        return [f"G91{sp}G38.2{sp}Z-{f(self.probe_depth)}{sp}F{f(self.probe_feed)}",
                f"G0{sp}Z1",
                f"G38.2{sp}Z-2{sp}F{f(slow)}",
                "G90"]

    def limits(self):
        """(maxfart X/Y/Z i mm/min, acceleration X/Y/Z i mm/s²) som GRBL $110-$122."""
        return ((self.rapid_rate, self.rapid_y, self.rapid_z),
                (self.accel, self.accel_y, self.accel_z))


def _known(cls, d: dict | None):
    """Skapa ``cls`` av fälten den känner till (en projektfil från en nyare
    version kan ha fler, och den ska ändå gå att öppna)."""
    names = cls.__dataclass_fields__
    return cls(**{k: v for k, v in (d or {}).items() if k in names})


def machine_profiles() -> dict[str, Machine]:
    """Alla maskinprofiler: de inbyggda plus användarens egna (library.py)."""
    out = builtin_machine_profiles()
    try:
        from .library import user_machines
        out.update(user_machines())
    except Exception:
        pass
    return out


def builtin_machine_profiles() -> dict[str, Machine]:
    """Färdiga maskinprofiler. Välj under Material > Maskin."""
    return {
        "generic": Machine(),
        "lunyee_ultra": Machine(
            name="LUNYEE 3018 Pro Ultra (500 W, 12 000 varv)", profile="lunyee_ultra",
            work_x=300, work_y=180, work_z=80,
            # Fabriksinställningar ($$) från en LUNYEE 3018 Pro Ultra
            rapid_rate=5000, rapid_y=2000, rapid_z=300,
            accel=200, accel_y=200, accel_z=50,
            max_rpm=12000,
            s_max=12000,          # S-värdet = varvtal. Fungerar även om $30=1000 (GRBL
                                  # begränsar då S till max = fullt varv)
            feed_factor=1.5,      # stark 500 W-spindel och linjärskena på X
            depth_factor=1.3,
        ),
    }


DEFAULT_MACHINE = "lunyee_ultra"

TOOLCHANGE_NAMES = {
    "files": "En fil per verktyg (säkrast med GRBL)",
    "probe": "En fil: paus + Z-probe (touch plate)",
    "m6": "En fil med T/M6 (sändaren sköter bytet: UGS, bCNC, gSender)",
}


@dataclass
class Operation:
    kind: str
    tool_id: str
    name: str = ""
    shape_ids: list[int] = field(default_factory=list)
    depth: float = 1.0           # totalt djup, mm (positivt tal)
    start_depth: float = 0.0     # börja så här långt ner, mm
    stepdown: float | None = None   # None = verktygets värde
    feed: float | None = None       # None = verktygets värde
    plunge: float | None = None     # None = verktygets värde
    rpm: int | None = None          # None = verktygets värde
    # Profil
    side: str = OUTSIDE
    climb: bool = True           # medfräsning (rekommenderas för 3018)
    tabs: int = 0                # antal hållflikar
    tab_width: float = 4.0
    tab_height: float = 1.0
    # Flikavstånd (2.5): >0 = minst en flik per så här många mm längs varje kontur
    # (stora delar får fler flikar, små minst ``tabs``). 0 = bara antalet.
    tab_spacing: float = 0.0
    # Egna lägen för hållflikarna (x, y), dragna i ritningen. Tom = jämnt fördelade.
    tab_positions: list = field(default_factory=list)
    allowance: float = 0.0       # lämna material att finfräsa, mm
    # Ficka
    stepover: float | None = None   # andel av diametern, None = verktygets värde
    # Borrning
    peck: float = 1.0            # stegborrning, mm per hack (0 = utan)
    # Nedgång: rampa längs banan i stället för att borra rakt ner (skonsamt för fräsen)
    ramp: bool = True
    ramp_angle: float = 3.0      # grader
    # Restmaterial (ficka): fräs bara det som ett större verktyg inte kom åt
    rest_diameter: float = 0.0   # diameter på det större verktyget (0 = av)
    # Ficka: "offset" = ringar inifrån och ut, "adaptive" = jämn belastning (grovfräsning)
    strategy: str = "offset"
    # Tvåsidig fräsning: 1 = ovansidan, 2 = undersidan (efter att materialet vänts)
    face: int = 1
    # Fasning
    chamfer_width: float = 1.0   # fasens bredd i ovankant, mm
    # 3D finfräsning
    direction: str = "x"         # "x", "y" eller "xy"
    boundary: str = "model"      # 3D: "model" = bara runt modellen, "stock" = hela materialet
    adapt_feed: bool = True      # matning efter ingrepp (planfräs), se feedadapt.py
    # Isolering (kretskort): så många varv runt kopparen, sidsteg = stepover
    passes: int = 2
    # Sidsteg i mm. Satt (inte None) = användaren valde mm, och då gäller det här
    # värdet oavsett fräsens diameter. stepover hålls ändå uppdaterad som andel.
    stepover_mm: float | None = None
    # Ficka: fräs ut över materialets kanter där fickan når kanten (planing ner
    # till en nivå, t.ex. efter klick på en plan yta i 3D-modellen)
    overhang: bool = False
    # Profil: mjuk in- och utkörning i en kvartsbåge (inget märke där fräsen går ner)
    lead_in: bool = False
    lead_radius: float = 0.0     # bågens radie, mm (0 = automatiskt: halva fräsens diameter)
    # Ficka och profil: hörnfrigång i innerhörn, "off", "dogbone" eller "tbone"
    corner_relief: str = "off"
    # Fräs ner material utanför delen som spännhylsan (colleten) annars slår i, se holderclear
    holder_clear: bool = True
    enabled: bool = True
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def display_name(self) -> str:
        return self.name or OP_NAMES.get(self.kind, self.kind)

    def stepover_distance(self, tool, ref: float, default: float | None = None) -> float:
        """Sidsteget i mm. ``ref`` är diametern som procenten räknas på."""
        if self.stepover_mm:
            return float(self.stepover_mm)
        if self.stepover:
            return self.stepover * ref
        if default is None and getattr(tool, "stepover_mm", None):
            return float(tool.stepover_mm)
        return (default if default is not None else tool.stepover) * ref

    @staticmethod
    def from_dict(d: dict) -> "Operation":
        known = set(Operation.__dataclass_fields__)
        return Operation(**{k: v for k, v in d.items() if k in known})


@dataclass
class Project:
    stock: Stock = field(default_factory=Stock)
    machine: Machine = field(default_factory=lambda: machine_profiles()[DEFAULT_MACHINE])
    drawing_path: str = ""
    drawing_offset: tuple[float, float] = (0.0, 0.0)   # förflyttning av ritningen
    drawing_rotation: float = 0.0   # vridning av ritningen runt sin mitt, grader moturs
    model_path: str = ""                                # 3D-modell (STL)
    model_placement: ModelPlacement = field(default_factory=ModelPlacement)
    material: str = "wood"                              # se materials.MATERIALS
    texts: list[dict] = field(default_factory=list)     # texter: text, font, height, x, y, bold
    operations: list[Operation] = field(default_factory=list)
    # Tvåsidig fräsning: materialet vänds över styrstift i styrhål
    two_sided: bool = False
    flip_axis: str = "y"       # "y" = vänd höger-vänster (runt Y-axeln), "x" = vänd upp-ner
    dowel_d: float = 6.0       # styrhålens diameter (stiftens diameter), mm
    dowel_margin: float = 6.0  # styrhålens mitt från materialets kant, mm
    dowel_extra: float = 4.0   # så här djupt ner i offerskivan, mm
    probe_map: dict | None = None   # höjdkarta från sond, se probe.py
    probe_apply: bool = True
    # Spännjärn (hinder): {"x", "y", "w", "h", "z"} i materialets koordinater
    # (nedre vänstra hörnet = 0, 0). "z" = höjd över materialets ovansida, mm.
    clamps: list = field(default_factory=list)
    clamp_margin: float = 3.0       # avstånd i sidled (XY) som banorna håller, mm
    clamp_z_margin: float = 3.0     # avstånd ovanför spännjärnen vid förflyttningar, mm
    # Kontroll före körning (2.5): var nollpunkten (X0 Y0) ligger på maskinen,
    # [X, Y] mm från maskinens främre vänstra ändläge. None = okänt.
    origin_on_machine: list | None = None

    def probe_reference(self) -> tuple[float, float] | None:
        """Höjdkartans första punkt (där Z nollställdes när kartan mättes), i
        programmets koordinater. None om ingen höjdkarta används.

        Z måste mätas om just där efter ett fräsbyte: höjdkartan räknar alla
        höjder från den punkten. Mäts Z någon annanstans blir djupet fel med
        så mycket som ytan skiljer mellan punkterna."""
        pm = self.probe_map
        if not pm or pm.get("z") is None or not self.probe_apply:
            return None
        return (float(pm["x0"]), float(pm["y0"]))
    # Kretskort från Gerber: {"files": {roll: [sökvägar]}, "sides": ..., "margin": ...}.
    # Ritningen byggs om från filerna när projektet öppnas (pcb.drawing_for_project).
    pcb: dict | None = None
    # Många delar tätt (2.9): var filens former och kopiorna ligger, se
    # nesting.apply_layout. None = ritningen ligger som i filen.
    nest: dict | None = None

    def to_json(self) -> str:
        d = asdict(self)
        return json.dumps(d, indent=2, ensure_ascii=False)

    def save(self, path: str | Path) -> None:
        write_text(path, self.to_json())

    @staticmethod
    def load(path: str | Path) -> "Project":
        return Project.from_json(Path(path).read_text(encoding="utf-8"))

    @staticmethod
    def from_json(text: str) -> "Project":
        d = json.loads(text)
        p = Project()
        p.stock = _known(Stock, d.get("stock"))
        p.machine = _known(Machine, d.get("machine"))
        # Äldre projekt skrev S1000 för fullt varv på LUNYEE. Med $30=12000 (eller 10000)
        # gav det bara ca 8 % varvtal. S = varvtal fungerar för alla $30-värden.
        if p.machine.profile == "lunyee_ultra" and p.machine.s_max == 1000:
            p.machine.s_max = p.machine.max_rpm
        # Äldre projekt saknar fart och acceleration per axel: ta dem från profilen
        prof = machine_profiles().get(p.machine.profile)
        if prof is not None and "rapid_z" not in d.get("machine", {}):
            for k in ("rapid_rate", "rapid_y", "rapid_z", "accel", "accel_y", "accel_z"):
                setattr(p.machine, k, getattr(prof, k))
        p.drawing_path = d.get("drawing_path", "")
        p.drawing_offset = tuple(d.get("drawing_offset", (0.0, 0.0)))
        p.model_path = d.get("model_path", "")
        p.model_placement = _known(ModelPlacement, d.get("model_placement"))
        p.material = d.get("material", "wood")
        p.texts = d.get("texts", [])
        p.operations = [Operation.from_dict(o) for o in d.get("operations", [])]
        for k in ("two_sided", "flip_axis", "dowel_d", "dowel_margin", "dowel_extra",
                  "probe_map", "probe_apply", "pcb", "drawing_rotation",
                  "clamps", "clamp_margin", "clamp_z_margin", "origin_on_machine", "nest"):
            if k in d:
                setattr(p, k, d[k])
        # Tvåsidig och Runt om kan inte vara på samtidigt (äldre projekt kunde det)
        if p.two_sided and getattr(p.model_placement, "rotary", False):
            p.two_sided = False
        return p
