"""Slumpade 2D-bearbetningar (profil, ficka, borrning) genom banor, G-kodkontroll
och simulering. Kör fler fall: python -m tests.fuzz2d 0 500"""
import sys, random, math, traceback
import numpy as np
from shapely.geometry import box, Point, Polygon
from shapely import affinity
import shapely
from cnccam.geometry import Shape, Drawing
from cnccam.project import Project, Stock, Operation, PROFILE, POCKET, DRILL, INSIDE, OUTSIDE, ON
from cnccam.toolpath import generate_all, RAPID
from cnccam.tools import default_tools
from cnccam.gcode import write_gcode
from cnccam.simulation import HeightMap, build_steps
from tests.gcode_check import run as gcheck

tools = {t.id: t for t in default_tools()}
class Lib:
    tools = list(tools.values())
    def get(s, i): return tools.get(i)

def star(cx, cy, r1, r2, n):
    pts = [((r1 if k % 2 == 0 else r2) * math.cos(math.pi * k / n) + cx,
            (r1 if k % 2 == 0 else r2) * math.sin(math.pi * k / n) + cy) for k in range(2 * n)]
    return Polygon(pts)

def rand_poly(rng, cx, cy, s):
    k = rng.randrange(5)
    if k == 0: return box(cx - s, cy - s * 0.6, cx + s, cy + s * 0.6)
    if k == 1: return Point(cx, cy).buffer(s, 32)
    if k == 2: return star(cx, cy, s, s * rng.uniform(0.3, 0.7), rng.randint(3, 7))
    if k == 3: return box(cx - s, cy - s, cx + s, cy + s).difference(box(cx, cy, cx + s + 1, cy + s + 1))
    return affinity.rotate(box(cx - s, cy - s * 0.3, cx + s, cy + s * 0.3), rng.uniform(0, 180))

def sh(poly):
    return Shape(np.asarray(poly.exterior.coords), True)

def case(seed):
    rng = random.Random(seed)
    W, H, T = 80, 60, rng.choice([3, 6, 10])
    p = Project(stock=Stock(W, H, T))
    tool = tools[rng.choice(["flat3175", "flat2", "flat1"])]
    kind = rng.choice([PROFILE, PROFILE, POCKET, DRILL])
    side = rng.choice([OUTSIDE, INSIDE]) if kind == PROFILE else OUTSIDE
    polys = []
    n = rng.randint(1, 3)
    for i in range(n):
        s = rng.choice([rng.uniform(0.3, 1.5), rng.uniform(3, 12)])
        cx = 15 + i * 25 + rng.uniform(-2, 2); cy = 30 + rng.uniform(-5, 5)
        polys.append(rand_poly(rng, cx, cy, s))
    if rng.random() < 0.3 and n > 1:   # two close parts
        q = polys[0]
        polys[1] = affinity.translate(q, q.bounds[2] - q.bounds[0] + rng.uniform(0.2, 3.0), 0)
    if rng.random() < 0.35 and polys[0].area > 30:   # hål i första delen
        c = polys[0].representative_point()
        hole = rand_poly(rng, c.x, c.y, rng.uniform(1.0, 4.0))
        if polys[0].buffer(-0.5).contains(hole):
            polys.append(hole)
    polys = [q.buffer(0) for q in polys if q.is_valid or q.buffer(0).geom_type == "Polygon"]
    polys = [q for q in polys if q.geom_type == "Polygon" and not q.is_empty]
    keep = []
    for q in polys:
        if all(not q.intersects(k) or k.contains(q) or q.contains(k) for k in keep):
            # överlappande former hoppas över, men hål (helt inuti) är ok
            if all(not (q.intersects(k) and not (k.contains(q) or q.contains(k))) for k in keep):
                keep.append(q)
    polys = [k for k in keep if not any(k.boundary.intersects(o.boundary) for o in keep if o is not k)]
    circ = {}
    if kind == DRILL:
        polys = []
        for i in range(rng.randint(1, 4)):
            cr = rng.choice([0.5, 1.0, 1.6, 2.5, 4.0, 8.0])
            cx, cy = 12 + i * 18, 30 + rng.uniform(-8, 8)
            polys.append(Point(cx, cy).buffer(cr, 64)); circ[len(polys) - 1] = (cx, cy, cr)
    shapes_ = [sh(q) for q in polys]
    for k, c in circ.items():
        shapes_[k].circle = c
    d = Drawing(shapes_)
    depth = rng.choice([0.5, 1.5, T, T + 0.3])
    op = Operation(kind, tool.id, shape_ids=list(range(len(polys))), depth=depth, side=side)
    op.ramp = rng.random() < 0.6
    op.lead_in = kind == PROFILE and rng.random() < 0.5
    op.tabs = rng.choice([0, 0, 2, 4]) if kind == PROFILE and side == OUTSIDE and depth >= T else 0
    op.tab_height = rng.choice([0.6, 1.0, 2.0])
    op.corner_relief = rng.choice(["off", "off", "dogbone", "tbone"])
    op.allowance = rng.choice([0, 0, 0.2])
    op.climb = rng.random() < 0.8
    op.stepdown = rng.choice([None, 0.5, 2.0])
    p.operations = [op]
    desc = f"seed={seed} {kind}/{side} tool={tool.id} T={T} depth={depth} ramp={op.ramp} lead={op.lead_in} tabs={op.tabs}/{op.tab_height} relief={op.corner_relief} allow={op.allowance} climb={op.climb} n={len(polys)}"
    problems = []
    tps = generate_all(p, d, Lib())
    tp = tps[-1]
    zs = [m.z for m in tp.moves]
    if any(not np.isfinite([m.x, m.y, m.z]).all() for m in tp.moves):
        problems.append("NaN i banan")
    if zs and min(zs) < -depth - 0.011:
        problems.append(f"för djupt {min(zs)}")
    g = write_gcode([tp], p)
    errs = gcheck(g)[1]
    if errs: problems.append(f"G-kod: {errs[:3]}")
    hm = HeightMap(p.stock, 0.1)
    for s in build_steps(tps, p.machine.rapid_rate, p.machine.accel, p.machine.limits()):
        hm.apply(s)
    if hm.collisions: problems.append(f"snabbförflyttning i material: {hm.collisions[:2]}")
    X, Y = np.meshgrid(hm.xs, hm.ys)
    tol = 0.12 + op.allowance * 0  # rutnät
    from cnccam.toolpath import region_from_shapes
    union = shapely.union_all(polys)
    region = region_from_shapes([sh(q) for q in polys])
    cut = hm.z < -0.02
    if kind == PROFILE and side == OUTSIDE:
        prot = region.buffer(op.allowance - tol)
    elif kind == PROFILE and side == INSIDE:
        prot = box(-1, -1, W + 1, H + 1).difference(union.buffer(-op.allowance + tol))
    elif kind == DRILL:
        big = [Point(c[0], c[1]).buffer(max(c[2], tool.diameter / 2) + tol) for c in circ.values()]
        prot = box(-1, -1, W + 1, H + 1).difference(shapely.union_all(big))
    else:
        prot = box(-1, -1, W + 1, H + 1).difference(region.buffer(-op.allowance + tol))
    if op.corner_relief != "off":
        prot = prot.difference(shapely.union_all([q.exterior for q in polys]).buffer(tool.diameter * 1.6))
    inside = shapely.contains_xy(prot, X, Y)
    bad = cut & inside
    if bad.sum() > 0:
        j, i = np.argwhere(bad)[0]
        problems.append(f"skär i delen: {bad.sum()} rutor, t.ex. ({hm.xs[i]:.2f},{hm.ys[j]:.2f}) z={hm.z[j,i]:.2f}")
    if hm.holder and depth <= tool.flute_len():
        problems.append(f"skaft/hylsa: {hm.holder}")
    return desc, problems, tp.warnings

if __name__ == "__main__":
    a, b = int(sys.argv[1]), int(sys.argv[2])
    nbad = 0
    for seed in range(a, b):
        try:
            desc, probs, warns = case(seed)
        except Exception as e:
            desc, probs, warns = f"seed={seed}", ["UNDANTAG " + "".join(traceback.format_exception_only(e)).strip()], []
        if probs:
            nbad += 1
            print(desc); [print("   ", x) for x in probs]
    print("klart", b - a, "fall,", nbad, "med problem")
