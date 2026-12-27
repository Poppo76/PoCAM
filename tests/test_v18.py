"""1.8: tvåsidig fräsning i 3D, bara ett läge och ett språk åt gången, snabbare simulering."""
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from cnccam.geometry import Drawing, Shape
from cnccam.project import Operation, Project, Stock, POCKET
from cnccam.simulation import BarSim, HeightMap, Step, build_steps, vertex_normals
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate_all, two_sided_fit, dowel_positions


def _rect(x0, y0, x1, y1):
    return Shape(np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], float), True)


def _two_sided(tmp_path, axis="y"):
    """Ficka på sida 1 och en ficka på sida 2 (ritad som den syns ovanifrån)."""
    p = Project(stock=Stock(60, 40, 6))
    p.two_sided, p.flip_axis = True, axis
    lib = ToolLibrary(Path(tmp_path) / "tools.json")
    d = Drawing(shapes=[_rect(15, 12, 25, 22), _rect(35, 18, 45, 28)], source="")
    p.operations = [Operation(POCKET, "flat3175", shape_ids=[0], depth=2, stepdown=1),
                    Operation(POCKET, "flat3175", shape_ids=[1], depth=2, stepdown=1)]
    p.operations[1].face = 2
    return p, lib, d


# ------------------------------------------------------------------ anpassa materialet
def test_two_sided_fit_leaves_room_for_dowels():
    p = Project()
    p.dowel_margin, p.dowel_d = 6.0, 6.0
    p.flip_axis = "y"                       # hålen vid vänster och höger kant
    w, h = two_sided_fit((10, 20, 50, 45), p)
    hole = 6 + 3 + 3
    assert (w, h) == (40 + 2 * hole, 25 + 10)
    p.flip_axis = "x"                       # hålen vid nedre och övre kant
    w, h = two_sided_fit((10, 20, 50, 45), p)
    assert (w, h) == (40 + 10, 25 + 2 * hole)
    # Delen mitt på det anpassade materialet når inte styrhålen (+ fräsens radie)
    p.stock = replace(p.stock, width=w, height=h)
    x0, y0 = (w - 40) / 2, (h - 25) / 2
    for cx, cy in dowel_positions(p):
        gap_y = max(y0 - cy, cy - (y0 + 25))
        assert gap_y >= p.dowel_d / 2 + 1.5


# ------------------------------------------------------------------ 3D-simulering, båda sidor
def test_steps_get_side_from_face(tmp_path):
    p, lib, d = _two_sided(tmp_path)
    tps = generate_all(p, d, lib)
    steps = build_steps(tps, 1000, sides=[0, 2], by_face=True)
    assert {s.side for s in steps} == {0, 2}
    # Sida 1 (med styrhålen) först, sedan sida 2
    sides = [s.side for s in steps]
    assert sides == sorted(sides)


@pytest.mark.parametrize("axis", ["x", "y"])
def test_flip_view_mirrors_like_the_flipped_stock(axis):
    s = Stock(30, 12, 6)
    b = BarSim(s, 0.5, flip=axis)
    v, dy, dz, hk, tk = b.side_view(2)
    assert v.shape == b.vox.shape and (hk, tk) == (s.height, s.thickness)
    # En punkt på sida 2 (materialets koordinater efter vändningen) ...
    x, y, z = 4.25, 2.25, -0.25
    bx, by, bz = b.to_bar(2, x, y, z)
    if axis == "y":
        assert np.allclose((bx, by, bz), (s.width - x, y, -s.thickness - z))
    else:
        assert np.allclose((bx, by, bz), (x, s.height - y, -s.thickness - z))
    # ... är samma kub som i stången (vy av samma data)
    v[int(x / b.dx), int(y / dy), int((z + tk) / dz)] = False
    assert not b.vox[int(bx / b.dx), int(by / b.dy), int((bz + s.thickness) / b.dz)]


@pytest.mark.parametrize("axis", ["x", "y"])
def test_side_two_is_milled_from_below(tmp_path, axis):
    """Fickan på sida 2 hamnar i undersidan, speglad som när materialet vänds,
    och fickan på sida 1 i ovansidan. Båda syns i samma stång."""
    p, lib, d = _two_sided(tmp_path, axis)
    tps = generate_all(p, d, lib)
    steps = build_steps(tps, 1000, sides=[0, 2], by_face=True)
    b = BarSim(p.stock, 0.25, flip=axis)
    for s in steps:
        b.apply(s)
    W, H, T = p.stock.width, p.stock.height, p.stock.thickness

    def solid(x, y, z):
        return bool(b.vox[int(x / b.dx), int(y / b.dy), int((z + T) / b.dz)])

    # Sida 1: fickan 15–25 × 12–22 i ovansidan
    assert not solid(20, 17, -0.5) and solid(20, 17, -2.6)
    # Sida 2: fickan ritad vid 35–45 × 18–28 (som den syns ovanifrån) sitter i
    # undersidan just där. Banan är speglad (materialet är vänt när den körs).
    assert not solid(40, 23, -T + 0.5) and solid(40, 23, -T + 2.6)
    assert solid(40, 23, -0.5)                 # ovansidan orörd där
    mx, my = (W - 40, 23) if axis == "y" else (40, H - 23)
    assert solid(mx, my, -T + 0.5)             # inte på den speglade platsen
    tp2 = [tp for tp in tps if getattr(tp.operation, "face", 1) == 2][0]
    xs = [m.x for m in tp2.moves if m.z < 0]
    ys = [m.y for m in tp2.moves if m.z < 0]
    assert abs(np.mean(xs) - mx) < 1.0 and abs(np.mean(ys) - my) < 1.0
    # Samma som höjdkartan för varje sida för sig
    for k, face in ((0, 1), (2, 2)):
        hm = HeightMap(p.stock, 0.25)
        for s in steps:
            if s.side == k:
                hm.apply(s)
        top = b.top_height(k)
        assert top.shape == hm.z.shape
        assert np.mean(np.abs(top - hm.z) < 0.3) > 0.97


def test_simulation_view_two_sided(tmp_path):
    from PySide6.QtWidgets import QApplication
    from cnccam.gui.simview import SimulationView
    QApplication.instance() or QApplication([])
    p, lib, d = _two_sided(tmp_path, "y")
    tps = generate_all(p, d, lib)
    v = SimulationView()
    if v.view is None:
        return
    v.set_data(p.stock, tps, 1000, flip="y")
    assert v.rotary and v.flip == "y" and v.sides == [0, 2]
    assert isinstance(v.hm, BarSim) and v.hm.flip == "y"
    assert v.follow.isVisibleTo(v) and "Vänd" in v.follow.text()
    assert "Sida 2 av 2" in v.info.text()
    # Vänd 180°: stångens punkt hamnar där sida 2 har den
    m = v._bar_matrix(180.0)
    pt = m @ np.array([10.0, 5.0, -1.0, 1.0])
    assert np.allclose(pt[:3], (p.stock.width - 10, 5, -p.stock.thickness + 1))
    assert np.allclose(v._bar_matrix(0.0), np.eye(4))
    # Spola tillbaka till sida 1
    first2 = next(i for i, s in enumerate(v.steps) if s.side == 2)
    v.seek(first2 - 1)
    assert "Sida 1 av 2" in v.info.text()
    # Normalerna är redan räknade (pyqtgraph:s egen loop var det som gjorde det segt)
    assert v.surface.opts["meshdata"]._vertexNormals is not None


# ------------------------------------------------------------------ snabbare yta
def _cut_bar():
    s = Stock(40, 10, 10)
    b = BarSim(s, 0.25)
    from cnccam.tools import default_tools
    tool = {t.id: t for t in default_tools()}["flat3175"]
    for k, y in enumerate((2.0, 5.0, 8.0)):
        b.apply(Step(tool, 3, y, -2 - k, 37, y, -2 - k, "feed", 0, 1.0, side=k % 4))
    return b, tool


def test_mesh_in_slabs_equals_whole_mesh():
    import cnccam.simulation as sim
    b, tool = _cut_bar()
    parts = b.mesh(normals=True)
    old = sim.MESH_SLAB
    try:
        sim.MESH_SLAB = 10_000                      # allt i en bit
        b._slabs.clear()
        whole = b.mesh(normals=True)
    finally:
        sim.MESH_SLAB = old
    a = np.unique(np.round(parts[0], 3), axis=0)
    c = np.unique(np.round(whole[0], 3), axis=0)
    assert len(parts[1]) == len(whole[1]) and a.shape == c.shape and np.allclose(a, c, atol=2e-3)
    assert len(parts[3]) == len(parts[0])
    assert np.allclose(np.linalg.norm(parts[3], axis=1), 1, atol=1e-3)
    # Normalerna åt samma håll som de pyqtgraph räknar från trianglarna (samma ljus)
    assert np.mean(np.sum(parts[3] * vertex_normals(parts[0], parts[1]), axis=1)) > 0.9


def test_mesh_is_recomputed_only_where_cut():
    b, tool = _cut_bar()
    b.mesh()
    before = dict(b._slabs)
    b.apply(Step(tool, 30, 5, -1, 32, 5, -1, "feed", 0, 1.0))
    after = b.mesh()
    changed = [k for k in b._slabs if b._slabs[k] is not before.get(k)]
    assert 0 < len(changed) < len(before)
    # Och resultatet är som en ny beräkning
    b2 = BarSim(b.stock, b.res)
    b2.set_state(b.copy_state())
    fresh = b2.mesh()
    assert len(after[1]) == len(fresh[1])
    # Bakåt (sparat läge) räknas om där det skiljer
    st = BarSim(b.stock, b.res).copy_state()
    b.set_state(st)
    assert len(b.mesh()[1]) == len(BarSim(b.stock, b.res).mesh()[1])


def test_vertex_normals_match_pyqtgraph():
    import pyqtgraph.opengl as gl
    b, _ = _cut_bar()
    verts, faces, _c = b.mesh(step=3)
    ours = vertex_normals(verts, faces)
    md = gl.MeshData(vertexes=verts, faces=faces)
    ref = md.vertexNormals()
    assert np.allclose(ours, ref, atol=1e-3)


# ------------------------------------------------------------------ bara ett läge åt gången
def test_loading_project_with_both_modes_keeps_rotary(tmp_path):
    p = Project()
    p.two_sided = True
    p.model_placement.rotary = True
    f = tmp_path / "p.cnccam"
    p.save(f)
    q = Project.load(f)
    assert q.model_placement.rotary and not q.two_sided


def test_dialogs_turn_off_the_other_mode():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from cnccam.gui.extras import RotaryDialog, TwoSidedDialog
    p = Project(stock=Stock(80, 20, 20))
    p.model_placement.rotary = True
    dlg = TwoSidedDialog(p, (10, 5, 50, 15))
    dlg.on.setChecked(True)
    dlg.apply()
    assert p.two_sided and not p.model_placement.rotary
    dlg = RotaryDialog(p, (60, 15, 15))
    dlg.on.setChecked(True)
    dlg.apply()
    assert p.model_placement.rotary and not p.two_sided


def test_two_sided_dialog_sets_stock_and_fits():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from cnccam.gui.extras import TwoSidedDialog
    p = Project(stock=Stock(50, 30, 6))
    dlg = TwoSidedDialog(p, (5, 5, 65, 35))
    assert "⚠" in dlg.size_info.text()            # för litet för styrhålen
    dlg.fit.click()
    assert dlg.fitted and "⚠" not in dlg.size_info.text()
    dlg.thick.setValue(9)
    dlg.on.setChecked(True)
    dlg.apply()
    assert (p.stock.width, p.stock.height, p.stock.thickness) == \
        (*two_sided_fit((5, 5, 65, 35), p), 9)
    # Utan ritning går det inte att anpassa
    assert not TwoSidedDialog(Project(), None).fit.isEnabled()


@pytest.fixture
def win(tmp_path, monkeypatch):
    try:
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        if not isinstance(app, QApplication):
            pytest.skip("Qt startades utan fönsterstöd")
        from cnccam.gui import main_window
    except ImportError as e:
        pytest.skip(str(e))
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)
    w = main_window.MainWindow()
    w.settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    yield w
    w.close()
    app.processEvents()


def test_only_one_language_is_checked(win):
    w = win

    def checked():
        out = []
        for acts in (w.lang_button_acts, w.lang_menu_acts):
            out.append(sorted(c for c, a in acts.items() if a.isChecked()))
        return out

    assert checked() == [["sv"], ["sv"]]
    w.lang_menu_acts["en"].trigger()
    assert checked() == [["en"], ["en"]]
    # Tillbaka till svenska (språket som gäller nu): förr blev båda markerade
    w.lang_button_acts["sv"].trigger()
    assert checked() == [["sv"], ["sv"]]
    # Klicka på det redan valda: det ska inte avmarkeras
    w.lang_menu_acts["sv"].trigger()
    assert checked() == [["sv"], ["sv"]]
    for acts in (w.theme_menu_acts,):
        assert sum(a.isChecked() for a in acts.values()) == 1


def test_mode_buttons_show_which_is_on(win, tmp_path):
    w = win
    w.project.two_sided = True
    w.refresh_all()
    assert w.acts["flip"].isChecked() and not w.acts["rotate"].isChecked()
