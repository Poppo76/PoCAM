"""Verktygsbibliotek.

Verktygen sparas som JSON i användarens hemkatalog (~/.cnccam/tools.json),
så att samma bibliotek används i alla projekt.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path

from .fileio import backup_broken, write_text

# Verktygstyper
FLAT = "flat"      # Planfräs (rak ände)
BALL = "ball"      # Kulfräs
VBIT = "vbit"      # V-fräs / gravyrstift

TOOL_TYPE_NAMES = {FLAT: "Planfräs", BALL: "Kulfräs", VBIT: "V-fräs"}
TOOL_MATERIAL_NAMES = {"carbide": "Hårdmetall", "hss": "Snabbstål (HSS)"}


@dataclass
class Tool:
    name: str
    type: str = FLAT
    diameter: float = 3.175      # mm
    flutes: int = 2
    rpm: int = 10000             # varv/min
    feed: float = 400.0          # matning sidled, mm/min
    plunge: float = 100.0        # matning nedåt, mm/min
    stepdown: float = 0.5        # skärdjup per varv, mm
    stepover: float = 0.4        # sidsteg som andel av diametern (0.4 = 40 %)
    angle: float = 30.0          # spetsvinkel för V-fräs, grader
    tip: float = 0.1             # spetsdiameter för V-fräs, mm
    # Mått (0 = räkna ut ett rimligt värde)
    shank: float = 0.0           # skaftdiameter ovanför skäret, mm
    flute_length: float = 0.0    # skärlängd (hur högt skäret går), mm
    stickout: float = 0.0        # utstick: längd under spännhylsan, mm
    holder_d: float = 0.0        # chuckens/spännhylsmutterns diameter, mm (0 = ER11, 16 mm)
    holder_length: float = 0.0   # chuckens längd (höjd) ovanför utsticket, mm (0 = 14 mm)
    material: str = "carbide"    # carbide (hårdmetall) / hss
    number: int = 0              # verktygsnummer (T-nummer), 0 = inget
    notes: str = ""
    stepover_mm: float | None = None   # satt = sidsteget anges i mm i stället för procent
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    # ------------------------------------------------------------- mått
    def shank_d(self) -> float:
        return self.shank if self.shank > 0 else self.diameter

    def cone_height(self) -> float:
        """V-fräs: höjden på den koniska delen."""
        import math
        if self.type != VBIT:
            return 0.0
        return (self.diameter - self.tip) / 2 / max(math.tan(math.radians(max(self.angle, 1) / 2)), 1e-3)

    def flute_len(self) -> float:
        if self.flute_length > 0:
            return self.flute_length
        if self.type == VBIT:
            return round(self.cone_height(), 2)
        return round(min(max(3 * self.diameter, 3.0), 17.0), 1)

    def stickout_len(self) -> float:
        return self.stickout if self.stickout > 0 else round(self.flute_len() + 10, 1)

    def holder_dia(self) -> float:
        """Chuckens (spännhylsmutterns) diameter i mm."""
        return self.holder_d if self.holder_d > 0 else max(16.0, self.shank_d() * 2.8)

    def holder_len(self) -> float:
        """Chuckens längd (höjd) i mm, från utsticket och uppåt."""
        return self.holder_length if self.holder_length > 0 else 14.0

    @property
    def radius(self) -> float:
        return self.diameter / 2.0

    def cutting_diameter(self) -> float:
        """Diameter som används vid offset-beräkning.

        För V-fräs räknar vi med spetsen, eftersom den mest används för gravyr.
        """
        return self.tip if self.type == VBIT else self.diameter

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "Tool":
        known = {f for f in Tool.__dataclass_fields__}
        return Tool(**{k: v for k, v in d.items() if k in known})


def holder_radius(tool: Tool) -> float:
    """Chuckens (spännhylsmutterns) radie i mm. En 3018 har ER11: mutter ca 16 mm.
    Ställs in per verktyg (``holder_d``). Samma mått som simuleringen ritar."""
    if hasattr(tool, "holder_dia"):
        return tool.holder_dia() / 2
    return max(8.0, tool.shank_d() * 1.4)


def reach(tool: Tool) -> float:
    """Hur djupt fräsen kan gå utan att skaftet (eller hylsan) kommer ner i
    materialet: skärlängden, men aldrig mer än utsticket minus 1 mm."""
    return min(tool.flute_len(), tool.stickout_len() - 1.0)


def reaching_tool(tools, preferred: Tool | None, depth: float, types=(FLAT,)) -> Tool | None:
    """Fräsen som ska göra ett snitt till ``depth`` mm. ``preferred`` om den
    når; annars den minsta (sedan kortaste) fräsen av rätt typ som når hela
    djupet; finns ingen, ``preferred``. (Guiden tog förr samma fräs till
    allt, och en 2 mm-fräs med 8 mm skär fick skära ut 10 mm material: skaftet
    gned mot delens kant.)"""
    if preferred is not None and reach(preferred) >= depth - 1e-6:
        return preferred
    ok = [t for t in tools if t.type in types and reach(t) >= depth - 1e-6]
    if not ok:
        return preferred
    return min(ok, key=lambda t: (t.diameter, t.flute_len()))


def default_tools() -> list[Tool]:
    """Typiska fräsar som följer med en 3018 eller är vanliga att köpa till."""
    return [
        Tool("Planfräs 3.175 mm 2-skär", FLAT, 3.175, 2, 10000, 400, 100, 0.5, 0.4,
             shank=3.175, flute_length=12, stickout=20, id="flat3175"),
        Tool("Planfräs 2.0 mm 2-skär", FLAT, 2.0, 2, 10000, 300, 80, 0.3, 0.4,
             shank=3.175, flute_length=8, stickout=18, id="flat2"),
        Tool("Planfräs 1.0 mm 2-skär", FLAT, 1.0, 2, 10000, 200, 60, 0.2, 0.4,
             shank=3.175, flute_length=4, stickout=16, id="flat1"),
        Tool("Kulfräs 3.175 mm", BALL, 3.175, 2, 10000, 400, 100, 0.5, 0.15,
             shank=3.175, flute_length=12, stickout=20, id="ball3175"),
        Tool("V-fräs 30° 0.1 mm", VBIT, 3.175, 1, 10000, 300, 80, 0.2, 0.2, 30, 0.1,
             shank=3.175, stickout=18, id="vbit30"),
        Tool("V-fräs 60° 0.2 mm", VBIT, 6.0, 2, 10000, 400, 100, 0.5, 0.2, 60, 0.2,
             shank=6.0, stickout=18, id="vbit60"),
        Tool("V-fräs 90° 0.2 mm", VBIT, 6.0, 2, 10000, 400, 100, 0.5, 0.2, 90, 0.2,
             shank=6.0, stickout=18, id="vbit90"),
    ]


def library_path() -> Path:
    return Path.home() / ".cnccam" / "tools.json"


class ToolLibrary:
    def __init__(self, path: Path | None = None):
        self.path = path or library_path()
        self.tools: list[Tool] = []
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.tools = [Tool.from_dict(t) for t in data.get("tools", [])]
                # Äldre bibliotek saknar mått: hämta dem från standardverktyget
                defaults = {t.id: t for t in default_tools()}
                for t in self.tools:
                    d = defaults.get(t.id)
                    if d is not None:
                        for f in ("shank", "flute_length", "stickout"):
                            if getattr(t, f) <= 0:
                                setattr(t, f, getattr(d, f))
                # Lägg till nya standardverktyg från senare versioner (men inte sådana
                # som användaren redan sett och tagit bort)
                seen = set(data.get("seen_defaults", [t.id for t in self.tools]))
                ids = {t.id for t in self.tools}
                added = [t for t in default_tools() if t.id not in ids and t.id not in seen]
                if added:
                    self.tools.extend(added)
                    self.save()
                return
            except (OSError, ValueError, TypeError, AttributeError):
                # Trasig fil: börja om med standardverktygen, men spara en kopia
                # (tools.json.bak) så att de egna verktygen går att rädda
                backup_broken(self.path)
        self.tools = default_tools()
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"tools": [t.to_dict() for t in self.tools],
                "seen_defaults": [t.id for t in default_tools()]}
        write_text(self.path, json.dumps(data, indent=2, ensure_ascii=False))

    def get(self, tool_id: str) -> Tool | None:
        return next((t for t in self.tools if t.id == tool_id), None)

    def add(self, tool: Tool) -> None:
        self.tools.append(tool)
        self.save()

    def remove(self, tool_id: str) -> None:
        self.tools = [t for t in self.tools if t.id != tool_id]
        self.save()
