"""2.3: mjuk in- och utkörning, hörnfrigång (dogbone/T-bone) och spännjärn som hinder."""
import math
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import LineString, Point, Polygon, box

from cnccam import clamps as clamps_mod
from cnccam.gcode import write_gcode
from cnccam.geometry import Drawing, Shape
from cnccam.project import INSIDE, OUTSIDE, POCKET, PROFILE, Operation, Project
from cnccam.tools import ToolLibrary
from cnccam.toolpath import PLUNGE, RAPID, generate, generate_all

EX = Path(__file__).resolve().parents[1] / "examples"
R = 3.175 / 2


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def rect(x0, y0, w, h):
    return Shape(np.array([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h), (x0, y0)],
                          float), True)


def circle(cx, cy, d, n=96):
    a = np.linspace(0, 2 * math.pi, n + 1)
    return Shape(np.c_[cx + d / 2 * np.cos(a), cy + d / 2 * np.sin(a)], True,
                 circle=(cx, cy, d / 2))


def cuts(tp):
    return [m for m in tp.moves if m.kind != RAPID]


def min_dist_to(tp, x, y):
    return min(math.hypot(m.x - x, m.y - y) for m in cuts(tp))


# ---------------------------------------------------------------------- in- och utkörning

@pytest.mark.parametrize("side", [OUTSIDE, INSIDE])
def test_lead_in_plunges_in_the_waste_and_never_gouges(lib, side):
    d = Drawing([rect(20, 20, 40, 30)])
    part = Polygon(d.shapes[0].points)
    op = Operation(PROFILE, "flat3175", shape_ids=[0], depth=3, stepdown=1, side=side,
                   lead_in=True, ramp=False)
    tp = generate(op, lib.get("flat3175"), d, Project())
    assert not tp.warnings
    plunges = [m for m in tp.moves if m.kind == PLUNGE]
    assert len(plunges) == 3                      # en nedgång per djup
    for m in plunges:
        # Nedgången sker en bit ut i spillet, inte på konturen (där den lämnar märke)
        assert part.exterior.distance(Point(m.x, m.y)) > R + 1.0
        assert part.contains(Point(m.x, m.y)) == (side == INSIDE)
    # Ingen rörelse skär i delen: fräsens mitt är aldrig närmare kanten än radien
    for m in cuts(tp):
        if m.z < 0:
            assert part.exterior.distance(Point(m.x, m.y)) >= R - 1e-3
    # Bågarna blir G2/G3 i G-koden
    g = write_gcode([tp], Project())
    assert any(l.startswith(("G2", "G3")) for l in g.splitlines())


def test_lead_in_arc_is_tangent_to_the_wall(lib):
    d = Drawing([rect(20, 20, 40, 30)])
    op = Operation(PROFILE, "flat3175", shape_ids=[0], depth=1, stepdown=1, lead_in=True,
                   ramp=False)
    tp = generate(op, lib.get("flat3175"), d, Project())
    mv = tp.moves
    k = next(i for i, m in enumerate(mv) if m.kind == PLUNGE)
    arc = [(m.x, m.y) for m in mv[k:k + 14]]
    # Bågens sista bit är parallell med väggen den möter (rak sida på rektangeln)
    (x1, y1), (x2, y2) = arc[-2], arc[-1]
    assert abs(x2 - x1) < 1e-3 or abs(y2 - y1) < 1e-3
    # och mötespunkten ligger på den förskjutna konturen, mitt på en sida
    off = Polygon(d.shapes[0].points).buffer(R, join_style="round", quad_segs=16)
    assert off.exterior.distance(Point(arc[-1])) < 1e-3


def test_lead_in_with_ramp_descends_along_the_arc(lib):
    d = Drawing([rect(20, 20, 40, 30)])
    op = Operation(PROFILE, "flat3175", shape_ids=[0], depth=2, stepdown=0.1, lead_in=True,
                   ramp=True, ramp_angle=3)
    tp = generate(op, lib.get("flat3175"), d, Project())
    plunges = [m for m in tp.moves if m.kind == PLUNGE]
    # Det lilla skärdjupet ryms i bågen: fräsen står kvar på förra nivån och rampar ner
    z = -0.1
    k = tp.moves.index(plunges[1])
    assert plunges[1].z == pytest.approx(-0.1, abs=1e-6)
    after = tp.moves[k + 1:k + 14]
    zs = [m.z for m in after]
    assert zs == sorted(zs, reverse=True) and zs[-1] == pytest.approx(-0.2, abs=1e-6)
    assert z > zs[-1]


def test_lead_in_falls_back_in_a_tiny_hole(lib):
    d = Drawing([circle(30, 30, 4.0)])
    op = Operation(PROFILE, "flat3175", shape_ids=[0], depth=1, side=INSIDE, lead_in=True)
    tp = generate(op, lib.get("flat3175"), d, Project())
    assert cuts(tp)
    assert any("fick inte plats" in w for w in tp.warnings)


def test_lead_in_keeps_the_tabs(lib):
    d = Drawing([rect(20, 20, 40, 30)])
    op = Operation(PROFILE, "flat3175", shape_ids=[0], depth=3, stepdown=1, lead_in=True,
                   tabs=4, tab_height=1, ramp=False)
    tp = generate(op, lib.get("flat3175"), d, Project())
    assert len(tp.tabs_xy) == 4
    tab_top = -3 + 1
    mv = tp.moves
    for x, y in tp.tabs_xy:
        over = [(a, b) for a, b in zip(mv, mv[1:]) if b.kind != RAPID and
                LineString([(a.x, a.y), (b.x + 1e-9, b.y)]).distance(Point(x, y)) < 0.05]
        assert len(over) >= 3                       # ett varv per djup går över fliken
        assert min(min(a.z, b.z) for a, b in over) >= tab_top - 1e-6
    # Nedgången sker inte på en flik
    for m in (m for m in tp.moves if m.kind == PLUNGE):
        assert all(math.hypot(m.x - x, m.y - y) > 3 for x, y in tp.tabs_xy)


def test_lead_in_off_is_unchanged(lib):
    d = Drawing([rect(20, 20, 40, 30)])
    a = generate(Operation(PROFILE, "flat3175", shape_ids=[0], depth=2), lib.get("flat3175"),
                 d, Project())
    b = generate(Operation(PROFILE, "flat3175", shape_ids=[0], depth=2, lead_in=False,
                           corner_relief="off"), lib.get("flat3175"), d, Project())
    assert [(m.kind, m.x, m.y, m.z) for m in a.moves] == [(m.kind, m.x, m.y, m.z) for m in b.moves]


# ---------------------------------------------------------------------- hörnfrigång

CORNERS = [(20, 20), (60, 20), (60, 50), (20, 50)]


def test_dogbone_reaches_into_pocket_corners(lib):
    d = Drawing([rect(20, 20, 40, 30)])
    plain = generate(Operation(POCKET, "flat3175", shape_ids=[0], depth=2), lib.get("flat3175"),
                     d, Project())
    bone = generate(Operation(POCKET, "flat3175", shape_ids=[0], depth=2,
                              corner_relief="dogbone"), lib.get("flat3175"), d, Project())
    for cx, cy in CORNERS:
        assert min_dist_to(plain, cx, cy) == pytest.approx(R * math.sqrt(2), abs=0.02)
        # Fräsens kant når hörnets spets
        assert min_dist_to(bone, cx, cy) == pytest.approx(R, abs=1e-3)
    assert not bone.warnings


def test_tbone_goes_straight_out_along_the_long_side(lib):
    d = Drawing([rect(20, 20, 40, 30)])            # 40 lång (X), 30 bred (Y)
    tp = generate(Operation(POCKET, "flat3175", shape_ids=[0], depth=2, corner_relief="tbone"),
                  lib.get("flat3175"), d, Project())
    for cx, cy in CORNERS:
        assert min_dist_to(tp, cx, cy) == pytest.approx(R, abs=1e-3)
        # Fräsens mitt står på kortsidans linje (x = 20 eller 60): urgröpningen går ut i X
        sy = 1 if cy == 20 else -1
        assert any(abs(m.x - cx) < 1e-6 and abs(m.y - (cy + sy * R)) < 1e-6 for m in cuts(tp))


def test_corner_relief_on_profiles(lib):
    # L-form: ett inåtgående hörn (270°) i delen vid (40, 40)
    L = Shape(np.array([(20, 20), (60, 20), (60, 40), (40, 40), (40, 60), (20, 60), (20, 20)],
                       float), True)
    d = Drawing([L])
    out_plain = generate(Operation(PROFILE, "flat3175", shape_ids=[0], depth=1),
                         lib.get("flat3175"), d, Project())
    out_bone = generate(Operation(PROFILE, "flat3175", shape_ids=[0], depth=1,
                                  corner_relief="dogbone"), lib.get("flat3175"), d, Project())
    assert min_dist_to(out_plain, 40, 40) == pytest.approx(R * math.sqrt(2), abs=0.02)
    assert min_dist_to(out_bone, 40, 40) == pytest.approx(R, abs=1e-3)
    # Insida av en rektangel (genomgående tapphål): alla fyra hörnen
    d2 = Drawing([rect(20, 20, 40, 30)])
    ins = generate(Operation(PROFILE, "flat3175", shape_ids=[0], depth=1, side=INSIDE,
                             corner_relief="tbone", lead_in=True), lib.get("flat3175"), d2,
                   Project())
    for cx, cy in CORNERS:
        assert min_dist_to(ins, cx, cy) == pytest.approx(R, abs=1e-3)


def test_corner_relief_skips_round_shapes_and_warns(lib):
    d = Drawing([circle(40, 40, 20)])
    tp = generate(Operation(POCKET, "flat3175", shape_ids=[0], depth=1, corner_relief="dogbone"),
                  lib.get("flat3175"), d, Project())
    assert cuts(tp)
    assert any("inga innerhörn" in w for w in tp.warnings)


def test_corner_relief_with_adaptive_warns(lib):
    d = Drawing([rect(20, 20, 40, 30)])
    tp = generate(Operation(POCKET, "flat3175", shape_ids=[0], depth=1, corner_relief="dogbone",
                            strategy="adaptive"), lib.get("flat3175"), d, Project())
    assert any("vanlig strategi" in w for w in tp.warnings)


# ---------------------------------------------------------------------- spännjärn

def clamp_project(**kw):
    p = Project()
    p.stock.width, p.stock.height = 120, 80
    p.clamps = [{"x": 50, "y": -5, "w": 20, "h": 30, "z": 12}]
    p.clamp_margin = kw.get("margin", 3.0)
    p.clamp_z_margin = kw.get("z_margin", 3.0)
    return p


def test_pocket_keeps_away_from_clamp(lib):
    p = clamp_project()
    d = Drawing([rect(10, 10, 100, 60)])
    p.operations = [Operation(POCKET, "flat3175", shape_ids=[0], depth=1)]
    tp = generate_all(p, d, lib)[0]
    zone = box(50, -5, 70, 25)
    for m in cuts(tp):
        assert zone.distance(Point(m.x, m.y)) >= R + 3.0 - 1e-3
    assert any("spännjärn" in w for w in tp.warnings)
    assert not any("KROCK" in w for w in tp.warnings)


def test_rapids_are_lifted_over_clamps(lib):
    p = clamp_project()
    p.clamps = [{"x": 50, "y": -5, "w": 20, "h": 90, "z": 12}]     # tvärs över materialet
    d = Drawing([rect(10, 10, 20, 20), rect(90, 10, 20, 20)])
    p.operations = [Operation(PROFILE, "flat3175", shape_ids=[0, 1], depth=1)]
    tp = generate_all(p, d, lib)[0]
    assert not tp.warnings
    clear = 12 + 3
    zone = box(50, -5, 70, 85).buffer(R + 3.0)
    for a, b in zip(tp.moves, tp.moves[1:]):
        seg = LineString([(a.x, a.y), (b.x + 1e-9, b.y)])
        if seg.intersects(zone):
            assert min(a.z, b.z) >= clear - 1e-6
    assert max(m.z for m in tp.moves) == pytest.approx(clear)
    # Utan spännjärn: inget högt lyft
    p.clamps = []
    tp2 = generate_all(p, d, lib)[0]
    assert max(m.z for m in tp2.moves) == pytest.approx(p.machine.safe_z)


def test_collision_and_near_warnings(lib):
    p = clamp_project()
    d = Drawing([rect(10, 5, 100, 60)])          # profilen går rakt igenom spännjärnet
    p.operations = [Operation(PROFILE, "flat3175", shape_ids=[0], depth=1)]
    tp = generate_all(p, d, lib)[0]
    # 2.3.4: banan lyfts över spännjärnet i stället för att krocka
    assert not any("KROCK" in w for w in tp.warnings)
    assert any("Spännjärn 1 är i vägen" in w for w in tp.warnings)
    assert clamps_mod.collisions(tp, p) == []
    # Utan lyftet hade det varit en krock
    raw = generate(p.operations[0], lib.get("flat3175"), d, p)
    assert clamps_mod.collisions(raw, p) == [(1, "hit")]
    # Strax utanför spännjärnet men inom avståndet: lyfts också (2.3.4)
    p.clamps = [{"x": 50, "y": -10, "w": 20, "h": 10, "z": 12}]
    tp = generate_all(p, d, lib)[0]
    assert not any("KROCK" in w for w in tp.warnings)
    assert clamps_mod.collisions(tp, p) == []
    assert any("Spännjärn 1 är i vägen" in w for w in tp.warnings)
    # Utan lyftet hade banan bara gått för nära
    raw = generate(p.operations[0], lib.get("flat3175"), d, p)
    assert clamps_mod.collisions(raw, p) == [(1, "near")]


def test_gcode_starts_and_travels_above_clamps(lib):
    p = clamp_project()
    d = Drawing([rect(10, 10, 20, 20), rect(90, 10, 20, 20)])
    p.operations = [Operation(POCKET, "flat3175", shape_ids=[0], depth=1),
                    Operation(POCKET, "flat3175", shape_ids=[1], depth=1)]
    g = write_gcode(generate_all(p, d, lib), p).splitlines()
    zs = [l for l in g if l.startswith("G0 Z")]
    assert zs[0] == "G0 Z15"                    # första förflyttningen från okänt läge
    # Mellan fickorna (på var sin sida om spännjärnet) lyfts fräsen över det
    k = next(i for i, l in enumerate(g) if "Bearbetning" in l and i > 10 and
             any("Bearbetning" in x for x in g[:i]))
    before = g[k - 6:k + 8]
    assert any("Z15" in l for l in before)


def test_safe_rapid_and_rotary_ignore():
    p = clamp_project()
    via = clamps_mod.safe_rapid(p, (0, 10, 2), (100, 10, 2), R)
    assert via == [(0, 10, 15), (100, 10, 15)]
    assert clamps_mod.safe_rapid(p, (0, 60, 2), (100, 60, 2), R) == []    # går bredvid
    assert clamps_mod.safe_rapid(p, (0, 10, 20), (100, 10, 20), R) == []  # redan över
    p.model_placement.rotary = True
    assert clamps_mod.clamp_list(p) == []


def test_make_clamp_from_drag():
    c = clamps_mod.make_clamp(30, 20, 10, 5)
    assert c == {"x": 10, "y": 5, "w": 20, "h": 15, "z": clamps_mod.DEFAULT_HEIGHT}
    assert clamps_mod.make_clamp(0, 0, 0.5, 10) is None


def test_project_roundtrip(tmp_path):
    p = clamp_project(margin=4.5, z_margin=6)
    p.operations = [Operation(PROFILE, "flat3175", lead_in=True, lead_radius=2.5,
                              corner_relief="tbone")]
    p.save(tmp_path / "a.cncp")
    q = Project.load(tmp_path / "a.cncp")
    assert q.clamps == p.clamps and q.clamp_margin == 4.5 and q.clamp_z_margin == 6
    op = q.operations[0]
    assert op.lead_in and op.lead_radius == 2.5 and op.corner_relief == "tbone"


def test_clamp_changes_make_paths_stale(lib):
    from cnccam import jobs
    p = clamp_project()
    p.operations = [Operation(POCKET, "flat3175")]
    a = jobs.signatures(p, lib)
    p.clamps[0]["z"] = 20
    assert jobs.signatures(p, lib) != a


# ---------------------------------------------------------------------- fönstret

@pytest.fixture
def win(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    try:
        from cnccam.gui import main_window
    except ImportError as e:
        pytest.skip(str(e))
    monkeypatch.setattr(main_window.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)
    w = main_window.MainWindow()
    yield w
    w.close()


def test_draw_clamp_in_drawing(win):
    w = win
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    w.set_draw_mode("clamp")
    assert w.draw_buttons["clamp"].isChecked()
    assert w.add_figure("clamp", -5, 10, 15, 30) == 0
    assert w.project.clamps == [{"x": -5, "y": 10, "w": 20, "h": 20, "z": 12.0}]
    assert w.view2d.item_counts()["clamps"] == 1
    w.refresh_all()                                 # ritningen byggs om: spännjärnet är kvar
    assert w.view2d.item_counts()["clamps"] == 1
    assert w.add_figure("clamp", 0, 0, 0.2, 0.2) is None
    # Profil runt skylten krockar med spännjärnet
    w.view2d.select_all()
    w.add_operation(PROFILE)
    op = w.project.operations[-1]
    assert op.lead_in                               # nya profiler får mjuk in- och utkörning
    w.recompute()
    # 2.3.4: profilen lyfts över spännjärnet (ingen krock kvar), med en varning
    assert any("i vägen" in x for x in w.panel.warnings.get(op.id, []))
    assert not any("KROCK" in x for x in w.panel.warnings.get(op.id, []))
    w.set_draw_mode(None)


def test_clamp_dialog(win, monkeypatch):
    from cnccam.gui import clampdialog
    w = win
    w.project.clamps = [{"x": 1, "y": 2, "w": 10, "h": 5, "z": 8}]

    def fake_exec(self):
        assert self.table.rowCount() == 1
        self._add_row({"x": 50, "y": 50, "w": 10, "h": 10, "z": 15})
        self.margin.setValue(5)
        return True
    monkeypatch.setattr(clampdialog.ClampDialog, "exec", fake_exec)
    assert w.edit_clamps()
    assert len(w.project.clamps) == 2 and w.project.clamps[1]["z"] == 15
    assert w.project.clamp_margin == 5
    assert w.view2d.item_counts()["clamps"] == 2


def test_operation_panel_rows(win):
    w = win
    p = w.panel
    op = Operation(PROFILE, "flat3175", lead_in=True, corner_relief="dogbone")
    w.project.operations.append(op)
    p.set_operations(w.project.operations)
    p.list.setCurrentRow(0) if hasattr(p, "list") else None
    p.set_advanced(False)
    p._show(op)
    assert not p.rows["lead_in"].isHidden() and not p.rows["corner_relief"].isHidden()
    assert p.rows["lead_radius"].isHidden()          # bara i avancerat läge
    assert p.lead_in.isChecked() and p.corner_relief.currentData() == "dogbone"
    p.set_advanced(True)
    p._show(op)
    assert not p.rows["lead_radius"].isHidden()


def test_english_catalog_has_the_new_texts():
    from cnccam import i18n
    try:
        i18n.load_catalog("en")
        assert i18n.tr("Hörnfrigång") == "Corner relief"
        assert i18n.tr("Mjuk in- och utkörning (båge)") == "Smooth lead-in and lead-out (arc)"
        assert i18n.tr("Spännjärn") == "Clamps"
        assert i18n.tr("⚠ KROCK: banan går in i spännjärn 2. Flytta spännjärnet eller ändra "
                       "bearbetningen.").startswith("⚠ COLLISION: the toolpath runs into clamp 2")
    finally:
        i18n.load_catalog("sv")


def test_lead_in_does_not_cut_into_a_neighbour(lib):
    # Två delar 4 mm isär: bågen ut i spillet får inte skära i grannen
    d = Drawing([rect(20, 20, 30, 30), rect(54, 20, 30, 30)])
    op = Operation(PROFILE, "flat3175", shape_ids=[0, 1], depth=1, lead_in=True, lead_radius=3)
    tp = generate(op, lib.get("flat3175"), d, Project())
    parts = [Polygon(s.points) for s in d.shapes]
    for m in cuts(tp):
        if m.z < 0:
            assert min(q.distance(Point(m.x, m.y)) for q in parts) >= R - 1e-3


def test_gcode_is_valid_and_never_hits_a_clamp(lib):
    """Hela kedjan: in-/utkörning, hörnfrigång och spännjärn ger giltig GRBL-kod, och
    verktygets verkliga bana (bågarna uppdelade) går aldrig genom spännjärnet."""
    from tests.gcode_check import run
    p = clamp_project()
    p.clamps = [{"x": 48, "y": -5, "w": 10, "h": 90, "z": 12}]
    d = Drawing([rect(10, 10, 30, 30), rect(70, 10, 30, 30)])
    p.operations = [Operation(POCKET, "flat3175", shape_ids=[0], depth=1, corner_relief="tbone"),
                    Operation(PROFILE, "flat3175", shape_ids=[0, 1], depth=2, lead_in=True,
                              corner_relief="dogbone", tabs=2)]
    tps = generate_all(p, d, lib)
    # Rektanglar har inga inåtgående hörn på utsidan: bara den varningen
    assert [w for tp in tps for w in tp.warnings] == [
        "Hörnfrigång: inga innerhörn hittades (bara rundade eller trubbiga hörn)."]
    pts, errors = run(write_gcode(tps, p))
    assert not errors
    clamp = box(48, -5, 58, 85)
    for (x0, y0, z0, _), (x1, y1, z1, _) in zip(pts, pts[1:]):
        if LineString([(x0, y0), (x1 + 1e-9, y1)]).distance(clamp) < R:
            assert min(z0, z1) >= 12
