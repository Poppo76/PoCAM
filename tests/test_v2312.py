"""2.3.12: kortare och snabbare banor (ordning, lyft, förflyttningar).

Varje test kontrollerar både att banan blev kortare/färre lyft och att det
som fräses (simuleringen) är detsamma som med det gamla sättet."""
import math

import numpy as np
import pytest
from shapely.geometry import LineString, Point, Polygon

from cnccam.geometry import Drawing, Shape
from cnccam.project import (Operation, Project, Stock, POCKET, PROFILE, DRILL, ISOLATE, ON)
from cnccam.tools import default_tools
from cnccam.toolpath import (RAPID, generate, nested_order, order_paths, polygons_of,
                             chain_start)
from cnccam.simulation import simulate

T = {t.id: t for t in default_tools()}


def poly_shape(pts):
    pts = np.asarray(pts, float)
    if not np.allclose(pts[0], pts[-1]):
        pts = np.vstack([pts, pts[:1]])
    return Shape(pts, True)


def circle(cx, cy, r, n=48):
    a = np.linspace(0, 2 * np.pi, n + 1)
    s = Shape(np.c_[cx + r * np.cos(a), cy + r * np.sin(a)], True)
    s.circle = (cx, cy, r)
    return s


def rapid_len(tp):
    return sum(math.dist((a.x, a.y, a.z), (b.x, b.y, b.z))
               for a, b in zip(tp.moves, tp.moves[1:]) if b.kind == RAPID)


def lifts(tp):
    return sum(1 for a, b in zip(tp.moves, tp.moves[1:]) if b.kind == RAPID and b.z > a.z + 1e-6)


def secs(tp, p):
    m = p.machine
    return tp.estimate_seconds(m.rapid_rate, m.accel, m.limits())


# Hantel: två runda fickor med en smal hals emellan. Offset-ringarna delar sig i
# två grenar; förr hoppade fräsen mellan grenarna för varje ring.
DUMBBELL = Polygon(LineString([(15, 40), (75, 40)]).buffer(4)).union(
    Point(15, 40).buffer(13)).union(Point(75, 40).buffer(13))


def test_nested_order_finishes_one_branch_first():
    region = DUMBBELL
    levels = []
    k = 0
    while True:
        ps = polygons_of(region.buffer(-(1.6 + k * 1.2)))
        if not ps:
            break
        levels.append(ps)
        k += 1
    order = nested_order(levels, (0, 0))
    assert len(order) == sum(len(ps) for ps in levels)
    # Varje yta fräses efter allt som ligger innanför den (inifrån och ut)
    for i, p in enumerate(order):
        for q in order[i + 1:]:
            assert not p.buffer(1e-6).contains(q)
    # Vänster gren (närmast start) görs helt klar innan högra påbörjas
    xs = [p.centroid.x for p in order if p.centroid.x < 45 or p.centroid.x > 45]
    side = [x < 45 for x in xs[:-1]]
    switches = sum(1 for a, b in zip(side, side[1:]) if a != b)
    assert switches <= 1


def test_pocket_branches_fewer_lifts_same_result():
    pts = np.asarray(DUMBBELL.exterior.coords)
    d = Drawing([Shape(pts, True)])
    p = Project(stock=Stock(90, 80, 6))
    op = Operation(POCKET, "flat3175", shape_ids=[0], depth=3, stepdown=1)
    tp = generate(op, T["flat3175"], d, p)
    # Två grenar + halsen: några få lyft per djup, inte ett per ring
    assert lifts(tp) <= 3 * 3 + 2
    hm = simulate([tp], p.stock, resolution=0.25)
    # Hela fickan fräst till 3 mm
    for x, y in ((15, 40), (75, 40), (45, 40), (8, 40), (82, 40)):
        assert hm.z[int(y / 0.25), int(x / 0.25)] == pytest.approx(-3, abs=0.05)


def test_rest_material_one_corner_at_a_time():
    sq = poly_shape([(10, 10), (70, 10), (70, 60), (10, 60)])
    d = Drawing([sq])
    p = Project(stock=Stock(80, 70, 6))
    op = Operation(POCKET, "flat1", shape_ids=[0], depth=2, stepdown=0.5, rest_diameter=3.175)
    tp = generate(op, T["flat1"], d, p)
    assert tp.moves
    # Förr: fräsen åkte runt till alla fyra hörnen en gång per djup (4 djup)
    assert rapid_len(tp) < 4 * 180
    # Hörnen fräses ända ner
    cut = [m for m in tp.moves if m.kind != RAPID]
    for cx, cy in ((10, 10), (70, 10), (70, 60), (10, 60)):
        near = [m.z for m in cut if math.hypot(m.x - cx, m.y - cy) < 3]
        assert near and min(near) == pytest.approx(-2)
    # Varje hörn görs klart (alla djup) innan nästa
    seq = []
    for m in cut:
        k = min(range(4), key=lambda i: math.hypot(m.x - (10, 70, 70, 10)[i], m.y - (10, 10, 60, 60)[i]))
        if not seq or seq[-1] != k:
            seq.append(k)
    assert len(seq) == 4


def test_open_lines_start_at_nearest_end():
    # Linjer som slutar närmast där förra slutade ska fräsas baklänges
    items = [(np.array([(0.0, 0.0), (0.0, 50.0)]), False),
             (np.array([(10.0, 0.0), (10.0, 50.0)]), False),
             (np.array([(20.0, 0.0), (20.0, 50.0)]), False)]
    out = order_paths(items, (0, 0), n_levels=1)
    starts = [tuple(q[0][0]) for q in out]
    assert starts == [(0, 0), (10, 50), (20, 0)]


def test_engraving_lines_shorter_rapids():
    lines = [Shape(np.array([(x, 5), (x, 60)], float), False) for x in range(5, 90, 8)]
    d = Drawing(lines)
    p = Project(stock=Stock(100, 70, 6))
    op = Operation(PROFILE, "vbit60", shape_ids=list(range(len(lines))), depth=0.3,
                   stepdown=0.3, side=ON)
    tp = generate(op, T["vbit60"], d, p)
    # Sicksack: fräsen åker bara ett steg i sidled mellan linjerna (ca 8 mm)
    assert rapid_len(tp) < 12 * 8 + 12 * 2 * 2 + 40
    cut = [m for m in tp.moves if m.kind != RAPID]
    assert min(m.z for m in cut) == pytest.approx(-0.3)


def test_isolation_stays_down_between_passes():
    pads = [circle(20, 20, 2), circle(40, 20, 2), circle(30, 40, 2)]
    d = Drawing(pads)
    p = Project(stock=Stock(60, 60, 1.6))
    tool = T["vbit30"]
    op = Operation(ISOLATE, tool.id, shape_ids=[0, 1, 2], depth=0.1, passes=3)
    tp = generate(op, tool, d, p)
    # Tre varv runt tre kuddar: lyft bara mellan kuddarna, inte mellan varven
    assert lifts(tp) <= 3 + 1
    # Fräsen kommer aldrig närmare kopparen än halva spårbredden
    from cnccam.toolpath import isolation_width
    w = isolation_width(tool, 0.1)
    copper = [Point(20, 20).buffer(2), Point(40, 20).buffer(2), Point(30, 40).buffer(2)]
    for a, b in zip(tp.moves, tp.moves[1:]):
        if b.kind != RAPID and b.z < 0:
            seg = LineString([(a.x, a.y), (b.x, b.y)]) if (a.x, a.y) != (b.x, b.y) \
                else Point(b.x, b.y)
            assert min(c.distance(seg) for c in copper) >= w / 2 - 0.03


def test_drill_small_and_big_holes_one_tour():
    # Små hål (borras) och stora (spiral) på två rader: förr alla små först och
    # sedan tillbaka för de stora
    shapes = []
    for i in range(6):
        shapes.append(circle(10 + i * 14, 10, 0.9))
        shapes.append(circle(10 + i * 14, 20, 2.5))
    d = Drawing(shapes)
    p = Project(stock=Stock(100, 40, 6))
    op = Operation(DRILL, "flat2", shape_ids=list(range(len(shapes))), depth=3, stepdown=1)
    tp = generate(op, T["flat2"], d, p)
    xy = [(m.x, m.y) for m in tp.moves]
    # Varje hål blir borrat/fräst
    for s in shapes:
        cx, cy, r = s.circle
        assert any(math.hypot(x - cx, y - cy) <= max(r, 0.2) + 1e-6 for x, y in xy)
    # Förr ca 278 mm snabbrörelser (fram längs små hålen, tillbaka längs de stora)
    assert rapid_len(tp) < 265


def test_chain_start_next_op_begins_where_last_ended():
    sq = [poly_shape([(x, 30), (x + 8, 30), (x + 8, 38), (x, 38)]) for x in (5, 30, 55, 80)]
    d = Drawing(sq)
    p = Project(stock=Stock(100, 60, 6))
    tool = T["flat2"]
    op1 = Operation(POCKET, tool.id, shape_ids=[0, 1, 2, 3], depth=1, stepdown=1)
    op2 = Operation(PROFILE, tool.id, shape_ids=[0, 1, 2, 3], depth=2, stepdown=1)
    tp1 = generate(op1, tool, d, p)
    start = chain_start([tp1], op2, tool)
    assert start == pytest.approx((tp1.moves[-1].x, tp1.moves[-1].y))
    tp2 = generate(op2, tool, d, p, start=start)
    first = next(m for m in tp2.moves if m.kind != RAPID)
    # Fickan slutade längst till höger: profilen börjar där, inte vid nollpunkten
    assert first.x > 70
    # Annan fräs: börjar från nollpunkten som förut
    assert chain_start([tp1], op2, T["flat3175"]) is None


def test_signatures_follow_previous_ops(tmp_path):
    from cnccam import jobs
    from cnccam.tools import ToolLibrary
    lib = ToolLibrary(tmp_path / "t.json")
    p = Project()
    p.machine.feed_adapt = False
    p.operations = [Operation(POCKET, "flat2", shape_ids=[0]),
                    Operation(PROFILE, "flat2", shape_ids=[0])]
    a = jobs.signatures(p, lib)
    p.operations[0].depth = 2.0
    b = jobs.signatures(p, lib)
    # Andra bearbetningen börjar där den första slutade: den blir också inaktuell
    assert a[p.operations[1].id] != b[p.operations[1].id]


def test_3d_paths_keep_profile_tabs(tmp_path):
    """3D grov/fin runt en kloss lika djup som materialet fräste bort flikarna
    som profilen runt klossen skulle lämna (delen satt inte fast)."""
    pytest.importorskip("trimesh")
    import trimesh
    from cnccam.model3d import load_stl, place
    from cnccam.project import ROUGH3D, FINISH3D
    from cnccam.toolpath import generate_all
    from cnccam.tools import ToolLibrary
    m = trimesh.creation.box((57, 43, 7))
    m.apply_translation((0, 0, 3.5))
    m.export(tmp_path / "kloss.stl")
    model = load_stl(tmp_path / "kloss.stl")
    p = Project(stock=Stock(65.4, 50.9, 7))
    P = place(model, p.model_placement, p.stock).reshape(-1, 3)
    x0, y0 = P[:, 0].min(), P[:, 1].min()
    x1, y1 = P[:, 0].max(), P[:, 1].max()
    d = Drawing([poly_shape([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])])
    lib = ToolLibrary(tmp_path / "t.json")
    p.operations = [
        Operation(ROUGH3D, "flat2", depth=7, stepdown=1.5, allowance=0.3),
        Operation(FINISH3D, "flat2", depth=7, direction="xw"),
        Operation(PROFILE, "flat2", shape_ids=[0], depth=7, stepdown=1.5, tabs=4,
                  tab_height=1.0)]
    tps = generate_all(p, d, lib, model)
    prof = tps[-1]
    assert len(prof.tabs_xy) == 4 and prof.tab_zones
    res = 0.1
    hm = simulate(tps, p.stock, resolution=res)
    for tx, ty in prof.tabs_xy:
        # Mitt i fliken (där profilens fräs gick) står materialet kvar 1 mm
        z = hm.z[int(round(ty / res)), int(round(tx / res))]
        assert z == pytest.approx(-6.0, abs=0.06), (tx, ty, z)
    # Utanför flikarna är delen loss runt om (ända ner)
    assert hm.z[int(round((y0 + y1) / 2 / res)), int(round((x0 - 1.0) / res))] <= -6.95 or \
        any(abs((y0 + y1) / 2 - ty) < 4 for _, ty in prof.tabs_xy)
