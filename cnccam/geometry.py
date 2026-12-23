"""Import av ritningar (DXF och SVG) till enkla polylinjer i millimeter.

Alla former blir en `Shape`: en lista med (x, y)-punkter och en flagga om
formen är sluten. Cirklar sparas också som cirklar så att de kan borras.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

# Hur noga kurvor delas upp i raka bitar (mm). 0.02 mm räcker gott för en 3018.
FLATTEN_TOL = 0.01
# Hur nära två ändpunkter måste vara för att räknas som ihopkopplade (mm).
JOIN_TOL = 0.01


@dataclass
class Shape:
    points: np.ndarray            # N x 2
    closed: bool
    circle: tuple[float, float, float] | None = None  # (cx, cy, r) om formen är en cirkel
    layer: str = "0"
    depth: float | None = None   # djup under ovansidan (former tagna ur en 3D-modell)
    group: int | None = None     # former som hör till samma yta (yttre kant + hål)

    def __post_init__(self):
        # En sluten form ska sluta i sin startpunkt. Annars saknas sista kanten
        # när den ritas eller fräses (t.ex. en rektangel utan överkant).
        pts = np.asarray(self.points, float)
        if self.closed and len(pts) > 2 and not np.allclose(pts[0], pts[-1], atol=1e-9):
            pts = np.vstack([pts, pts[:1]])
        self.points = pts

    def bounds(self) -> tuple[float, float, float, float]:
        return (float(self.points[:, 0].min()), float(self.points[:, 1].min()),
                float(self.points[:, 0].max()), float(self.points[:, 1].max()))


@dataclass
class Drawing:
    shapes: list[Shape] = field(default_factory=list)
    source: str = ""

    def bounds(self) -> tuple[float, float, float, float]:
        if not self.shapes:
            return (0.0, 0.0, 0.0, 0.0)
        b = np.array([s.bounds() for s in self.shapes])
        return (b[:, 0].min(), b[:, 1].min(), b[:, 2].max(), b[:, 3].max())

    def translate(self, dx: float, dy: float) -> None:
        for s in self.shapes:
            s.points = s.points + np.array([dx, dy])
            if s.circle:
                cx, cy, r = s.circle
                s.circle = (cx + dx, cy + dy, r)

    def rotate(self, angle: float, cx: float | None = None, cy: float | None = None) -> None:
        """Vrid ritningen ``angle`` grader moturs runt (cx, cy) (standard: mitten)."""
        if cx is None or cy is None:
            x0, y0, x1, y1 = self.bounds()
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        rotate_shapes(self.shapes, angle, cx, cy)

    def move_to_origin(self) -> None:
        """Flytta ritningen så att nedre vänstra hörnet hamnar i (0, 0)."""
        x0, y0, _, _ = self.bounds()
        self.translate(-x0, -y0)


def rotate_point(x: float, y: float, angle: float, cx: float, cy: float) -> tuple[float, float]:
    a = math.radians(angle)
    c, s = math.cos(a), math.sin(a)
    if abs(angle % 90) < 1e-9:      # exakta kvartsvarv, inga avrundningsfel
        c, s = round(c), round(s)
    dx, dy = x - cx, y - cy
    return cx + c * dx - s * dy, cy + s * dx + c * dy


def rotate_shapes(shapes, angle: float, cx: float, cy: float) -> None:
    """Vrid formerna på plats, moturs i grader."""
    if not angle % 360:
        return
    a = math.radians(angle)
    c, s = math.cos(a), math.sin(a)
    if abs(angle % 90) < 1e-9:
        c, s = round(c), round(s)
    m = np.array([[c, s], [-s, c]])          # radvektorer: p @ m = R p
    for sh in shapes:
        sh.points = (sh.points - (cx, cy)) @ m + (cx, cy)
        if sh.circle:
            x, y, r = sh.circle
            x, y = rotate_point(x, y, angle, cx, cy)
            sh.circle = (x, y, r)


def load_drawing(path: str | Path) -> Drawing:
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".dxf":
        shapes = _load_dxf(path)
    elif ext == ".svg":
        shapes = _load_svg(path)
    else:
        raise ValueError(f"Filtypen {ext} stöds inte. Använd DXF eller SVG.")
    shapes = join_open_shapes(shapes)
    return Drawing(shapes=shapes, source=str(path))


# --------------------------------------------------------------------------- DXF

def _load_dxf(path: Path) -> list[Shape]:
    import ezdxf
    from ezdxf import path as ezpath

    doc = ezdxf.readfile(str(path))
    msp = doc.modelspace()
    # DXF-enheter ($INSUNITS). 4 = mm, 0 = okänt (vi antar mm).
    units = doc.header.get("$INSUNITS", 4)
    scale = {1: 25.4, 2: 304.8, 5: 10.0, 6: 1000.0, 8: 25.4e-6, 9: 0.0254, 10: 914.4,
             13: 0.001, 14: 100.0}.get(units, 1.0)

    shapes: list[Shape] = []
    supported = "LINE LWPOLYLINE POLYLINE CIRCLE ARC SPLINE ELLIPSE"
    kinds = set(supported.split())
    entities = []

    def collect(items, depth=0):
        for e in items:
            if e.dxftype() == "INSERT":
                # Block: lös upp till vanliga entiteter, även block inuti block
                if depth < 16:
                    if e.mcount > 1:             # block i rader och kolumner
                        for one in e.multi_insert():
                            collect(one.virtual_entities(), depth + 1)
                    else:
                        collect(e.virtual_entities(), depth + 1)
            elif e.dxftype() in kinds:
                entities.append(e)

    collect(msp.query(supported + " INSERT"))

    for e in entities:
        layer = e.dxf.get("layer", "0")
        if e.dxftype() == "CIRCLE":
            # Mitten ligger i cirkelns eget koordinatsystem (speglade ritningar har
            # normalen nedåt, och då är X omvänt)
            c = e.ocs().to_wcs(e.dxf.center)
            r = e.dxf.radius
            pts = _circle_points(c.x, c.y, r)
            shapes.append(Shape(pts * scale, True, (c.x * scale, c.y * scale, r * scale), layer))
            continue
        try:
            p = ezpath.make_path(e)
        except (TypeError, ValueError):
            continue
        pts = np.array([(v.x, v.y) for v in p.flattening(FLATTEN_TOL / scale)], dtype=float)
        if len(pts) < 2:
            continue
        closed = bool(np.linalg.norm(pts[0] - pts[-1]) < JOIN_TOL)
        if e.dxftype() in ("LWPOLYLINE", "POLYLINE") and e.is_closed:
            closed = True
        if closed and np.linalg.norm(pts[0] - pts[-1]) > 1e-9:
            pts = np.vstack([pts, pts[0]])
        shapes.append(Shape(pts * scale, closed, None, layer))
    return shapes


def _circle_points(cx: float, cy: float, r: float) -> np.ndarray:
    n = max(24, int(math.ceil(2 * math.pi * r / 0.5)))
    a = np.linspace(0, 2 * math.pi, n + 1)
    return np.column_stack([cx + r * np.cos(a), cy + r * np.sin(a)])


# --------------------------------------------------------------------------- SVG

def _load_svg(path: Path) -> list[Shape]:
    from svgelements import SVG, Shape as SvgShape, Path as SvgPath, Circle, Move, Close

    svg = SVG.parse(str(path), reify=True, ppi=96.0)
    px_to_mm = 25.4 / 96.0
    shapes: list[Shape] = []
    for el in svg.elements():
        if not isinstance(el, SvgShape):
            continue
        if isinstance(el, Circle) and el.rx == el.ry:
            cx, cy, r = el.cx * px_to_mm, -el.cy * px_to_mm, el.rx * px_to_mm
            shapes.append(Shape(_circle_points(cx, cy, r), True, (cx, cy, r)))
            continue
        p = SvgPath(el)
        if len(p) == 0:
            continue
        # Dela upp i delbanor vid varje Move
        current: list[tuple[float, float]] = []
        closed = False

        def flush():
            nonlocal current, closed
            if len(current) >= 2:
                arr = np.array(current) * px_to_mm
                arr[:, 1] *= -1  # SVG har Y nedåt, CNC har Y uppåt
                c = closed or np.linalg.norm(arr[0] - arr[-1]) < JOIN_TOL
                if c and np.linalg.norm(arr[0] - arr[-1]) > 1e-9:
                    arr = np.vstack([arr, arr[0]])
                shapes.append(Shape(arr, bool(c)))
            current = []
            closed = False

        for seg in p:
            if isinstance(seg, Move):
                flush()
                current = [(seg.end.x, seg.end.y)]
                continue
            if isinstance(seg, Close):
                if current:
                    current.append(current[0])
                closed = True
                flush()
                continue
            length = seg.length(error=1e-3) * px_to_mm
            n = max(1, int(math.ceil(length / 0.25)))     # bågar: högst ca 0,01 mm fel
            if type(seg).__name__ == "Line":
                n = 1
            for i in range(1, n + 1):
                pt = seg.point(i / n)
                if not current:
                    start = seg.point(0)
                    current = [(start.x, start.y)]
                current.append((pt.x, pt.y))
        flush()
    return shapes


# --------------------------------------------------------------------------- hjälp

def join_open_shapes(shapes: list[Shape], tol: float = JOIN_TOL) -> list[Shape]:
    """Koppla ihop lösa linjestycken (vanligt i DXF) till längre kedjor.

    Kedjor som slutar där de börjar markeras som slutna.
    """
    closed = [s for s in shapes if s.closed]
    segs = [(s.points.copy(), s.layer) for s in shapes if not s.closed]
    # Ändpunkterna i ett rutnät med tolerans stora rutor, så att grannarna hittas
    # direkt. Förr jämfördes alla mot alla: en ritning med tiotusentals lösa
    # streck tog minuter att öppna.
    cells: dict[tuple[int, int], set[int]] = {}

    def cell(p) -> tuple[int, int]:
        return int(math.floor(p[0] / tol)), int(math.floor(p[1] / tol))

    def near(p) -> set[int]:
        cx, cy = cell(p)
        return {i for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                for i in cells.get((cx + dx, cy + dy), ())}

    def close(p, q) -> bool:
        return math.hypot(p[0] - q[0], p[1] - q[1]) < tol

    def take(i: int) -> None:
        for p in (segs[i][0][0], segs[i][0][-1]):
            cells.get(cell(p), set()).discard(i)

    for i, (pts, _) in enumerate(segs):
        for p in (pts[0], pts[-1]):
            cells.setdefault(cell(p), set()).add(i)
    used = [False] * len(segs)
    chains: list[tuple[np.ndarray, str]] = []
    for first, (pts, layer) in enumerate(segs):
        if used[first]:
            continue
        used[first] = True
        take(first)
        before: list[np.ndarray] = []        # bitar före starten, närmast först
        after: list[np.ndarray] = [pts]
        start, end = pts[0], pts[-1]
        n = len(pts)
        while not (n > 2 and close(start, end)):        # en sluten kedja är klar
            for i in sorted(near(end) | near(start)):
                seg = segs[i][0]
                if close(end, seg[0]):
                    after.append(seg[1:])
                    end = seg[-1]
                elif close(end, seg[-1]):
                    after.append(seg[::-1][1:])
                    end = seg[0]
                elif close(start, seg[-1]):
                    before.append(seg[:-1])
                    start = seg[0]
                elif close(start, seg[0]):
                    before.append(seg[::-1][:-1])
                    start = seg[-1]
                else:
                    continue
                used[i] = True
                take(i)
                n += len(seg) - 1
                break
            else:
                break
        chains.append((np.vstack(before[::-1] + after), layer))
    result = list(closed)
    for c, layer in chains:
        is_closed = len(c) > 2 and np.linalg.norm(c[0] - c[-1]) < tol
        if is_closed:
            c[-1] = c[0]
        result.append(Shape(c, is_closed, None, layer))
    return result
