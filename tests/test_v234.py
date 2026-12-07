"""2.3.4: banorna lyfts över spännjärnen (inte bara varning) och verktygshuvudet
(spännhylsan) räknas med. Simuleringen visar krock med spännjärn."""
import math
from pathlib import Path

import numpy as np
import pytest
import trimesh
from shapely.geometry import LineString, Point, box

from cnccam import clamps as clamps_mod
from cnccam.gcode import write_gcode
from cnccam.geometry import Drawing, Shape
from cnccam.model3d import place
from cnccam.project import (DRILL, OUTSIDE, INSIDE, POCKET, PROFILE, ROUGH3D, FINISH3D,
                            Operation, Project, Stock)
from cnccam.simulation import HeightMap, build_steps
from cnccam.tools import ToolLibrary, holder_radius
from cnccam.toolpath import RAPID, generate, generate_all

R = 3.175 / 2
CLAMP = {"x": -5, "y": 30, "w": 15, "h": 20, "z": 12}     # på vänsterkanten


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def rect(x0, y0, w, h):
    return Shape(np.array([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h), (x0, y0)],
                          float), True)


def project(**kw):
    p = Project(stock=Stock(100, 80, kw.get("t", 6)))
    p.clamps = [dict(kw.get("clamp", CLAMP))]
    p.clamp_margin = 3.0
    p.clamp_z_margin = 3.0
    return p


def min_clearance(tp, c, below):
    """Minsta avstånd i sidled från fräsens mitt till spännjärnet, för
    rörelser som är lägre än ``below``."""
    bx = box(c["x"], c["y"], c["x"] + c["w"], c["y"] + c["h"])
    best = math.inf
    for a, b in zip(tp.moves, tp.moves[1:]):
        if min(a.z, b.z) < below:
            g = (Point(a.x, a.y) if (a.x, a.y) == (b.x, b.y)
                 else LineString([(a.x, a.y), (b.x, b.y)]))
            best = min(best, bx.distance(g))
    return best


def simulate(tps, p):
    hm = HeightMap(p.stock)
    hm.clamps = clamps_mod.clamp_list(p)
    for s in build_steps(tps, 1000):
        hm.apply(s)
    return hm


@pytest.mark.parametrize("side", [OUTSIDE, INSIDE])
def test_profile_is_lifted_over_clamp(lib, side):
    p = project()
    d = Drawing([rect(5, 5, 90, 70)])
    op = Operation(PROFILE, "flat3175", shape_ids=[0], depth=3, stepdown=1, side=side)
    tool = lib.get("flat3175")
    raw = generate(op, tool, d, p)
    assert simulate([raw], p).clamp_hits            # utan lyft: krock i simuleringen
    tp = generate(op, tool, d, p)
    clamps_mod.check(tp, p)
    assert not any("KROCK" in w for w in tp.warnings)
    assert any("Spännjärn 1 är i vägen" in w for w in tp.warnings)
    assert clamps_mod.collisions(tp, p) == []
    # Fräsen håller avståndet under spännjärnets ovansida + Z-avståndet
    assert min_clearance(tp, CLAMP, 15 - 1e-6) >= R + 3 - 2e-3
    # och går över dem på spännjärnets höjd + Z-avståndet
    assert max(m.z for m in tp.moves) >= 15 - 1e-9
    assert not simulate([tp], p).clamp_hits
    # Resten av profilen fräses som vanligt: fortfarande ner på fullt djup
    assert min(m.z for m in tp.moves) == pytest.approx(-3)
    g = write_gcode([tp], p)
    assert "G0 Z15" in g


def test_lift_comes_down_with_plunge_feed(lib):
    p = project()
    d = Drawing([rect(5, 5, 90, 70)])
    op = Operation(PROFILE, "flat3175", shape_ids=[0], depth=2, stepdown=1, lead_in=False)
    tp = generate(op, lib.get("flat3175"), d, p)
    clamps_mod.check(tp, p)
    mv = tp.moves
    for i in range(1, len(mv)):
        a, b = mv[i - 1], mv[i]
        # Ingen matning (G1) som går ner från säker höjd över spännjärnet
        if b.kind != RAPID and b.z < a.z - 1e-9:
            assert a.z <= p.machine.clearance + 1e-9


def test_holder_counts_when_cutting_deep(lib):
    """Högt spännjärn och djup ficka: spännhylsan (inte bara fräsen) ska hålla avståndet."""
    c = dict(CLAMP, z=25)
    p = project(clamp=c, t=12)
    tool = lib.get("flat3175")
    assert tool.stickout_len() == 20
    d = Drawing([rect(5, 5, 90, 70)])
    op = Operation(POCKET, "flat3175", shape_ids=[0], depth=10, stepdown=2)
    tp = generate(op, tool, d, p)
    clamps_mod.check(tp, p)
    assert clamps_mod.collisions(tp, p) == []
    # Under Z-5 är hylsan (Z + 20) nere i spännjärnets höjd (25)
    assert min_clearance(tp, c, -5) >= holder_radius(tool) + 3 - 2e-3
    # Grunt nog: bara fräsen räknas
    assert min_clearance(tp, c, 0) >= R + 3 - 2e-3
    assert not simulate([tp], p).clamp_hits


def test_reach_uses_holder_shank_or_cutter():
    p = project()
    from cnccam.tools import Tool, FLAT
    t = Tool("x", FLAT, 1.0, shank=3.175, flute_length=4, stickout=16)
    c = {"x": 0, "y": 0, "w": 10, "h": 10, "z": 12}
    assert clamps_mod.reach(t, 0, dict(c, z=3)) == pytest.approx(0.5)     # bara fräsen
    assert clamps_mod.reach(t, 0, c) == pytest.approx(3.175 / 2)       # skaftet når upp
    assert clamps_mod.reach(t, -3, c) == pytest.approx(3.175 / 2)      # skaftet
    assert clamps_mod.reach(t, -5, c) == pytest.approx(holder_radius(t))   # hylsan
    assert clamps_mod.reach(1.5, -5, c) == 1.5                        # bara radie


def test_drill_under_clamp_is_skipped(lib):
    p = project()
    hole = Shape(np.c_[2 + 1.5 * np.cos(np.linspace(0, 6.3, 40)),
                       40 + 1.5 * np.sin(np.linspace(0, 6.3, 40))], True, circle=(2, 40, 1.5))
    other = Shape(np.c_[60 + 1.5 * np.cos(np.linspace(0, 6.3, 40)),
                        40 + 1.5 * np.sin(np.linspace(0, 6.3, 40))], True, circle=(60, 40, 1.5))
    d = Drawing([hole, other])
    op = Operation(DRILL, "flat3175", shape_ids=[0, 1], depth=3, stepdown=1)
    tp = generate(op, lib.get("flat3175"), d, p)
    clamps_mod.check(tp, p)
    assert clamps_mod.collisions(tp, p) == []
    assert min(m.z for m in tp.moves if abs(m.x - 60) < 2) < -2       # det andra hålet borras
    assert all(m.z >= 15 - 1e-9 for m in tp.moves if abs(m.x - 2) < 0.01 and
               abs(m.y - 40) < 0.01)


def test_3d_roughing_goes_over_clamp(lib):
    p = project(t=10)
    model = np.asarray(trimesh.creation.box((90, 70, 5)).triangles) + [50, 40, -2.5]
    p.operations = [Operation(ROUGH3D, "flat3175", depth=5, stepdown=2, allowance=0.3,
                              stepover=0.45)]
    tps = [tp for tp in generate_all(p, Drawing([]), lib, model) if tp.moves]
    assert tps
    for tp in tps:
        assert clamps_mod.collisions(tp, p) == []
        assert min_clearance(tp, CLAMP, 15 - 1e-6) >= R + 3 - 2e-3
    assert not simulate(tps, p).clamp_hits


def test_simulation_reports_holder_hitting_clamp(lib):
    """Fräsen går bredvid spännjärnet men spännhylsan träffar det."""
    from cnccam.toolpath import Move, Toolpath, FEED
    p = project(clamp=dict(CLAMP, z=18), t=12)
    tool = lib.get("flat3175")
    tp = Toolpath(Operation(POCKET, "flat3175"), tool, 10000,
                  [Move(RAPID, 15, 10, 5), Move(FEED, 15, 10, -8, 100),
                   Move(FEED, 15, 70, -8, 400)])
    hm = simulate([tp], p)
    assert hm.clamp_hits
    assert hm.clamp_hits[0].what.startswith("spännhylsan")
    assert hm.clamp_marks
    # Samma bana grunt: hylsan är över spännjärnet, fräsen 5 mm bredvid = ingen krock
    tp.moves = [Move(RAPID, 15, 10, 5), Move(FEED, 15, 10, -1, 100), Move(FEED, 15, 70, -1, 400)]
    assert not simulate([tp], p).clamp_hits


def test_face_two_is_not_moved(lib):
    p = project()
    p.two_sided = True
    d = Drawing([rect(5, 5, 90, 70)])
    op = Operation(PROFILE, "flat3175", shape_ids=[0], depth=2, stepdown=1)
    op.face = 2
    tp = generate(op, lib.get("flat3175"), d, p)
    n = len(tp.moves)
    clamps_mod.check(tp, p)
    assert not any("i vägen" in w for w in tp.warnings)


def test_simulation_view_warns_about_clamp():
    pytest.importorskip("PySide6")
    try:
        from PySide6.QtWidgets import QApplication
        from cnccam.gui.simview import SimulationView
    except ImportError as e:
        pytest.skip(str(e))
    from cnccam.tools import Tool
    from cnccam.toolpath import Move, Toolpath, FEED, PLUNGE
    QApplication.instance() or QApplication([])
    t = Tool("f", diameter=3.0, flute_length=12, stickout=20)
    mv = [Move(RAPID, 20, 40, 5), Move(PLUNGE, 20, 40, -1, 100), Move(FEED, 0, 40, -1, 400)]
    tps = [Toolpath(Operation(PROFILE, t.id), t, 10000, mv)]
    v = SimulationView()
    if v.view is None:
        return
    v.clamps = [dict(CLAMP)]
    v.set_data(Stock(100, 80, 6), tps, 1000)
    assert "går in i spännjärn 1" in v.warn.text()
    assert len(v.collision_item.pos) > 0
