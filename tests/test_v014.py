"""Tester för 0.14: rättelser från granskningen."""
import math

import numpy as np
import pytest

from cnccam.gcode import _fit
from cnccam.geometry import Shape, Drawing
from cnccam.project import Operation, Project, Stock, POCKET, VCARVE
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate
from cnccam.toolpath3d import _simplify_row


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def _dev(pts, poly):
    P, out, best = np.array(pts), np.array(poly), None
    best = np.full(len(P), np.inf)
    for a, b in zip(out, out[1:]):
        ab = b - a
        t = np.clip(((P - a) @ ab) / max(ab @ ab, 1e-12), 0, 1)
        best = np.minimum(best, np.linalg.norm(P - (a + t[:, None] * ab), axis=1))
    return best.max()


def test_gcode_line_merge_keeps_gentle_curves():
    x = np.arange(0, 30, 0.1)
    z = np.sqrt(1000 ** 2 - (x - 15) ** 2) - 1000        # flack kupol, R 1000 mm
    pts = [(float(a), 10.0, float(b)) for a, b in zip(x, z)]
    items = _fit(pts)
    assert _dev(pts, [pts[0]] + [it[1] for it in items]) < 0.003   # förr 0,11 mm


def test_simplify_row_douglas_peucker():
    x = np.arange(0, 30, 0.1)
    z = np.sqrt(500 ** 2 - (x - 15) ** 2) - 500
    rx, rz = _simplify_row(x, z)
    assert len(rx) < len(x) / 3
    assert np.max(np.abs(np.interp(x, rx, rz) - z)) < 0.006


def test_adaptive_no_rapid_through_island(lib):
    from cnccam.simulation import simulate
    U = np.array([(5, 5), (65, 5), (65, 55), (45, 55), (45, 20), (25, 20), (25, 55), (5, 55), (5, 5)])
    p = Project(stock=Stock(70, 60, 8))
    t = lib.get("flat3175")
    op = Operation(POCKET, t.id, shape_ids=[0], depth=6, stepdown=1.24, strategy="adaptive")
    tp = generate(op, t, Drawing([Shape(U, True)]), p)
    assert not simulate([tp], p.stock, resolution=0.1).collisions


def test_vcarve_flat_bottom_is_flat(lib):
    from cnccam.simulation import simulate
    from shapely.geometry import box
    import shapely
    p = Project(stock=Stock(40, 30, 6))
    t = lib.get("vbit90")
    sq = Shape(np.array([(5, 5), (35, 5), (35, 25), (5, 25), (5, 5)], float), True)
    tp = generate(Operation(VCARVE, t.id, shape_ids=[0], depth=1.0), t, Drawing([sq]), p)
    hm = simulate([tp], p.stock, resolution=0.05)
    X, Y = np.meshgrid(hm.xs, hm.ys)
    m = shapely.contains_xy(box(5, 5, 35, 25).buffer(-1.3), X, Y)
    assert hm.z[m].mean() < -0.95                        # förr -0,71 (åsar)


def test_stop_waits_for_hold(tmp_path):
    import time
    from cnccam.sender import GrblSender, Program
    from tests.fake_grbl import FakeGrbl
    g = FakeGrbl()
    s = GrblSender()
    s.connect(g, wait_welcome=1)
    s.start(Program.from_text("\n".join(f"G1 X{i} F100" for i in range(3000))))
    time.sleep(0.3)
    s.status.state = "Run"
    t0 = time.time()
    s.stop()
    # Återställning först efter paus (Hold:0), och inga rader efter den
    rt = g.realtime
    assert b"!" in rt and rt.index(b"!") < rt.index(b"\x18")
    assert time.time() - t0 >= 0.3
    n = len(g.lines)
    time.sleep(0.2)
    assert len(g.lines) == n
    s.disconnect()


@pytest.mark.parametrize("boundary", ["model", "stock"])
def test_rough_around_model_cuts_all_four_sides(lib, tmp_path, boundary):
    """Banan runt modellen får inte tappa en kant (0.14: nederkanten saknades)."""
    import trimesh
    import shapely
    from shapely.geometry import box
    from cnccam.model3d import load_stl
    from cnccam.project import ROUGH3D
    from cnccam.simulation import simulate
    from cnccam.toolpath3d import model_outline
    m = trimesh.creation.box((100, 40, 3))
    m.apply_translation((50, 20, 1.5))
    m.export(tmp_path / "platta.stl")
    model = load_stl(tmp_path / "platta.stl")
    p = Project(stock=Stock(110, 50, 10))
    p.model_placement.depth = 9
    t = lib.get("flat3175")
    tp = generate(Operation(ROUGH3D, t.id, depth=9, stepover=0.45, stepdown=1.04,
                            boundary=boundary), t, None, p, model)
    hm = simulate([tp], p.stock, resolution=0.1)
    assert not hm.collisions
    x0, y0, x1, y1 = model_outline().bounds
    X, Y = np.meshgrid(hm.xs, hm.ys)
    for b in (box(x0 + 3, y0 - 1.9, x1 - 3, y0 - 0.3), box(x0 + 3, y1 + 0.3, x1 - 3, y1 + 1.9),
              box(x0 - 1.9, y0 + 3, x0 - 0.3, y1 - 3), box(x1 + 0.3, y0 + 3, x1 + 1.9, y1 - 3)):
        m_ = shapely.contains_xy(b, X, Y)
        assert (hm.z[m_] < -8.5).mean() > 0.95


def test_outline_of_big_model_is_fast():
    import time
    from cnccam.model3d import place, ModelPlacement
    from cnccam.toolpath3d import _outline_raster, _outline_exact
    from cnccam import image as ci
    h = np.zeros((300, 600))
    h[50:250, 100:500] = 2.0
    tris = ci.heightfield_triangles(h, 120.0)
    assert len(tris) > 300_000
    t0 = time.time()
    o = _outline_raster(tris)
    assert time.time() - t0 < 3
    assert o.area == pytest.approx(120.0 * 59.8, rel=0.01)
