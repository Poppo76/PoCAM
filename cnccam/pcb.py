"""Kretskort från Gerber: koppar, borrhål och kontur blir former och bearbetningar.

1. ``find_files`` letar upp lagren i en mapp (KiCad, Eagle, EasyEDA m.fl.).
2. ``load_board`` läser dem (gerber.py).
3. ``make_project`` lägger kortet på materialet och skapar bearbetningarna:
   isolering av ovansidan, borrning per hålstorlek, isolering av undersidan
   (sida 2, speglad när kortet vänts) och utskärning med flikar.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from shapely.geometry import LineString, Polygon
from shapely.ops import linemerge, polygonize, unary_union

from .gerber import Drill, GerberLayer, polygons, read_excellon, read_gerber
from .geometry import Drawing, Shape

TOP, BOTTOM, OUTLINE, DRILL = "top", "bottom", "outline", "drill"
ROLE_NAMES = {TOP: "Koppar ovansida", BOTTOM: "Koppar undersida", OUTLINE: "Kontur",
              DRILL: "Borrhål"}
LAYER_TOP = "Koppar ovansida"
LAYER_BOTTOM = "Koppar undersida"
LAYER_OUTLINE = "Kontur"

GERBER_EXT = (".gbr", ".gtl", ".gbl", ".gm1", ".gko", ".gml", ".gbo", ".gto", ".gbs", ".gts",
              ".gtp", ".gbp", ".ger", ".pho", ".art", ".cmp", ".sol", ".gm3")
DRILL_EXT = (".drl", ".xln", ".exc", ".drd", ".txt", ".tap", ".nc")


def is_gerber_path(p: str | Path) -> bool:
    return Path(p).suffix.lower() in GERBER_EXT + (".drl", ".xln", ".exc", ".drd")


def _sniff(path: Path) -> str:
    try:
        head = path.read_text(encoding="latin-1", errors="replace")[:4000]
    except OSError:
        return ""
    return head


def classify(path: str | Path) -> str | None:
    """Vilket lager en fil är: top, bottom, outline, drill eller None (annat)."""
    p = Path(path)
    name = p.name.lower()
    ext = p.suffix.lower()
    head = _sniff(p)
    m = re.search(r"%TF\.FileFunction,([^*%]*)", head)
    if m:
        f = m.group(1).lower()
        if f.startswith("copper"):
            return TOP if ",top" in f else BOTTOM if ",bot" in f else None
        if f.startswith("profile"):
            return OUTLINE
        if "plated" in f or "drill" in f:
            return DRILL
        return None
    if "M48" in head[:400] or (ext in DRILL_EXT and re.search(r"^T\d+C", head, re.M)):
        return DRILL
    if ext in (".gtl", ".cmp") or re.search(r"(f[._-]cu|top[._-]?(layer|copper)|copper[._-]?top)", name):
        return TOP
    if ext in (".gbl", ".sol") or re.search(r"(b[._-]cu|bottom[._-]?(layer|copper)|copper[._-]?bot)", name):
        return BOTTOM
    if ext in (".gm1", ".gko", ".gml") or re.search(r"(edge[._-]?cuts|outline|profile|board)", name):
        return OUTLINE
    return None


def find_files(path: str | Path) -> dict[str, list[Path]]:
    """Alla lager i samma mapp som ``path`` (eller i mappen ``path``)."""
    p = Path(path)
    folder = p if p.is_dir() else p.parent
    out: dict[str, list[Path]] = {}
    for f in sorted(folder.iterdir()):
        if not f.is_file() or f.suffix.lower() not in GERBER_EXT + DRILL_EXT:
            continue
        role = classify(f)
        if role:
            out.setdefault(role, []).append(f)
    return out


@dataclass
class Board:
    top: object = None              # Shapely-geometri för kopparen
    bottom: object = None
    outline: Polygon | None = None  # kortets form (med eventuella urtag som hål)
    drill: Drill = field(default_factory=Drill)
    warnings: list[str] = field(default_factory=list)
    files: dict = field(default_factory=dict)   # roll -> filer som kortet lästes från

    def bounds(self):
        if self.outline is not None:
            return self.outline.bounds
        gs = [g for g in (self.top, self.bottom) if g is not None and not g.is_empty]
        if not gs:
            return (0.0, 0.0, 0.0, 0.0)
        return unary_union(gs).bounds


def outline_from_strokes(layer: GerberLayer) -> Polygon | None:
    """Kortets kontur från linjerna i Edge.Cuts (mittlinjen på linjerna)."""
    lines = [ln for ln, _ in layer.strokes]
    if not lines:
        polys = polygons(layer.geometry)
        if not polys:
            return None
        # Bara fyllda ytor (t.ex. en region): ta den största
        return max(polys, key=lambda q: q.area)
    # Knyt ihop ändar som nästan möts (avrundning i filen)
    snapped = []
    for ln in lines:
        c = np.round(np.asarray(ln.coords), 3)
        snapped.append(LineString(c))
    faces = list(polygonize(linemerge(unary_union(snapped))))
    if not faces:
        return None
    outer = max(faces, key=lambda q: q.area)
    holes = [f for f in faces if f is not outer and outer.contains(f.representative_point())
             and not any(g is not f and g is not outer and g.contains(f.representative_point())
                         for g in faces)]
    shape = Polygon(outer.exterior.coords, [h.exterior.coords for h in holes])
    return shape if shape.is_valid else shape.buffer(0)


def load_board(files: dict[str, list[Path]]) -> Board:
    b = Board(files={r: list(fs) for r, fs in files.items()})
    if files.get(TOP):
        L = read_gerber(files[TOP][0])
        b.top = L.geometry
        b.warnings += [f"Ovansida: {w}" for w in L.warnings]
    if files.get(BOTTOM):
        L = read_gerber(files[BOTTOM][0])
        b.bottom = L.geometry
        b.warnings += [f"Undersida: {w}" for w in L.warnings]
    if files.get(OUTLINE):
        L = read_gerber(files[OUTLINE][0], keep_strokes=True)
        b.outline = outline_from_strokes(L)
        if b.outline is None:
            b.warnings.append("Konturen (Edge.Cuts) är inte sluten: kortet skärs inte ut.")
    for f in files.get(DRILL, []):
        d = read_excellon(f)
        b.drill.holes += d.holes
        b.drill.slots += d.slots
        b.drill.warnings += d.warnings
    if b.outline is None:
        x0, y0, x1, y1 = b.bounds()
        if x1 > x0:
            b.outline = Polygon([(x0 - 1, y0 - 1), (x1 + 1, y0 - 1), (x1 + 1, y1 + 1),
                                 (x0 - 1, y1 + 1)])
            b.warnings.append("Ingen kontur hittades: kortet skärs ut som en rektangel "
                              "1 mm utanför kopparen.")
    return b


# ---------------------------------------------------------------- former

def _poly_shapes(geom, layer: str, group0: int) -> tuple[list[Shape], int]:
    out = []
    g = group0
    for p in polygons(geom):
        out.append(Shape(np.asarray(p.exterior.coords), True, layer=layer, group=g))
        for h in p.interiors:
            out.append(Shape(np.asarray(h.coords), True, layer=layer, group=g))
        g += 1
    return out, g


def _circle_shape(x, y, d, layer):
    n = max(16, int(d * 12))
    a = np.linspace(0, 2 * math.pi, n + 1)
    pts = np.column_stack([x + d / 2 * np.cos(a), y + d / 2 * np.sin(a)])
    return Shape(pts, True, circle=(x, y, d / 2), layer=layer)


def hole_layer(d: float) -> str:
    return f"Hål {d:.2f}".rstrip("0").rstrip(".").replace(".", ",") + " mm"


def board_drawing(b: Board, margin: float = 5.0) -> tuple[Drawing, tuple[float, float]]:
    """Former för kortet, flyttade så att konturen börjar ``margin`` mm in på materialet.
    Ger (ritning, (bredd, höjd) på materialet)."""
    x0, y0, x1, y1 = b.bounds()
    dx, dy = margin - x0, margin - y0
    shapes: list[Shape] = []
    g = 0
    if b.top is not None and not b.top.is_empty:
        s, g = _poly_shapes(b.top, LAYER_TOP, g)
        shapes += s
    if b.bottom is not None and not b.bottom.is_empty:
        s, g = _poly_shapes(b.bottom, LAYER_BOTTOM, g)
        shapes += s
    if b.outline is not None:
        shapes.append(Shape(np.asarray(b.outline.exterior.coords), True, layer=LAYER_OUTLINE))
        for h in b.outline.interiors:
            shapes.append(Shape(np.asarray(h.coords), True, layer=LAYER_OUTLINE + " (urtag)"))
    for x, y, d in sorted(b.drill.holes, key=lambda h: h[2]):
        shapes.append(_circle_shape(x, y, d, hole_layer(d)))
    for x1_, y1_, x2_, y2_, d in b.drill.slots:
        # Avlångt hål: mittlinjen, fräses med en fräs lika bred som hålet
        shapes.append(Shape(np.array([(x1_, y1_), (x2_, y2_)]), False,
                            layer=f"Spår {d:g} mm"))
    dw = Drawing(shapes, source="Gerber")
    dw.translate(dx, dy)
    return dw, (round(x1 - x0 + 2 * margin, 2), round(y1 - y0 + 2 * margin, 2))


# ---------------------------------------------------------------- projekt

@dataclass
class PcbOptions:
    sides: str = "top"              # "top", "bottom" eller "both"
    iso_tool: str = "vbit30"
    iso_depth: float = 0.1
    iso_passes: int = 2
    iso_overlap: float = 0.5        # sidsteg som andel av spårets bredd
    outline_tool: str = "flat2"
    thickness: float = 1.6
    tabs: int = 4
    margin: float = 5.0
    drill: bool = True
    cut_out: bool = True
    clear_copper: bool = False      # fräs bort all koppar som inte används
    clear_tool: str = "flat1"


def options_to_json(o: PcbOptions) -> str:
    """Valen i kretskortsguiden som text, så att de kan sparas till nästa gång."""
    import json
    from dataclasses import asdict
    return json.dumps(asdict(o))


def options_from_json(text) -> PcbOptions:
    """Läs tillbaka sparade val. Okända eller trasiga värden ger standardvärdet."""
    import json
    from dataclasses import fields
    o = PcbOptions()
    try:
        d = json.loads(text) if text else {}
    except (TypeError, ValueError):
        return o
    if not isinstance(d, dict):
        return o
    for f in fields(PcbOptions):
        if f.name in d:
            v, default = d[f.name], getattr(o, f.name)
            try:
                setattr(o, f.name, type(default)(v))
            except (TypeError, ValueError):
                pass
    return o


def _cut(tool, material, machine):
    from .materials import cutting_data, get_material
    return cutting_data(tool, get_material(material), machine)


def drill_tool_for(library, d: float, add_missing: bool = True):
    """Verktyget för ett hål: en planfräs/borr med samma diameter (±0,05 mm) om den
    finns. Hål upp till 1,6 mm borras med en ny borr av rätt storlek (läggs till i
    biblioteket); större hål fräses med spiral med den största fräsen som får plats."""
    from .tools import FLAT, Tool
    flats = [t for t in library.tools if t.type == FLAT]
    same = [t for t in flats if abs(t.diameter - d) <= 0.05]
    if same:
        return min(same, key=lambda t: abs(t.diameter - d))
    if d <= 1.6:
        if not add_missing:
            return None
        t = Tool(f"Borr {d:g} mm (kretskort)", FLAT, round(d, 3), 2, 10000, 200, 60, 0.5, 0.4,
                 notes="Lades till av kretskortsimporten")
        library.add(t)
        return t
    fits = [t for t in flats if t.diameter <= d * 0.8]
    return max(fits, key=lambda t: t.diameter) if fits else None


def _mirror_all(drawing: Drawing, p) -> None:
    """Bara undersidan: kortet ligger med kopparen uppåt, så allt speglas."""
    from .toolpath import mirror_shape
    drawing.shapes = [mirror_shape(sh, p) for sh in drawing.shapes]


def drawing_for_project(p, base: str | Path | None = None) -> Drawing:
    """Bygg om kortets ritning när ett sparat kretskortsprojekt öppnas.
    Filerna letas också upp i projektfilens mapp om de har flyttats."""
    def find(f):
        f = Path(f)
        if not f.exists() and base is not None and (Path(base) / f.name).exists():
            return Path(base) / f.name
        return f
    files = {r: [find(f) for f in fs] for r, fs in p.pcb["files"].items()}
    missing = [f for fs in files.values() for f in fs if not f.exists()]
    if missing:
        raise FileNotFoundError("Hittar inte " + ", ".join(str(f) for f in missing))
    board = load_board(files)
    drawing, _ = board_drawing(board, p.pcb.get("margin", 5.0))
    if p.pcb.get("sides") == "bottom":
        _mirror_all(drawing, p)
    return drawing


def clear_allowance(iso_tool, opts: PcbOptions) -> float:
    """Avstånd från kopparen till rensfräsens kant: lite innanför isoleringens
    yttersta varv, så att de två överlappar och ingen koppar blir kvar emellan."""
    if iso_tool is None:
        return 0.3
    from .toolpath import isolation_width
    w = isolation_width(iso_tool, opts.iso_depth)
    total = w + (max(1, opts.iso_passes) - 1) * w * opts.iso_overlap
    return round(max(0.05, total - 0.5 * w), 3)


def make_project(board: Board, library, opts: PcbOptions, machine=None):
    """Projekt med material, ritning och bearbetningar för kortet.
    Ger (projekt, ritning, varningar)."""
    from .project import (Operation, Project, Stock, DRILL as OP_DRILL, ISOLATE, CLEAR_COPPER,
                          PROFILE, OUTSIDE, INSIDE, ON)
    warnings = list(board.warnings) + list(board.drill.warnings)
    margin = opts.margin
    if opts.sides == "both":
        margin = max(margin, 12.0)     # plats för styrhålen (6 mm, 6 mm från kanten)
    drawing, (w, h) = board_drawing(board, margin)
    p = Project(stock=Stock(w, h, opts.thickness))
    if machine is not None:
        p.machine = machine
    p.material = "pcb"
    if opts.sides in ("bottom", "both"):
        p.two_sided = opts.sides == "both"
        p.flip_axis = "y"
    if opts.sides == "bottom":
        _mirror_all(drawing, p)
        warnings.append("Bara undersidan: allt är speglat. Lägg kortet med kopparen uppåt.")
    p.pcb = {"files": {r: [str(Path(f).resolve()) for f in fs]
                       for r, fs in (board.files or {}).items()},
             "sides": opts.sides, "margin": margin}
    layers: dict[str, list[int]] = {}
    for i, s in enumerate(drawing.shapes):
        layers.setdefault(s.layer, []).append(i)

    def new_op(kind, tool, ids, **kw):
        op = Operation(kind, tool.id, shape_ids=ids, **kw)
        d = _cut(tool, p.material, p.machine)
        op.feed, op.plunge, op.rpm = d["feed"], d["plunge"], d["rpm"]
        if kind != ISOLATE:
            op.stepdown = d["stepdown"]
            op.stepover = d["stepover"]
        p.operations.append(op)
        return op

    iso = library.get(opts.iso_tool)
    if iso is None:
        warnings.append("Isoleringsfräsen finns inte i biblioteket.")
    face_bottom = 2 if opts.sides == "both" else 1
    clear = library.get(opts.clear_tool) if opts.clear_copper else None
    if opts.clear_copper and clear is None:
        warnings.append("Fräsen för att rensa koppar finns inte i biblioteket.")
    keep = clear_allowance(iso, opts)
    edge_ids = layers.get(LAYER_OUTLINE, [])

    def clear_op(layer, name, face):
        if clear is None or not layers.get(layer):
            return
        op = new_op(CLEAR_COPPER, clear, layers[layer] + edge_ids, name=name,
                    depth=opts.iso_depth, allowance=keep, face=face)
        op.stepdown = max(op.stepdown or 0.0, opts.iso_depth)

    if opts.sides in ("top", "both"):
        clear_op(LAYER_TOP, "Rensa koppar ovansida", 1)
    if iso is not None and opts.sides in ("top", "both") and layers.get(LAYER_TOP):
        new_op(ISOLATE, iso, layers[LAYER_TOP], name="Isolering ovansida",
               depth=opts.iso_depth, passes=opts.iso_passes, stepover=opts.iso_overlap)
    if opts.drill:
        sizes: dict[float, list[int]] = {}
        for i, s in enumerate(drawing.shapes):
            if s.circle and s.layer.startswith("Hål"):
                sizes.setdefault(round(s.circle[2] * 2, 2), []).append(i)
        for d, ids in sorted(sizes.items()):
            t = drill_tool_for(library, d)
            if t is None:
                warnings.append(f"Ingen fräs passar för hål {d:g} mm: hoppas över.")
                continue
            new_op(OP_DRILL, t, ids, name=f"Hål {d:g} mm ({len(ids)} st)",
                   depth=round(opts.thickness + 0.2, 2), peck=0.0)
        slots: dict[str, list[int]] = {}
        for i, s in enumerate(drawing.shapes):
            if s.layer.startswith("Spår"):
                slots.setdefault(s.layer, []).append(i)
        for layer, ids in slots.items():
            d = float(layer.split()[1])
            t = drill_tool_for(library, d)
            if t is None or t.diameter > d + 0.05:
                warnings.append(f"Ingen fräs passar för {layer.lower()}: hoppas över.")
                continue
            new_op(PROFILE, t, ids, name=f"Avlånga hål {d:g} mm ({len(ids)} st)", side=ON,
                   depth=round(opts.thickness + 0.2, 2), ramp=True)
    if opts.sides in ("bottom", "both"):
        clear_op(LAYER_BOTTOM, "Rensa koppar undersida", face_bottom)
    if iso is not None and opts.sides in ("bottom", "both") and layers.get(LAYER_BOTTOM):
        new_op(ISOLATE, iso, layers[LAYER_BOTTOM], name="Isolering undersida",
               depth=opts.iso_depth, passes=opts.iso_passes, stepover=opts.iso_overlap,
               face=face_bottom)
    if opts.cut_out:
        t = library.get(opts.outline_tool)
        if t is None:
            warnings.append("Fräsen för utskärningen finns inte i biblioteket.")
        else:
            depth = round(opts.thickness + 0.2, 2)
            if layers.get(LAYER_OUTLINE + " (urtag)"):
                new_op(PROFILE, t, layers[LAYER_OUTLINE + " (urtag)"], name="Urtag",
                       side=INSIDE, depth=depth, face=face_bottom)
            if layers.get(LAYER_OUTLINE):
                # Tvåsidigt: skärs ut sist, efter att kortet vänts (sida 2)
                new_op(PROFILE, t, layers[LAYER_OUTLINE], name="Skär ut kortet", side=OUTSIDE,
                       depth=depth, tabs=opts.tabs, face=face_bottom,
                       tab_height=max(0.5, round(opts.thickness * 0.4, 1)))
    return p, drawing, warnings
