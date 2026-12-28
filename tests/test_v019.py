"""v0.19: kretskort från Gerber och Excellon, isoleringsfräsning."""
import math
from pathlib import Path

import pytest
from shapely.geometry import Point

from cnccam import pcb
from cnccam.gerber import eval_expr, parse_excellon, parse_gerber, polygons
from cnccam.project import ISOLATE, DRILL, PROFILE, Operation, Project, Stock
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate, generate_all, isolation_width, RAPID
from cnccam.gcode import write_gcode

HEAD = "%FSLAX46Y46*%\n%MOMM*%\n"

# Två kopparytor (pad + ledare + pad) och en separat rund pad
TOP = HEAD + """%TF.FileFunction,Copper,L1,Top*%
%ADD10C,0.400000*%
%ADD11R,2.000000X2.000000*%
%ADD12C,2.000000*%
D11*
X5000000Y5000000D03*
D12*
X20000000Y5000000D03*
X12000000Y15000000D03*
D10*
X5000000Y5000000D02*
X20000000Y5000000D01*
M02*
"""

OUTLINE = HEAD + """%TF.FileFunction,Profile,NP*%
%ADD10C,0.100000*%
D10*
X0Y0D02*
X25000000Y0D01*
X25000000Y20000000D01*
X0Y20000000D01*
X0Y0D01*
M02*
"""

DRILL_TXT = """M48
METRIC,TZ
T1C0.800
T2C1.000
%
G90
G05
T1
X5.0Y5.0
X20.0Y5.0
T2
X12.0Y15.0
M30
"""


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


@pytest.fixture
def board_dir(tmp_path):
    d = tmp_path / "kort"
    d.mkdir()
    (d / "kort-F_Cu.gtl").write_text(TOP)
    (d / "kort-Edge_Cuts.gm1").write_text(OUTLINE)
    (d / "kort.drl").write_text(DRILL_TXT)
    return d


# ------------------------------------------------------------------ parser

def test_macro_expressions():
    v = {1: 2.0, 2: 3.0}
    assert eval_expr("$1+$2x2", v) == pytest.approx(8.0)
    assert eval_expr("($1+$2)x2", v) == pytest.approx(10.0)
    assert eval_expr("-$1/4", v) == pytest.approx(-0.5)


def test_pads_and_trace_merge():
    L = parse_gerber(TOP)
    polys = polygons(L.geometry)
    # Fyrkantig pad + ledare + rund pad är en yta, den ensamma paden en annan
    assert len(polys) == 2
    big = max(polys, key=lambda p: p.area)
    assert big.contains(Point(12.5, 5.0))          # ledaren
    assert big.contains(Point(5.9, 5.9))           # hörnet på den fyrkantiga paden
    lone = min(polys, key=lambda p: p.area)
    assert lone.area == pytest.approx(math.pi, rel=0.02)
    assert L.function.lower().startswith("copper")


def test_region_and_clear_polarity():
    text = HEAD + """%LPD*%
G36*
X0Y0D02*
G01*
X10000000Y0D01*
X10000000Y10000000D01*
X0Y10000000D01*
X0Y0D01*
G37*
%LPC*%
%ADD10C,2.000000*%
D10*
X5000000Y5000000D03*
M02*
"""
    g = parse_gerber(text).geometry
    assert g.area == pytest.approx(100 - math.pi, rel=0.01)
    assert not g.contains(Point(5, 5))


def test_arc_trace():
    text = HEAD + """%ADD10C,0.200000*%
D10*
G75*
X10000000Y0D02*
G03*
X-10000000Y0I-10000000J0D01*
M02*
"""
    g = parse_gerber(text).geometry
    # Halvcirkel med radie 10, spårbredd 0,2 mm: area ≈ π·10·0,2
    assert g.area == pytest.approx(math.pi * 10 * 0.2, rel=0.03)
    assert g.distance(Point(0, 10)) < 1e-6


def test_excellon_metric_and_inch():
    d = parse_excellon(DRILL_TXT)
    assert d.sizes() == {0.8: 2, 1.0: 1}
    assert (12.0, 15.0, 1.0) in [tuple(round(v, 3) for v in h) for h in d.holes]
    inch = parse_excellon("M48\nINCH,LZ\nT1C0.0394\n%\nT1\nX01000Y00500\nM30\n")
    x, y, dia = inch.holes[0]
    assert dia == pytest.approx(1.0, abs=0.01)
    assert (x, y) == pytest.approx((25.4, 12.7), abs=0.01)


def test_classify_and_find(board_dir):
    files = pcb.find_files(board_dir)
    assert set(files) == {pcb.TOP, pcb.OUTLINE, pcb.DRILL}
    assert pcb.is_gerber_path(board_dir / "kort-F_Cu.gtl")


def test_outline_from_edge_cuts(board_dir):
    b = pcb.load_board(pcb.find_files(board_dir))
    assert b.outline.area == pytest.approx(25 * 20, rel=1e-3)
    assert b.bounds() == pytest.approx((0, 0, 25, 20), abs=1e-3)


# --------------------------------------------------------------- isolering

def test_isolation_width_vbit(lib):
    t = lib.get("vbit30")
    w = isolation_width(t, 0.1)
    assert w == pytest.approx(0.1 + 2 * 0.1 * math.tan(math.radians(15)), rel=1e-6)
    assert isolation_width(lib.get("flat1") or lib.get("flat2"), 0.1) >= 1.0


def test_isolation_paths_keep_clear_of_copper(board_dir, lib):
    b = pcb.load_board(pcb.find_files(board_dir))
    p, dw, warns = pcb.make_project(b, lib, pcb.PcbOptions(sides="top", iso_passes=2))
    iso = next(o for o in p.operations if o.kind == ISOLATE)
    tp = generate(iso, lib.get(iso.tool_id), dw, p)
    cut = [m for m in tp.moves if m.kind != RAPID and m.z < 0]
    assert cut and min(m.z for m in cut) == pytest.approx(-0.1, abs=1e-6)
    from cnccam.toolpath import copper_region
    copper = copper_region([dw.shapes[i] for i in iso.shape_ids])
    w = isolation_width(lib.get(iso.tool_id), 0.1)
    # Fräsens mitt ligger minst halva spårbredden från kopparen: inget äts upp
    dmin = min(copper.distance(Point(m.x, m.y)) for m in cut[::5])
    assert dmin >= w / 2 - 0.01
    # Två varv: några punkter ligger längre ut än det första varvet
    assert max(copper.distance(Point(m.x, m.y)) for m in cut[::5]) > w * 0.9


def test_make_project_operations(board_dir, lib):
    b = pcb.load_board(pcb.find_files(board_dir))
    p, dw, warns = pcb.make_project(b, lib, pcb.PcbOptions(sides="top", tabs=3))
    kinds = [o.kind for o in p.operations]
    assert kinds[0] == ISOLATE and kinds[-1] == PROFILE
    drills = [o for o in p.operations if o.kind == DRILL]
    assert len(drills) == 2       # en bearbetning per hålstorlek
    assert {round(lib.get(o.tool_id).diameter, 2) for o in drills} == {0.8, 1.0}
    cut = p.operations[-1]
    assert cut.tabs == 3 and cut.depth == pytest.approx(1.8)
    assert p.stock.width == pytest.approx(25 + 10) and p.material == "pcb"
    tps = generate_all(p, dw, lib)
    g = write_gcode([t for t in tps if t.moves], p)
    assert "G1" in g and "nan" not in g.lower()


def test_both_sides_mirrors_bottom(board_dir, lib, tmp_path):
    (board_dir / "kort-B_Cu.gbl").write_text(TOP.replace("Copper,L1,Top", "Copper,L2,Bot"))
    b = pcb.load_board(pcb.find_files(board_dir))
    p, dw, _ = pcb.make_project(b, lib, pcb.PcbOptions(sides="both"))
    assert p.two_sided
    bottom = next(o for o in p.operations if o.name == "Isolering undersida")
    assert bottom.face == 2
    assert next(o for o in p.operations if o.name == "Skär ut kortet").face == 2
    top = next(o for o in p.operations if o.name == "Isolering ovansida")
    assert top.face == 1
    # Sparat projekt: ritningen byggs om från Gerber-filerna
    f = tmp_path / "kort.cncp"
    p.save(f)
    q = Project.load(f)
    d2 = pcb.drawing_for_project(q)
    assert len(d2.shapes) == len(dw.shapes)
    assert d2.bounds() == pytest.approx(dw.bounds())


def test_bottom_only_is_mirrored(board_dir, lib):
    b = pcb.load_board(pcb.find_files(board_dir))
    p1, d1, _ = pcb.make_project(b, lib, pcb.PcbOptions(sides="top"))
    p2, d2, w2 = pcb.make_project(b, lib, pcb.PcbOptions(sides="bottom"))
    assert any("speglat" in w for w in w2)
    # Den fyrkantiga paden (vänster ovanifrån) hamnar till höger när kortet speglas
    sq1 = [s for s in d1.shapes if s.layer == pcb.LAYER_TOP]
    xs1 = min(s.bounds()[0] for s in sq1)
    W = p2.stock.width
    xs2 = max(s.bounds()[2] for s in d2.shapes if s.layer == pcb.LAYER_TOP)
    assert xs2 == pytest.approx(W - xs1, abs=1e-6)


def test_missing_outline_falls_back_to_rectangle(tmp_path, lib):
    d = tmp_path / "x"
    d.mkdir()
    (d / "a-F_Cu.gtl").write_text(TOP)
    b = pcb.load_board(pcb.find_files(d))
    assert b.outline is not None
    assert any("rektangel" in w for w in b.warnings)


def test_drill_tool_added_once(lib):
    n = len(lib.tools)
    t1 = pcb.drill_tool_for(lib, 0.7)
    t2 = pcb.drill_tool_for(lib, 0.72)
    assert t1 is t2 and len(lib.tools) == n + 1
    assert pcb.drill_tool_for(lib, 3.2).id == "flat3175"     # samma storlek ±0,05 mm
    big = pcb.drill_tool_for(lib, 4.0)                       # fräses med spiral
    assert big.diameter <= 4.0 * 0.8


def test_gui_isolate_tile_and_pcb_dialog(tmp_path, monkeypatch, board_dir):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    from cnccam.gui.main_window import MainWindow
    from cnccam.gui import pcbdialog
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(pcbdialog.PcbDialog, "exec", lambda self: (self.accept(), 1)[1])
    w = MainWindow()
    try:
        assert ISOLATE in w.panel.btn_add
        assert w.open_path(str(board_dir / "kort-F_Cu.gtl"))
        names = [o.name for o in w.project.operations]
        assert names[0] == "Isolering ovansida" and "Skär ut kortet" in names
        assert w.project.pcb["sides"] == "top"
        w.panel.list.setCurrentRow(0)
        assert w.panel.passes.isVisibleTo(w.panel) or not w.panel.advanced
        w.generate(wait=True)
        assert not w.panel.stale
    finally:
        w.close()


# ---------------------------------------------------------- v0.20: rensa koppar

def _sim_cut_area(tps, p, inside=None):
    import numpy as np
    from shapely import contains_xy
    from cnccam.simulation import simulate
    hm = simulate(tps, p.stock, resolution=0.04)
    xs = (np.arange(hm.nx) + 0.5) * hm.res
    ys = (np.arange(hm.ny) + 0.5) * hm.res
    X, Y = np.meshgrid(xs, ys)
    Z = hm.z if hm.z.shape == X.shape else hm.z.T
    cut = Z < -0.03
    return cut, X, Y, hm.res


def test_more_passes_clear_wider(board_dir, lib):
    b = pcb.load_board(pcb.find_files(board_dir))
    areas = []
    for n in (1, 3, 8):
        p, dw, _ = pcb.make_project(b, lib, pcb.PcbOptions(sides="top", iso_passes=n,
                                                           drill=False, cut_out=False))
        iso = p.operations[0]
        assert iso.passes == n
        cut, X, Y, res = _sim_cut_area([generate(iso, lib.get(iso.tool_id), dw, p)], p)
        areas.append(cut.sum() * res ** 2)
    assert areas[0] < areas[1] < areas[2]
    assert areas[2] > 4 * areas[0]


def test_clear_copper_removes_rest_but_not_traces(board_dir, lib):
    from shapely import contains_xy
    from cnccam.project import CLEAR_COPPER
    from cnccam.toolpath import copper_region, shape_polygon
    b = pcb.load_board(pcb.find_files(board_dir))
    p, dw, _ = pcb.make_project(b, lib, pcb.PcbOptions(sides="top", clear_copper=True,
                                                       drill=False, cut_out=False))
    kinds = [o.kind for o in p.operations]
    assert kinds == [CLEAR_COPPER, ISOLATE]          # rensning först, isoleringen sist
    clr = p.operations[0]
    assert clr.tool_id == "flat1" and clr.depth == pytest.approx(0.1)
    tps = [generate(o, lib.get(o.tool_id), dw, p) for o in p.operations]
    assert all(not t.warnings for t in tps)
    zs = [m.z for m in tps[0].moves if m.kind != RAPID and m.z < 0]
    assert min(zs) == pytest.approx(-0.1)            # ett enda djup
    cut, X, Y, res = _sim_cut_area(tps, p)
    copper = copper_region([s for s in dw.shapes if s.layer == pcb.LAYER_TOP])
    board = shape_polygon(next(s for s in dw.shapes if s.layer == pcb.LAYER_OUTLINE))
    inc = contains_xy(copper.buffer(-0.05), X, Y)
    inb = contains_xy(board.buffer(-0.05), X, Y)
    assert not (cut & inc).any()                     # ledare och pads är kvar
    free = inb & ~contains_xy(copper.buffer(0.05), X, Y)
    left = (free & ~cut).sum() / free.sum()
    assert left < 0.02                               # nästan all annan koppar är borta


def test_gui_clear_copper_tile(tmp_path, monkeypatch, board_dir):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    from cnccam.project import CLEAR_COPPER
    from cnccam.gui.main_window import MainWindow
    from cnccam.gui import pcbdialog
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))

    def run(self):
        self.clear.setChecked(True)
        self.accept()
        return 1
    monkeypatch.setattr(pcbdialog.PcbDialog, "exec", run)
    w = MainWindow()
    try:
        assert w.open_path(str(board_dir / "kort-F_Cu.gtl"))
        assert w.project.operations[0].kind == CLEAR_COPPER
        op = w.add_operation(CLEAR_COPPER)
        assert op is not None and op.kind == CLEAR_COPPER and op.depth == pytest.approx(0.1)
        w.generate(wait=True)
        assert not w.panel.stale
    finally:
        w.close()
