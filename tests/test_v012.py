"""Tester för 0.12: trokoider, 2-opt, waterline, färre lyft och bildimport."""
import math

import numpy as np
import pytest
from shapely.geometry import Point, Polygon, box

from cnccam.geometry import Shape, Drawing, load_drawing
from cnccam.project import Operation, Project, Stock, POCKET, VCARVE, DRILL, FINISH3D
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate, tour, RAPID, PLUNGE


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def _path_len(P, order, start=(0, 0)):
    c, s = start, 0.0
    for i in order:
        s += math.dist(c, P[i])
        c = P[i]
    return s


def test_tour_is_permutation_and_beats_nearest_neighbour():
    rng = np.random.default_rng(3)
    P = [tuple(p) for p in rng.uniform(0, 200, (60, 2))]
    o = tour(P, (0, 0))
    assert sorted(o) == list(range(60))
    left, c, nn = list(range(60)), (0, 0), []
    while left:
        k = min(left, key=lambda i: math.dist(c, P[i]))
        left.remove(k)
        nn.append(k)
        c = P[k]
    assert _path_len(P, o) < _path_len(P, nn)


def test_drill_order_uses_tour(lib):
    pts = [(x, y) for x in range(5, 100, 10) for y in range(5, 60, 10)]
    shapes = [Shape(np.array([(x + 1 * math.cos(a), y + 1 * math.sin(a))
                              for a in np.linspace(0, 2 * math.pi, 13)]), True, (x, y, 1.0))
              for x, y in pts]
    t = lib.get("flat3175")
    tp = generate(Operation(DRILL, t.id, shape_ids=list(range(len(shapes))), depth=2), t,
                  Drawing(shapes), Project(stock=Stock(110, 70, 6)))
    holes = [(m.x, m.y) for a, m in zip(tp.moves, tp.moves[1:]) if m.kind == PLUNGE and m.z < -1]
    travel = sum(math.dist(a, b) for a, b in zip(holes, holes[1:]))
    # 60 hål med 10 mm avstånd: en bra ordning är nära 59 × 10 mm
    assert travel < 59 * 10 * 1.15


def test_trochoid_in_narrow_slot(lib):
    from cnccam.simulation import simulate
    t = lib.get("flat3175")
    W = 4.0
    pts = np.array([(5, 5), (60, 5), (60, 5 + W), (5 + W, 5 + W), (5 + W, 40), (5, 40), (5, 5)])
    p = Project(stock=Stock(70, 50, 6))
    op = Operation(POCKET, t.id, shape_ids=[0], depth=3, strategy="adaptive", stepdown=1.24,
                   stepover=0.4)
    tp = generate(op, t, Drawing([Shape(pts, True)]), p)
    mv = tp.moves
    straight = [b for a, b in zip(mv, mv[1:]) if b.kind == PLUNGE and b.z < -0.01
                and abs(a.x - b.x) < 1e-6 and abs(a.y - b.y) < 1e-6]
    assert len(straight) <= 1
    hm = simulate([tp], p.stock, resolution=0.25)
    inner = Polygon(pts).buffer(-0.3)
    bad = tot = 0
    for j in range(hm.z.shape[0]):
        for i in range(hm.z.shape[1]):
            if inner.contains(Point((i + .5) * hm.res, (j + .5) * hm.res)):
                tot += 1
                bad += hm.z[j, i] > -2.9
    assert bad / tot < 0.005
    # Aldrig utanför spåret
    outer = Polygon(pts).buffer(-t.diameter / 2 + 0.02)
    for m in mv:
        if m.z < -0.01:
            assert outer.buffer(0.01).contains(Point(m.x, m.y))


def test_vcarve_few_lifts(lib):
    # Sex ringar (som bokstaven O): varje ring ska fräsas klart med få lyft
    shapes = []
    for k in range(6):
        cx = 12 + k * 18
        a = np.linspace(0, 2 * math.pi, 73)
        shapes.append(Shape(np.column_stack([cx + 7 * np.cos(a), 15 + 7 * np.sin(a)]), True))
        shapes.append(Shape(np.column_stack([cx + 3 * np.cos(a), 15 + 3 * np.sin(a)]), True))
    tool = lib.get("vbit60")
    tp = generate(Operation(VCARVE, tool.id, shape_ids=list(range(len(shapes))), depth=3,
                            stepdown=1), tool, Drawing(shapes), Project(stock=Stock(120, 30, 6)))
    lifts = sum(1 for a, b in zip(tp.moves, tp.moves[1:]) if b.kind == RAPID and b.z > a.z + 0.5)
    assert lifts <= 6 * 2 + 2


def test_waterline_cleans_steep_walls(lib, tmp_path):
    import trimesh
    from cnccam.model3d import load_stl
    from cnccam.simulation import simulate
    from cnccam.toolpath3d import heightmap_for
    path = tmp_path / "kula.stl"
    trimesh.creation.icosphere(subdivisions=4, radius=10).export(path)
    model = load_stl(path)
    p = Project(stock=Stock(30, 30, 10))
    p.model_placement.depth = 9
    ball = lib.get("ball3175")
    grid, H = heightmap_for(model, p, 0.2)
    gy, gx = np.gradient(H, grid.dy, grid.dx)
    # Branta partier där raderna (längs X) går tvärs i höjdled: lutning i Y
    steep = (np.abs(gy) > 1.2) & (np.abs(gx) < 0.5) & (H > -8)
    assert steep.sum() > 50
    left = {}
    for d in ("x", "xw"):
        op = Operation(FINISH3D, ball.id, depth=10, stepover=0.6, direction=d, boundary="stock")
        tp = generate(op, ball, None, p, model)
        hm = simulate([tp], p.stock, resolution=0.2)
        n = min(hm.z.shape[0], H.shape[0]), min(hm.z.shape[1], H.shape[1])
        diff = hm.z[:n[0], :n[1]] - H[:n[0], :n[1]]
        left[d] = float(np.mean(diff[steep[:n[0], :n[1]]]))
    assert left["xw"] < left["x"] * 0.6


def test_image_vectorize(tmp_path):
    from PIL import Image, ImageDraw
    from cnccam import image as ci
    im = Image.new("RGB", (400, 200), "white")
    dr = ImageDraw.Draw(im)
    dr.ellipse((20, 20, 180, 180), fill="black")
    dr.ellipse((60, 60, 140, 140), fill="white")
    dr.rectangle((220, 40, 380, 160), fill="black")
    im.save(tmp_path / "logo.png")
    g, _ = ci.load_gray(tmp_path / "logo.png")
    assert 0.3 < ci.auto_threshold(g) < 0.7
    n = ci.make_vector(tmp_path / "logo.png", tmp_path / "logo.dxf", width=80)
    assert n == 3
    d = load_drawing(tmp_path / "logo.dxf")
    widths = sorted(round(s.bounds()[2] - s.bounds()[0]) for s in d.shapes)
    assert widths == [16, 32, 32]
    assert all(s.closed for s in d.shapes)


def test_image_relief_and_lithophane(tmp_path):
    from PIL import Image
    import trimesh
    from cnccam import image as ci
    from cnccam.model3d import load_stl, model_size, model_shapes, place, ModelPlacement
    g = np.tile(np.linspace(0, 255, 300), (150, 1)).astype(np.uint8)
    Image.fromarray(g).save(tmp_path / "grad.png")
    sz = ci.make_relief(tmp_path / "grad.png", tmp_path / "r.stl", width=60, depth=3)
    assert sz[0] == pytest.approx(60) and sz[1] == pytest.approx(30, abs=0.5)
    assert sz[2] == pytest.approx(3, abs=0.05)
    m = trimesh.load(tmp_path / "r.stl")
    assert m.is_watertight
    tris = load_stl(tmp_path / "r.stl")
    # Relief: ljust (höger) högt
    top = tris[:, :, 2].max(axis=1)
    right = tris[:, :, 0].mean(axis=1) > 55
    left = tris[:, :, 0].mean(axis=1) < 5
    assert top[right].max() > 2.5 and top[left & (top > 0.01)].max() < 0.5
    # Kontur ur stora modeller går snabbt och blir en rektangel
    shapes = model_shapes(place(tris, ModelPlacement(), Stock(70, 40, 6)))
    assert len(shapes) == 1
    x0, y0, x1, y1 = shapes[0].bounds()
    assert x1 - x0 == pytest.approx(60, abs=0.3)
    # Litofan: mörkt tjockt, tunnast min_thickness
    ci.make_relief(tmp_path / "grad.png", tmp_path / "l.stl", width=60, depth=3,
                   mode=ci.LITHOPHANE, min_thickness=0.8)
    tl = load_stl(tmp_path / "l.stl")
    topl = tl[:, :, 2].max(axis=1)
    rl = tl[:, :, 0].mean(axis=1) > 59
    assert topl[rl].max() == pytest.approx(0.8, abs=0.1)
    assert model_size(tl)[2] == pytest.approx(3, abs=0.05)
