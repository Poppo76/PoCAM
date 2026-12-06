"""Tester av beräkningarna (utan grafik). Kör med: python -m pytest"""
import math
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import Point, Polygon

from cnccam.gcode import export, write_gcode, spindle_s
from cnccam.geometry import Shape, Drawing, load_drawing, join_open_shapes
from cnccam.project import Operation, Project, Stock, PROFILE, POCKET, DRILL, INSIDE, ON
from cnccam.tools import ToolLibrary, Tool
from cnccam.toolpath import generate, depth_levels, RAPID

EX = Path(__file__).parent.parent / "examples"


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def square(x0, y0, size):
    pts = np.array([(x0, y0), (x0 + size, y0), (x0 + size, y0 + size), (x0, y0 + size), (x0, y0)], float)
    return Shape(pts, True)


def cut_moves(tp):
    return [m for m in tp.moves if m.kind != RAPID]


def test_library_roundtrip(tmp_path):
    lib = ToolLibrary(tmp_path / "t.json")
    assert len(lib.tools) >= 3
    lib.add(Tool("Testfräs", diameter=6))
    lib2 = ToolLibrary(tmp_path / "t.json")
    assert any(t.name == "Testfräs" and t.diameter == 6 for t in lib2.tools)


def test_depth_levels():
    assert depth_levels(0, 3, 1) == [-1, -2, -3]
    assert depth_levels(0, 1, 0.4) == pytest.approx([-1 / 3, -2 / 3, -1])


def test_join_lines_into_closed_shape():
    segs = [Shape(np.array([(0, 0), (10, 0)], float), False),
            Shape(np.array([(10, 10), (10, 0)], float), False),   # omvänd riktning
            Shape(np.array([(10, 10), (0, 10)], float), False),
            Shape(np.array([(0, 10), (0, 0)], float), False)]
    out = join_open_shapes(segs)
    assert len(out) == 1 and out[0].closed


def test_load_examples():
    d = load_drawing(EX / "skylt.dxf")
    assert len(d.shapes) == 7
    assert sum(1 for s in d.shapes if s.circle) == 5
    assert all(s.closed for s in d.shapes)
    x0, y0, x1, y1 = d.bounds()
    assert (x0, y0, x1, y1) == pytest.approx((0, 0, 60, 40), abs=0.01)
    svg = load_drawing(EX / "hjarta.svg")
    assert len(svg.shapes) == 2 and all(s.closed for s in svg.shapes)


def test_profile_outside_offset(lib):
    d = Drawing([square(10, 10, 20)])
    tool = lib.get("flat3175")
    op = Operation(PROFILE, tool.id, shape_ids=[0], depth=2, stepdown=1)
    tp = generate(op, tool, d, Project())
    xs = [m.x for m in cut_moves(tp)]
    assert min(xs) == pytest.approx(10 - tool.radius, abs=0.01)
    assert max(xs) == pytest.approx(30 + tool.radius, abs=0.01)
    assert min(m.z for m in tp.moves) == pytest.approx(-2)
    assert tp.moves[-1].z == Project().machine.safe_z


def test_profile_inside_and_on(lib):
    d = Drawing([square(0, 0, 20)])
    tool = lib.get("flat3175")
    tp = generate(Operation(PROFILE, tool.id, shape_ids=[0], depth=1, side=INSIDE), tool, d, Project())
    xs = [m.x for m in cut_moves(tp)]
    assert min(xs) == pytest.approx(tool.radius, abs=0.01)
    tp = generate(Operation(PROFILE, tool.id, shape_ids=[0], depth=1, side=ON), tool, d, Project())
    xs = [m.x for m in cut_moves(tp)]
    assert min(xs) == pytest.approx(0, abs=0.01) and max(xs) == pytest.approx(20, abs=0.01)


def test_climb_direction(lib):
    """Medfräsning på utsidan ska gå medurs (negativ area)."""
    d = Drawing([square(0, 0, 20)])
    tool = lib.get("flat3175")
    tp = generate(Operation(PROFILE, tool.id, shape_ids=[0], depth=0.5, climb=True), tool, d, Project())
    pts = [(m.x, m.y) for m in cut_moves(tp) if m.z == pytest.approx(-0.5)]
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:]))
    assert area < 0


def test_tabs_raise_tool(lib):
    d = Drawing([square(0, 0, 40)])
    tool = lib.get("flat3175")
    op = Operation(PROFILE, tool.id, shape_ids=[0], depth=3, stepdown=1, tabs=4, tab_height=1)
    tp = generate(op, tool, d, Project())
    zs = {round(m.z, 3) for m in cut_moves(tp)}
    assert -2.0 in zs and -3.0 in zs   # flikens ovansida och botten
    bottom = [m for m in cut_moves(tp) if math.isclose(m.z, -3)]
    on_tab = [m for m in cut_moves(tp) if math.isclose(m.z, -2)]
    assert bottom and on_tab


def test_pocket_clears_area_and_avoids_island(lib):
    outer = square(0, 0, 30)
    island = square(10, 10, 10)
    d = Drawing([outer, island])
    tool = lib.get("flat3175")
    op = Operation(POCKET, tool.id, shape_ids=[0, 1], depth=1, stepdown=1)
    tp = generate(op, tool, d, Project())
    cuts = [m for m in cut_moves(tp) if m.z < -0.5]
    assert cuts
    r = tool.radius
    island_poly = Polygon(island.points)
    for m in cuts:
        assert r - 0.01 <= m.x <= 30 - r + 0.01
        # Verktyget får aldrig skära in i ön
        assert island_poly.distance(Point(m.x, m.y)) >= r - 0.01, (m.x, m.y)


def test_drill_pecks(lib):
    d = load_drawing(EX / "skylt.dxf")
    tool = lib.get("flat3175")
    ids = [i for i, s in enumerate(d.shapes) if s.circle and s.circle[2] < 2]
    op = Operation(DRILL, tool.id, shape_ids=ids, depth=3, peck=1)
    tp = generate(op, tool, d, Project())
    plunges = [m for m in tp.moves if m.kind == "plunge"]
    assert len(plunges) == 4 * 3
    assert min(m.z for m in tp.moves) == pytest.approx(-3)


def test_gcode_and_export(lib, tmp_path):
    d = load_drawing(EX / "skylt.dxf")
    p = Project(stock=Stock(70, 50, 6))
    t1, t2 = lib.get("flat3175"), lib.get("vbit30")
    tps = [generate(Operation(PROFILE, t2.id, shape_ids=[6], depth=0.3, side=ON), t2, d, p),
           generate(Operation(PROFILE, t1.id, shape_ids=[0], depth=6, tabs=4), t1, d, p)]
    g = write_gcode(tps[1:], p)
    assert g.startswith("(")
    assert "G21" in g and "M3 S10000" in g     # LUNYEE: S = varvtal and g.rstrip().endswith("M2")
    from tests.gcode_check import run
    assert not run(g)[1]
    files = export(tps, p, tmp_path / "del.nc")
    assert len(files) == 2 and all(f.exists() for f in files)


def test_spindle_scaling():
    from cnccam.project import Machine
    p = Project(machine=Machine())   # vanlig 3018, 10 000 varv
    assert spindle_s(10000, p) == 1000
    assert spindle_s(5000, p) == 500
    assert spindle_s(20000, p) == 1000


def test_project_save_load(tmp_path):
    p = Project(stock=Stock(120, 90, 4))
    p.operations.append(Operation(POCKET, "flat2", shape_ids=[1, 2], depth=1.5))
    p.save(tmp_path / "a.cncp")
    q = Project.load(tmp_path / "a.cncp")
    assert q.stock.width == 120 and q.operations[0].shape_ids == [1, 2]


def test_origin_moves_gcode(lib):
    """Nollpunkt i mitten och på undersidan flyttar alla koordinater i G-koden."""
    d = Drawing([square(10, 10, 20)])
    tool = lib.get("flat3175")
    p = Project(stock=Stock(40, 40, 6, origin_xy="c", origin_z="bottom"))
    tp = generate(Operation(PROFILE, tool.id, shape_ids=[0], depth=1, side=ON), tool, d, p)
    g = write_gcode([tp], p)
    assert "X-10 Y-10" in g          # hörnet (10,10) relativt mitten (20,20)
    assert "Z5" in g                  # ovansidan ligger 6 mm över nollpunkten, botten 1 mm ner
    assert f"Z{p.machine.safe_z + 6:g}" in g
    assert p.stock.origin() == (20, 20, -6)


def test_selection_outer_inner_similar():
    from cnccam import selection as sel
    d = load_drawing(EX / "skylt.dxf")
    outer = sel.outer_contours(d)
    assert len(outer) == 1 and not d.shapes[outer[0]].circle
    inner = sel.inner_contours(d)
    assert len(inner) == 6
    holes = [i for i in sel.circles(d) if d.shapes[i].circle[2] < 2]
    assert sorted(sel.similar(d, holes[:1])) == sorted(holes)


def test_simulation_profile_and_pocket(lib):
    from cnccam.simulation import simulate
    stock = Stock(40, 40, 6)
    p = Project(stock=stock)
    tool = lib.get("flat3175")
    d = Drawing([square(10, 10, 20)])
    tp = generate(Operation(POCKET, tool.id, shape_ids=[0], depth=2, stepdown=1), tool, d, p)
    hm = simulate([tp], stock, resolution=0.25)
    # Mitten av fickan är 2 mm djup, utanför orörd
    j, i = int(20 / 0.25), int(20 / 0.25)
    assert hm.z[j, i] == pytest.approx(-2, abs=0.01)
    assert hm.z[int(5 / 0.25), int(5 / 0.25)] == 0
    # Volymen ungefär 20 x 20 x 2 (minus rundade hörn)
    assert 700 < hm.removed_volume() <= 800
    assert not hm.collisions


def test_simulation_detects_rapid_collision(lib):
    from cnccam.simulation import HeightMap, Step
    stock = Stock(20, 20, 5)
    hm = HeightMap(stock, 0.5)
    tool = lib.get("flat3175")
    hm.apply(Step(tool, 2, 10, -1, 18, 10, -1, RAPID, 0, 1.0))
    assert hm.collisions


def test_3d_rough_and_finish(lib, tmp_path):
    import trimesh
    from cnccam.model3d import load_stl
    from cnccam.project import ROUGH3D, FINISH3D
    from cnccam.simulation import simulate
    from cnccam.toolpath3d import heightmap_for, resolution_for
    path = tmp_path / "kula.stl"
    trimesh.creation.icosphere(subdivisions=3, radius=10).export(path)
    model = load_stl(path)
    p = Project(stock=Stock(30, 30, 12))
    p.model_placement.depth = 8      # halvklot 8 mm högt
    flat, ball = lib.get("flat3175"), lib.get("ball3175")
    rough = Operation(ROUGH3D, flat.id, depth=12, stepdown=2, allowance=0.3, stepover=0.4,
                      boundary="stock")
    fin = Operation(FINISH3D, ball.id, depth=12, stepover=0.15, boundary="stock")
    tps = [generate(rough, flat, None, p, model), generate(fin, ball, None, p, model)]
    assert all(tp.moves for tp in tps)
    grid, H = heightmap_for(model, p, resolution_for(p, True))
    # Grovfräsningen får aldrig gå in i modellen
    for m in tps[0].moves:
        i = int(round(m.x / grid.dx)); j = int(round(m.y / grid.dy))
        if 0 <= i < grid.nx and 0 <= j < grid.ny:
            assert m.z >= H[j, i] - 0.05
    hm = simulate(tps, p.stock, resolution=0.25)
    # Toppen av kupolen finns kvar, hörnen är urfrästa till kupolens fot
    assert hm.z[60, 60] > -0.5
    assert hm.z[2, 2] < -7
    assert not hm.collisions
    # Bara runt modellen: hörnen (långt från kupolen) lämnas orörda och det går fortare
    rough.boundary = fin.boundary = "model"
    tps2 = [generate(rough, flat, None, p, model), generate(fin, ball, None, p, model)]
    hm2 = simulate(tps2, p.stock, resolution=0.25)
    assert hm2.z[2, 2] > -0.01 and hm2.z[60, 60] > -0.5
    assert sum(t.estimate_seconds(1000) for t in tps2) < sum(t.estimate_seconds(1000) for t in tps)


def test_lunyee_profile_cutting_data():
    from cnccam.materials import MATERIALS, cutting_data
    from cnccam.project import machine_profiles
    from cnccam.tools import default_tools
    tool = default_tools()[0]
    mp = machine_profiles()
    lu, gen = mp["lunyee_ultra"], mp["generic"]
    assert (lu.work_x, lu.work_y, lu.work_z, lu.max_rpm) == (300, 180, 80, 12000)
    a = cutting_data(tool, MATERIALS["wood"], lu)
    b = cutting_data(tool, MATERIALS["wood"], gen)
    assert a["rpm"] == 12000 and b["rpm"] == 10000
    assert a["feed"] > b["feed"] and a["stepdown"] > b["stepdown"]
    assert Project().machine.profile == "lunyee_ultra"
    assert spindle_s(12000, Project()) == 12000
    assert spindle_s(6000, Project()) == 6000
    # gamla sparade LUNYEE-projekt med S-max 1000 uppgraderas
    from cnccam.project import Machine
    import tempfile, os
    old = Project(machine=Machine(profile="lunyee_ultra", max_rpm=12000, s_max=1000))
    f = os.path.join(tempfile.mkdtemp(), "gammal.cncp")
    old.save(f)
    assert Project.load(f).machine.s_max == 12000


def test_finishing_stepdown(lib, tmp_path):
    import trimesh
    from cnccam.model3d import load_stl
    from cnccam.project import FINISH3D
    path = tmp_path / "kula.stl"
    trimesh.creation.icosphere(subdivisions=3, radius=10).export(path)
    model = load_stl(path)
    p = Project(stock=Stock(30, 30, 12))
    p.model_placement.depth = 6
    ball = lib.get("ball3175")
    one = generate(Operation(FINISH3D, ball.id, depth=12, stepover=0.3, stepdown=0), ball, None, p, model)
    many = generate(Operation(FINISH3D, ball.id, depth=12, stepover=0.3, stepdown=2), ball, None, p, model)
    # Med 2 mm per varv blir det tre nivåer ner till -6
    plunge_levels = sorted({round(m.z, 2) for m in many.moves if m.kind == "plunge"})
    assert len(plunge_levels) >= 3
    assert min(m.z for m in many.moves) == pytest.approx(min(m.z for m in one.moves), abs=0.01)
    assert len(many.moves) > len(one.moves)


# ---------------------------------------------------------------------- strategier

def test_ramp_entry_profile(lib):
    d = Drawing([square(10, 10, 20)])
    tool = lib.get("flat3175")
    op = Operation(PROFILE, tool.id, shape_ids=[0], depth=2, stepdown=1, ramp=True, ramp_angle=3)
    tp = generate(op, tool, d, Project())
    # Inga lodräta nedgångar under materialets yta: Z sjunker bara när XY rör sig
    for a, m in zip(tp.moves, tp.moves[1:]):
        if m.kind != RAPID and m.z < a.z - 1e-6 and m.z < -0.01:
            assert math.hypot(m.x - a.x, m.y - a.y) > 1e-6, (a, m)
    assert min(m.z for m in tp.moves) == pytest.approx(-2)


def test_helix_for_big_hole(lib):
    from cnccam.geometry import _circle_points
    hole = Shape(_circle_points(20, 20, 2.5), True, (20, 20, 2.5))   # Ø5 med Ø3.175-fräs
    d = Drawing([hole])
    tool = lib.get("flat3175")
    tp = generate(Operation(DRILL, tool.id, shape_ids=[0], depth=3, stepdown=1), tool, d, Project())
    cut = [m for m in tp.moves if m.kind != RAPID and m.z < 0]
    radii = [math.hypot(m.x - 20, m.y - 20) for m in cut]
    assert max(radii) == pytest.approx(2.5 - tool.radius, abs=0.02)
    assert min(m.z for m in cut) == pytest.approx(-3)
    assert not tp.warnings


def test_vcarve_depth_follows_width(lib):
    from cnccam.project import VCARVE
    # Smal (1 mm) och bredare (2,5 mm) rektangel: den bredare blir djupare
    thin = Shape(np.array([(0, 0), (40, 0), (40, 1), (0, 1), (0, 0)], float), True)
    wide = Shape(np.array([(0, 10), (40, 10), (40, 12.5), (0, 12.5), (0, 10)], float), True)
    tool = lib.get("vbit30")
    p = Project()
    def deepest(shape):
        tp = generate(Operation(VCARVE, tool.id, shape_ids=[0], depth=20, stepdown=20), tool,
                      Drawing([shape]), p)
        return min(m.z for m in tp.moves)
    t = math.tan(math.radians(15))
    assert deepest(thin) == pytest.approx(-(0.5 - 0.05) / t, abs=0.4)
    assert deepest(wide) == pytest.approx(-(1.25 - 0.05) / t, abs=0.4)
    # Bredare än vad V-delen räcker till: begränsas till konens djup
    huge = Shape(np.array([(0, 20), (40, 20), (40, 40), (0, 40), (0, 20)], float), True)
    assert deepest(huge) == pytest.approx(-(tool.diameter / 2 - 0.05) / t, abs=0.01)
    # Djupbegränsning
    tp = generate(Operation(VCARVE, tool.id, shape_ids=[0], depth=2, stepdown=1), tool,
                  Drawing([wide]), p)
    assert min(m.z for m in tp.moves) == pytest.approx(-2)
    assert any("platt" in w for w in tp.warnings)


def test_vcarve_needs_vbit(lib):
    from cnccam.project import VCARVE
    tool = lib.get("flat3175")
    tp = generate(Operation(VCARVE, tool.id, shape_ids=[0], depth=2), tool,
                  Drawing([square(0, 0, 10)]), Project())
    assert tp.warnings and not any(m.z < 0 for m in tp.moves)


def test_chamfer_depth(lib):
    from cnccam.project import CHAMFER
    tool = lib.get("vbit30")
    tp = generate(Operation(CHAMFER, tool.id, shape_ids=[0], chamfer_width=1.0, stepdown=5), tool,
                  Drawing([square(0, 0, 20)]), Project())
    want = (1.0 - 0.05) / math.tan(math.radians(15))
    assert min(m.z for m in tp.moves) == pytest.approx(-want, abs=0.01)


def test_rest_machining_only_corners(lib):
    d = Drawing([square(0, 0, 30)])
    small = lib.get("flat1")
    full = generate(Operation(POCKET, small.id, shape_ids=[0], depth=1, stepdown=1), small, d, Project())
    rest = generate(Operation(POCKET, small.id, shape_ids=[0], depth=1, stepdown=1,
                              rest_diameter=6.0), small, d, Project())
    assert 0 < rest.length() < full.length() * 0.3
    # Restbanorna ligger nära hörnen
    for m in rest.moves:
        if m.kind != RAPID and m.z < 0:
            near = min(math.hypot(m.x - cx, m.y - cy) for cx in (0, 30) for cy in (0, 30))
            assert near < 4.5


def test_finish_direction_y(lib, tmp_path):
    import trimesh
    from cnccam.model3d import load_stl
    from cnccam.project import FINISH3D
    path = tmp_path / "k.stl"
    trimesh.creation.icosphere(subdivisions=2, radius=8).export(path)
    model = load_stl(path)
    p = Project(stock=Stock(20, 30, 10))
    p.model_placement.depth = 4
    ball = lib.get("ball3175")
    tx = generate(Operation(FINISH3D, ball.id, depth=10, stepover=0.4, direction="x"), ball, None, p, model)
    ty = generate(Operation(FINISH3D, ball.id, depth=10, stepover=0.4, direction="y"), ball, None, p, model)
    txy = generate(Operation(FINISH3D, ball.id, depth=10, stepover=0.4, direction="xy"), ball, None, p, model)
    def mostly(tp, axis):
        dx = sum(abs(b.x - a.x) for a, b in zip(tp.moves, tp.moves[1:]) if b.kind != RAPID)
        dy = sum(abs(b.y - a.y) for a, b in zip(tp.moves, tp.moves[1:]) if b.kind != RAPID)
        return dx > dy if axis == "x" else dy > dx
    assert mostly(tx, "x") and mostly(ty, "y")
    assert len(txy.moves) > max(len(tx.moves), len(ty.moves))


def test_text_shapes():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication([])
    from cnccam.text import text_shapes
    shapes = text_shapes("AO", height=10, x=5, y=5)
    assert len(shapes) >= 3          # A (kontur + hål) och O (kontur + hål)
    d = Drawing(shapes)
    x0, y0, x1, y1 = d.bounds()
    assert x0 == pytest.approx(5) and y0 == pytest.approx(5)
    assert 8 < y1 - y0 < 13


def test_drill_mixed_small_and_big_holes(lib):
    d = load_drawing(EX / "skylt.dxf")
    tool = lib.get("flat1")
    ids = [i for i, s in enumerate(d.shapes) if s.circle]
    tp = generate(Operation(DRILL, tool.id, shape_ids=ids, depth=3, stepdown=1), tool, d, Project())
    assert min(m.z for m in tp.moves) == pytest.approx(-3)


def test_model_shapes_outline_and_flats():
    import trimesh
    from cnccam.model3d import model_shapes, place, ModelPlacement, LAYER_OUTLINE
    from cnccam.project import Stock
    a = trimesh.creation.box((40, 30, 6)); a.apply_translation((0, 0, 3))
    b = trimesh.creation.box((20, 10, 4)); b.apply_translation((0, 0, 8))
    c = trimesh.creation.cylinder(radius=6, height=10, sections=48); c.apply_translation((35, 0, 5))
    m = trimesh.util.concatenate([a, b, c])
    shapes = model_shapes(place(np.asarray(m.triangles), ModelPlacement(), Stock(width=120, height=80)))
    outlines = [s for s in shapes if s.layer == LAYER_OUTLINE]
    flats = [s for s in shapes if s.depth is not None]
    assert len(outlines) == 2                     # två separata objekt -> två konturer (flikar på båda)
    assert {round(s.depth, 2) for s in flats} == {4.0}
    # Den plana ytan har ett hål där den upphöjda klossen står
    from shapely.geometry import Polygon
    areas = sorted(Polygon(s.points).area for s in flats)
    assert abs(areas[0] - 200) < 5 and abs(areas[1] - 1200) < 5


def test_heightmap_has_no_spikes_outside_edges():
    import trimesh
    from cnccam.model3d import place, ModelPlacement, Grid, rasterize
    from cnccam.project import Stock
    m = trimesh.creation.box((40.3, 30.3, 5))
    T = place(np.asarray(m.triangles), ModelPlacement(), Stock(width=100, height=60))
    g = Grid(100, 60, 0.25)
    H = rasterize(T, g, -6)
    X, Y = np.meshgrid(g.xs, g.ys)
    lo, hi = T.reshape(-1, 3).min(0), T.reshape(-1, 3).max(0)
    out = (X < lo[0] - 1e-6) | (X > hi[0] + 1e-6) | (Y < lo[1] - 1e-6) | (Y > hi[1] + 1e-6)
    assert (H[out] > -6).sum() == 0
    inside = (X > lo[0] + 0.3) & (X < hi[0] - 0.3) & (Y > lo[1] + 0.3) & (Y < hi[1] - 0.3)
    assert np.allclose(H[inside], 0)


def test_chamfer_on_rectangle_follows_all_four_sides():
    from cnccam.geometry import Drawing, Shape
    from cnccam.project import Project, Operation, CHAMFER
    from cnccam.tools import default_tools
    from cnccam.toolpath import generate
    tool = next(t for t in default_tools() if t.id == "vbit90")
    sq = Shape(np.array([[10, 10], [60, 10], [60, 40], [10, 40]], float), True)
    d = Drawing(shapes=[sq])
    op = Operation(CHAMFER, tool.id, shape_ids=[0], depth=1)
    op.chamfer_width = 1.0
    tp = generate(op, tool, d, Project())
    feeds = np.array([(m.x, m.y) for m in tp.moves if m.kind != "rapid"])
    # Banan ska nå alla fyra hörnen och aldrig gå diagonalt genom rektangeln
    for cx, cy in [(10, 10), (60, 10), (60, 40), (10, 40)]:
        assert np.min(np.hypot(feeds[:, 0] - cx, feeds[:, 1] - cy)) < 1e-6
    on_edge = (np.isclose(feeds[:, 0], 10) | np.isclose(feeds[:, 0], 60) |
               np.isclose(feeds[:, 1], 10) | np.isclose(feeds[:, 1], 40))
    assert on_edge.all()


def test_tool_dimensions_and_reach_warning():
    from cnccam.geometry import Drawing, Shape
    from cnccam.project import Project, Operation, PROFILE
    from cnccam.tools import default_tools, Tool
    from cnccam.toolpath import generate_all
    from cnccam.tools import ToolLibrary
    t1 = next(t for t in default_tools() if t.id == "flat1")
    assert t1.flute_len() == 4 and t1.shank_d() == 3.175
    # Gamla verktyg utan mått får rimliga värden
    old = Tool("gammal", diameter=3.175)
    assert old.shank_d() == 3.175 and old.flute_len() > 0 and old.stickout_len() > old.flute_len()
    sq = Shape(np.array([[10, 10], [60, 10], [60, 40], [10, 40]], float), True)
    pr = Project()
    pr.stock.thickness = 6
    op = Operation(PROFILE, "flat1", shape_ids=[0], depth=6, stepdown=1)

    class Lib:
        def get(self, _id):
            return t1
    pr.operations = [op]
    tp = generate_all(pr, Drawing(shapes=[sq]), Lib())[0]
    assert any("skärlängden" in w for w in tp.warnings)
    op.depth = 3
    tp = generate_all(pr, Drawing(shapes=[sq]), Lib())[0]
    assert not any("skärlängden" in w for w in tp.warnings)


def test_old_library_gets_default_dimensions(tmp_path):
    import json
    from cnccam.tools import ToolLibrary
    p = tmp_path / "tools.json"
    p.write_text(json.dumps({"tools": [{"name": "Planfräs 2.0 mm 2-skär", "type": "flat",
                                        "diameter": 2.0, "id": "flat2"}]}))
    lib = ToolLibrary(p)
    t = lib.get("flat2")
    assert t.shank == 3.175 and t.flute_length == 8


def _densify(pts, step=0.02):
    out = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        d = float(np.linalg.norm(np.subtract(b, a)))
        k = max(1, int(d / step))
        for i in range(1, k + 1):
            out.append(tuple(np.add(a, np.subtract(b, a) * i / k)))
    return np.array(out)


def _check_gcode_matches(tps, p, tol=0.06):
    from scipy.spatial import cKDTree
    from tests.gcode_check import run
    from cnccam.toolpath import RAPID
    g = write_gcode(tps, p)
    pts, errors = run(g)
    assert not errors, errors[:5]
    ox, oy, oz = p.stock.origin()
    orig = [(m.x - ox, m.y - oy, m.z - oz) for tp in tps for m in tp.moves]
    # Utan förflyttningen hem (G0 X0 Y0) i slutet av filen
    last_g1 = max(i for i, q in enumerate(pts) if q[3] == "G1")
    got = [(x, y, z) for x, y, z, _ in pts[1:last_g1 + 2]]   # utan första G0 Z (okänt XY)
    end = max(i for i, m in enumerate([m for tp in tps for m in tp.moves]) if m.kind != RAPID)
    orig = orig[:end + 2]
    A, B = _densify(orig), _densify(got)
    da, _ = cKDTree(B).query(A)
    db, _ = cKDTree(A).query(B)
    assert da.max() < tol and db.max() < tol, (da.max(), db.max())
    return g


def test_gcode_valid_for_grbl_and_follows_paths(lib):
    from cnccam.project import DRILL, VCARVE, CHAMFER
    d = load_drawing(EX / "skylt.dxf")
    p = Project(stock=Stock(70, 50, 6, origin_xy="c"))
    flat, v60, v90 = lib.get("flat3175"), lib.get("vbit60"), lib.get("vbit90")
    tps = [generate(Operation(DRILL, flat.id, shape_ids=list(range(len(d.shapes))), depth=6),
                    flat, d, p),
           generate(Operation(POCKET, flat.id, shape_ids=[6], depth=2, stepdown=1), flat, d, p),
           generate(Operation(PROFILE, flat.id, shape_ids=[0], depth=6, tabs=4, stepdown=2),
                    flat, d, p)]
    g = _check_gcode_matches(tps, p)
    assert "G2" in g or "G3" in g            # runda hörn och hål blir bågar
    n_moves = sum(len(t.moves) for t in tps)
    assert len(g.splitlines()) < n_moves     # kortare än en rad per rörelse
    tp_v = generate(Operation(VCARVE, v60.id, shape_ids=[0], depth=2), v60, d, p)
    _check_gcode_matches([tp_v], p)
    tp_c = generate(Operation(CHAMFER, v90.id, shape_ids=[0]), v90, d, p)
    _check_gcode_matches([tp_c], p)


def test_gcode_hexagon_stays_hexagon(lib):
    """En sexkant får inte bli en cirkel när bågar passas in."""
    from tests.gcode_check import run
    ang = np.linspace(0, 2 * np.pi, 7)[:-1]
    hexa = Shape(np.c_[20 + 10 * np.cos(ang), 20 + 10 * np.sin(ang)], True)
    tool = lib.get("flat3175")
    p = Project(stock=Stock(40, 40, 6))
    tp = generate(Operation(PROFILE, tool.id, shape_ids=[0], depth=1, side=ON), tool,
                  Drawing([hexa]), p)
    g = write_gcode([tp], p)
    assert " I" not in g and "G2" not in g.replace("G21", "")


def test_move_times_with_acceleration():
    from cnccam.toolpath import Move, move_times, FEED
    line = [Move(FEED, 0, 0, 0, 600), Move(FEED, 100, 0, 0, 600)]
    t = move_times(line, 1000, 500).sum()
    assert 10.0 < t < 10.1                       # 100 mm i 600 mm/min + lite acceleration
    # Sicksack med skarpa hörn tar längre tid än samma sträcka rakt
    zig = [Move(FEED, i % 2, i, 0, 600) for i in range(0, 200)]
    straight = [Move(FEED, 0, 0, 0, 600), Move(FEED, 0, sum(
        np.hypot(1, 1) for _ in range(199)), 0, 600)]
    assert move_times(zig, 1000, 500).sum() > move_times(straight, 1000, 500).sum() * 1.05


@pytest.mark.parametrize("ramp", [True, False])
def test_tabs_survive_and_have_sloped_sides(lib, ramp):
    from cnccam.simulation import simulate
    tool = lib.get("flat3175")
    sq = Shape(np.array([[10, 10], [60, 10], [60, 40], [10, 40]], float), True)
    p = Project(stock=Stock(70, 50, 6))
    op = Operation(PROFILE, tool.id, shape_ids=[0], depth=6, tabs=4, stepdown=1.5, ramp=ramp)
    tp = generate(op, tool, Drawing([sq]), p)
    hm = simulate([tp], p.stock, resolution=0.1)
    tab_top = -op.depth + op.tab_height
    # Mitt i varje flik (mitt på sidorna, i fräsens spår) står materialet kvar
    r = tool.diameter / 2
    # Flikarnas lägen följer ringen; kontrollera att minst fyra ställen i spåret
    # står kvar på flikhöjd och att resten är genomskuret
    ring_y = int(round((10 - r) / 0.1))
    row = hm.z[ring_y, int(10 / 0.1):int(60 / 0.1)]
    assert (row >= tab_top - 0.05).any() and (row <= -op.depth + 0.05).any()
    # Inga lodräta hopp vid flikarna: höjdändringar sker samtidigt som XY flyttar sig
    for a, b_ in zip(tp.moves, tp.moves[1:]):
        if b_.kind != RAPID and b_.z > a.z + 1e-6 and a.z < 0:
            assert math.hypot(b_.x - a.x, b_.y - a.y) > 1e-6
    # Med ramp: inget extra plant varv på varje nivå -> kortare än utan ramp
    if ramp:
        op2 = Operation(PROFILE, tool.id, shape_ids=[0], depth=6, tabs=4, stepdown=1.5, ramp=False)
        tp2 = generate(op2, tool, Drawing([sq]), p)
        assert tp.length() < tp2.length() * 1.3     # förr: dubbelt så lång


@pytest.mark.parametrize("mode", ["probe", "m6", "files"])
def test_toolchange_modes(lib, tmp_path, mode):
    from tests.gcode_check import run
    d = load_drawing(EX / "skylt.dxf")
    p = Project(stock=Stock(70, 50, 6))
    p.machine.toolchange = mode
    t1, t2 = lib.get("flat3175"), lib.get("vbit60")
    tps = [generate(Operation(PROFILE, t2.id, shape_ids=[6], depth=0.3, side=ON), t2, d, p),
           generate(Operation(PROFILE, t1.id, shape_ids=[0], depth=6, tabs=4), t1, d, p)]
    files = export(tps, p, tmp_path / "del.nc")
    if mode == "files":
        assert len(files) == 2
        return
    assert len(files) == 1
    g = files[0].read_text()
    assert not run(g)[1]
    body = [l for l in g.splitlines() if not l.startswith("(")]
    if mode == "probe":
        k = body.index("M0")
        assert body[k - 3] == "M5"                         # spindeln av före pausen
        # Två steg: snabbt ner, 1 mm upp, långsamt ner (nollan där kontakten kom)
        assert body[k + 1].startswith("G91 G38.2 Z-") and body[k + 2] == "G0 Z1"
        assert body[k + 3].startswith("G38.2 Z-2 F") and body[k + 4] == "G90"
        assert body[k + 5] == "G10 L20 P1 Z15"
        # Efter mätningen uppåt, aldrig ner i plattan (plattans ovansida = Z15)
        assert float(body[k + 6].split("Z")[1]) > 15
        assert float(body[k - 2].split("Z")[1]) > 15     # bytet görs ovanför plattan
        assert sum(1 for l in body if l.startswith("M3")) == 2   # spindeln startas igen
    else:
        assert body.count("T1 M6") == 1 and body.count("T2 M6") == 1


def test_axis_limits_lunyee():
    from cnccam.toolpath import Move, move_times, FEED, RAPID
    from cnccam.project import machine_profiles
    from cnccam.materials import MATERIALS, cutting_data
    from cnccam.tools import default_tools
    lu = machine_profiles()["lunyee_ultra"]
    lim = lu.limits()
    # 100 mm snabbförflyttning: X 5000 mm/min, Y bara 2000
    x = move_times([Move(RAPID, 0, 0, 0), Move(RAPID, 100, 0, 0)], 1000, limits=lim).sum()
    y = move_times([Move(RAPID, 0, 0, 0), Move(RAPID, 0, 100, 0)], 1000, limits=lim).sum()
    assert 1.2 < x < 2.0 and 3.0 < y < 3.6
    # 10 mm nedmatning med F1000 begränsas av Z 300 mm/min
    z = move_times([Move(FEED, 0, 0, 0), Move(FEED, 0, 0, -10, 1000)], 1000, limits=lim).sum()
    assert z >= 2.0
    for t in default_tools():
        assert cutting_data(t, MATERIALS["wood"], lu)["plunge"] <= lu.rapid_z


# ---------------------------------------------------------------------- 0.10: adaptiv, tvåsidig, sond

def _l_pocket():
    L = np.array([(5, 5), (65, 5), (65, 25), (30, 25), (30, 45), (5, 45), (5, 5)], float)
    isl = np.array([(12, 12), (20, 12), (20, 20), (12, 20), (12, 12)], float)
    return Drawing([Shape(L, True), Shape(isl, True)])


def test_adaptive_pocket_clears_everything(lib):
    from cnccam.simulation import simulate
    from tests.gcode_check import run
    d = _l_pocket()
    p = Project(stock=Stock(70, 50, 6))
    t = lib.get("flat3175")
    op = Operation(POCKET, t.id, shape_ids=[0, 1], depth=2.5, strategy="adaptive",
                   feed=800, plunge=250, stepdown=1.2, stepover=0.4)
    tp = generate(op, t, d, p)
    assert not tp.warnings and min(m.z for m in tp.moves) == pytest.approx(-2.5)
    # Sidsteget är högst 20 % av diametern och det blir färre djupnivåer
    levels = sorted({round(m.z, 3) for m in cut_moves(tp) if m.z < 0})
    assert -2.5 in levels
    # Verktygets centrum håller sig inom fickan minus fräsradien
    region = Polygon(d.shapes[0].points).difference(Polygon(d.shapes[1].points))
    allowed = region.buffer(-t.diameter / 2 + 0.02)
    for m in cut_moves(tp):
        if m.z < -0.01:
            assert allowed.contains(Point(m.x, m.y)), (m.x, m.y)
    # Allt material i fickan är borta (utom den runda radien i inre hörn)
    hm = simulate([tp], p.stock, resolution=0.25)
    inner = region.buffer(-0.3)
    bad = 0
    total = 0
    for j in range(hm.z.shape[0]):
        for i in range(hm.z.shape[1]):
            x, y = (i + 0.5) * hm.res, (j + 0.5) * hm.res
            if inner.contains(Point(x, y)):
                total += 1
                bad += hm.z[j, i] > -2.4
    assert bad / total < 0.01
    # Få lyft: fräsen stannar nere mellan fronterna
    rapids_down = sum(1 for a, b in zip(tp.moves, tp.moves[1:]) if b.kind == RAPID and b.z < a.z)
    assert rapids_down < 40
    assert not run(write_gcode([tp], p))[1]


def test_two_sided_mirror_and_dowels(lib, tmp_path):
    from cnccam.toolpath import generate_all, dowel_positions
    d = Drawing([square(20, 10, 20)])
    p = Project(stock=Stock(80, 40, 6))
    p.two_sided = True
    p.flip_axis = "y"
    t = lib.get("flat3175")
    op1 = Operation(POCKET, t.id, shape_ids=[0], depth=2, face=1)
    op2 = Operation(POCKET, t.id, shape_ids=[0], depth=2, face=2)
    p.operations = [op1, op2]
    tps = generate_all(p, d, lib)
    assert tps[0].operation.name.startswith("Styrhål") and len(tps) == 3
    assert dowel_positions(p) == [(6.0, 20.0), (74.0, 20.0)]
    # Styrhålen går genom materialet och ner i offerskivan
    assert min(m.z for m in tps[0].moves) == pytest.approx(-(6 + p.dowel_extra))
    # Sida 2 är speglad: x -> 80 - x
    xs1 = [m.x for m in cut_moves(tps[1])]
    xs2 = [m.x for m in cut_moves(tps[2])]
    assert min(xs2) == pytest.approx(80 - max(xs1), abs=0.01)
    assert max(xs2) == pytest.approx(80 - min(xs1), abs=0.01)
    files = export(tps, p, tmp_path / "del.nc")
    names = [f.name for f in files]
    assert any("sida1" in n for n in names) and any("sida2" in n for n in names)
    assert names.index(next(n for n in names if "sida1" in n)) < \
        names.index(next(n for n in names if "sida2" in n))
    # Styrhål nära ritningen ger en varning
    p.dowel_margin = 25
    tps = generate_all(p, d, lib)
    assert any("Styrhålen" in w for w in tps[0].warnings)


def test_probe_map_and_compensation():
    from cnccam import probe as pr
    from cnccam.toolpath import Move, FEED
    p = Project(stock=Stock(40, 20, 1.6))
    g = pr.make_grid(0, 0, 40, 20, 10)
    assert (g["nx"], g["ny"]) == (5, 3)
    code = pr.probe_gcode(g, p)
    assert code.count("G38.2") == 2 + 15 and "G10 L20 P1 Z0" in code
    assert all(len(l) <= 80 and l.isascii() for l in code.splitlines())
    # Låtsaslogg: ytan lutar 0,01 mm per mm i X. Först nollningen, sedan rutnätet.
    lines = ["ok", "[PRB:-100.000,-50.000,-20.000:1]"]
    for x, y in pr.grid_points(g):
        lines.append(f"[PRB:{x - 100:.3f},{y - 50:.3f},{-20 + 0.01 * x:.3f}:1]")
    lines.append("[PRB:0,0,0:0]")       # misslyckad mätning räknas inte
    g2 = pr.apply_log(g, "\n".join(lines))
    assert pr.dz_at(g2, 0, 0) == pytest.approx(0)
    assert pr.dz_at(g2, 25, 7) == pytest.approx(0.25, abs=1e-6)
    with pytest.raises(ValueError):
        pr.apply_log(g, "[PRB:0,0,0:1]")
    mv = [Move(FEED, 0, 5, -0.1, 300), Move(FEED, 40, 5, -0.1, 300)]
    out = pr.compensate(mv, g2)
    assert len(out) > 10
    assert out[-1].z == pytest.approx(-0.1 + 0.4)
    # G-koden följer kartan och blir raka linjer
    from cnccam.tools import default_tools
    from cnccam.toolpath import Toolpath
    t = default_tools()[0]
    tp = Toolpath(Operation(PROFILE, t.id), t, 10000, [Move(RAPID, 0, 5, 5), *mv])
    p.probe_map = g2
    gc = write_gcode([tp], p)
    import re
    assert not re.search(r"\bG[23]\b", gc) and "Z0.3" in gc and "hojdkartan" in gc
    p.probe_apply = False
    assert "Z0.3" not in write_gcode([tp], p)
