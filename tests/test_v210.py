"""2.10: material utanför delen som spännhylsan (colleten) skulle slå i fräses ner först."""
import json

import numpy as np
import pytest
from shapely.geometry import Point, box

from cnccam import i18n, jobs
from cnccam.geometry import Drawing, Shape
from cnccam.model3d import ModelPlacement, rotary_sides, side_stock
from cnccam.project import (FINISH3D, Operation, OUTSIDE, POCKET, PROFILE, Project,
                            ROUGH3D, Stock)
from cnccam.simulation import HeightMap, build_steps
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate_all
from tests.stl_shapes import terrace

S = 100.0


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def slab(bottom=-28.0, top=-12.0, boss=0.0):
    """Låg platta 40 × 40 mitt i materialet, med en hög tapp i mitten."""
    e = [30, 45, 55, 70]
    return terrace(e, e, [[top] * 3, [top, boss, top], [top] * 3], bottom)


def square():
    return Drawing([Shape(np.array([(30, 30), (70, 30), (70, 70), (30, 70), (30, 30)], float), True)])


def project(ops, t=30.0, **kw):
    # Modellen ligger redan på sin plats
    p = Project(stock=Stock(S, S, t), operations=ops, **kw)
    return p


@pytest.fixture(autouse=True)
def as_is(monkeypatch):
    """Modellen är redan i materialets koordinater."""
    import cnccam.model3d as m3
    real = m3.place
    monkeypatch.setattr(m3, "place", lambda t, pl, s: real(t, pl, s) if pl.rotary
                        else np.asarray(t, float).reshape(-1, 3, 3))


def simulate(tps, p, model=None, res=0.25):
    hm = HeightMap(p.stock, res)
    hm.set_model(model)
    for s in build_steps(tps, 1000):
        hm.apply(s)
    return hm


def rough(**kw):
    return Operation(ROUGH3D, "flat3175", depth=28, stepdown=2.0, allowance=0.3, **kw)


def profile(**kw):
    kw.setdefault("depth", 28)
    return Operation(PROFILE, "flat3175", shape_ids=[0], side=OUTSIDE, stepdown=2.0, **kw)


def test_rough_and_profile_go_free_and_part_is_untouched(lib):
    model = slab()
    ops = [rough(), profile()]
    p = project(ops)
    for o in ops:
        o.holder_clear = False
    hm = simulate(generate_all(p, square(), lib, model), p, model)
    assert hm.holder and max(h.worst for h in hm.holder.values()) > 5      # så var det förr
    for o in ops:
        o.holder_clear = True
    tps = generate_all(p, square(), lib, model)
    hm = simulate(tps, p, model)
    assert not hm.holder and not hm.gouges and not hm.collisions
    assert any("fräses därför ner" in w for w in tps[0].warnings)
    assert not any("är för stort för" in w for tp in tps for w in tp.warnings)
    # Bara så djupt som behövs (28 - 20 + 1), och hörnen långt bort står kvar
    assert hm.z[2, 2] == 0
    ring = hm.z[(np.abs(hm.ys - 20) < 1)][:, np.abs(hm.xs - 50) < 5]
    assert -9.3 < ring.min() and ring.max() < -7.9


def test_shallow_job_is_unchanged(lib):
    op = profile(depth=10)
    p = project([op])
    a = generate_all(p, square(), lib)[0]
    op.holder_clear = False
    b = generate_all(p, square(), lib)[0]
    assert a.moves == b.moves and a.warnings == b.warnings


def test_collet_in_the_part_itself_only_warns(lib):
    """En vanlig profil i full höjd: colleten når in över delen, det hjälper inte att
    fräsa ner spillet."""
    op = profile()
    p = project([op])
    a = generate_all(p, square(), lib)[0]
    assert any("tar i själva delen" in w for w in a.warnings)
    assert any("är för stort för" in w for w in a.warnings)
    op.holder_clear = False
    assert generate_all(p, square(), lib)[0].moves == a.moves


def test_unknown_part_is_left_alone(lib):
    op = Operation(POCKET, "flat3175", shape_ids=[0], depth=26, stepdown=2.0)
    p = project([op])
    a = generate_all(p, square(), lib)[0]
    assert not any("fräses därför ner" in w or "själva delen" in w for w in a.warnings)
    op.holder_clear = False
    assert generate_all(p, square(), lib)[0].moves == a.moves


def test_other_drawn_shapes_and_clamps_are_kept(lib):
    model = slab()
    dr = square()
    other = box(76, 40, 84, 60)
    dr.shapes.append(Shape(np.asarray(other.exterior.coords), True))
    p = project([rough(), profile()])
    p.clamps = [{"x": 40, "y": -5, "w": 20, "h": 18, "z": 12}]
    tps = generate_all(p, dr, lib, model)
    hm = HeightMap(p.stock, 0.25)
    hm.clamps = p.clamps
    for s in build_steps(tps, 1000):
        hm.apply(s)
    X, Y = np.meshgrid(hm.xs, hm.ys)
    keep = (X > 76.2) & (X < 83.8) & (Y > 40.2) & (Y < 59.8)
    assert (hm.z[keep] == 0).all()
    assert not hm.clamp_hits
    assert any("tar i själva delen" in w for w in tps[0].warnings)   # grannen är i vägen


def test_finish_and_ball(lib):
    model = slab()
    ops = [rough(), Operation(FINISH3D, "ball3175", depth=28, stepover=0.3)]
    p = project(ops)
    tps = generate_all(p, None, lib, model)
    hm = simulate(tps, p, model)
    assert not hm.holder and not hm.gouges and not hm.collisions
    ops[0].holder_clear = False               # då gör finfräsen det själv
    tps = generate_all(p, None, lib, model)
    hm = simulate(tps, p, model)
    assert 1 not in hm.holder and not hm.gouges and not hm.collisions


def test_compute_gives_the_same(lib):
    p = project([rough(), profile()])
    res = jobs.compute(jobs.snapshot(p, square(), lib, slab()))
    ref = generate_all(p, square(), lib, slab())
    assert [len(t.moves) for t in res.toolpaths] == [len(t.moves) for t in ref]
    assert any("fräses" in w for w in res.warnings[p.operations[0].id])


def test_side_two_is_mirrored(lib):
    dr = Drawing([Shape(np.array([(20, 30), (50, 30), (50, 70), (20, 70), (20, 30)], float), True)])
    from cnccam.holderclear import part_area
    p = project([Operation(PROFILE, "flat3175", shape_ids=[0], side=OUTSIDE, face=2)],
                two_sided=True)
    a = part_area(p, dr, None, 2)
    assert a.contains(box(50, 30, 80, 70)) and not a.contains(Point(30, 50))
    assert a.contains(Point(S - p.dowel_margin, S / 2))


def test_old_project_and_translation(lib):
    d = json.loads(project([rough()]).to_json())
    d["operations"][0].pop("holder_clear")
    assert Project.from_json(json.dumps(d)).operations[0].holder_clear
    tps = generate_all(project([rough(), profile()]), square(), lib, slab())
    tps += generate_all(project([profile()]), square(), lib)
    i18n.load_catalog("en")
    try:
        for w in [w for tp in tps for w in tp.warnings if "colleten" in w]:
            assert "colleten" not in i18n.tr(w) and "collet" in i18n.tr(w)
        assert i18n.tr("Fräs ner material som tar i") != "Fräs ner material som tar i"
    finally:
        i18n.load_catalog("sv")


def test_rotary_ends_go_free(lib):
    """Runt om med grov stång: colleten slog i stångens ändar."""
    a = np.linspace(0, 2 * np.pi, 33)
    t = []
    for u, v in zip(a[:-1], a[1:]):
        (y0, z0), (y1, z1) = [(12 * np.cos(q), 12 * np.sin(q)) for q in (u, v)]
        t += [[(0, y0, z0), (50, y0, z0), (50, y1, z1)], [(0, y0, z0), (50, y1, z1), (0, y1, z1)],
              [(0, 0, 0), (0, y0, z0), (0, y1, z1)], [(50, 0, 0), (50, y1, z1), (50, y0, z0)]]
    model = np.array(t, float)
    pl = ModelPlacement(rotary=True)
    op = Operation(ROUGH3D, "flat3175", depth=60, stepdown=2.0, allowance=0.3)
    p = Project(stock=Stock(100, 50, 50), operations=[op], model_placement=pl)

    def worst(on):
        op.holder_clear = on
        tps = generate_all(p, None, lib, model)
        out = []
        for tp, k in zip(tps, rotary_sides(pl)):
            q = Project(stock=side_stock(p.stock, pl, k))
            hm = simulate([tp], q)
            assert not hm.collisions
            out.append(max([h.worst for h in hm.holder.values()], default=0.0))
        return tps, out
    assert min(worst(False)[1]) > 4
    tps, out = worst(True)
    assert max(out) == 0
    assert all(min(m.z for m in tp.moves) >= -26 for tp in tps)


def test_checkbox_in_panel(lib):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from cnccam.gui.operations import OperationPanel
    w = OperationPanel(lib)
    op = profile()
    w.set_operations([op])
    w.list.setCurrentRow(0)
    assert w.holder_clear.isHidden()
    w.set_advanced(True)
    assert not w.holder_clear.isHidden() and w.holder_clear.isChecked()
    w.holder_clear.setChecked(False)
    assert op.holder_clear is False


def test_thin_bit_with_thick_shank_can_clear_deep(lib):
    """2 mm-fräs, 8 mm skär, 3,175 mm skaft: frigången görs bredare upptill, så att varken
    colleten eller skaftet tar i när den fräses."""
    model = slab(-31.0, -19.0, -19.0)
    # Grov med en lång fräs först, sedan profilen med den korta
    first = rough(holder_clear=False)
    first.depth = 20
    op = profile(depth=31)
    op.tool_id = "flat2"
    p = project([first, op], t=33.0)
    tp = generate_all(p, square(), lib, model)[1]
    op.holder_clear = False
    n = len(generate_all(p, square(), lib, model)[1].moves)
    hm = simulate([generate_all(p, square(), lib, model)[0], tp], p, model)
    assert not any(h.what == "hylsa" for h in hm.holder.values()) and not hm.gouges
    tp.moves = tp.moves[:-n]
    assert min(m.z for m in tp.moves) < -12
    assert not simulate([tp], p, model).holder
