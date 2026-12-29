"""POcam 2.6: mellanrum mellan delar som ligger närmare varandra än fräsen.

En profil (utsida) slår ihop delar som ligger närmare varandra än fräsens
diameter, annars skulle fräsen skära i grannen. Mellanrummet blir då kvar.
Nu kan en profil med en mindre fräs och "Restmaterial efter" fräsa just
mellanrummen (och bara dem)."""
from dataclasses import replace

import numpy as np
import pytest
from shapely.geometry import Point, box

from cnccam.geometry import Drawing
from cnccam.project import INSIDE, OUTSIDE, PROFILE, Operation, Project, Stock
from cnccam.toolpath import FEED, RAPID, narrowest_gap, parts_area

from tests.test_v243 import _cut_inside, _run, _shape

A, B = box(8, 20, 21, 34), box(22.4, 20, 36, 34)          # 1,4 mm isär


def _gap_z(hm):
    X, Y = np.meshgrid(hm.xs, hm.ys)
    gap = (X > 21.3) & (X < 22.1) & (Y > 21) & (Y < 33)
    return hm.z[gap]


def _ops(**kw):
    big = Operation(PROFILE, "flat2", shape_ids=[0, 1], depth=1.5, side=OUTSIDE, stepdown=0.5,
                    **kw)
    small = replace(big, id="gaps", tool_id="flat1", rest_diameter=2.0)
    return big, small


def test_big_bit_leaves_the_gap_and_small_bit_cuts_it():
    d = Drawing([_shape(A), _shape(B)])
    p = Project(stock=Stock(50, 50, 3))
    big, small = _ops()
    p.operations = [big]
    tps, hm = _run(p, d, 0.05)
    assert any("knappen nedan" in w for w in tps[0].warnings)
    assert _gap_z(hm).max() > -0.01                   # mellanrummet står kvar
    p.operations = [big, small]
    tps, hm = _run(p, d, 0.05)
    assert not tps[1].warnings
    assert not tps[0].warnings                        # varningen stämmer inte längre
    assert _gap_z(hm).max() < -1.45                   # nu är det urfräst
    assert _cut_inside(hm, A.union(B), 0.06) == 0     # utan att skära i delarna


def test_gap_pass_only_cuts_where_material_is_left():
    """Restprofilen följer inte hela konturen: bara biten i mellanrummet."""
    d = Drawing([_shape(A), _shape(B)])
    p = Project(stock=Stock(50, 50, 3))
    big, small = _ops()
    p.operations = [big, small]
    tps, _ = _run(p, d, 0.2)
    cut = [m for m in tps[1].moves if m.kind != RAPID and m.z < -0.1]
    xs = np.array([m.x for m in cut])
    ys = np.array([m.y for m in cut])
    assert len(cut) > 4
    assert xs.min() > 19 and xs.max() < 24            # bara kring mellanrummet
    assert tps[1].length(FEED) < 0.5 * tps[0].length(FEED)


def test_gap_pass_leaves_a_tab_in_each_gap():
    """Med hållflikar får varje bit i mellanrummet en flik, så att delarna
    hänger kvar i grannen (annars kunde en del utan egen flik lossna)."""
    d = Drawing([_shape(A), _shape(B)])
    p = Project(stock=Stock(50, 50, 3))
    big, small = _ops(tabs=2, tab_height=0.8)
    p.operations = [big, small]
    tps, hm = _run(p, d, 0.05)
    assert tps[1].tabs_xy and tps[1].tab_zones
    z = _gap_z(hm)
    assert z.max() == pytest.approx(-0.7, abs=0.05)   # fliken (1,5 - 0,8)
    assert (z < -1.45).mean() > 0.4                   # resten är urfräst
    assert _cut_inside(hm, A.union(B), 0.06) == 0


def test_gap_pass_respects_holes_and_too_big_rest_tool():
    ring = Point(30, 25).buffer(8, 64)
    hole = Point(30, 25).buffer(3, 64)
    d = Drawing([_shape(ring), _shape(hole)])
    p = Project(stock=Stock(60, 50, 3))
    op = Operation(PROFILE, "flat1", shape_ids=[0, 1], depth=1, side=OUTSIDE, rest_diameter=2.0)
    p.operations = [op]
    tps, hm = _run(p, d, 0.1)
    assert any("kom åt allt" in w for w in tps[0].warnings)
    assert not [m for m in tps[0].moves if m.kind != RAPID and m.z < -0.1]
    # Restfräsen måste vara större än profilens egen fräs
    op2 = replace(op, tool_id="flat2", rest_diameter=1.0)
    p.operations = [op2]
    tps, _ = _run(p, d, 0.2)
    assert any("måste vara mindre" in w for w in tps[0].warnings)
    assert [m for m in tps[0].moves if m.kind != RAPID and m.z < -0.1]


def test_parts_area_and_narrowest_gap():
    outer, hole, island = box(0, 0, 20, 20), box(5, 5, 15, 15), box(8, 8, 12, 12)
    p = parts_area([outer, hole, island])
    assert p.area == pytest.approx(400 - 100 + 16)
    assert narrowest_gap([A, B, box(60, 0, 70, 10)], 2.0) == pytest.approx(1.4)
    assert narrowest_gap([A, B], 1.0) is None


# ------------------------------------------------------------ fönstret

@pytest.fixture
def win(monkeypatch, tmp_path):
    qt = pytest.importorskip("PySide6.QtWidgets")
    if qt.QApplication.instance() is None:
        pytest.skip("Qt saknas")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    from cnccam.gui import main_window
    monkeypatch.setattr(main_window.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(main_window.QMessageBox, "question",
                        lambda *a, **k: main_window.QMessageBox.Yes)
    w = main_window.MainWindow()
    yield w
    w._dirty = False
    w.close()
    w.deleteLater()


def test_window_button_adds_gap_pass(win, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    win.drawing = Drawing([_shape(A), _shape(B)])
    win.project.stock = Stock(50, 50, 3)
    win.refresh_all()
    op = Operation(PROFILE, "flat2", shape_ids=[0, 1], depth=1.5, side=OUTSIDE, stepdown=0.5,
                   feed=600, plunge=150, rpm=12000)
    win.project.operations.append(op)
    win.panel.refresh_list(0)
    win.schedule_update()
    assert win.generate(wait=True)
    win.panel.refresh_list(0)
    assert win.panel.needs_gap_pass(op)
    assert not win.panel.btn_gaps.isHidden()
    asked = []
    monkeypatch.setattr(QInputDialog, "getItem",
                        lambda *a, **k: (asked.append(a[3]) or a[3][a[4]], True))
    new = win.add_gap_pass(op)
    assert new is not None and win.project.operations[1] is new
    tool = win.library.get(new.tool_id)
    assert tool.cutting_diameter() < 1.4 and new.rest_diameter == pytest.approx(2.0)
    assert new.shape_ids == [0, 1] and new.side == OUTSIDE and new.id != op.id
    win.schedule_update()
    assert win.generate(wait=True)
    assert not win.panel.needs_gap_pass(op)           # knappen försvinner
    assert not win.panel.warnings.get(op.id)          # och varningen
    assert win.toolpaths[1].moves


def test_window_without_smaller_bit_explains(win, monkeypatch):
    from cnccam.gui import main_window
    shown = []
    monkeypatch.setattr(main_window.QMessageBox, "information",
                        lambda *a, **k: shown.append(a[2]))
    win.drawing = Drawing([_shape(A), _shape(B)])
    small = min(win.library.tools, key=lambda t: t.cutting_diameter() if t.type != "vbit"
                else 99)
    op = Operation(PROFILE, small.id, shape_ids=[0, 1], depth=1.5, side=OUTSIDE)
    win.project.operations.append(op)
    assert win.add_gap_pass(op) is None
    assert shown and "mindre fräs" in shown[0]
    assert len(win.project.operations) == 1


def test_english_catalog_has_gap_texts():
    import json
    from pathlib import Path
    from cnccam import i18n
    data = json.loads((Path(i18n.__file__).with_name("lang_en.json")).read_text(encoding="utf-8"))
    for sv in ("Fräs mellanrummen med en mindre fräs…", "Ingen mindre fräs", "Mellanrum"):
        assert sv in data["statics"], sv
    i18n.load_catalog("en")
    try:
        assert i18n.tr("Det smalaste mellanrummet är 0.80 mm.") == "The narrowest gap is 0.80 mm."
    finally:
        i18n.load_catalog("sv")


def test_gap_pass_skips_inner_corners_but_cuts_small_holes():
    """Innerhörnen i en och samma del lämnas (de behövs inte för att få loss
    delen och tar lång tid), men ett hål som den stora fräsen inte kom in i fräses."""
    ell = box(10, 10, 40, 20).union(box(10, 10, 20, 40))
    small_hole = Point(15, 15).buffer(0.8, 64)          # Ø1,6: för litet för Ø2
    d = Drawing([_shape(ell), _shape(small_hole)])
    p = Project(stock=Stock(50, 50, 3))
    op = Operation(PROFILE, "flat1", shape_ids=[0], depth=1, side=OUTSIDE, rest_diameter=2.0)
    p.operations = [op]
    tps, _ = _run(p, d, 0.2)
    assert any("kom åt allt" in w for w in tps[0].warnings)   # hörnet i L:et lämnas
    p.operations = [replace(op, shape_ids=[0, 1])]
    tps, hm = _run(p, d, 0.05)
    i, j = np.argmin(np.abs(hm.xs - 15)), np.argmin(np.abs(hm.ys - 15))
    assert hm.z[j, i] < -0.95                                  # hålet är fräst
    assert _cut_inside(hm, ell.difference(small_hole), 0.06) == 0


def test_gap_pass_moves_through_the_cleared_groove():
    """Från ett mellanrum till nästa går fräsen genom spåret som den stora fräsen
    redan rensade (skär inget) i stället för att lyfta, men aldrig genom en del."""
    a, b, c = box(8, 20, 21, 34), box(22.4, 20, 25.4, 34), box(26.8, 20, 40, 34)
    d = Drawing([_shape(a), _shape(b), _shape(c)])
    p = Project(stock=Stock(50, 50, 3))
    big = Operation(PROFILE, "flat2", shape_ids=[0, 1, 2], depth=1.5, side=OUTSIDE,
                    stepdown=0.5)
    small = replace(big, id="gaps", tool_id="flat1", rest_diameter=2.0)
    p.operations = [big, small]
    tps, hm = _run(p, d, 0.05)
    moves = tps[1].moves
    # Länkar under/över delen i mitten (mellanrummen är lodräta, länkarna vågräta)
    deep_links = [m for a_, m in zip(moves, moves[1:]) if m.kind != RAPID and m.z < -1.4
                  and a_.z < -1.4 and abs(m.y - a_.y) < 0.01 and abs(m.x - a_.x) > 2.0]
    assert deep_links                                  # minst en förflyttning i spåret
    assert _cut_inside(hm, a.union(b).union(c), 0.06) == 0
    X, Y = np.meshgrid(hm.xs, hm.ys)
    for x0, x1 in ((21.3, 22.1), (25.7, 26.5)):
        assert hm.z[(X > x0) & (X < x1) & (Y > 21) & (Y < 33)].max() < -1.45
