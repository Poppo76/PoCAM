"""1.5: 3D-finish "Linjer + höjdkurvor" med V-fräs mellan upphöjda bokstäver."""
import math

import numpy as np
import pytest
from scipy import ndimage

from cnccam.project import Project, Stock, Operation, FINISH3D
from cnccam.tools import default_tools


def _tool(tid):
    return {t.id: t for t in default_tools()}[tid]


def _ribs(tmp_path):
    """Platta med smala, snedställda upphöjda ribbor (som bokstäver), 1 mm höga."""
    import trimesh
    parts = [trimesh.creation.box((44, 24, 3), trimesh.transformations.translation_matrix((0, 0, 1.5)))]
    for k, ang in enumerate((-20, 0, 25, 60)):
        m = trimesh.transformations.rotation_matrix(math.radians(ang), (0, 0, 1))
        m = trimesh.transformations.translation_matrix((-15 + k * 10, 0, 3.5)) @ m
        parts.append(trimesh.creation.box((2.0, 16, 1.0), m))
    path = tmp_path / "ribbor.stl"
    trimesh.util.concatenate(parts).export(path)
    from cnccam.model3d import load_stl
    return load_stl(path)


def _floor_left(direction, stepover, tmp_path):
    from cnccam.toolpath3d import generate_3d
    from cnccam.simulation import simulate
    from cnccam.model3d import Grid, place, rasterize
    model = _ribs(tmp_path)
    p = Project(stock=Stock(50, 30, 6))
    tool = _tool("vbit60")
    op = Operation(FINISH3D, tool.id, depth=1.0, stepover=stepover, direction=direction,
                   boundary="model")
    tp = generate_3d(op, tool, model, p)
    res = 0.05
    hm = simulate([tp], p.stock, resolution=res)
    g = Grid(50, 30, res)
    H = rasterize(place(model, p.model_placement, p.stock) - np.array([res / 2, res / 2, 0]),
                  g, -6)[:hm.ny, :hm.nx]
    # Golvet mellan ribborna, mer än V-fräsens fas (0,1 + tan 30° · 1 mm) från väggarna
    rib = H > -0.5
    near = ndimage.binary_dilation(rib, iterations=int(0.8 / res))
    floor = (np.abs(H + 1.0) < 0.01) & ~near
    floor &= ndimage.binary_erosion(H > -2.9, iterations=int(4 / res))   # inte plattans kant
    left = hm.z[floor] - H[floor]
    return float(np.mean(left > 0.12)), tp


@pytest.mark.parametrize("stepover", [0.03])
def test_lines_and_contours_reach_floor_between_letters(tmp_path, stepover):
    # Förr slutade linjerna nästan 1 mm från varje vägg (marginalen räknades på
    # V-fräsens 6 mm diameter) och höjdkurvorna tar bara branta partier: en remsa
    # golv runt varje bokstav lämnades ofräst
    share_xw, _ = _floor_left("xw", stepover, tmp_path)
    share_x, _ = _floor_left("x", stepover, tmp_path)
    assert share_xw < 0.01
    assert share_xw <= share_x + 0.01


def test_vbit_wide_stepover_warns(tmp_path):
    _, tp = _floor_left("xw", 0.05, tmp_path)
    assert any("ränder" in w and "3 %" in w for w in tp.warnings)
    assert any("sneda" in w for w in tp.warnings) or not any("når inte" in w for w in tp.warnings)
    _, tp = _floor_left("xw", 0.03, tmp_path)
    assert not any("ränder" in w for w in tp.warnings)


def test_overlap_follows_stepover_not_diameter():
    from cnccam.model3d import Grid
    from cnccam.toolpath3d import _overlap
    g = Grid(50, 30, 0.1)
    op = Operation(FINISH3D, "vbit60", stepover=0.05)
    assert _overlap(g, _tool("vbit60"), op) < 0.6      # förr 1,5 mm (diameter/4)


def test_theme_dark_default_and_switch(tmp_path):
    pytest.importorskip("PySide6")
    from cnccam.gui import theme
    from PySide6.QtCore import QSettings
    assert theme.DEFAULT == "dark"
    qs = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    theme.save_theme("light", qs)
    assert qs.value("theme") == "light"
    old = theme.current()
    try:
        theme.set_current("dark")
        assert "#3d8bfd" in theme.css() and "{ASSETS}" not in theme.css()
        theme.set_current("light")
        assert theme.col("text") == "#1d2327" and theme.css() == theme.LIGHT_CSS
        theme.set_current("nonsens")
        assert theme.current() == "dark"
    finally:
        theme.set_current(old)
    # Alla teman har samma färgnycklar
    assert set(theme.COLORS["dark"]) == set(theme.COLORS["light"])


# ---------------------------------------------------------------- hållflikar

def _rect(x0, y0, x1, y1):
    from cnccam.geometry import Shape
    return Shape(np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], float), True)


def _profile(shapes, **kw):
    from cnccam.geometry import Drawing
    from cnccam.project import PROFILE, OUTSIDE
    from cnccam.toolpath import generate
    t = _tool("flat3175")
    op = Operation(PROFILE, t.id, shape_ids=list(range(len(shapes))), depth=6, stepdown=1.24,
                   side=OUTSIDE, tabs=4, tab_width=4, tab_height=1, **kw)
    p = Project(stock=Stock(120, 60, 6))
    return op, generate(op, t, Drawing(shapes), p), p


def _tab_cells(tp, p):
    from cnccam.simulation import simulate
    hm = simulate([tp], p.stock, resolution=0.2)
    return hm, int(((hm.z > -5.3) & (hm.z < -4.7)).sum())


def test_same_outline_twice_keeps_tabs():
    # STL-konturen och kanten på den plana ytan är samma rektangel. Förr fräste
    # den andra ringen (med flikarna på andra ställen) bort den förstas flikar.
    _, tp1, p = _profile([_rect(10, 10, 110, 50)])
    _, tp2, _ = _profile([_rect(10, 10, 110, 50), _rect(10, 10, 110, 50)])
    assert len(tp1.tabs_xy) == 4 and len(tp2.tabs_xy) == 4
    _, n1 = _tab_cells(tp1, p)
    _, n2 = _tab_cells(tp2, p)
    assert n1 > 50 and n2 >= n1 * 0.9


def test_tabs_do_not_depend_on_start_point():
    from cnccam.toolpath import ring_tab_intervals, tab_centers_xy
    ring = np.array([(0, 0), (100, 0), (100, 40), (0, 40), (0, 0)], float)
    rolled = np.vstack([ring[2:-1], ring[:3]])
    a = sorted(np.round(tab_centers_xy(ring, ring_tab_intervals(ring, 4, 5.0)), 3).tolist())
    b = sorted(np.round(tab_centers_xy(rolled, ring_tab_intervals(rolled, 4, 5.0)), 3).tolist())
    assert a == b


def test_dragged_tab_position_is_used():
    op, tp, p = _profile([_rect(10, 10, 110, 50)])
    # Flytta en flik till mitten av vänstra kanten (utanför kanten: fräsens bana)
    xs = [list(q) for q in tp.tabs_xy]
    xs[0] = [8.4, 30.0]
    op2, tp2, _ = _profile([_rect(10, 10, 110, 50)], tab_positions=xs)
    got = np.array(tp2.tabs_xy)
    assert len(got) == 4
    assert np.min(np.hypot(got[:, 0] - 8.4, got[:, 1] - 30.0)) < 0.5
    hm, n = _tab_cells(tp2, p)
    j, i = int(30 / hm.res), int(8.4 / hm.res)
    assert hm.z[j, i] > -5.3          # materialet står kvar där fliken är


def test_drag_tab_in_drawing_updates_operation(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    from PySide6.QtWidgets import QApplication
    from cnccam.gui.main_window import MainWindow
    from cnccam.project import PROFILE
    from pathlib import Path
    w = MainWindow()
    w.open_path(str(Path(__file__).resolve().parents[1] / "examples" / "skylt.dxf"))
    w.view2d.select_all()
    w.add_operation(PROFILE)
    op = w.panel.current()
    op.tabs = 4
    w.panel.load(op) if hasattr(w.panel, "load") else None
    assert w.generate(wait=True)
    QApplication.processEvents()
    w._update_tab_handles()
    hs = w.view2d.tab_items
    assert len(hs) >= 4
    h = hs[0]
    h.setPos(h.pos().x() + 3, h.pos().y())
    w.generate = lambda *a, **k: True        # räkna inte om i testet
    w.view2d.tabs_dragged()
    assert len(op.tab_positions) == len(hs)
    assert abs(op.tab_positions[0][0] - h.pos().x()) < 1e-2
    w.close()


def test_guide_and_dialogs_scroll(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    from PySide6.QtWidgets import QApplication, QScrollArea
    from cnccam.gui.main_window import MainWindow
    from cnccam.gui.wizard import GuideDialog
    from cnccam.gui.textdialog import TextDialog
    w = MainWindow()
    d = GuideDialog(w)
    assert isinstance(d.stack.currentWidget(), QScrollArea)
    assert d._current_page() is d.p_file
    t = TextDialog(w.project.stock, w)
    t.show()
    QApplication.processEvents()
    assert getattr(t, "_scrollable", False) and isinstance(t.scroll_box, QScrollArea)
    t.close()
    d.close()
    w.close()


# ---------------------------------------------------------------- egna objekt

def _win(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    from cnccam.gui.main_window import MainWindow
    return MainWindow()


def _spec(text):
    return {"text": text, "font": "DejaVu Sans", "height": 10.0, "bold": False}


def _bbox(w, ids):
    b = [w.drawing.shapes[i].bounds() for i in ids]
    return (min(v[0] for v in b), min(v[1] for v in b), max(v[2] for v in b), max(v[3] for v in b))


def test_second_text_not_on_top_and_moves_alone(tmp_path, monkeypatch):
    w = _win(tmp_path, monkeypatch)
    a = w.place_text(_spec("ABC"))
    b = w.place_text(_spec("XYZ"))
    ba, bb = _bbox(w, a), _bbox(w, b)
    assert bb[1] >= ba[3]                      # den nya texten ligger ovanför, inte över
    w.view2d.select_ids(b)
    assert w.move_selection(10, -2)
    assert _bbox(w, a) == pytest.approx(ba)    # den första står kvar
    nb = _bbox(w, b)
    assert nb[0] == pytest.approx(bb[0] + 10) and nb[1] == pytest.approx(bb[1] - 2)
    w.close()


def test_draw_figures_edit_and_delete(tmp_path, monkeypatch):
    from cnccam.project import PROFILE
    w = _win(tmp_path, monkeypatch)
    t = w.place_text(_spec("HI"))
    r = w.add_figure("rect", 10, 10, 40, 30)
    c = w.add_figure("circle", 60, 20, 65, 20)
    ln = w.add_figure("line", 0, 0, 0.05, 0)       # för kort: ingen linje
    assert ln is None
    assert _bbox(w, r) == pytest.approx((10, 10, 40, 30))
    sc = w.drawing.shapes[c[0]]
    assert sc.circle == pytest.approx((60, 20, 5))
    # En profil på cirkeln behåller rätt form när rektangeln tas bort
    w.view2d.select_ids(c)
    w.add_operation(PROFILE)
    op = w.panel.current()
    assert op.shape_ids == c
    w.view2d.select_ids(r)
    assert w.delete_selected_items()
    assert len(w.project.texts) == 2
    assert w.drawing.shapes[op.shape_ids[0]].circle == pytest.approx((60, 20, 5))
    # Former ur en fil kan inte tas bort eller flyttas en och en
    assert w._items_for_ids(t) == [0]
    w.close()


def test_drag_selected_figure_in_view(tmp_path, monkeypatch):
    w = _win(tmp_path, monkeypatch)
    r = w.add_figure("rect", 10, 10, 20, 20)
    assert w.view2d.can_drag(r)
    w.view2d.selection_moved.emit(5.0, 0.0)
    assert _bbox(w, r) == pytest.approx((15, 10, 25, 20))
    w.close()
