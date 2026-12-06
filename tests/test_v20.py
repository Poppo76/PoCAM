"""2.0: klicka i 3D-modellen.

* Klick på ett golv, en vägg, ett hål eller en kant ger rätt sorts bearbetning
  med exakt det djup som modellen har (Z i fräsen = Z i STL-filen vid 1:1).
* Fickor i fickan blir egna nivåer, öar lämnas kvar, hål blir borrning.
* Planing går ut över materialets kant.
* Modellen kan vändas fritt (lägg en yta uppåt/nedåt), och det sparas i projektet.
"""
import math
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import Point

from cnccam import stlpick as sp
from cnccam.geometry import Drawing
from cnccam.model3d import ModelPlacement, place, orientation, model_size
from cnccam.project import POCKET, PROFILE, DRILL, Operation, Project, Stock
from cnccam.sketch import item_shapes, poly_item
from cnccam.tools import Tool, ToolLibrary
from cnccam.toolpath import generate, FEED, PLUNGE

from stl_shapes import terrace, hole_block


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def _pocket_block():
    """60 × 40 × 10 mm. Ficka 4 mm (X 20–40, Y 10–30) med en ö (X 28–32, Y 18–22,
    hela höjden) och en djupare ficka 7 mm (X 36–40, Y 18–22)."""
    xs = [0, 20, 28, 32, 36, 40, 60]
    ys = [0, 10, 18, 22, 30, 40]
    H = np.zeros((5, 6))
    H[1:4, 1:5] = -4
    H[2, 2] = 0
    H[2, 4] = -7
    return terrace(xs, ys, H, -10)


def _click(tris, x, y, rect, z=50.0, d=(0, 0, -1)):
    h = sp.ray_hit(tris, (x, y, z), d)
    assert h is not None
    return sp.analyze(tris, h[0], h[1], rect)


# ------------------------------------------------------------------ strålar
def test_ray_hit_and_height():
    t = _pocket_block()
    k, p, uv = sp.ray_hit(t, (25, 15, 30), (0, 0, -1))
    assert p[2] == pytest.approx(-4)
    assert np.allclose(sp.point_on(t[k], uv), p)
    assert sp.height_at(t, 30, 20) == pytest.approx(0)       # ön
    assert sp.height_at(t, 38, 20) == pytest.approx(-7)
    assert sp.height_at(t, 100, 100) is None
    # Från sidan träffas ytterväggen
    k, p, _ = sp.ray_hit(t, (-20, 5, -5), (1, 0, 0))
    assert p[0] == pytest.approx(0)


# ------------------------------------------------------------------ fickor
def test_click_pocket_floor_gives_exact_depth_island_and_levels():
    pick = _click(_pocket_block(), 25, 15, (0, 0, 60, 40))
    assert pick.kind == "flat" and pick.floor == pytest.approx(-4)
    s = pick.suggestions[0]
    assert s.action == sp.POCKET_ACT and s.depth == 4.0
    region = s.polys[0]
    assert region.area == pytest.approx(400 - 16, abs=1e-3)    # ön är ett hål
    assert len(region.interiors) == 1
    assert not region.contains(Point(30, 20))                   # ön lämnas kvar
    assert region.contains(Point(38, 20))                        # den djupare fickan ingår
    assert region.bounds == pytest.approx((20, 10, 40, 30), abs=0.01)
    # Den djupare fickan som egen nivå
    assert len(s.levels) == 1
    d, polys = s.levels[0]
    assert d == 7.0 and polys[0].area == pytest.approx(16, abs=0.05)
    # Bara den här nivån finns som andra val
    assert pick.suggestions[1].levels == []


def test_click_pocket_wall_and_island_wall_give_same_pocket():
    t = _pocket_block()
    rect = (0, 0, 60, 40)
    k, p, _ = sp.ray_hit(t, (30, 15, -2), (-1, 0, 0))            # fickans vägg vid X 20
    wall = sp.analyze(t, k, p, rect)
    assert wall.kind == "wall" and wall.floor == pytest.approx(-4)
    assert wall.suggestions[0].action == sp.POCKET_ACT
    k, p, _ = sp.ray_hit(t, (24, 20, -2), (1, 0, 0))             # öns vägg vid X 28
    isl = sp.analyze(t, k, p, rect)
    assert isl.suggestions[0].depth == 4.0
    assert isl.suggestions[0].polys[0].area == pytest.approx(384, abs=1e-3)


def test_top_surface_needs_nothing():
    pick = _click(_pocket_block(), 5, 5, (0, 0, 60, 40))
    assert pick.kind == "flat" and pick.suggestions == []
    assert "ovansida" in pick.info


# ------------------------------------------------------------------ hål
def test_through_hole_becomes_drill_with_circle():
    t = hole_block(30, -8, 2.5)
    k, p, _ = sp.ray_hit(t, (15, 15, 2), (0.3, 0.1, -1))          # snett ner i hålet
    pick = sp.analyze(t, k, p, (0, 0, 30, 30))
    assert pick.kind == "wall"
    s = pick.suggestions[0]
    assert s.action == sp.DRILL_ACT and s.through
    assert s.depth == 8.0
    cx, cy, r = s.circle
    assert (cx, cy) == pytest.approx((15, 15), abs=1e-6) and r == pytest.approx(2.5, abs=0.005)


def test_blind_hole_bottom():
    t = hole_block(30, -8, 1.5, depth=3)
    pick = _click(t, 15.3, 15.1, (0, 0, 30, 30))
    assert pick.kind == "flat" and pick.floor == pytest.approx(-3)
    s = pick.suggestions[0]
    assert s.action == sp.DRILL_ACT and not s.through and s.depth == 3.0
    assert s.circle[2] == pytest.approx(1.5, abs=0.005)
    assert pick.suggestions[1].action == sp.POCKET_ACT


# ------------------------------------------------------------------ plana ytor och kanter
def _ledge():
    """Ett block 40 × 30 × 10 med en upphöjd mitt (X 10–30, Y 8–22) i ovansidan
    och en avsats 3 mm ner runt om."""
    xs, ys = [0, 10, 30, 40], [0, 8, 22, 30]
    H = np.full((3, 3), -3.0)
    H[1, 1] = 0
    return terrace(xs, ys, H, -10)


def test_click_ledge_faces_down_to_it_over_the_edge():
    t = _ledge()
    pick = _click(t, 3, 3, (0, 0, 40, 30))
    s = pick.suggestions[0]
    assert s.action == sp.FACE_ACT and s.depth == 3.0
    poly = s.polys[0]
    assert poly.area == pytest.approx(40 * 30 - 20 * 14, abs=0.05)
    assert poly.bounds == pytest.approx((0, 0, 40, 30), abs=0.01)


def test_click_raised_wall_gives_face_and_profile_at_ledge_depth():
    t = _ledge()
    k, p, _ = sp.ray_hit(t, (5, 15, -1), (1, 0, 0))               # mittens vägg vid X 10
    pick = sp.analyze(t, k, p, (0, 0, 40, 30))
    acts = {s.action: s for s in pick.suggestions}
    assert acts[sp.FACE_ACT].depth == 3.0
    prof = acts[sp.PROFILE_ACT]
    assert prof.depth == 3.0 and not prof.through
    assert prof.polys[0].bounds == pytest.approx((10, 8, 30, 22), abs=0.01)


def test_outer_wall_through_gives_cut_out():
    t = _pocket_block()
    k, p, _ = sp.ray_hit(t, (-20, 5, -5), (1, 0, 0))
    pick = sp.analyze(t, k, p, (0, 0, 60, 40))
    assert [s.action for s in pick.suggestions] == [sp.PROFILE_ACT]
    s = pick.suggestions[0]
    assert s.through and s.depth == 10.0
    assert s.polys[0].bounds == pytest.approx((0, 0, 60, 40), abs=0.01)


def test_facing_pocket_runs_over_the_stock_edge(lib):
    from shapely.geometry import box
    t = _ledge()
    pick = _click(t, 3, 3, (0, 0, 40, 30))
    spec = poly_item(pick.suggestions[0].polys, "Plana")
    shapes = item_shapes(spec)
    p = Project(stock=Stock(40, 30, 10))
    tool = lib.get("flat3175")
    op = Operation(POCKET, tool.id, shape_ids=list(range(len(shapes))), depth=3, stepdown=1.5)
    tp_in = generate(op, tool, Drawing(shapes), p)
    op.overhang = True
    tp_out = generate(op, tool, Drawing(shapes), p)
    cut = lambda tp: [m for m in tp.moves if m.kind in (FEED, PLUNGE) and m.z < -0.01]
    xs_in = [m.x for m in cut(tp_in)]
    xs_out = [m.x for m in cut(tp_out)]
    r = tool.diameter / 2
    assert min(xs_in) >= r - 1e-3                    # utan: fräsen stannar innanför
    assert min(xs_out) < 0 and max(xs_out) > 40      # med: ut över kanten
    assert min(m.z for m in tp_out.moves) == pytest.approx(-3)
    # Mitten (upphöjningen) skärs aldrig i
    mid = box(10, 8, 30, 22).buffer(r - 1e-3)
    assert not any(mid.contains(Point(m.x, m.y)) for m in cut(tp_out))


# ------------------------------------------------------------------ vända modellen
def test_align_matrix():
    for n in [(1, 0, 0), (0, -1, 0), (0, 0, -1), (0, 0, 1), (1, 2, 3)]:
        R = sp.align_matrix(n, (0, 0, 1))
        v = R @ (np.array(n, float) / np.linalg.norm(n))
        assert np.allclose(v, (0, 0, 1))
        assert np.allclose(R @ R.T, np.eye(3)) and np.linalg.det(R) == pytest.approx(1)
    # Upp och ner blir exakt (inga avrundningsfel kvar i matrisen)
    m = np.array(sp.clean_matrix(sp.align_matrix((0, 0, -1), (0, 0, 1)))).reshape(3, 3)
    assert set(np.abs(m).ravel()) <= {0.0, 1.0} and (m @ (0, 0, -1))[2] == 1.0


def test_orient_is_used_and_saved(tmp_path):
    t = hole_block(30, -8, 1.5, depth=3)
    pl = ModelPlacement()
    pl.orient = sp.clean_matrix(sp.align_matrix((1, 0, 0), (0, 0, 1)))   # höger sida upp
    stock = Stock(60, 60, 40)
    placed = place(t, pl, stock)
    assert model_size(placed) == pytest.approx((8, 30, 30))
    assert placed[:, :, 2].max() == pytest.approx(0)
    p = Project(stock=stock)
    p.model_placement = pl
    p.save(tmp_path / "p.json")
    q = Project.load(tmp_path / "p.json")
    assert q.model_placement.orient == pl.orient
    assert np.allclose(orientation(q.model_placement), orientation(pl))
    hash(tuple(q.model_placement.__dict__.values()))      # används som nyckel i 3D


def test_poly_item_follows_moves():
    from shapely.geometry import box
    poly = box(10, 10, 20, 15).difference(box(12, 12, 14, 13))
    spec = poly_item([poly], "Ficka")
    sh = item_shapes(spec)
    assert len(sh) == 2 and sh[0].layer == "STL klick"
    spec["x"] += 5
    sh2 = item_shapes(spec)
    assert np.allclose(sh2[0].points[:, 0], sh[0].points[:, 0] + 5)
    c = poly_item([Point(5, 6).buffer(2)], "Hål", (5, 6, 2))
    assert item_shapes(c)[0].circle == pytest.approx((5, 6, 2))


# ------------------------------------------------------------------ huvudfönstret
def _window(tmp_path, tris, stock=(70, 50, 12)):
    pytest.importorskip("PySide6.QtWidgets")
    import trimesh
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None:
        pytest.skip("Ingen Qt")
    from cnccam.gui.main_window import MainWindow
    fn = tmp_path / "m.stl"
    trimesh.Trimesh(vertices=tris.reshape(-1, 3), faces=np.arange(len(tris) * 3).reshape(-1, 3),
                    process=False).export(fn)
    w = MainWindow()
    w.library = ToolLibrary(tmp_path / "tools.json")
    w.panel.lib = w.library
    s = w.project.stock
    s.width, s.height, s.thickness = stock
    assert w.load_model_file(str(fn))
    return w


def test_window_click_pocket_makes_ops_with_model_depth(tmp_path):
    w = _window(tmp_path, _pocket_block() + np.array([0, 0, 10.0]))   # STL: botten på 0
    pm = w.placed_model
    assert w.project.model_placement.is_true_scale()
    assert pm[:, :, 2].max() == pytest.approx(0) and pm[:, :, 2].min() == pytest.approx(-10)
    assert w.scale_status() == ("✓ 1:1: Z i fräsen = Z i STL-filen", False)
    x0, y0 = pm[:, :, 0].min(), pm[:, :, 1].min()
    k, p, uv = sp.ray_hit(pm, (x0 + 25, y0 + 15, 20), (0, 0, -1))
    menu = w.model_clicked(k, p, uv, None)
    texts = [a.text() for a in menu.actions()]
    assert texts[0] == "Z −4 mm under materialets ovansida"
    assert "I STL-filen: Z 6 mm" in texts
    ops = w.apply_suggestion(w._last_pick.suggestions[0])
    assert [o.depth for o in ops] == [4.0, 7.0] and ops[1].start_depth == 4.0
    assert all(o in w.project.operations for o in ops)
    assert w.generate(wait=True)
    tps = {tp.operation.id: tp for tp in w.toolpaths}
    assert min(m.z for m in tps[ops[0].id].moves) == pytest.approx(-4.0, abs=1e-9)
    assert min(m.z for m in tps[ops[1].id].moves) == pytest.approx(-7.0, abs=1e-9)


def test_window_hole_and_scale_status(tmp_path):
    w = _window(tmp_path, hole_block(30, -8, 1.5, depth=3), stock=(40, 40, 10))
    pm = w.placed_model
    cx = (pm[:, :, 0].min() + pm[:, :, 0].max()) / 2
    cy = (pm[:, :, 1].min() + pm[:, :, 1].max()) / 2
    k, p, uv = sp.ray_hit(pm, (cx + 0.3, cy, 20), (0, 0, -1))
    w.model_clicked(k, p, uv, None)
    ops = w.apply_suggestion(w._last_pick.suggestions[0])
    assert ops[0].kind == DRILL and ops[0].depth == 3.0
    shp = w.drawing.shapes[ops[0].shape_ids[0]]
    assert shp.circle[2] == pytest.approx(1.5, abs=0.005)
    # Skalad modell: varning och knappen Gör 1:1
    w.project.model_placement.scale = 0.5
    w._apply_model()
    text, warn = w.scale_status()
    assert warn and "skala 50 %" in text
    w.make_true_scale()
    assert w.project.model_placement.is_true_scale()
    assert not w.scale_status()[1]


def test_window_flip_and_face(tmp_path):
    w = _window(tmp_path, hole_block(30, -8, 1.5, depth=3), stock=(40, 40, 40))
    w.flip_model("flip")
    pm = w.placed_model
    # Upp och ner: hålet går nu upp från undersidan, ovansidan är slät (botten)
    assert sp.height_at(pm, pm[:, :, 0].mean(), pm[:, :, 1].mean()) == pytest.approx(0)
    w.flip_model("flip")
    assert np.allclose(w.project.model_placement.orient, np.eye(3).ravel())
    w.face_model((1, 0, 0), up=True)                    # en sida uppåt
    assert model_size(w.placed_model) == pytest.approx((8, 30, 30))
    w.flip_model("turn")
    assert w.project.model_placement.rot_z == 90


def test_loading_tall_model_keeps_true_z(tmp_path):
    w = _window(tmp_path, _pocket_block(), stock=(70, 50, 6))   # 10 mm hög, 6 mm material
    pl = w.project.model_placement
    assert pl.depth == 0 and pl.is_true_scale()
    assert w.placed_model[:, :, 2].min() == pytest.approx(-10)
    # 2.1: materialet görs så tjockt att modellen ryms (modellen plattas inte till)
    assert w.project.stock.thickness == 10
    assert w.scale_status()[0].startswith("✓ 1:1")
    # Väljer man tunnare material själv blir det en varning, Z är kvar
    w.project.stock.thickness = 6
    w._apply_model()
    text, warn = w.scale_status()
    assert "materialet är bara" in text
    assert w.placed_model[:, :, 2].min() == pytest.approx(-10)
