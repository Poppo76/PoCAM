"""2.4: ångra/gör om, öppna färdig G-kod, matning och varvtal under körning,
starta om från en rad, och bättre 3D-finish i hörn."""
from pathlib import Path

import pytest

from cnccam.history import History

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------- ångra/gör om
def test_history_basic():
    h = History(limit=3)
    h.record("a", 1)
    assert not h.can_undo()
    assert h.record("b", 1) and h.record("c", 1)
    assert not h.record("c", 1)                    # samma läge: inget nytt steg
    assert h.undo() == "b" and h.undo() == "a" and h.undo() is None
    assert h.redo() == "b"
    h.record("x", 1)                               # ny ändring tar bort gör om
    assert not h.can_redo() and h.undo() == "b"


def test_history_limit_and_new_file():
    h = History(limit=2)
    for s in "abcd":
        h.record(s, 1)
    assert h.undo() == "c" and h.undo() == "b" and h.undo() is None
    h.record("z", 2)                               # ny fil: börja om
    assert not h.can_undo() and not h.can_redo()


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


def test_undo_operation_text_and_stock(win):
    w = win
    assert w.load_drawing_file(str(ROOT / "examples" / "skylt.dxf"))
    w._checkpoint()
    assert not w.history.can_undo()                # ny fil: inget att ångra
    n_ops = len(w.project.operations)
    w.view2d.select_ids([0])
    w.add_operation("profile")
    w._checkpoint()
    assert len(w.project.operations) == n_ops + 1
    op_id = w.project.operations[-1].id
    w.project.operations[-1].depth = 2.5
    w.schedule_update()
    w._checkpoint()
    w.set_stock_size(150, 120, 8)
    w._checkpoint()
    assert w.undo() and w.project.stock.width != 150
    assert w.project.operations[-1].depth == 2.5
    assert w.undo() and w.project.operations[-1].depth != 2.5
    assert w.project.operations[-1].id == op_id
    assert w.undo() and len(w.project.operations) == n_ops
    assert w.panel.current() is None or w.panel.current() in w.project.operations
    assert w.redo() and w.redo() and w.redo()
    assert w.project.stock.width == 150 and w.project.operations[-1].depth == 2.5
    assert not w.redo()
    # Ett nytt projekt kan inte ångras tillbaka till det gamla
    w._dirty = False
    w.project_path = None
    w._confirm_discard = lambda: True
    w.new_project()
    assert not w.history.can_undo()


def test_undo_drawn_figure_keeps_shape_numbers(win):
    w = win
    assert w.load_drawing_file(str(ROOT / "examples" / "skylt.dxf"))
    n = len(w.drawing.shapes)
    ids = w.add_figure("rect", 10, 10, 40, 30)
    w._checkpoint()
    assert len(w.drawing.shapes) == n + 1
    w.view2d.select_ids(ids)
    w.add_operation("pocket")
    w._checkpoint()
    assert w.project.operations[-1].shape_ids == ids
    assert w.undo()                                # bort med fickan
    assert w.undo()                                # bort med rektangeln
    assert len(w.drawing.shapes) == n and not w.project.texts
    assert w.redo() and w.redo()
    assert len(w.drawing.shapes) == n + 1
    assert w.project.operations[-1].shape_ids == ids


# ------------------------------------------------------------- öppna G-kod
FUSION = """%
(T1 D=3.175 CR=0. - ZMIN=-3. - flat end mill)
(T2 D=1. CR=0. - ZMIN=-6. - flat end mill)
G90 G94
G17
G21
G28 G91 Z0.
G90
T1 M6
S10000 M3
G54
G0 X0. Y0.
G43 Z15. H1
G0 Z5.
G1 Z-1. F300.
G1 X20. F800.
G3 X30. Y10. I0. J10.
G3 X20. Y20. R10.
G1 X0. Y20.
G1 X0. Y0.
G0 Z15.
G28 G91 Z0.
G90
M5
T2 M6
S12000 M3
G0 X10. Y10.
G43 Z15. H2
G98 G83 X10. Y10. Z-6. R2. Q2. F100.
X15.
G80
G0 Z15.
M5
M30
%
"""


def test_parse_arcs_tools_and_cycles():
    from cnccam.gcodeimport import parse
    from cnccam.toolpath import RAPID
    p = parse(FUSION)
    assert p.tool_numbers() == [1, 2]
    assert p.tool_dia == {1: 3.175, 2: 1.0}
    b = p.bounds()
    assert b[0] == pytest.approx(0) and b[3] == pytest.approx(30, abs=0.01)
    assert b[4] == pytest.approx(20, abs=0.01) and b[2] == pytest.approx(-6)
    # Bågen G3 från (20, 0) till (30, 10) runt (20, 10): alla punkter på radien 10
    t1 = p.runs[0].moves
    arc = [m for m in t1 if m.kind != RAPID and m.x > 20 and m.y < 10 - 1e-6]
    assert arc and all(abs(((m.x - 20) ** 2 + (m.y - 10) ** 2) ** 0.5 - 10) < 0.011 for m in arc)
    # Två hål med stegborrning: 3 stick per hål (2 + 2 + 2 mm under R)
    from cnccam.toolpath import PLUNGE
    t2 = p.runs[1].moves
    assert sum(1 for m in t2 if m.kind == PLUNGE) == 2 * 4
    assert min(m.z for m in t2) == pytest.approx(-6)
    assert p.cycles == 2


def test_inch_and_relative():
    from cnccam.gcodeimport import parse
    p = parse("G20 G91\nG0 X1 Y1\nG1 Z-0.1 F10\nG1 X1\n")
    m = p.runs[0].moves
    assert m[-1].x == pytest.approx(50.8) and m[-1].z == pytest.approx(-2.54)
    assert m[-1].f == pytest.approx(254)


def test_to_grbl_runs_in_fake_grbl():
    """Den omgjorda filen ska gå igenom låtsas-GRBL utan fel, en del per verktyg."""
    from cnccam.gcodeimport import grbl_parts
    from cnccam.grblsim import GrblSim
    parts, notes = grbl_parts(FUSION)
    assert [p.tool_no for p in parts] == [1, 2]
    assert any("borrcykler" in n for n in notes)
    for part in parts:
        from cnccam.sender import Program
        code = "\n".join(Program.from_text(part.text).lines)
        assert "G83" not in code and "G43" not in code and "M6" not in code
        sim = GrblSim(log=lambda *_: None)
        for ln in part.text.splitlines():
            from cnccam.sender import clean_line
            c = clean_line(ln)
            if c:
                assert sim._gcode(c) == 0, ln
    # Del 2 börjar på säker höjd med spindeln igång
    head = parts[1].text.splitlines()
    assert "G0 Z15" in head
    first_cut = next(i for i, h in enumerate(head) if h.startswith("G1 ") or "G83" in h)
    assert any("M3" in h for h in head[:first_cut])


def test_gcode_window_and_send(win, tmp_path):
    f = tmp_path / "del.nc"
    f.write_text(FUSION)
    w = win
    assert w.open_gcode(str(f))
    g = w.gcode_win
    assert len(g.tps) == 2
    assert g.tool_for(1).diameter == pytest.approx(3.175, abs=0.5)
    assert g.stock.width == pytest.approx(34, abs=0.01)
    jobs = g.jobs()
    assert len(jobs) == 2 and jobs[0][0].name == "del_1_T1.nc"
    assert w.send_external_jobs(jobs, f.name)
    mw = w.machine_win
    assert mw.job_combo.count() == 2 and mw.external == f.name
    g.close()
    mw.shutdown()


# ------------------------------------------------------------- under körning
class _Port:
    def __init__(self):
        self.data = b""

    def write(self, b):
        self.data += b


def test_overrides_bytes_and_status():
    from cnccam.grblsim import GrblSim
    from cnccam.sender import GrblSender
    s = GrblSender()
    s.ser = _Port()
    s.feed_override(10)
    s.feed_override(10)
    s.spindle_override(-10)
    s.rapid_override(25)
    s.feed_override(-1)
    assert s.ser.data == b"\x91\x91\x9b\x97\x94"
    sim = GrblSim(log=lambda *_: None)
    sim.receive(s.ser.data)
    s._parse_status(sim.status_line())
    assert s.status.ov == (119, 25, 90)
    s.feed_override(0)
    s.spindle_override(0)
    sim.receive(s.ser.data[-2:])
    s._parse_status(sim.status_line())
    assert s.status.ov[0] == 100 and s.status.ov[2] == 100


RESUME = """G21 G90
(Fräs 1)
M3 S10000
G0 Z5
G0 X1 Y1
G1 Z-1 F300
G1 X10 F800
G1 Y10
G1 X1
G0 Z5
M5
M30
"""


def test_resume_from_line():
    from cnccam.grblsim import GrblSim
    from cnccam.sender import Program, resume_text
    text, desc = resume_text(RESUME, 8)              # G1 Y10
    desc = " ".join(desc)
    lines = text.splitlines()
    assert "rad 8" in desc and "M3 S10000" in desc
    k = lines.index("G1 Y10")
    head = lines[:k]
    # Först upp, spindeln på, sedan till X10 Y1 och ner med matning
    assert head.index("G0 Z5") < head.index("M3 S10000") < head.index("G0 X10 Y1")
    assert any(h.startswith("G1 Z-1 ") for h in head)
    assert lines[k:] == RESUME.splitlines()[7:]
    sim = GrblSim(log=lambda *_: None)
    for ln in Program.from_text(text).lines:
        assert sim._gcode(ln) == 0, ln
    # Spindeln var av före rad 12: inget M3
    text2, desc2 = resume_text(RESUME, 12)
    desc2 = " ".join(desc2)
    assert "AV" in desc2 and not any(l.split()[0] == "M3" for l in text2.splitlines() if l.strip())


def test_resume_relative_mode():
    from cnccam.sender import resume_text
    t = "G21 G90\nG0 X5 Y5 Z2\nG91\nG1 X1 F100\nG1 X1\nG1 X1\n"
    text, _ = resume_text(t, 6)
    lines = text.splitlines()
    assert "G0 X7 Y5" in lines and lines[lines.index("G1 X1") - 2] == "G91"


def test_machine_window_override_and_from_line(win):
    from cnccam.gui.machine import MachineWindow
    from cnccam.sender import Status
    mw = MachineWindow(win)
    assert len(mw.ov_buttons) >= 13
    st = Status(state="Run", ov=(80, 50, 110))
    mw.sender.events.put(type("E", (), {"kind": "status", "data": st, "text": ""})())
    mw._poll()
    assert mw.ov_labels["feed"].text() == "80 %" and mw.ov_labels["rapid"].text() == "50 %"
    assert mw.ov_labels["spindle"].text() == "110 %"
    # Raden i filen när ett jobb som startats mitt i avbryts
    from cnccam.sender import Program, resume_text
    text, _ = resume_text(RESUME, 7)
    head = len(text.splitlines()) - (len(RESUME.splitlines()) - 7 + 1)
    mw.sender.program = Program.from_text(text)
    mw.run_offset = 7 - 1 - head
    j = mw.sender.program.lines.index("G1Y10")
    mw.sender.acked = j + 1 + 16                       # GRBL har 16 rader i kön
    assert mw.file_line() == 8                          # G1 Y10 är rad 8 i filen
    mw.sender.acked = 30
    mw.sender.program = Program.from_text(RESUME * 4)
    mw.run_offset = 0
    assert 1 <= mw.file_line() <= len((RESUME * 4).splitlines())
    mw.shutdown()
    mw.deleteLater()


# ------------------------------------------------------------- 3D-finish
def _shape(kind):
    import math
    import numpy as np
    from cnccam.model3d import Grid
    g = Grid(40, 40, 0.1)
    X, Y = np.meshgrid(g.xs, g.ys)
    if kind == "valley":       # dal längs X med 35° sidor
        H = np.minimum(0, -4 + np.abs(Y - 12) * math.tan(math.radians(35)))
    else:                      # ås längs X med 25° sidor
        H = np.maximum(np.minimum(0, -6 + (8 - np.abs(Y - 20)) * math.tan(math.radians(25))), -6)
    return g, H


def _sample(C, g, x, y):
    import numpy as np
    i = int(np.clip(round(x / g.dx), 0, g.nx - 1))
    j = int(np.clip(round(y / g.dy), 0, g.ny - 1))
    return C[j, i]


def test_pencil_follows_valley_and_never_gouges():
    from cnccam.project import FINISH3D, Operation, Project
    from cnccam.toolpath import RAPID
    from cnccam.toolpath3d import crease_mask, finishing, tool_contact_map
    from cnccam.tools import BALL, Tool
    g, H = _shape("valley")
    t = Tool("b2", BALL, 2.0)
    C = tool_contact_map(H, g, t)
    m = crease_mask(H, C, g, t)
    import numpy as np
    ys = np.nonzero(m)[0] * g.dy
    assert m.any() and np.all(np.abs(ys - 12) < 0.3)       # bara dalens botten
    op = Operation(FINISH3D, t.id, depth=8, direction="p", boundary="stock")
    tp = finishing(H, g, t, op, Project().machine)
    cuts = [mv for mv in tp.moves if mv.kind != RAPID]
    assert cuts and not tp.warnings
    assert all(abs(mv.y - 12) < 0.3 for mv in cuts)
    span = max(mv.x for mv in cuts) - min(mv.x for mv in cuts)
    assert span > 35                                         # hela dalen
    assert all(mv.z >= _sample(C, g, mv.x, mv.y) - 1e-6 for mv in cuts)
    # Ingen dal: inga banor, en förklaring
    tp2 = finishing(np.zeros_like(H) - 1, g, t, op, Project().machine)
    assert not tp2.moves and tp2.warnings


def test_even_surface_adds_cross_lines_on_slopes():
    import numpy as np
    from cnccam.project import FINISH3D, Operation, Project, Stock
    from cnccam.simulation import simulate
    from cnccam.toolpath import RAPID
    from cnccam.toolpath3d import finishing
    from cnccam.tools import BALL, Tool
    g, H = _shape("ridge")
    t = Tool("b3", BALL, 3.0, stepover=0.15)
    p = Project(stock=Stock(40, 40, 8))
    out = {}
    for d in ("xw", "xs"):
        op = Operation(FINISH3D, t.id, depth=8, direction=d, boundary="stock")
        tp = finishing(H, g, t, op, p.machine)
        hm = simulate([tp], p.stock, resolution=0.1)
        Hs = H[:hm.ny, :hm.nx]
        diff = hm.z[:Hs.shape[0], :Hs.shape[1]] - Hs
        gy = np.abs(np.gradient(Hs, 0.1, axis=0))
        slope = (gy > 0.3) & (gy < 0.6)
        out[d] = (tp, float(np.percentile(diff[slope], 99)), float(diff.min()))
    tp_xs = out["xs"][0]
    # Linjer längs Y finns, och bara på sluttningarna
    along_y = [(a, b) for a, b in zip(tp_xs.moves, tp_xs.moves[1:])
               if b.kind != RAPID and abs(b.x - a.x) < 1e-6 and abs(b.y - a.y) > 0.05]
    assert along_y
    assert out["xs"][1] < out["xw"][1] * 0.85                # lägre kammar på sluttningarna
    assert out["xs"][2] > -0.05                              # skär inte in i ytan


# ------------------------------------------------------------- 2.4.1: delar och skaft
def _two_parts(tmp_path, gap=True):
    trimesh = pytest.importorskip("trimesh")
    from cnccam.model3d import load_stl
    box = trimesh.creation.box((30, 30, 10))
    box.apply_translation((15, 15, 5))
    ring = trimesh.creation.annulus(4, 7, 10)
    ring.apply_translation((45, 15, 5))
    path = tmp_path / "delar.stl"
    trimesh.util.concatenate([box, ring]).export(path)
    return load_stl(path)


def _run_3d(model, tool_id="flat2", directions=(("rough3d", "x"), ("finish3d", "xw"))):
    from cnccam.project import Operation, Project, Stock
    from cnccam.simulation import HeightMap, build_steps
    from cnccam.toolpath3d import generate_3d
    from cnccam.tools import default_tools
    tool = {t.id: t for t in default_tools()}[tool_id]
    p = Project(stock=Stock(71, 40, 10))
    tps = [generate_3d(Operation(k, tool.id, depth=10, direction=d), tool, model, p)
           for k, d in directions]
    hm = HeightMap(p.stock, 0.1)
    for s in build_steps(tps, p.machine.rapid_rate, p.machine.accel, p.machine.limits()):
        hm.apply(s)
    return tps, hm


def test_no_groove_between_separate_parts(monkeypatch):
    """Förflyttningar på djupet mellan två delar skar ett spår genom materialet
    mellan dem (Per-Olofs trappa: mellan cirkeln och fyrkanten). Allt som
    skär under ovansidan ska ligga inom området som grovfräsningen tar bort."""
    import numpy as np
    from shapely.geometry import Point, box
    from cnccam import toolpath3d as t3
    from cnccam.model3d import Grid
    from cnccam.project import FINISH3D, Operation, Project
    from cnccam.toolpath import RAPID
    from cnccam.tools import default_tools
    g = Grid(71, 40, 0.1)
    X, Y = np.meshgrid(g.xs, g.ys)
    # Två låga delar med branta sidor och ett mellanrum där materialet står kvar
    frame = box(4, 4, 30, 36)
    disk = Point(56, 20).buffer(10)
    H = np.full(X.shape, -10.0)
    H[(X > 4) & (X < 30) & (Y > 4) & (Y < 36)] = -5.0
    H[np.hypot(X - 56, Y - 20) <= 10] = -5.0
    monkeypatch.setitem(t3._cache, "outline", frame.union(disk))
    # Kvar från ett Runt om-test i samma process? Bandet täcker mellanrummet.
    monkeypatch.setitem(t3._cache, "band", None)
    tool = {t.id: t for t in default_tools()}["flat2"]
    m = Project().machine
    for d in ("xw", "w", "x"):
        op = Operation(FINISH3D, tool.id, depth=10, direction=d)
        tp = t3.finishing(H, g, tool, op, m)
        import shapely
        open_ = shapely.contains_xy(frame.union(disk).buffer(tool.diameter + 1.0), X, Y)
        prev = tp.moves[0]
        for mv in tp.moves[1:]:
            if mv.kind != RAPID and min(mv.z, prev.z) < -0.05:
                for f in np.linspace(0, 1, 12):
                    x = prev.x + (mv.x - prev.x) * f
                    y = prev.y + (mv.y - prev.y) * f
                    i = min(int(round(x / g.dx)), g.nx - 1)
                    j = min(int(round(y / g.dy)), g.ny - 1)
                    assert open_[j, i], (d, prev, mv)
            prev = mv


def test_shank_never_rubs_and_hole_is_cleared(tmp_path):
    """Djupare än skärlängden med tjockare skaft: banorna låter skaftet vara,
    och hålet mitt i ringen fräses ut (förr stod en pelare kvar)."""
    import numpy as np
    tps, hm = _run_3d(_two_parts(tmp_path))
    assert not hm.holder, hm.holder
    assert any("Skaftet" in w for tp in tps for w in tp.warnings)
    from cnccam.toolpath3d import _cache
    P = _cache["placed"]
    cx = float(P[:, :, 0].max()) - 7
    cy = (float(P[:, :, 1].min()) + float(P[:, :, 1].max())) / 2
    i = int(np.argmin(np.abs(hm.xs - cx)))
    j = int(np.argmin(np.abs(hm.ys - cy)))
    assert hm.z[j, i] < -9                     # mitten av hålet är bortfräst


def test_long_flute_reaches_full_depth(tmp_path):
    """Med en fräs vars skär räcker ändras ingenting och ingen varning ges."""
    tps, hm = _run_3d(_two_parts(tmp_path), tool_id="flat3175")
    assert not any("Skaftet" in w for tp in tps for w in tp.warnings)
    assert min(m.z for m in tps[1].moves) < -9.9
