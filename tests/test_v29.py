"""2.9: automatisk sparning, placera delar tätt och installation utan Python."""
import json
import math
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import Point, Polygon

from cnccam import autosave, nesting
from cnccam.geometry import Shape
from cnccam.nesting import Part, nest, transform
from cnccam.project import DRILL, Operation, POCKET, PROFILE, Project
from cnccam.tools import ToolLibrary

EX = Path(__file__).resolve().parents[1] / "examples"
SQUARE = Polygon([(0, 0), (20, 0), (20, 20), (0, 20)])
ELL = Polygon([(0, 0), (40, 0), (40, 10), (10, 10), (10, 40), (0, 40)])


def _check(parts, res, w, h, gap, margin, obstacles=(), ogap=0.0):
    """Riktig kontroll mot de exakta konturerna, inte mot de förenklade."""
    ps = [transform(parts[q.part].outline, q) for q in res.placed]
    for i, a in enumerate(ps):
        x0, y0, x1, y1 = a.bounds
        assert min(x0, y0, w - x1, h - y1) >= margin - 0.002
        assert all(a.distance(b) >= gap - 0.01 for b in ps[:i])
        assert all(a.distance(o) >= ogap - 0.01 for o in obstacles)


# ------------------------------------------------------------- geometrin
def test_exact_fit_and_full_sheet():
    parts = [Part([0], SQUARE)]
    r = nest(parts, [4], 96, 24, 4, 2)                 # precis fyra i rad
    assert len(r.placed) == 4 and r.missing == [0]
    r = nest(parts, [1], 300, 180, 4, 2, fill=0)       # 12 × 7
    assert len(r.placed) == 84
    _check(parts, r, 300, 180, 4, 2)
    assert nest(parts, [5], 96, 24, 4, 2).missing == [1]
    assert not nest(parts, [1], 10, 10, 4, 2).placed   # för litet material


def test_concave_parts_interlock_and_keep_distance():
    rng = np.random.default_rng(3)
    a = np.linspace(0, 2 * math.pi, 90, endpoint=False)
    blob = Polygon(np.column_stack([np.cos(a), np.sin(a)])
                   * (12 + 4 * np.sin(5 * a) + rng.random(90))[:, None])
    parts = [Part([0], ELL), Part([1], blob), Part([2], SQUARE)]
    r = nest(parts, [6, 4, 3], 220, 160, 5, 3)
    assert r.missing == [0, 0, 0]
    _check(parts, r, 220, 160, 5, 3)
    two = nest([Part([0], ELL)], [2], 200, 200, 2, 0)
    x0, y0, x1, y1 = two.used
    assert (x1 - x0) * (y1 - y0) < 2 * 40 * 40         # griper in i varandra


def test_obstacles_and_angles():
    clamp = Polygon([(0, 0), (30, 0), (30, 30), (0, 30)])
    parts = [Part([0], SQUARE)]
    r = nest(parts, [1], 150, 100, 4, 2, obstacles=[clamp], obstacle_gap=6, fill=0)
    assert len(r.placed) > 10
    _check(parts, r, 150, 100, 4, 2, [clamp], 6)
    bar = [Part([0], Polygon([(0, 0), (50, 0), (50, 8), (0, 8)]))]
    assert not nest(bar, [1], 20, 80, 2, 1, angles=(0, 180)).placed
    assert nest(bar, [1], 20, 80, 2, 1).placed[0].angle in (90, 270)


def test_find_parts():
    def sq(x, y, s):
        return Shape(np.array([(x, y), (x + s, y), (x + s, y + s), (x, y + s)], float), True)
    line = Shape(np.array([(2, 2), (6, 6)], float), False)
    shapes = [sq(0, 0, 20), sq(5, 5, 4), line, sq(40, 0, 10), sq(60, 0, 5), sq(70, 0, 5)]
    parts = nesting.find_parts(shapes, together=[[4, 5]])
    assert sorted(p.ids for p in parts) == [[0, 1, 2], [3], [4, 5]]


# ------------------------------------------------------------- i programmet
@pytest.fixture
def win(monkeypatch):
    qt = pytest.importorskip("PySide6.QtWidgets")
    if qt.QApplication.instance() is None:
        pytest.skip("Qt saknas")
    from cnccam.gui import main_window
    for k in ("warning", "information"):
        monkeypatch.setattr(main_window.QMessageBox, k, lambda *a, **k: None)
    w = main_window.MainWindow()
    yield w
    w._autosave_timer.stop()
    w.close()


def _tool(win, d=3.0):
    return min((t for t in win.library.tools if t.type == "flat"), key=lambda t: abs(t.diameter - d))


def _sign_with_ops(win):
    from cnccam import selection as sel
    assert win.open_path(str(EX / "skylt.dxf"))
    d = win.drawing
    t = _tool(win)
    win.project.stock.width, win.project.stock.height = 400, 300
    win.project.operations[:] = [
        Operation(POCKET, t.id, shape_ids=sel.inner_contours(d), depth=2),
        Operation(PROFILE, t.id, shape_ids=sel.outer_contours(d), depth=6, tabs=3)]
    win.refresh_all()
    return t


def _nest(win, n, gap=8.0, margin=6.0, **k):
    parts, _ = win.nest_parts()
    s = win.project.stock
    res = nest(parts, [n] * len(parts), s.width, s.height, gap, margin, **k)
    assert not sum(res.missing) and win.apply_nest(parts, res)
    return parts, res


def _outlines(win):
    from cnccam import selection as sel
    return [Polygon(win.drawing.shapes[i].points) for i in sel.outer_contours(win.drawing)]


def test_nest_drawing_operations_follow(win):
    _sign_with_ops(win)
    n = len(win.drawing.shapes)
    before = [len(op.shape_ids) for op in win.project.operations]
    win.rotate_layout(30)                               # även från en vriden ritning
    _nest(win, 4)
    assert len(win.drawing.shapes) == 4 * n
    assert [len(op.shape_ids) for op in win.project.operations] == [4 * b for b in before]
    out = _outlines(win)
    assert len(out) == 4 and all(abs(p.area - out[0].area) < 0.1 for p in out)
    assert all(a.distance(b) > 7.99 for i, a in enumerate(out) for b in out[:i])
    # Varje kopias ficka ligger i sin egen del
    for i in win.project.operations[0].shape_ids:
        q = Polygon(win.drawing.shapes[i].points)
        assert any(p.buffer(0.01).contains(q) for p in out)
    assert win.generate(wait=True) and len(win.toolpaths) == 2
    assert not any("närmare varandra" in w for tp in win.toolpaths for w in tp.warnings)
    # Utskärningen går aldrig in i någon del
    r = win.library.get(win.project.operations[1].tool_id).diameter / 2
    cuts = [m for m in win.toolpaths[1].moves if m.z < -0.1]
    assert cuts and all(p.distance(Point(m.x, m.y)) > r - 0.05 for m in cuts[::7] for p in out)


def test_nest_undo_save_and_again(win, tmp_path):
    _sign_with_ops(win)
    n = len(win.drawing.shapes)
    win._checkpoint()
    _nest(win, 3)
    pts = np.vstack([s.points for s in win.drawing.shapes])
    assert win.undo() and len(win.drawing.shapes) == n
    assert win.redo() and len(win.drawing.shapes) == 3 * n
    assert np.allclose(np.vstack([s.points for s in win.drawing.shapes]), pts, atol=1e-3)
    fn = tmp_path / "a.cncp"
    win.project.save(fn)
    assert win.load_project_file(str(fn))
    assert np.allclose(np.vstack([s.points for s in win.drawing.shapes]), pts, atol=1e-3)
    win.move_layout(3, -2)                              # allt följer med
    assert np.allclose(np.vstack([s.points for s in win.drawing.shapes]), pts + (3, -2), atol=1e-3)
    parts, counts = win.nest_parts()
    assert len(parts) == 1 and counts == {0: 3}
    _nest(win, 2)                                       # om igen: kopiorna räknas inte som delar
    assert len(win.drawing.shapes) == 2 * n
    assert len(win.project.operations[1].shape_ids) == 2 and len(_outlines(win)) == 2


def test_nest_drawn_figures_and_text(win):
    t = _tool(win)
    win.project.stock.width, win.project.stock.height = 300, 200
    win.project.texts[:] = [
        {"kind": "rect", "x": 10, "y": 10, "w": 40, "h": 25, "r": 3.0, "angle": 20},
        {"kind": "text", "text": "Hi", "font": "DejaVu Sans", "height": 8, "x": 22, "y": 18},
        {"kind": "circle", "x": 80, "y": 10, "d": 12}]
    win._apply_offset()
    circle = win._item_ids([2])
    win.project.operations[:] = [Operation(DRILL, t.id, shape_ids=circle, depth=3),
                                 Operation(PROFILE, t.id, shape_ids=win._item_ids([0]), depth=3)]
    win.refresh_all()
    parts, _ = win.nest_parts()
    assert len(parts) == 2                              # skylten med text, och cirkeln
    _nest(win, 3)
    assert len(win.project.texts) == 9
    assert len(win.project.operations[0].shape_ids) == 3
    assert all(win.drawing.shapes[i].circle for i in win.project.operations[0].shape_ids)
    rects = [Polygon(win.drawing.shapes[i].points) for i in win.project.operations[1].shape_ids]
    assert len(rects) == 3 and all(abs(r.area - rects[0].area) < 0.01 for r in rects)
    letters = [win._item_ids([k]) for k, x in enumerate(win.project.texts) if x["kind"] == "text"]
    for ids in letters:
        assert any(all(r.contains(Polygon(win.drawing.shapes[i].points)) for i in ids) for r in rects)
    _nest(win, 2)
    assert len(win.project.texts) == 6 and len(win.project.operations[0].shape_ids) == 2


def test_nest_moves_custom_tabs(win):
    _sign_with_ops(win)
    op = win.project.operations[1]
    ring = win.drawing.shapes[op.shape_ids[0]].points
    op.tab_positions = [list(map(float, (ring[0] + ring[1]) / 2))]
    _nest(win, 3)
    assert len(op.tab_positions) == 3
    out = _outlines(win)
    for x, y in op.tab_positions:
        assert min(p.exterior.distance(Point(x, y)) for p in out) < 0.01
    assert len({min(range(3), key=lambda k: out[k].distance(Point(p))) for p in op.tab_positions}) == 3


def test_gap_leaves_material_for_tabs(win):
    from cnccam.gui.nestdialog import cutter_needs
    t = _sign_with_ops(win)
    gap, edge = cutter_needs(win.project, win.library)
    assert gap >= 2 * t.diameter + 1 and edge > t.diameter
    win.project.operations[1].tabs = 0
    assert t.diameter < cutter_needs(win.project, win.library)[0] < 2 * t.diameter


def _run_dialog(dlg, done, ms=20000):
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    tick = QTimer()
    tick.timeout.connect(lambda: done() and loop.quit())
    tick.start(20)
    QTimer.singleShot(ms, loop.quit)
    loop.exec()
    assert done()


def test_nest_dialog(win, monkeypatch):
    from cnccam.gui import nestdialog
    _sign_with_ops(win)
    n = len(win.drawing.shapes)

    def answer(dlg):
        _run_dialog(dlg, lambda: dlg.result is not None)
        dlg.counts[0].setValue(500)
        assert not dlg.ok.isEnabled()                   # gammalt förslag går inte att använda
        _run_dialog(dlg, lambda: dlg.result is not None)
        assert "fick inte plats" in dlg.info.text()
        dlg.counts[0].setValue(2)
        _run_dialog(dlg, lambda: dlg.result is not None)
        assert dlg.ok.isEnabled() and not dlg.grab().isNull()
        dlg.done(1)
        return 1
    monkeypatch.setattr(nestdialog.NestDialog, "exec", answer)
    assert win.nest_layout() and len(win.drawing.shapes) == 2 * n
    monkeypatch.setattr(nestdialog.NestDialog, "exec", lambda d: d.done(0) or 0)
    assert not win.nest_layout() and len(win.drawing.shapes) == 2 * n


# ------------------------------------------------------------- automatisk sparning
def test_autosave_written_and_cleared(win, tmp_path):
    _sign_with_ops(win)
    assert win._autosave_timer.isActive()
    win.autosave_now()
    f = win.autosave.file
    d = json.loads(f.read_text(encoding="utf-8"))
    assert len(json.loads(d["project"])["operations"]) == 2
    assert not autosave.find()                          # fönstret är öppet: erbjuds inte
    win.project_path = tmp_path / "p.cncp"
    assert win.save_project() and not f.exists()
    win.autosave_now()
    assert not f.exists()                               # inget osparat: ingen fil


def _crashed(tmp_path, win, path=""):
    a = autosave.AutoSave()
    assert a.write(win.project.to_json(), path)
    a._lock.unlock()                                    # programmet dog
    return a.file


def test_recovery(win, tmp_path, monkeypatch):
    _sign_with_ops(win)
    _nest(win, 2)
    n = len(win.drawing.shapes)
    f = _crashed(tmp_path, win, str(tmp_path / "jobb.cncp"))
    win._mark_saved()
    monkeypatch.setattr(type(win), "_confirm_discard", lambda self: True)
    win.new_project()
    monkeypatch.setattr(win, "_ask_recover", lambda s: "later")
    assert not win.offer_recovery() and f.exists()
    monkeypatch.setattr(win, "_ask_recover", lambda s: "restore")
    assert win.offer_recovery()
    assert len(win.drawing.shapes) == n and len(win.project.operations) == 2
    assert win.project_path.name == "jobb.cncp" and win.has_unsaved_changes()
    assert not f.exists() and win.autosave.file.exists()    # skyddat hela vägen


def test_recovery_drop_and_broken_file(win, tmp_path, monkeypatch):
    _sign_with_ops(win)
    f = _crashed(tmp_path, win)
    (autosave.folder() / "trasig.json").write_text("{halv", encoding="utf-8")
    assert [s.name for s in autosave.find()] == ["skylt.dxf"]
    assert (autosave.folder() / "trasig.trasig").exists()
    monkeypatch.setattr(win, "_ask_recover", lambda s: "drop")
    assert not win.offer_recovery() and not f.exists()


def test_autosave_reports_full_disk(win, monkeypatch):
    _sign_with_ops(win)

    def full(*a):
        raise OSError("disken är full")
    monkeypatch.setattr(autosave, "write_text", full)
    win.autosave_now()
    assert "disken är full" in win.statusBar().currentMessage()


def test_old_projects_have_no_layout():
    d = json.loads(Project().to_json())
    del d["nest"]
    assert Project.from_json(json.dumps(d)).nest is None


def test_new_texts_are_translated():
    from cnccam import i18n
    try:
        i18n.load_catalog("en")
        assert i18n.tr("Placera delar tätt …") == "Nest parts …"
        assert i18n.tr("25 delar på 279 × 172 mm. 53 % av materialet blir delar.") == \
            "25 parts on 279 × 172 mm. 53 % of the stock becomes parts."
        assert "restore it?" in i18n.tr("POcam stängdes innan a.cncp var sparat. Arbetet från "
                                        "2026-12-28 23:10 finns kvar. Vill du ta tillbaka det?")
    finally:
        i18n.load_catalog("sv")


def test_killed_program_leaves_recoverable_work(tmp_path):
    """Programmet dödas på riktigt (som vid en krasch): låset ska inte spärra filen."""
    import subprocess
    import sys
    code = ("import sys, time; from pathlib import Path; from cnccam.autosave import AutoSave\n"
            "from cnccam.project import Project\n"
            "a = AutoSave(Path(sys.argv[1])); assert a.write(Project().to_json())\n"
            "print('klar', flush=True); time.sleep(60)")
    p = subprocess.Popen([sys.executable, "-c", code, str(tmp_path / "a")], stdout=subprocess.PIPE,
                         cwd=str(EX.parent))
    try:
        assert p.stdout.readline().strip() == b"klar"
        assert not autosave.find(tmp_path / "a")        # körs fortfarande
    finally:
        p.kill()
        p.wait()
        p.stdout.close()
    assert len(autosave.find(tmp_path / "a")) == 1
