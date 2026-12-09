"""POcam 2.4.3: skaftet i djupa profiler, hål och nära delar i profiler,
snabbrörelser vid hållflikar, för små borrhål och ramper i simuleringen."""
from pathlib import Path

import numpy as np
import pytest
import shapely
from shapely.geometry import Point, box

from cnccam.geometry import Drawing, Shape
from cnccam.project import DRILL, INSIDE, OUTSIDE, PROFILE, Operation, Project, Stock
from cnccam.simulation import HeightMap, build_steps
from cnccam.toolpath import RAPID, PathBuilder, generate_all
from cnccam.tools import default_tools, reach, reaching_tool

EX = Path(__file__).resolve().parents[1] / "examples"
TOOLS = {t.id: t for t in default_tools()}


class Lib:
    tools = list(TOOLS.values())

    def get(self, i):
        return TOOLS.get(i)


def _shape(poly, circle=None):
    s = Shape(np.asarray(poly.exterior.coords), True)
    s.circle = circle
    return s


def _run(project, drawing, res=0.1):
    tps = generate_all(project, drawing, Lib())
    hm = HeightMap(project.stock, res)
    m = project.machine
    for s in build_steps(tps, m.rapid_rate, m.accel, m.limits()):
        hm.apply(s)
    return tps, hm


def _cut_inside(hm, region, tol=0.12):
    X, Y = np.meshgrid(hm.xs, hm.ys)
    return int(((hm.z < -0.02) & shapely.contains_xy(region.buffer(-tol), X, Y)).sum())


# ------------------------------------------------------------- skaftet i profilen
PART = box(8, 8, 30, 32).union(Point(50, 20).buffer(8, 64))


def _deep_profile(tool_id):
    d = Drawing([_shape(box(8, 8, 30, 32)), _shape(Point(50, 20).buffer(8, 64))])
    p = Project(stock=Stock(71, 40, 10))
    p.operations = [Operation(PROFILE, tool_id, shape_ids=[0, 1], depth=10, side=OUTSIDE)]
    return p, d


def test_deep_profile_clears_waste_side_for_shank():
    """Profil 10 mm djup med 2 mm-fräsen (8 mm skär, 3,175 mm skaft): spåret
    fräses bredare upptill på spillsidan, så att skaftet bara kan nudda delens
    egen kant. Förr gned det mot båda väggarna."""
    p, d = _deep_profile("flat2")
    tps, hm = _run(p, d)
    assert _cut_inside(hm, PART) == 0                     # delen är orörd
    assert hm.holder_marks                                # mot delens kant: går inte att undvika
    on_waste = [m for m in hm.holder_marks if not PART.buffer(0.05).contains(Point(m[0], m[1]))]
    assert not on_waste, on_waste[:3]
    w = " ".join(tps[0].warnings)
    assert "spillsidan" in w and "skärlängden" in w
    assert "Planfräs 3.175 mm" in w                       # tipset om en fräs som når
    # Spåret upptill är bredare än fräsen: minst skaftets bredd
    x = np.argmin(np.abs(hm.xs - 32.5))
    y = np.argmin(np.abs(hm.ys - 20.0))
    assert hm.z[y, x] < -2.0                              # 2,5 mm från kanten, 2 mm-fräs: ny frigång


def test_deep_profile_with_long_tool_is_unchanged():
    p, d = _deep_profile("flat3175")
    tps, hm = _run(p, d)
    assert not hm.holder and not tps[0].warnings
    assert _cut_inside(hm, PART) == 0


def test_reaching_tool_picks_a_bit_that_reaches():
    lib = list(TOOLS.values())
    assert reach(TOOLS["flat2"]) == 8
    assert reaching_tool(lib, TOOLS["flat2"], 6).id == "flat2"         # når: behåll
    assert reaching_tool(lib, TOOLS["flat2"], 10.3).id == "flat3175"    # når inte: byt
    assert reaching_tool(lib, TOOLS["flat2"], 40).id == "flat2"         # ingen når
    assert reaching_tool(lib, None, 10).id == "flat3175"


# ------------------------------------------------------------- hål och nära delar
def test_outside_profile_cuts_holes_on_their_inside():
    """Utsida på en del med ett hål: hålet fräses inuti. Förr fräste profilen
    utanför hålets kant, rakt in i delen."""
    outer, hole = box(10, 10, 50, 40), Point(30, 25).buffer(6, 64)
    d = Drawing([_shape(outer), _shape(hole)])
    p = Project(stock=Stock(70, 50, 6))
    p.operations = [Operation(PROFILE, "flat3175", shape_ids=[0, 1], depth=6, side=OUTSIDE)]
    tps, hm = _run(p, d)
    assert _cut_inside(hm, outer.difference(hole)) == 0
    i, j = np.argmin(np.abs(hm.xs - 30 - 4.5)), np.argmin(np.abs(hm.ys - 25))
    assert hm.z[j, i] < -5.9                               # hålets kant är fräst


def test_inside_profile_is_unchanged_by_nesting():
    outer, hole = box(10, 10, 50, 40), Point(30, 25).buffer(6, 64)
    d = Drawing([_shape(outer), _shape(hole)])
    p = Project(stock=Stock(70, 50, 6))
    p.operations = [Operation(PROFILE, "flat3175", shape_ids=[1], depth=2, side=INSIDE)]
    tps, hm = _run(p, d)
    assert _cut_inside(hm, box(0, 0, 70, 50).difference(hole)) == 0


def test_parts_closer_than_the_bit_are_cut_together():
    """Två delar 1,4 mm isär med en 3,175 mm-fräs: förr skar fräsen i grannen."""
    a, b = box(8, 20, 21, 34), box(22.4, 20, 36, 34)
    d = Drawing([_shape(a), _shape(b), _shape(Point(55, 25).buffer(6, 64))])
    p = Project(stock=Stock(80, 50, 3))
    p.operations = [Operation(PROFILE, "flat3175", shape_ids=[0, 1, 2], depth=1.5,
                              side=OUTSIDE)]
    tps, hm = _run(p, d)
    assert _cut_inside(hm, a.union(b)) == 0
    assert any("närmare varandra" in w for w in tps[0].warnings)
    i, j = np.argmin(np.abs(hm.xs - 55 - 6.8)), np.argmin(np.abs(hm.ys - 25))
    assert hm.z[j, i] < -1.4                               # den tredje fräses som vanligt


# ------------------------------------------------------------- snabbrörelser och borrning
def test_plunge_never_rapids_below_target():
    """Står fräsen på en hållflik (målet ovanför förra nivån) gick
    snabbrörelsen förr ner i fliken och matningen sedan upp igen."""
    m = Project().machine
    b = PathBuilder(m, 300, 80)
    b.z = 2.0
    b.plunge(-1.0, -1.2)
    rapids = [mv.z for mv in b.moves if mv.kind == RAPID]
    assert min(rapids) >= -1.0 + 1e-9
    assert b.z == pytest.approx(-1.0)


def test_profile_with_tabs_and_lead_has_no_rapid_into_stock():
    d = Drawing([_shape(Point(20, 20).buffer(9, 64))])
    p = Project(stock=Stock(40, 40, 3))
    op = Operation(PROFILE, "flat2", shape_ids=[0], depth=3, side=OUTSIDE, tabs=4,
                   tab_height=2.0, ramp=False, lead_in=True)
    p.operations = [op]
    tps, hm = _run(p, d)
    assert not hm.collisions, hm.collisions[:3]


def test_holes_smaller_than_the_bit_are_warned():
    d = Drawing([_shape(Point(10, 10).buffer(0.5, 32), (10, 10, 0.5)),
                 _shape(Point(30, 10).buffer(1.6, 32), (30, 10, 1.6))])
    p = Project(stock=Stock(40, 20, 3))
    p.operations = [Operation(DRILL, "flat3175", shape_ids=[0, 1], depth=3)]
    tps = generate_all(p, d, Lib())
    assert any("1 hål är mindre än fräsen" in w for w in tps[0].warnings)


# ------------------------------------------------------------- simuleringen
def test_ramp_down_leaves_no_wedge_behind_the_bit():
    """En planfräs som rampar ner: hela fräsens fotavtryck i slutläget är
    nere på slutdjupet. Förr blev en kil kvar bakom fräsen, och lyftet efter
    syntes som en krock."""
    from cnccam.toolpath import Toolpath, Move, FEED
    t = TOOLS["flat2"]
    tp = Toolpath(Operation(PROFILE, t.id), t, 10000)
    tp.moves = [Move(RAPID, 10, 10, 1), Move(FEED, 10, 10, 0, 80), Move(FEED, 20, 10, -2, 300),
                Move(RAPID, 20, 10, 5)]
    st = Stock(30, 20, 5)
    hm = HeightMap(st, 0.05)
    for s in build_steps([tp], 1000):
        hm.apply(s)
    X, Y = np.meshgrid(hm.xs, hm.ys)
    foot = np.hypot(X - 20, Y - 10) <= 0.9
    assert float(hm.z[foot].max()) <= -1.99
    assert not hm.collisions


# ------------------------------------------------------------- guiden och ny profil
@pytest.fixture
def win(monkeypatch):
    qt = pytest.importorskip("PySide6.QtWidgets")
    if qt.QApplication.instance() is None:
        pytest.skip("Qt saknas")
    from cnccam.gui import main_window
    monkeypatch.setattr(main_window.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)
    w = main_window.MainWindow()
    yield w
    w._dirty = False
    w.close()
    w.deleteLater()


def test_new_cut_out_profile_gets_a_bit_that_reaches(win):
    w = win
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    w.project.stock.thickness = 10
    w.settings.setValue("last_tool", "flat2")
    if w.library.get("flat3175") is None or w.library.get("flat2") is None:
        pytest.skip("standardfräsarna saknas i biblioteket")
    w.view2d.select_ids([0])
    op = w.add_operation(PROFILE)
    assert op.tool_id == "flat3175" and op.depth == 10
    w.project.stock.thickness = 5                         # 2 mm-fräsen når: behålls
    w.settings.setValue("last_tool", "flat2")
    w.view2d.select_ids([0])
    op = w.add_operation(PROFILE)
    assert op.tool_id == "flat2"


def test_wizard_cuts_out_with_a_bit_that_reaches(win):
    """Guiden: grovfräsning med 2 mm-fräsen i 10 mm material. Utskärningen
    får 3,175 mm-fräsen (12 mm skär), inte 2 mm-fräsen (8 mm skär)."""
    from cnccam.gui.wizard import GuideDialog
    w = win
    if w.library.get("flat3175") is None or w.library.get("flat2") is None:
        pytest.skip("standardfräsarna saknas i biblioteket")
    g = GuideDialog(w)
    g._load(str(EX / "trappa.stl"))
    g.thick.setValue(10.0)
    g._apply_material()
    g._prepare_quality()
    g._prepare_tools()
    for b in g.tool_group.buttons():
        b.setChecked(b.property("tid") == "flat2")
    g.cut3d.setChecked(True)
    g._build()
    tools = {op.kind: op.tool_id for op in w.project.operations}
    assert tools["rough3d"] == "flat2"
    assert tools[PROFILE] == "flat3175"
    g.close()


def test_random_2d_operations():
    """Ett urval slumpade profiler, fickor och borrningar (fler: python -m tests.fuzz2d 0 500).
    Inget får skära i delen, gå snabbt genom material eller ge ogiltig G-kod."""
    from tests.fuzz2d import case
    bad = []
    for seed in (0, 7, 76, 79, 144, 511, 1063, 1118, 1156, 2003):
        desc, probs, _ = case(seed)
        if probs:
            bad.append((desc, probs))
    assert not bad, bad
