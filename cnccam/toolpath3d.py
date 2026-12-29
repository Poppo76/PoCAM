"""3D-banor från en höjdkarta: grovfräsning (nivå för nivå) och finfräsning
(parallella linjer som följer ytan).

Metoden: först räknas modellens höjdkarta ut. Sedan "rullas" verktyget över
kartan (gråskale-dilatation med verktygets profil) så att vi för varje punkt
vet hur långt ner verktygets spets kan gå utan att skära i modellen. Det är
samma princip som drop-cutter i OpenCAMLib, fast på ett rutnät.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

from .model3d import Grid
from .tools import Tool, BALL, VBIT
from . import progress
from .toolpath import PathBuilder, Toolpath, RAPID


def tool_contact_map(H: np.ndarray, grid: Grid, tool: Tool, allowance: float = 0.0) -> np.ndarray:
    """Lägsta tillåtna Z för verktygets spets i varje rutpunkt."""
    r = tool.diameter / 2 + allowance
    ni = int(math.ceil(r / grid.dx))
    nj = int(math.ceil(r / grid.dy))
    oy, ox = np.mgrid[-nj:nj + 1, -ni:ni + 1]
    d = np.hypot(ox * grid.dx, oy * grid.dy)
    foot = d <= r + 1e-9
    if tool.type == BALL:
        prof = np.sqrt(np.maximum(r * r - d * d, 0.0)) - r
    elif tool.type == VBIT:
        half = math.radians(max(tool.angle, 1.0) / 2)
        prof = -np.maximum(d - tool.tip / 2, 0.0) / math.tan(half)
    else:
        prof = np.zeros_like(d)
    structure = np.where(foot, prof, 0.0)
    C = ndimage.grey_dilation(H, footprint=foot, structure=structure, mode="nearest")
    return C + allowance


ROUGH_ALLOWANCE = 0.3   # vad grovfräsningen brukar lämna på väggarna, mm


def shank_relief(tool: Tool, depth: float) -> float:
    """Hur mycket bredare (per sida) området upptill måste vara för att skaftet
    ska få plats, när det är tjockare än skäret och banan går djupare än
    skärlängden. 0 = behövs inte."""
    r = tool.diameter / 2
    rs = tool.shank_d() / 2
    if rs <= r + 1e-6 or depth <= tool.flute_len() + 1e-6 or tool.type == VBIT:
        return 0.0
    return rs - r + 0.3


def shank_warning(tool: Tool, C_before, C_after, depth: float) -> str | None:
    """Text om skaftet hindrade fräsen från att nå ner någonstans."""
    lost = (C_after - C_before) > 0.05
    lost &= C_before < -tool.flute_len()
    if not lost.any():
        return None
    left = float(np.max((C_after - C_before)[lost]))
    need = math.ceil(min(depth, -float(C_before.min())) + 0.5)
    return (f"Skaftet på {tool.name} ({tool.shank_d():g} mm) är tjockare än skäret och skäret "
            f"är bara {tool.flute_len():g} mm långt. Intill höga väggar går fräsen därför inte "
            f"ända ner (upp till {left:.1f} mm blir kvar längst ner), annars skulle skaftet "
            f"gnida mot väggen. Välj en fräs med minst {need} mm skärlängd för att nå hela djupet.")


def shank_limit(C, H, grid: Grid, tool: Tool, open_mask=None, allowance: float = 0.0) -> np.ndarray:
    """Lägsta Z för spetsen så att skaftet (ovanför skärlängden) aldrig går ner
    i material: modellen (H) och, utanför ``open_mask``, orört material
    (ovansidan, Z 0). Förr kunde skaftet gnida mot väggarna när banan gick
    djupare än skärlängden. ``allowance``: material som lämnas på väggarna
    (grovfräsning), som skaftet inte heller får gå in i."""
    r = tool.diameter / 2
    if tool.shank_d() / 2 <= r + 1e-6 or tool.type == VBIT:
        return C
    # Lite marginal: rutnätet och modellens kanter är inte exakta
    rs = tool.shank_d() / 2 + max(allowance, 0.0) + max(0.15, grid.dx)
    fl = tool.flute_len()
    O = H if open_mask is None else np.where(open_mask, H, 0.0)
    if float(C.min()) + fl >= float(O.max()) - 1e-6:
        return C                       # skaftet kommer aldrig ner till materialet
    ni = int(math.ceil(rs / grid.dx))
    nj = int(math.ceil(rs / grid.dy))
    oy, ox = np.mgrid[-nj:nj + 1, -ni:ni + 1]
    foot = np.hypot(ox * grid.dx, oy * grid.dy) <= rs + 1e-9
    Cs = ndimage.grey_dilation(O, footprint=foot, mode="nearest") + max(allowance, 0.0) - fl
    return np.maximum(C, Cs)


def _simplify_row(xs, zs, tol=0.005):
    """Ta bort punkter som ligger på en rak linje (färre G-kodrader).

    Douglas-Peucker: ingen borttagen punkt hamnar längre än ``tol`` från den
    förenklade linjen. (Förr jämfördes bara varje punkt med nästa korda, så på
    flacka, böjda ytor kunde felet växa till ett par tiondelar och fräsen skar
    in i modellen.)
    """
    if len(xs) <= 2:
        return xs, zs
    from shapely.geometry import LineString
    c = np.asarray(LineString(np.column_stack([xs, zs])).simplify(tol, preserve_topology=False).coords)
    return c[:, 0], c[:, 1]


def finishing(H, grid: Grid, tool: Tool, op, machine) -> Toolpath:
    """Finfräsning: sicksack-linjer som följer ytan, längs X, Y eller korsvis.

    Efter en grovfräsning räcker en passage, eftersom bara några tiondelar
    finns kvar. Har bearbetningen ett skärdjup per varv (op.stepdown > 0)
    görs flera passager som var och en går högst så djupt, så att finfräsen
    inte behöver ta hela djupet på en gång när ingen grovfräsning gjorts.
    """
    tp = Toolpath(op, tool, op.rpm or tool.rpm)
    C = tool_contact_map(H, grid, tool, op.allowance)
    C = np.maximum(C, -op.depth)
    # Skaftet: inte ner i modellen eller i materialet utanför grovfräsningens område
    open_mask = None
    if getattr(op, "boundary", "model") == "model":
        open_mask = rough_open_mask(grid, tool, shank_relief(tool, -float(C.min())))
    # Grovfräsningen lämnar lite material på väggarna, som finfräsen tar uppifrån
    # och ner. Raderna kan gå djupt innan väggen ovanför är klar: räkna med det.
    C0 = C
    C = shank_limit(C, H, grid, tool, open_mask, ROUGH_ALLOWANCE)
    w = shank_warning(tool, C0, C, op.depth)
    if w:
        tp.warnings.append(w)
    C_full = C
    # Förflyttningar som stannar nere får inte gå genom material som ingen
    # bearbetning tagit bort (mellan två delar av modellen, utanför området
    # runt modellen). Förr räknades där med modellens botten, och en
    # förflyttning på djupet skar ett spår mellan delarna.
    C_link = link_map(C_full, grid, tool, open_mask)
    zone = None
    if getattr(op, "boundary", "model") == "model":
        zone = model_zone(grid, tool)
        if zone is not None:
            C = np.where(zone, C, np.maximum(C, 0.0))
    direction = getattr(op, "direction", "x") or "x"
    if direction == "p":
        tp.moves = pencil_finish(H, C_full, grid, tool, op, machine, zone, C_link)
        if not tp.moves:
            tp.warnings.append("Penselbanan hittade inga inre hörn eller dalar som "
                               f"{tool.name} inte når med vanliga linjer.")
        return tp
    moves = []
    steep = None
    if direction == "xs":
        direction = "xw"
        cross = True
    else:
        cross = False
    if direction in ("xw", "w"):
        # Branta delar räknas på den riktiga ytan (inte på kanten av fräsområdet)
        # Alla branta partier (även de som linjerna går rakt upp och ner för: där
        # bestämmer Z-axelns 300 mm/min tiden) tas med höjdkurvor
        if direction == "xw":
            steep_raw = steep_mask(C_full, grid, tool, dilate=False)
            steep = _grow(steep_raw, grid, _overlap(grid, tool, op))
        else:
            steep_raw, steep = None, np.ones(C.shape, bool)
        if zone is not None:
            steep = steep & zone
    if direction in ("x", "xy", "xw"):
        # Kombinerat: linjerna tar de flacka delarna, höjdkurvorna de branta
        # Med höjdkurvor hoppar linjerna över de branta partierna: där är Z
        # (300 mm/min) flaskhalsen, och höjdkurvorna tar dem ändå
        moves += _raster_finish(C, grid.xs, grid.ys, grid.dy, tool, op, machine, levels=True,
                                outside=None if zone is None else ~zone, C_true=C_link,
                                skip=_skip_mask(steep_raw, grid) if direction == "xw" else None,
                                steep=steep_raw if direction == "xw" else None)
    if direction in ("xw", "w"):
        moves += waterline_finish(C_full, grid, tool, op, machine, steep,
                                  start=moves[-1] if moves else None, C_link=C_link)
    if cross:
        # Jämn yta: linjer längs X lämnar högre kammar på sluttningar som lutar
        # i Y-led (avståndet längs ytan blir sidsteget / cos(lutningen)). Där
        # går en andra omgång linjer längs Y, så att kammarna blir lika låga.
        need = slope_cross_mask(C_full, grid, tool, steep_raw)
        if zone is not None:
            need &= zone
        if need.any():
            mv = _raster_finish(C.T, grid.ys, grid.xs, grid.dx, tool, op, machine,
                                levels=False, skip=~need.T,
                                outside=None if zone is None else ~zone.T, C_true=C_link.T)
            for m in mv:
                m.x, m.y = m.y, m.x
            moves += mv
    if direction in ("y", "xy"):
        # Samma sak med X och Y ombytta. Korsvis: andra riktningen i en passage.
        mv = _raster_finish(C.T, grid.ys, grid.xs, grid.dx, tool, op, machine,
                            outside=None if zone is None else ~zone.T, C_true=C_link.T,
                            levels=(direction == "y"))
        for m in mv:
            m.x, m.y = m.y, m.x
        moves += mv
    tp.moves = moves
    if tool.type == VBIT and direction != "w":
        _vbit_groove_warning(tp, grid, tool, op)
    return tp


def _vbit_groove_warning(tp, grid: Grid, tool: Tool, op) -> None:
    """V-fräs: ett sidsteg bredare än spetsen lämnar ränder på plana ytor.

    Sidsteget räknas på hela diametern (6 mm på en vanlig V-fräs), så 5 % blir
    0,3 mm medan spetsen bara är 0,2 mm bred. Mellan linjerna står då en ås kvar.
    """
    step = max(op.stepover_distance(tool, tool.diameter), min(grid.dx, grid.dy))
    half = math.radians(max(tool.angle, 1.0) / 2)
    groove = max(step - tool.tip, 0.0) / 2 / math.tan(half)
    if groove < 0.03:
        return
    good = tool.tip + 2 * 0.01 * math.tan(half)        # ränder högst 0,01 mm
    pct = max(1, int(good / tool.diameter * 100))
    tp.warnings.append(
        f"Sidsteget {step:.2f} mm är bredare än spetsen på {tool.name}, så plana ytor "
        f"får ränder ca {groove:.2f} mm djupa. Välj sidsteg högst {pct} % "
        f"({good:.2f} mm) för en slät yta.")


def _overlap(grid: Grid, tool: Tool, op) -> float:
    """Hur långt höjdkurvorna går ut på de flacka partierna bredvid en brant vägg,
    så att de möter linjerna utan glipa.

    Räknas på sidsteget, inte på fräsens diameter. Förr var marginalen en
    fjärdedel av diametern, och för en V-fräs (diameter 6 mm, spets 0,2 mm)
    slutade linjerna nästan 1 mm från väggen. Höjdkurvorna går bara på branta
    partier, så den remsan av golvet mellan bokstäverna fräste ingen.
    """
    step = max(op.stepover_distance(tool, tool.diameter), min(grid.dx, grid.dy))
    return max(1.5 * step, 2 * min(grid.dx, grid.dy))


def _grow(mask, grid: Grid, dist: float):
    """Mask utökad med ``dist`` mm (rund, inte fyrkantig)."""
    n = int(math.ceil(dist / min(grid.dx, grid.dy)))
    if n <= 0 or not mask.any():
        return mask
    oy, ox = np.mgrid[-n:n + 1, -n:n + 1]
    disk = np.hypot(ox * grid.dx, oy * grid.dy) <= dist + 1e-9
    return ndimage.binary_dilation(mask, structure=disk)


def _skip_mask(steep_raw, grid: Grid):
    """Delar av linjerna som höjdkurvorna tar: bara de branta partierna själva
    (en ruta in från kanten). Linjerna går alltså ända fram till väggens fot och
    upp till dess krön, och höjdkurvorna (som går lite ut på det flacka, se
    ``_overlap``) överlappar dem där."""
    if steep_raw is None:
        return None
    return ndimage.binary_erosion(steep_raw, iterations=1)


STEEP_DEG = 40.0     # brantare än så: höjdkurvor i stället för linjer


def steep_mask(C, grid: Grid, tool: Tool, deg: float = STEEP_DEG, dilate: bool = True,
               across_rows: bool = False) -> np.ndarray:
    """Var ytan (för verktygets spets) lutar mer än ``deg`` grader.

    Med ``across_rows`` räknas bara lutningen tvärs linjerna (i Y). Linjer längs X
    följer redan branta väggar som lutar i X-led bra, det är väggar parallella med
    linjerna som blir trappiga.
    """
    gy, gx = np.gradient(C, grid.dy, grid.dx)
    g = np.abs(gy) if across_rows else np.hypot(gx, gy)
    m = g > math.tan(math.radians(deg))
    if not dilate:
        return m
    # Lite marginal så att linjerna och höjdkurvorna överlappar
    k = max(1, int(round(tool.diameter * 0.25 / min(grid.dx, grid.dy))))
    return ndimage.binary_dilation(m, iterations=k)


def waterline_finish(C, grid: Grid, tool: Tool, op, machine, mask=None, start=None,
                     C_link=None) -> list:
    """Höjdkurvor (waterline): fräsen går runt modellen på konstant höjd, nivå för nivå.

    Bra på branta väggar, där linjer fram och tillbaka lämnar trappsteg.
    Höjdskillnaden mellan kurvorna väljs så att avståndet längs väggen blir
    ungefär sidsteget. Med ``mask`` fräses bara de delar som är branta.
    """
    import contourpy
    feed = op.feed or tool.feed
    plunge = op.plunge or tool.plunge
    step = max(op.stepover_distance(tool, tool.diameter), min(grid.dx, grid.dy))
    zstep = step * 0.7                 # lite tätare i höjdled än sidsteget
    b = PathBuilder(machine, feed, plunge)
    b.bounds = (0.0, 0.0, float(grid.xs[-1]), float(grid.ys[-1]))
    if start is not None:
        b.x, b.y, b.z = start.x, start.y, start.z
    lowest = float(C.min())
    if lowest > -0.02:
        return []
    gen = contourpy.contour_generator(grid.xs, grid.ys, C, line_type="Separate")
    n = int(math.ceil(-lowest / zstep - 1e-9))
    levels = [-zstep * (k + 1) for k in range(n)]
    if levels and levels[-1] < lowest + 0.02:
        levels[-1] = lowest + 0.02      # sista kurvan strax ovanför botten
    min_len = tool.diameter * 0.5
    for z in levels:
        progress.step(levels.index(z) / max(len(levels), 1))
        pieces = []
        for line in gen.lines(z):
            if len(line) < 2:
                continue
            if mask is not None:
                ii = np.clip(np.round(line[:, 0] / grid.dx).astype(int), 0, grid.nx - 1)
                jj = np.clip(np.round(line[:, 1] / grid.dy).astype(int), 0, grid.ny - 1)
                keep = mask[jj, ii]
                for s0, e0 in _runs(keep):
                    seg = line[s0:e0 + 1]
                    if len(seg) >= 2 and np.sum(np.hypot(*np.diff(seg, axis=0).T)) >= min_len:
                        pieces.append(seg)
            elif np.sum(np.hypot(*np.diff(line, axis=0).T)) >= min_len:
                pieces.append(line)
        # Närmaste-granne-ordning; varje bit får köras åt det håll som är närmast
        while pieces:
            best, d_best, rev = 0, math.inf, False
            for i, p in enumerate(pieces):
                for r, q in ((False, p[0]), (True, p[-1])):
                    d = math.hypot(q[0] - b.x, q[1] - b.y)
                    if d < d_best:
                        best, d_best, rev = i, d, r
            p = pieces.pop(best)
            if rev:
                p = p[::-1]
            p = _simplify_xy(p, 0.005)
            sx, sy = float(p[0][0]), float(p[0][1])
            link_z = _link_height(C if C_link is None else C_link, grid, (b.x, b.y), (sx, sy))
            if b.z < machine.safe_z - 1e-6 and d_best <= 3 * step and link_z <= max(b.z, z) + 1e-6:
                b.feed_to(sx, sy, max(b.z, z))     # kort steg: stanna nere
                b.feed_to(sx, sy, z)
            elif b.z < machine.safe_z - 1e-6 and link_z + machine.clearance < 0 and \
                    _worth_staying_down(d_best, b.z, link_z + machine.clearance, feed, machine):
                hz = link_z + machine.clearance
                b.feed_to(b.x, b.y, max(b.z, hz))
                # Med matning, inte G0: grovfräsningen kan ha lämnat trappsteg
                # högre än 1 mm över ytan på branta partier som inte är klara än
                b.feed_to(sx, sy, max(b.z, hz))
                b.plunge(z, hz - machine.clearance)
            else:
                b.rapid_xy(sx, sy)
                # Grovfräsningen kan ha lämnat trappsteg: snabbt ner bara till ovansidan
                b.plunge(z, 0.0)
            for x, y in p[1:]:
                b.feed_to(float(x), float(y), z)
    b.retract(full=True)
    return b.moves


CROSS_DEG = 12.0     # sluttningar brantare än så (i Y-led) får linjer längs Y också


def slope_cross_mask(C, grid: Grid, tool: Tool, steep=None, deg: float = CROSS_DEG):
    """Var linjer längs X lämnar för höga kammar: ytan lutar mer än ``deg``
    grader i Y-led och mer i Y än i X. Branta väggar (``steep``) tas av
    höjdkurvorna och räknas inte."""
    gy, gx = np.gradient(C, grid.dy, grid.dx)
    m = (np.abs(gy) > math.tan(math.radians(deg))) & (np.abs(gy) > np.abs(gx))
    if steep is not None:
        m &= ~steep
    m &= C < -0.02                    # bara där det finns något att fräsa
    # Bort med enstaka rutor, lite marginal runt resten
    m = ndimage.binary_opening(m, iterations=1)
    k = max(1, int(round(tool.diameter * 0.5 / min(grid.dx, grid.dy))))
    return ndimage.binary_dilation(m, iterations=k)


# ------------------------------------------------------------------ penselbana
def crease_mask(H, C, grid: Grid, tool: Tool, zone=None) -> np.ndarray:
    """Inre hörn och dalar: där fräsen nuddar två ytor samtidigt.

    Där har kontaktkartan C en skarp dal (stor krökning uppåt) och fräsens
    spets kommer inte ner till modellen (C ovanför H). Vanliga linjer och
    höjdkurvor lämnar en kam just där, som penselbanan tar bort."""
    d = min(grid.dx, grid.dy)
    gy, gx = np.gradient(C, grid.dy, grid.dx)
    gyy, gyx = np.gradient(gy, grid.dy, grid.dx)
    gxy, gxx = np.gradient(gx, grid.dy, grid.dx)
    # Största egenvärdet av Hessianen (krökning i den mest krökta riktningen)
    tr = gxx + gyy
    det = gxx * gyy - 0.25 * (gxy + gyx) ** 2
    lam = tr / 2 + np.sqrt(np.maximum(tr * tr / 4 - det, 0.0))
    # En knäck i C på minst ca 25° mellan två rutor
    m = lam > math.tan(math.radians(25)) / d
    m &= (C - H) > 0.01               # fräsen når inte ner: ett hörn
    m &= C < -0.05                    # inte på materialets ovansida
    if zone is not None:
        m &= zone
    return m


def _thin(mask: np.ndarray) -> np.ndarray:
    """Zhang–Suen-förtunning: en pixel bred mittlinje av masken."""
    img = np.pad(mask.astype(np.uint8), 1)
    changed = True
    while changed:
        changed = False
        for step in (0, 1):
            P = img
            p2, p3, p4 = P[:-2, 1:-1], P[:-2, 2:], P[1:-1, 2:]
            p5, p6, p7 = P[2:, 2:], P[2:, 1:-1], P[2:, :-2]
            p8, p9 = P[1:-1, :-2], P[:-2, :-2]
            c = P[1:-1, 1:-1]
            nb = [p2, p3, p4, p5, p6, p7, p8, p9]
            B = sum(n.astype(int) for n in nb)
            seq = nb + [p2]
            A = sum(((seq[i] == 0) & (seq[i + 1] == 1)).astype(int) for i in range(8))
            if step == 0:
                cond = (p2 * p4 * p6 == 0) & (p4 * p6 * p8 == 0)
            else:
                cond = (p2 * p4 * p8 == 0) & (p2 * p6 * p8 == 0)
            rm = (c == 1) & (B >= 2) & (B <= 6) & (A == 1) & cond
            if rm.any():
                img[1:-1, 1:-1][rm] = 0
                changed = True
    return img[1:-1, 1:-1].astype(bool)


_NB = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


def _trace(skel: np.ndarray) -> list[list[tuple[int, int]]]:
    """Mittlinjen som linjer (listor av (rad, kolumn)), från ändpunkter och korsningar."""
    pts = set(zip(*np.nonzero(skel)))

    def nbrs(p):
        return [(p[0] + a, p[1] + b) for a, b in _NB if (p[0] + a, p[1] + b) in pts]

    deg = {p: len(nbrs(p)) for p in pts}
    used_edges = set()
    lines = []

    def walk(a, b):
        line = [a, b]
        used_edges.add(frozenset((a, b)))
        prev, cur = a, b
        while deg[cur] == 2:
            nxt = [q for q in nbrs(cur) if q != prev and frozenset((cur, q)) not in used_edges]
            if not nxt:
                break
            prev, cur = cur, nxt[0]
            used_edges.add(frozenset((prev, cur)))
            line.append(cur)
        return line

    starts = [p for p in pts if deg[p] != 2]
    for p in sorted(starts):
        for q in nbrs(p):
            if frozenset((p, q)) not in used_edges:
                lines.append(walk(p, q))
    # Slutna slingor (bara punkter med två grannar)
    for p in sorted(pts):
        for q in nbrs(p):
            if frozenset((p, q)) not in used_edges:
                lines.append(walk(p, q))
    return lines


def pencil_finish(H, C, grid: Grid, tool: Tool, op, machine, zone=None, C_link=None) -> list:
    """Penselbana: fräsen följer inre hörn och dalar, där den nuddar två ytor.

    Görs efter en vanlig finfräsning (gärna med samma eller en mindre kulfräs).
    Fräsen går på kontaktkartan C, så den skär aldrig in i modellen."""
    feed = op.feed or tool.feed
    plunge = op.plunge or tool.plunge
    m = crease_mask(H, C, grid, tool, zone)
    if not m.any():
        return []
    m = ndimage.binary_closing(m, iterations=1)
    skel = _thin(m)
    min_len = max(tool.diameter, 1.0)
    polys = []
    for line in _trace(skel):
        p = np.array([(grid.xs[j], grid.ys[i], C[i, j]) for i, j in line], float)
        if len(p) < 2 or np.sum(np.hypot(*np.diff(p[:, :2], axis=0).T)) < min_len:
            continue
        polys.append(p)
    b = PathBuilder(machine, feed, plunge)
    b.bounds = (0.0, 0.0, float(grid.xs[-1]), float(grid.ys[-1]))
    while polys:
        best, d_best, rev = 0, math.inf, False
        for i, p in enumerate(polys):
            for r, q in ((False, p[0]), (True, p[-1])):
                dd = math.hypot(q[0] - b.x, q[1] - b.y)
                if dd < d_best:
                    best, d_best, rev = i, dd, r
        p = polys.pop(best)
        if rev:
            p = p[::-1]
        # Färre punkter: högst 0,005 mm från linjen i 3D
        from shapely.geometry import LineString
        q = np.asarray(LineString(p).simplify(0.005, preserve_topology=False).coords)
        if q.shape[1] < 3:
            q = p
        sx, sy, sz = (float(v) for v in q[0])
        link = _link_height(C if C_link is None else C_link, grid, (b.x, b.y), (sx, sy))
        if b.z < machine.safe_z - 1e-6 and d_best <= 2 * tool.diameter and \
                link <= max(b.z, sz) + 1e-6:
            b.feed_to(sx, sy, max(b.z, sz))
            b.feed_to(sx, sy, sz)
        else:
            b.rapid_xy(sx, sy)
            b.plunge(sz, 0.0)
        for x, y, z in q[1:]:
            b.feed_to(float(x), float(y), float(z))
        progress.step(1 - len(polys) / max(len(polys) + 1, 1))
    b.retract(full=True)
    return b.moves


def _simplify_xy(p: np.ndarray, tol: float) -> np.ndarray:
    from shapely.geometry import LineString
    if len(p) < 3:
        return p
    closed = np.allclose(p[0], p[-1])
    s = np.asarray(LineString(p).simplify(tol).coords)
    if closed and not np.allclose(s[0], s[-1]):
        s = np.vstack([s, s[:1]])
    return s


def _link_height(C, grid: Grid, a, b) -> float:
    """Högsta tillåtna spetshöjd längs en rak förflyttning från a till b.

    Bilinjär interpolation, samma som höjdkurvorna räknas med.
    """
    dist = math.dist(a, b)
    n = max(2, int(dist / (0.5 * min(grid.dx, grid.dy))) + 1)
    fx = np.clip(np.linspace(a[0], b[0], n) / grid.dx, 0, grid.nx - 1.000001)
    fy = np.clip(np.linspace(a[1], b[1], n) / grid.dy, 0, grid.ny - 1.000001)
    i = fx.astype(int)
    j = fy.astype(int)
    tx, ty = fx - i, fy - j
    z = (C[j, i] * (1 - tx) + C[j, i + 1] * tx) * (1 - ty) + \
        (C[j + 1, i] * (1 - tx) + C[j + 1, i + 1] * tx) * ty
    return float(z.max()) + 0.01


def _follow_cheaper(xs, zrow, i0, i1, feed, plunge, machine) -> bool:
    """Tar det kortare tid att följa ytan från index i0 till i1 än att lyfta över?"""
    zr = max(getattr(machine, "rapid_z", 500.0), 1.0) / 60.0
    xyr = max(machine.rapid_rate, 1.0) / 60.0
    seg_x = np.diff(xs[i0:i1 + 1])
    seg_z = np.abs(np.diff(zrow[i0:i1 + 1]))
    follow = float(np.sum(np.maximum(np.abs(seg_x) / (feed / 60.0), seg_z / zr)))
    hop = min(getattr(machine, "hop_z", machine.safe_z), machine.safe_z)
    z0, z1 = float(zrow[i0]), float(zrow[i1])
    clear = machine.clearance
    lift = (hop - z0) / zr + abs(xs[i1] - xs[i0]) / xyr + (hop - z1 - clear) / zr + \
        clear / (max(plunge, 1.0) / 60.0) + 0.3      # + ca 0,3 s för inbromsningar
    return follow < lift


def _worth_staying_down(dist, z_now, z_link, feed, machine) -> bool:
    """Är det snabbare att flytta på låg höjd (över redan fräst yta) än att lyfta till lyfthöjden?

    Z är långsam på en 3018 (300 mm/min på LUNYEE), så korta lyft lönar sig ofta.
    """
    hop = min(getattr(machine, "hop_z", machine.safe_z), machine.safe_z)
    zr = max(getattr(machine, "rapid_z", 500.0), 1.0) / 60.0
    xyr = max(machine.rapid_rate, 1.0) / 60.0
    up_full = (hop - z_now) / zr * 2          # upp och ner igen
    up_low = max(z_link - z_now, 0) / zr * 2
    return up_low + dist / xyr < up_full + dist / xyr + 0.05 or z_link < hop


def _line_top(C, xs, ys, a, b) -> float:
    """Högsta C längs sträckan a-b (bilinjärt), för rutnät med axlarna xs, ys."""
    dx, dy = xs[1] - xs[0], ys[1] - ys[0]
    n = max(2, int(math.dist(a, b) / (0.5 * min(dx, dy))) + 1)
    fx = np.clip((np.linspace(a[0], b[0], n) - xs[0]) / dx, 0, len(xs) - 1.000001)
    fy = np.clip((np.linspace(a[1], b[1], n) - ys[0]) / dy, 0, len(ys) - 1.000001)
    i, j = fx.astype(int), fy.astype(int)
    tx, ty = fx - i, fy - j
    z = (C[j, i] * (1 - tx) + C[j, i + 1] * tx) * (1 - ty) + \
        (C[j + 1, i] * (1 - tx) + C[j + 1, i + 1] * tx) * ty
    return float(z.max()) + 0.01


def _raster_ordered(C, xs, ys, dy, tool, op, machine, skip, outside=None, C_true=None,
                    steep=None):
    """Linjer längs X utan de branta partierna (som höjdkurvorna tar), i en
    ordning som håller fräsen på samma höjd: alla bitar nere på botten i en
    följd, alla bitar uppe på toppen i en följd, osv. Förr gick varje rad upp
    och ner över branta väggar, och Z (300 mm/min) bestämde tiden."""
    feed = op.feed or tool.feed
    plunge = op.plunge or tool.plunge
    step = max(op.stepover_distance(tool, tool.diameter), dy)
    m = machine
    zr = max(getattr(m, "rapid_z", 500.0), 1.0) / 60.0
    xyr = max(m.rapid_rate, 1.0) / 60.0
    fr = max(feed, 1.0) / 60.0
    hop = min(getattr(m, "hop_z", m.safe_z), m.safe_z)
    ny = len(ys)
    rows = np.arange(0, ny, max(1, int(round(step / dy))))
    if rows[-1] != ny - 1:
        rows = np.append(rows, ny - 1)
    short = 1.5 * tool.diameter
    runs = []                              # (rx, rz, y)
    for j in rows:
        progress.step(j / max(ny, 1))
        cut = (C[j] < -0.01) & ~skip[j]
        if not cut.any():
            continue
        grown = _grow_runs(cut)
        if steep is not None:
            # Inte en ruta upp på en brant vägg: vid en lodrät vägg (en ruta bred, så
            # _skip_mask tar inte bort något) gick varje rad annars rakt upp till
            # väggens krön och ner igen. Väggen tar höjdkurvorna.
            grown &= cut | ~steep[j]
        cut = grown
        if outside is not None:
            # Inte en ruta ut över kanten av området runt modellen: där är höjden
            # satt till ovansidan, och fräsen klättrade rakt upp i luften (Z är
            # långsam) i slutet av varje rad
            cut &= ~outside[j]
        merged = []
        for s0, e0 in _runs(cut):
            if merged and xs[s0] - xs[merged[-1][1]] < short and _follow_cheaper(
                    xs, C[j], merged[-1][1], s0, feed, plunge, m):
                merged[-1] = (merged[-1][0], e0)
            else:
                merged.append((s0, e0))
        for s0, e0 in merged:
            rx, rz = _simplify_row(xs[s0:e0 + 1], C[j, s0:e0 + 1])
            runs.append((rx, rz, float(ys[j])))
    b = PathBuilder(m, feed, plunge)
    b.bounds = (0.0, 0.0, float(xs[-1]), float(ys[-1]))
    if not runs:
        return []
    # Ändpunkter: [x, y, z] för början (0) och slut (1) på varje bit
    E = np.array([[[r[0][0], r[2], r[1][0]], [r[0][-1], r[2], r[1][-1]]] for r in runs])
    used = np.zeros(len(runs), bool)
    Ct = C if C_true is None else C_true
    ri = int(math.ceil(tool.diameter / 2 / (xs[1] - xs[0])))
    rj = int(math.ceil(tool.diameter / 2 / dy))
    for _ in range(len(runs)):
        dxy = np.hypot(E[:, :, 0] - b.x, E[:, :, 1] - b.y)
        hop_cost = (max(hop - b.z, 0) + np.maximum(hop - E[:, :, 2], 0)) / zr + dxy / xyr + 0.3
        near_cost = dxy / fr + np.abs(E[:, :, 2] - b.z) / zr
        down = b.z < hop - 1e-6
        cost = np.where((dxy <= 3 * step) & down, np.minimum(near_cost, hop_cost), hop_cost)
        cost[used] = np.inf
        k, e = np.unravel_index(int(np.argmin(cost)), cost.shape)
        used[k] = True
        rx, rz, y = runs[k]
        if e == 1:
            rx, rz = rx[::-1], rz[::-1]
        sx, sz = float(rx[0]), float(rz[0])
        zl = max(b.z, sz)
        near = b.z < hop - 1e-6 and math.hypot(sx - b.x, y - b.y) <= 3 * step
        if near:
            # Över det högsta modellen har längs vägen (aldrig in i modellen)
            zl = max(zl, _line_top(C if C_true is None else C_true, xs, ys, (b.x, b.y), (sx, y)))
        if near and zl - max(b.z, sz) < 1.0:
            b.feed_to(b.x, b.y, zl)            # kort steg till grannraden
            b.feed_to(sx, y, zl)
            b.feed_to(sx, y, sz)
        else:
            if b.z < hop - 1e-6:
                # Bredvid kan det finnas orört material (de branta partierna tas
                # senare med höjdkurvor): lyft med matning tills fräsen är fri.
                # Z går ändå bara 300 mm/min, så det kostar ingen tid.
                top = _local_top(Ct, int(round((y - ys[0]) / dy)),
                                 int(round((b.x - xs[0]) / (xs[1] - xs[0]))), ri, rj)
                b.feed_to(b.x, b.y, min(hop, max(b.z, top) + 2.0))
            b.rapid_xy(sx, y)
            # Grovfräsningen kan ha lämnat trappsteg: snabbt ner bara till ovansidan
            b.plunge(sz, 0.0)
        for x, z in zip(rx[1:], rz[1:]):
            b.feed_to(float(x), y, float(z))
    b.retract(full=True)
    return b.moves


def _raster_finish(C, xs, ys, dy, tool, op, machine, levels=True, skip=None, outside=None,
                   C_true=None, steep=None):
    # Modellens verkliga kontaktkarta för kontroll av förflyttningar (C kan vara
    # höjd till ovansidan utanför området runt modellen)
    Ck = C if C_true is None else C_true
    if skip is not None and not (levels and op.stepdown and op.stepdown > 0
                                 and float(C.min()) < -op.stepdown):
        return _raster_ordered(C, xs, ys, dy, tool, op, machine, skip, outside, C_true, steep)
    feed = op.feed or tool.feed
    plunge = op.plunge or tool.plunge
    step = max(op.stepover_distance(tool, tool.diameter), dy)
    b = PathBuilder(machine, feed, plunge)
    ny = len(ys)
    rows = np.arange(0, ny, max(1, int(round(step / dy))))
    if rows[-1] != ny - 1:
        rows = np.append(rows, ny - 1)
    lowest = float(C.min())
    if levels and op.stepdown and op.stepdown > 0 and lowest < -op.stepdown:
        n = int(math.ceil(-lowest / op.stepdown - 1e-9))
        zlevels = [lowest * (k + 1) / n for k in range(n)]
    else:
        zlevels = [lowest]
    b.bounds = (0.0, 0.0, float(xs[-1]), float(ys[-1]))
    prev = None
    rad_i = int(math.ceil(tool.diameter / 2 / max(xs[1] - xs[0], 1e-6)))
    rad_j = int(math.ceil(tool.diameter / 2 / max(dy, 1e-6)))
    air = -0.01                      # ovanför detta finns inget material att ta bort
    gap = max(3.0, 2 * tool.diameter)
    if skip is not None:
        # Över korta branta partier: följ ytan i stället för att lyfta (Z är långsam)
        gap = max(gap, 15.0)
    for level in zlevels:
        Z = np.maximum(C, level)
        forward = True
        for j in rows:
            progress.step((zlevels.index(level) + j / max(ny, 1)) / len(zlevels))
            if prev is not None and np.all(Z[j] >= prev[j] - 1e-6):
                continue   # inget nytt att fräsa på den här raden
            y = float(ys[j])
            # Bara de delar av raden där det finns något att fräsa (plus en ruta runt)
            cut = Z[j] < air if prev is None else Z[j] < prev[j] - 1e-6
            if skip is not None:
                cut = cut & ~skip[j]
            if not cut.any():
                continue
            grown = _grow_runs(cut)
            if steep is not None:
                grown &= cut | ~steep[j]    # inte upp på en lodrät vägg (höjdkurvorna tar den)
            cut = grown
            if outside is not None:
                cut &= ~outside[j]          # inte klättra upp i luften vid kanten
            runs = _runs(cut)
            # Slå ihop delar när det går fortare att följa ytan över luckan än att
            # lyfta, flytta och gå ner igen (Z är långsam på en 3018)
            merged = []
            for s0, e0 in runs:
                if merged and (xs[s0] - xs[merged[-1][1]] < gap or _follow_cheaper(
                        xs, Z[j], merged[-1][1], s0, feed, plunge, machine)):
                    merged[-1] = (merged[-1][0], e0)
                else:
                    merged.append((s0, e0))
            if not forward:
                merged = [(e0, s0) for s0, e0 in reversed(merged)]
            for s0, e0 in merged:
                lo, hi = min(s0, e0), max(s0, e0)
                rx, rz = _simplify_row(xs[lo:hi + 1], Z[j, lo:hi + 1])
                if s0 > e0:
                    rx, rz = rx[::-1], rz[::-1]
                zlift = None
                if b.z < b.m.safe_z - 1e-6 and b.z <= 0 and math.hypot(rx[0] - b.x, y - b.y) <= gap:
                    # Över det högsta modellen har längs vägen (förr kontrollerades
                    # det inte, och fräsen kunde skära genom en kant mellan raderna)
                    zlift = max(b.z, float(rz[0]),
                                _line_top(Ck, xs, ys, (b.x, b.y), (float(rx[0]), y)))
                    if zlift - max(b.z, float(rz[0])) > 1.0:
                        zlift = None
                if zlift is None:
                    b.rapid_xy(float(rx[0]), y)
                    # Säkert: grovfräsningen kan ha lämnat trappsteg upp till ett skärdjup
                    # över ytan, så snabbt ner bara till strax ovanför materialets ovansida
                    # Efter ett tidigare varv: snabbt ner bara till det högsta som
                    # det varvet lämnade under fräsen här (inte radens lägsta punkt,
                    # då kunde G0 gå rakt ner i material)
                    cleared = 0.0 if prev is None else _local_top(prev, j, s0, rad_i, rad_j)
                    b.plunge(float(rz[0]), cleared)
                else:
                    # Gå över till nästa del på den högsta av de två höjderna
                    b.feed_to(b.x, b.y, zlift)
                    b.feed_to(float(rx[0]), y, zlift)
                    b.feed_to(float(rx[0]), y, float(rz[0]))
                for x, z in zip(rx[1:], rz[1:]):
                    b.feed_to(float(x), y, float(z))
            forward = not forward
        b.retract()
        prev = Z
    b.retract(full=True)
    return b.moves


def _local_top(Z, j, i, ri, rj) -> float:
    """Högsta värdet i Z inom fräsens radie runt (j, i), högst 0 (ovansidan)."""
    w = Z[max(0, j - rj):j + rj + 1, max(0, i - ri):i + ri + 1]
    return float(min(w.max(), 0.0)) if w.size else 0.0


# "offset": varje nivå fräses i ringar inifrån och ut (som en ficka), ett område i
# taget. "rows": rader längs X plus ett varv längs kanterna (0.14.1).
ROUGH_STRATEGY = "offset"
ZONE_MARGIN = 1.0
BAR_GAP = 1.0      # Runt om: så här långt förbi modellens ändar fräses hela tvärsnittet


def _level_regions(C_safe, grid: Grid, z: float):
    """Området där fräsens centrum får gå ner till z, som shapely-ytor."""
    import contourpy
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from .toolpath import polygons_of
    # Kant av "förbjudet" runt rutnätet, så att alla konturer blir slutna
    # Konturen av masken (inte av höjderna): C är ofta språngvis vid lodräta väggar,
    # och en interpolerad höjdkontur hamnar då på fel ställe eller försvinner.
    # Gränsen hamnar en halv ruta utanför tillåtna punkter; C_safe har en rutas
    # marginal mot modellen.
    Z = np.pad((C_safe > z + 1e-9).astype(float), 1, constant_values=1.0)
    xs = np.concatenate([[grid.xs[0] - grid.dx], grid.xs, [grid.xs[-1] + grid.dx]])
    ys = np.concatenate([[grid.ys[0] - grid.dy], grid.ys, [grid.ys[-1] + grid.dy]])
    polys = []
    for line in contourpy.contour_generator(xs, ys, Z, line_type="Separate").lines(0.5):
        if len(line) >= 4:
            q = Polygon(line).buffer(0)
            if not q.is_empty:
                polys.append(q)
    polys.sort(key=lambda q: -q.area)
    out = None
    for q in polys:
        out = q if out is None else out.symmetric_difference(q)
    if out is None:
        return []
    return [q.simplify(0.01) for q in polygons_of(unary_union(out)) if q.area > 1e-3]


def _offset_level(b: PathBuilder, C_safe, grid: Grid, T, z: float, prev: float, step: float,
                  tool: Tool, climb: bool = True) -> None:
    """En nivå av grovfräsningen: ringar inifrån och ut i varje område.

    Jämfört med rader längs X: en nedgång per område i stället för en per rad-
    stycke (Z är långsam på en 3018), och kanterna följs alltid hela vägen runt,
    även smala remsor längs X som raderna kunde missa."""
    from shapely.geometry import LineString
    from shapely.geometry.polygon import orient
    from .toolpath import (polygons_of, ring_coords, start_at_nearest, tour, nested_order,
                           uncut_centres)
    sign = 1.0 if climb else -1.0
    allowed_safe = C_safe <= z + 1e-9
    areas = _level_regions(C_safe, grid, z)
    if not areas:
        return
    plans = []
    for area in areas:
        levels = []
        k = 0
        while k < 2000:
            off = area if k == 0 else area.buffer(-k * step, join_style="round", quad_segs=8)
            ps = [p for p in polygons_of(off) if p.area > 1e-4]
            if k:
                ps = ps + uncut_centres(area, (k - 1) * step, tool.diameter / 2, step,
                                        off if ps else None)
            if not ps:
                break
            levels.append(ps)
            k += 1
        rings = []
        # Inifrån och ut, en gren i taget (se nested_order)
        for p in nested_order(levels, (b.x, b.y)):
            p = orient(p, sign)
            for r in [p.exterior, *p.interiors]:
                c = ring_coords(r)
                if len(c) >= 3:
                    rings.append(c)
        if rings:
            plans.append((area, rings))
    reps = [tuple(r[0][0]) for _, r in plans]
    for k in tour(reps, (b.x, b.y)):
        area, rings = plans[k]
        inside = area.buffer(1e-3)
        first = True
        while rings:
            # Närmaste ring bland de närmast följande (ringarna ligger inifrån och
            # ut; runt en ö tas t.ex. alla ringar närmast ön i en följd)
            window = rings[:6]
            i = min(range(len(window)), key=lambda i: float(np.min(np.hypot(
                window[i][:, 0] - b.x, window[i][:, 1] - b.y))))
            ring = start_at_nearest(rings.pop(i), b.x, b.y)
            sx, sy = float(ring[0][0]), float(ring[0][1])
            d = math.hypot(sx - b.x, sy - b.y)
            if first:
                # Nytt område på samma nivå: ofta små bitar en millimeter bort (t.ex.
                # längs en sluttning). Mata dit om vägen är fri och det går fortare
                # än att lyfta (Z är långsam), annars ett så lågt lyft som möjligt.
                _move_to(b, T, grid, allowed_safe, (sx, sy), z)
                first = False
            elif d > 1e-6:
                link = LineString([(b.x, b.y), (sx, sy)])
                if inside.contains(link) and (d <= 1.5 * tool.diameter or
                                              _feed_cheaper(b, T, grid, (sx, sy), z)):
                    b.feed_to(sx, sy, z)       # kort steg inne i området
                elif inside.contains(link):
                    # Hela området fräst på förra nivån: flytta strax ovanför den
                    h = prev + b.m.clearance
                    b._add(RAPID, b.x, b.y, h)
                    b._add(RAPID, sx, sy, h)
                    b.plunge(z, prev)
                else:
                    _low_hop(b, T, grid, (sx, sy), z)
            for x, y in ring[1:]:
                b.feed_to(float(x), float(y), z)


def roughing(H, grid: Grid, tool: Tool, op, machine) -> Toolpath:
    """Grovfräsning: fräs bort material nivå för nivå och lämna lite kvar."""
    feed = op.feed or tool.feed
    plunge = op.plunge or tool.plunge
    stepdown = op.stepdown or tool.stepdown
    tp = Toolpath(op, tool, op.rpm or tool.rpm)
    allowance = max(op.allowance, 0.0)
    C = tool_contact_map(H, grid, tool, allowance)
    zone_edge = None
    relief = shank_relief(tool, min(op.depth, -float(C.min())))
    if getattr(op, "boundary", "model") == "model":
        C_raw = C
        # Djupare än skärlängden med tjockare skaft: området görs bredare
        # upptill (ner till skärlängden), så att skaftet får plats
        C = limit_to_model(C, grid, tool, relief)
        C0 = C
        C = shank_limit(C, H, grid, tool, rough_open_mask(grid, tool, relief), allowance)
        w = shank_warning(tool, np.maximum(C0, -op.depth), np.maximum(C, -op.depth), op.depth)
        if w:
            tp.warnings.append(w)
        # Ytterkanten av området runt modellen behöver inget eget varv: bara
        # kanter där modellen finns nära (inom två rutor) fräses
        zone_edge = ndimage.maximum_filter(C_raw, size=5, mode="nearest")
    else:
        C0 = C
        C = shank_limit(C, H, grid, tool, None, allowance)
        w = shank_warning(tool, np.maximum(C0, -op.depth), np.maximum(C, -op.depth), op.depth)
        if w:
            tp.warnings.append(w)
    lowest = max(float(C.min()), -op.depth)
    if lowest >= -1e-6:
        tp.warnings.append("Det finns inget att grovfräsa.")
        return tp
    n = int(math.ceil(-lowest / stepdown - 1e-9))
    levels = [lowest * (k + 1) / n for k in range(n)]
    step = max(op.stepover_distance(tool, tool.diameter), grid.dy)
    rows = np.arange(0, grid.ny, max(1, int(round(step / grid.dy))))
    if rows[-1] != grid.ny - 1:
        rows = np.append(rows, grid.ny - 1)
    b = PathBuilder(machine, feed, plunge)
    b.bounds = (0.0, 0.0, float(grid.xs[-1]), float(grid.ys[-1]))
    done_levels: list[float] = []
    # En ruta marginal: konturerna följer inte mellanrummen mellan rutpunkterna
    C_safe = ndimage.maximum_filter(C, size=3, mode="nearest")
    for z in levels:
        progress.step(levels.index(z) / max(len(levels), 1))
        allowed = C <= z + 1e-9           # här får verktyget gå ner till z
        allowed_safe = C_safe <= z + 1e-9  # med en rutas marginal (för längre kopplingar)
        T = _material_map(C, grid, tool, done_levels)
        if ROUGH_STRATEGY == "offset":
            prev = done_levels[-1] if done_levels else 0.0
            _offset_level(b, C_safe, grid, T, z, prev, step, tool, getattr(op, "climb", True))
            done_levels.append(z)
            continue
        # Sträckorna kedjas ihop som en orm: från slutet av en sträcka till en
        # sträcka på nästa rad som nås utan att lyfta. Finns ingen sådan tas
        # närmaste kvarvarande sträcka (med ett så lågt lyft som möjligt).
        by_row = {}
        for ri, j in enumerate(rows):
            for s0, e in _runs(allowed[j]):
                by_row.setdefault(ri, []).append([s0, e, False])
        total = sum(len(v) for v in by_row.values())
        done = 0
        cur_ri = None
        while done < total:
            pick = None
            if cur_ri is not None:
                for nri in (cur_ri + 1, cur_ri - 1):
                    best = None
                    for run in by_row.get(nri, []):
                        if run[2]:
                            continue
                        y = float(grid.ys[rows[nri]])
                        for end, other in ((run[0], run[1]), (run[1], run[0])):
                            pt = (float(grid.xs[end]), y)
                            dd = math.hypot(pt[0] - b.x, pt[1] - b.y)
                            # Bara korta kopplingar (annars blir det ett fullbrett spår)
                            if dd <= 3 * step and (best is None or dd < best[0]) and \
                                    _link_ok(allowed, grid, (b.x, b.y), pt):
                                best = (dd, run, end, other, nri)
                    if best is not None:
                        pick = best
                        break
            linked = pick is not None
            if pick is None:
                best = None
                for ri, runs in by_row.items():
                    y = float(grid.ys[rows[ri]])
                    for run in runs:
                        if run[2]:
                            continue
                        for end, other in ((run[0], run[1]), (run[1], run[0])):
                            dd = math.hypot(float(grid.xs[end]) - b.x, y - b.y)
                            if best is None or dd < best[0]:
                                best = (dd, run, end, other, ri)
                pick = best
            _, run, end, other, ri = pick
            run[2] = True
            done += 1
            y = float(grid.ys[rows[ri]])
            x0, x1 = float(grid.xs[end]), float(grid.xs[other])
            if linked:
                b.feed_to(x0, y, z)
            else:
                _move_to(b, T, grid, allowed_safe, (x0, y), z)
            b.feed_to(x1, y, z)
            cur_ri = ri
        # Ett varv runt kanterna på nivån. Raderna går bara längs X, så en smal
        # remsa som ligger längs X (t.ex. kanten under modellen vid "Bara runt
        # modellen") kunde hamna mellan två rader och aldrig fräsas.
        need = _left_after_rows(allowed, rows, grid, tool)
        if zone_edge is not None:
            need &= zone_edge > z + 1e-4
        _contour_pass(b, C_safe, grid, T, z, tool, need, allowed_safe)
        done_levels.append(z)
    b.retract(full=True)
    tp.moves = b.moves
    return tp


def _disk(grid: Grid, r: float):
    ni = int(math.ceil(r / grid.dx))
    nj = int(math.ceil(r / grid.dy))
    oy, ox = np.mgrid[-nj:nj + 1, -ni:ni + 1]
    return np.hypot(ox * grid.dx, oy * grid.dy) <= r


def _left_after_rows(allowed, rows, grid: Grid, tool: Tool):
    """Var fräsen behöver gå längs kanten: nära material som raderna inte nådde."""
    r = tool.diameter / 2
    centers = np.zeros_like(allowed)
    centers[rows] = allowed[rows]
    disk = _disk(grid, r * 0.95)
    reach = ndimage.binary_dilation(allowed, structure=disk)
    covered = ndimage.binary_dilation(centers, structure=disk)
    left = reach & ~covered
    # Smala strimlor (tunnare än ca 0,5 mm) mellan raderna struntar vi i: de tar
    # finfräsningen. Det sparar många små varv och lyft.
    k = max(1, int(round(0.25 / min(grid.dx, grid.dy))))
    left = ndimage.binary_opening(left, iterations=k)
    return ndimage.binary_dilation(left, structure=_disk(grid, r))


def _contour_pass(b: PathBuilder, C_safe, grid: Grid, T, z: float, tool: Tool, need=None,
                  allowed_safe=None) -> None:
    """Fräs längs kanten av området där fräsen får gå ner till z (grovfräsning),
    bara där raderna lämnat material (``need``)."""
    import contourpy
    gen = contourpy.contour_generator(grid.xs, grid.ys, C_safe, line_type="Separate")
    pieces = []
    min_len = tool.diameter * 0.5
    for line in gen.lines(z + 1e-4):
        if len(line) < 2:
            continue
        segs = [line]
        if need is not None:
            ii = np.clip(np.round(line[:, 0] / grid.dx).astype(int), 0, grid.nx - 1)
            jj = np.clip(np.round(line[:, 1] / grid.dy).astype(int), 0, grid.ny - 1)
            segs = [line[s0:e0 + 1] for s0, e0 in _runs(need[jj, ii])]
        for q in segs:
            if len(q) >= 2 and np.sum(np.hypot(*np.diff(q, axis=0).T)) >= min_len:
                pieces.append(_simplify_xy(q, 0.01))
    while pieces:
        best, d_best, rev = 0, math.inf, False
        for i, q in enumerate(pieces):
            for r, e in ((False, q[0]), (True, q[-1])):
                d = math.hypot(e[0] - b.x, e[1] - b.y)
                if d < d_best:
                    best, d_best, rev = i, d, r
        q = pieces.pop(best)
        if rev:
            q = q[::-1]
        if np.allclose(q[0], q[-1]):
            # Sluten kontur: börja i punkten närmast fräsen
            k = int(np.argmin(np.hypot(q[:-1, 0] - b.x, q[:-1, 1] - b.y)))
            q = np.vstack([q[k:-1], q[:k + 1]])
        _move_to(b, T, grid, allowed_safe, (float(q[0][0]), float(q[0][1])), z)
        for x, y in q[1:]:
            b.feed_to(float(x), float(y), z)


def _dist_to_mask(mask, grid: Grid, x, y) -> float:
    jj, ii = np.nonzero(mask)
    return float(np.min(np.hypot(grid.xs[ii] - x, grid.ys[jj] - y)))


def _material_top(T, grid: Grid, a, b) -> float:
    """Högsta materialet längs a->b. T = kvarvarande materialhöjd, redan vidgad
    med verktygets radie (så att hela fräsen går fri, inte bara mitten)."""
    dist = math.dist(a, b)
    n = max(2, int(dist / (0.5 * min(grid.dx, grid.dy))) + 1)
    xs = np.linspace(a[0], b[0], n)
    ys = np.linspace(a[1], b[1], n)
    top = -np.inf
    for di in (0, 1):
        for dj in (0, 1):
            ii = np.clip(np.floor(xs / grid.dx).astype(int) + di, 0, grid.nx - 1)
            jj = np.clip(np.floor(ys / grid.dy).astype(int) + dj, 0, grid.ny - 1)
            top = max(top, float(T[jj, ii].max()))
    return top


def _material_map(C, grid: Grid, tool: Tool, done_levels) -> np.ndarray:
    """Hur högt material som kan finnas kvar, vidgat med fräsens radie."""
    T = np.zeros_like(C)
    for L in sorted(done_levels, reverse=True):      # -1, -2, -3 ...
        T = np.where(C <= L + 1e-9, L, T)
    r = tool.diameter / 2 + 0.2
    ni = int(math.ceil(r / grid.dx))
    nj = int(math.ceil(r / grid.dy))
    oy, ox = np.mgrid[-nj:nj + 1, -ni:ni + 1]
    foot = np.hypot(ox * grid.dx, oy * grid.dy) <= r
    return ndimage.maximum_filter(T, footprint=foot, mode="nearest")


def _move_to(b: PathBuilder, T, grid: Grid, allowed_safe, target, z):
    """Till nästa sträcka på nivån z: stanna nere och mata dit om vägen inte rör
    modellen och det går fortare än att lyfta, annars ett så lågt lyft som möjligt.

    Z är långsam på en 3018 (300 mm/min), så varje lyft och nedgång kostar ofta
    mer än att mata några centimeter i sidled. Matningen kan ta en remsa orört
    material på vägen (som ett spår); skärdjupet per varv tål det."""
    if allowed_safe is not None and abs(b.z - z) < 1e-6 and \
            _feed_cheaper(b, T, grid, target, z) and _link_ok(allowed_safe, grid, (b.x, b.y), target):
        b.feed_to(target[0], target[1], z)
        return
    _low_hop(b, T, grid, target, z)


def _feed_cheaper(b: PathBuilder, T, grid: Grid, target, z) -> bool:
    m = b.m
    dist = math.hypot(target[0] - b.x, target[1] - b.y)
    feed = max(b.feed, 1.0) / 60.0
    stay = dist / feed
    zr = max(getattr(m, "rapid_z", 500.0), 1.0) / 60.0
    xyr = max(m.rapid_rate, 1.0) / 60.0
    hop = min(getattr(m, "hop_z", m.safe_z), m.safe_z)
    if stay < 2 * m.clearance / zr:                # kortare än minsta lyft upp och ner
        return True
    h = min(_material_top(T, grid, (b.x, b.y), target) + m.clearance, hop)
    here = _material_top(T, grid, target, target) + m.clearance
    lift = (h - b.z) / zr + dist / xyr + max(h - here, 0) / zr + \
        max(here - z, 0) / (max(b.plunge_rate, 1.0) / 60.0) + 0.3
    return stay < lift


def _low_hop(b: PathBuilder, T, grid: Grid, target, z):
    """Flytta till target på nivå z med så lågt lyft som möjligt.

    Fräsen flyttas strax över det högsta material som kan finnas kvar längs vägen
    och går sedan snabbt ner till strax över materialet i målpunkten. Är det inte
    lägre än vanliga lyfthöjden lyfts som vanligt.
    """
    m = b.m
    hop = min(getattr(m, "hop_z", m.safe_z), m.safe_z)
    here = _material_top(T, grid, target, target)
    if b.z >= hop - 1e-6 or not b._inside(*target):
        b.rapid_xy(*target)
        b.plunge(z, here)
        return
    h = _material_top(T, grid, (b.x, b.y), target) + m.clearance
    if h >= hop:
        b.rapid_xy(*target)
        b.plunge(z, here)
        return
    if b.z < h:
        b._add(RAPID, b.x, b.y, h)
    b._add(RAPID, target[0], target[1], h)
    b.plunge(z, here)


def _grow_runs(cut: np.ndarray) -> np.ndarray:
    """Sträckorna av True en ruta längre åt båda hållen (utan att gå runt kanten:
    med np.roll fick rutan i andra änden av materialet också fräsas)."""
    out = cut.copy()
    out[1:] |= cut[:-1]
    out[:-1] |= cut[1:]
    return out


def _runs(mask_row: np.ndarray) -> list[tuple[int, int]]:
    """Sammanhängande sträckor av True: [(start, slut), ...]."""
    m = np.concatenate([[False], mask_row, [False]])
    d = np.diff(m.astype(int))
    starts = np.nonzero(d == 1)[0]
    ends = np.nonzero(d == -1)[0] - 1
    return list(zip(starts, ends))


def _link_ok(allowed, grid: Grid, a, b) -> bool:
    """Kan verktyget gå rakt från a till b på samma nivå utan att skära i modellen?"""
    dist = math.dist(a, b)
    n = max(2, int(dist / min(grid.dx, grid.dy)) + 1)
    xs = np.linspace(a[0], b[0], n)
    ys = np.linspace(a[1], b[1], n)
    ii = np.clip(np.round(xs / grid.dx).astype(int), 0, grid.nx - 1)
    jj = np.clip(np.round(ys / grid.dy).astype(int), 0, grid.ny - 1)
    return bool(allowed[jj, ii].all())


# ---------------------------------------------------------------------- koppling till projektet

# Nycklarna innehåller id(model). Modellen sparas därför också här: så länge den
# finns kvar kan ingen ny modell få samma id (förr kunde en ny modell då få den
# förra modellens höjdkarta).
_cache: dict = {}


def heightmap_for(model, project, res: float):
    """Modellens höjdkarta i materialet (sparas så att den inte räknas om i onödan)."""
    from dataclasses import astuple
    from .model3d import place, rasterize
    s = project.stock
    key = (id(model), astuple(project.model_placement), s.width, s.height, s.thickness, res)
    pl = project.model_placement
    if _cache.get("key") == key:
        return _cache["grid"], _cache["H"]
    P = place(model, project.model_placement, s)
    floor = max(float(P[:, :, 2].min()), -s.thickness)
    if getattr(pl, "rotary", False):
        # Runt om: varje sida fräser bara ner till strax under stångens mitt,
        # resten tas från de andra sidorna
        floor = -(s.thickness / 2 + pl.overlap)
    grid = Grid(s.width, s.height, res)
    H = rasterize(P, grid, floor)
    if getattr(pl, "rotary", False):
        H = np.maximum(H, floor)
        if pl.tab > 0 and getattr(pl, "tab_at", "center") != "ends":
            # Hållpinne längs mittlinjen: delen sitter kvar i stångens ändar även
            # när alla sidor är frästa (annars lossnar den efter vy 3)
            rows = np.abs(grid.ys - s.height / 2) <= pl.tab / 2
            H[rows, :] = np.maximum(H[rows, :], -s.thickness / 2 + pl.tab / 2)
        elif pl.tab > 0:
            # En hållpinne i varje ände, från där modellen sticker ut längst (t.ex.
            # öronen) rakt ut till stångens ände. Den går in en halv pinne i
            # modellen, så att den sitter fast. Pinnarna är fyrkantiga, så det blir
            # samma pinne från alla fyra sidor.
            from .model3d import tab_anchors
            t = pl.tab
            (xl, yl, zl), (xr, yr, zr) = tab_anchors(P, t)
            for xa, xb, yc, zc in ((-1.0, xl + t / 2, yl, zl), (xr - t / 2, s.width + 1.0, yr, zr)):
                rows = np.abs(grid.ys - yc) <= t / 2
                cols = (grid.xs >= xa) & (grid.xs <= xb)
                blk = H[np.ix_(rows, cols)]
                H[np.ix_(rows, cols)] = np.maximum(blk, zc + t / 2)
    band = None
    if getattr(pl, "rotary", False):
        # Runt om: allt mellan modellens ändar (och lite till) fräses bort i hela
        # stångens bredd, så att bara delen, hållpinnen och ändarna blir kvar.
        # Förr fräste banorna bara en fräsradie runt modellen: ändarna växte
        # ihop med delen, pinnen syntes inte och tunna bitar hängde kvar.
        x0, x1 = float(P[:, :, 0].min()), float(P[:, :, 0].max())
        band = (x0 - BAR_GAP, x1 + BAR_GAP, float(s.height))
    _cache.update(key=key, model=model, grid=grid, H=H, outline=None, placed=P, band=band,
                  okey=(id(model), astuple(project.model_placement), s.width, s.height, s.thickness))
    return grid, H


def model_outline():
    """Modellens kontur uppifrån (för senaste höjdkartan), som shapely-yta."""
    if _cache.get("outline") is None and _cache.get("placed") is not None:
        P = _cache["placed"]
        okey = _cache.get("okey")
        if okey is not None and _outline_cache.get("key") == okey:
            _cache["outline"] = _outline_cache["outline"]
        else:
            _cache["outline"] = _outline_raster(P) if len(P) > 20000 else _outline_exact(P)
            _outline_cache.update(key=okey, model=_cache.get("model"),
                                  outline=_cache["outline"])
    return _cache.get("outline")


_outline_cache: dict = {}


def _zone_outline():
    """Modellens kontur med hålen ifyllda: området där fräsningen runt modellen
    arbetar. Ett hål i modellen (t.ex. mitt i en ring) är spill som ska fräsas
    bort; förr räknades det som "utanför modellen" och en pelare stod kvar."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from .toolpath import polygons_of
    outline = model_outline()
    if outline is None or outline.is_empty:
        return outline
    out = unary_union([Polygon(p.exterior) for p in polygons_of(outline)])
    band = _cache.get("band")
    if band is not None:
        from shapely.geometry import box
        x0, x1, h = band
        out = unary_union([out, box(x0, -1.0, x1, h + 1.0)])
    return out


def _outline_exact(P):
    import shapely
    xy = P[:, :, :2]
    a, b = xy[:, 1] - xy[:, 0], xy[:, 2] - xy[:, 0]
    keep = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) > 1e-9
    rings = np.concatenate([xy[keep], xy[keep][:, :1]], axis=1)
    polys = shapely.buffer(shapely.polygons(rings), 0.02, quad_segs=1)
    return shapely.union_all(polys).buffer(-0.02, quad_segs=1)


def _outline_raster(P, res: float = 0.1):
    """Kontur för stora modeller (t.ex. reliefer från bilder med hundratusentals
    trianglar). Att slå ihop alla trianglar tog 10–20 s och fick programmet att
    verka hänga sig; via en höjdkarta tar det en bråkdel av en sekund. Konturen
    blir högst en ruta (0,1 mm) större, aldrig mindre."""
    import contourpy
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from .model3d import rasterize
    x0, y0 = float(P[:, :, 0].min()), float(P[:, :, 1].min())
    x1, y1 = float(P[:, :, 0].max()), float(P[:, :, 1].max())
    res = max(res, math.sqrt((x1 - x0) * (y1 - y0) / 4e6))
    Q = P.copy()
    Q[:, :, 0] -= x0 - 2 * res
    Q[:, :, 1] -= y0 - 2 * res
    g = Grid(x1 - x0 + 4 * res, y1 - y0 + 4 * res, res)
    H = rasterize(Q, g, -1e9)
    mask = (H > -1e8).astype(float)
    rings = []
    for line in contourpy.contour_generator(g.xs, g.ys, mask, line_type="Separate").lines(0.5):
        if len(line) >= 4:
            poly = Polygon(line).buffer(0)
            if not poly.is_empty:
                rings.append(poly)
    rings.sort(key=lambda q: -q.area)
    out = None
    for q in rings:
        out = q if out is None else out.symmetric_difference(q)
    if out is None:
        return None
    from shapely import affinity
    out = unary_union(out).buffer(res, quad_segs=2)
    return affinity.translate(out, x0 - 2 * res, y0 - 2 * res)


def model_zone(grid: Grid, tool: Tool):
    """Mask: modellens kontur plus en fräsradie (där fräsen får arbeta)."""
    import shapely
    outline = _zone_outline()
    if outline is None or outline.is_empty:
        return None
    zone = outline.buffer(tool.diameter / 2 + 0.5, quad_segs=8)
    X, Y = np.meshgrid(grid.xs, grid.ys)
    return shapely.contains_xy(zone, X, Y)


def link_map(C, grid: Grid, tool: Tool, open_mask=None) -> np.ndarray:
    """C för förflyttningar: där fräsen skulle nudda material som står kvar
    (utanför ``open_mask``) får den inte gå under ovansidan."""
    if open_mask is None or open_mask.all():
        return C
    r = tool.diameter / 2
    ni = int(math.ceil(r / grid.dx))
    nj = int(math.ceil(r / grid.dy))
    oy, ox = np.mgrid[-nj:nj + 1, -ni:ni + 1]
    foot = np.hypot(ox * grid.dx, oy * grid.dy) <= r + 1e-9
    blocked = ndimage.binary_dilation(~open_mask, structure=foot)
    return np.where(blocked, np.maximum(C, 0.0), C)


def rough_open_mask(grid: Grid, tool: Tool, relief: float = 0.0):
    """Var grovfräsningen ("Bara runt modellen") tar bort material: fräsens
    område plus en fräsradie. Utanför står materialet kvar till ovansidan.
    None = hela materialet (ingen modellkontur)."""
    import shapely
    outline = _zone_outline()
    if outline is None or outline.is_empty:
        return None
    zone = outline.buffer(tool.diameter + ZONE_MARGIN + relief, quad_segs=8)
    X, Y = np.meshgrid(grid.xs, grid.ys)
    return shapely.contains_xy(zone, X, Y)


def limit_to_model(C, grid: Grid, tool: Tool, relief: float = 0.0):
    """Sätt allt utanför modellens kontur + en fräsradie till 'luft' (0),
    så att bara området runt modellen fräses. ``relief``: lika mycket till
    runt om, för skaftet (se shank_relief)."""
    import shapely
    outline = _zone_outline()
    if outline is None or outline.is_empty:
        return C
    # Remsan runt modellen där fräsens centrum får gå: 1 mm (förr 0,5 mm = bara 2–3
    # rutor, som delades upp i småbitar och gav många lyft)
    zone = outline.buffer(tool.diameter / 2 + ZONE_MARGIN + relief, quad_segs=8)
    X, Y = np.meshgrid(grid.xs, grid.ys)
    mask = shapely.contains_xy(zone, X, Y)
    return np.where(mask, C, np.maximum(C, 0.0))


def resolution_for(project, fine: bool) -> float:
    s = project.stock
    cells = 500_000 if fine else 150_000
    base = 0.1 if fine else 0.2
    return round(max(base, math.sqrt(s.width * s.height / cells)), 3)


def generate_3d(op, tool: Tool, model, project) -> Toolpath:
    from .project import ROUGH3D
    if model is None:
        tp = Toolpath(op, tool, op.rpm or tool.rpm)
        tp.warnings.append("Ingen 3D-modell öppnad.")
        return tp
    grid, H = heightmap_for(model, project, resolution_for(project, op.kind != ROUGH3D))
    if op.kind == ROUGH3D:
        tp = roughing(H, grid, tool, op, project.machine)
    else:
        tp = finishing(H, grid, tool, op, project.machine)
    # Når fräsen inte ner till ytan på en del av modellen är detaljerna för smala:
    # kanterna blir rundade och små detaljer försvinner.
    rotary = getattr(project.model_placement, "rotary", False)
    # Runt om: branta sidor tas från de andra vyerna, så den varningen gäller inte
    outline = model_outline() if op.kind != ROUGH3D and not rotary else None   # grovfräsning lämnar ändå kvar
    if outline is not None and not outline.is_empty:
        C0 = tool_contact_map(H, grid, tool, 0.0)
        import shapely
        X, Y = np.meshgrid(grid.xs, grid.ys)
        inside = shapely.contains_xy(outline.buffer(-0.05), X, Y)
        miss = (C0 - H > 0.15) & inside
        share = miss.sum() / max(inside.sum(), 1)
        if share > 0.05 and tool.type == VBIT:
            # En V-fräs kan inte göra lodräta väggar: foten blir en fas. Det är
            # inget fel i banorna, och en mindre V-fräs hjälper inte.
            tp.warnings.append(
                f"{share * 100:.0f} % av modellens yta når inte {tool.name}: V-fräsen gör "
                f"väggarna sneda ({tool.angle:.0f}°), inte lodräta. Vill du ha raka väggar, "
                "finfräs med en liten planfräs eller kulfräs.")
        elif share > 0.05:
            tp.warnings.append(
                f"{share * 100:.0f} % av modellens yta når inte {tool.name} – detaljerna är "
                "smalare än fräsen, så kanterna blir rundade. Välj en mindre fräs, eller "
                "använd Ficka/V-carve på STL-formerna om modellen har plana ytor och raka väggar.")
    deepest = -float(H.min())
    if deepest > project.stock.thickness + 1e-3:
        tp.warnings.append("Modellen är djupare än materialet.")
    return tp
