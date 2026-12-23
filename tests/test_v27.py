"""2.7: genomgång av all kod. Ett test för varje fel som rättades."""
import json
import re
import time

import numpy as np
import pytest
from shapely.geometry import box

from cnccam import clamps, feedadapt, gcodeimport, geometry, probe
from cnccam.gcode import spindle_s, toolchange_block, write_gcode
from cnccam.geometry import Drawing, Shape, join_open_shapes, load_drawing
from cnccam.project import DRILL, POCKET, PROFILE, Operation, Project, Stock
from cnccam.sender import GrblSender, Program, resume_text
from cnccam.toolpath import FEED, RAPID, Move, Toolpath, generate
from cnccam.tools import ToolLibrary
from tests.fake_grbl import FakeGrbl
from tests.test_sender import events, wait


try:                                       # den riktiga frågan (conftest byter ut den i testerna)
    from cnccam.gui.main_window import MainWindow
    ASK_SAVE = MainWindow._ask_save
except Exception:
    ASK_SAVE = None


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


@pytest.fixture
def sender():
    s = GrblSender()
    yield s
    s.disconnect()


def _circle(x, y, r):
    return Shape(geometry._circle_points(x, y, r), True, (x, y, r))


def _rect(x0, y0, x1, y1):
    return Shape(np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]], float), True)


# ------------------------------------------------------------- spännjärn
def test_two_clamps_in_one_move(lib):
    """En lång rörelse över två spännjärn: ner mellan dem, aldrig bakåt genom det första."""
    p = Project(stock=Stock(200, 60, 6))
    p.clamps = [{"x": 40, "y": 20, "w": 20, "h": 20, "z": 12},
                {"x": 120, "y": 20, "w": 20, "h": 20, "z": 12}]
    tp = Toolpath(Operation(PROFILE, "flat3175", depth=1), lib.get("flat3175"), 10000)
    tp.moves = [Move(RAPID, 5, 30, 5), Move(FEED, 5, 30, -1, 100), Move(FEED, 195, 30, -1, 400)]
    clamps.check(tp, p)
    assert not clamps.collisions(tp, p)
    xs = [m.x for m in tp.moves]
    assert xs == sorted(xs)                                       # aldrig bakåt
    assert any(m.kind == FEED and m.z == -1 and 100 < m.x < 120 for m in tp.moves)


def _change_project():
    p = Project(stock=Stock(100, 80, 6))
    p.clamps = [{"x": 30, "y": 30, "w": 20, "h": 20, "z": 40}]    # högre än byteshöjden 25
    p.machine.toolchange = "probe"
    p.machine.change_x, p.machine.change_y = 5.0, 5.0
    return p


def test_toolchange_travels_above_clamps(lib):
    p = _change_project()
    a, b = lib.get("flat3175"), lib.get("flat2")

    def tp(tool, x):
        t = Toolpath(Operation(DRILL, tool.id, depth=1), tool, 10000)
        t.moves = [Move(RAPID, x, 70, 5), Move(FEED, x, 70, -1, 100), Move(RAPID, x, 70, 5)]
        return t

    text = write_gcode([tp(a, 90), tp(b, 85)], p)
    # Följ filen: sidledes nära spännjärnet bara över det
    x = y = z = None
    absolute = True
    for ln in text.splitlines():
        ln = re.sub(r"\(.*?\)", "", ln)
        if "G38" in ln or "G10" in ln:
            continue
        absolute = "G91" not in ln and (absolute or "G90" in ln)
        w = {k: float(v) for k, v in re.findall(r"([XYZ])(-?[\d.]+)", ln)}
        if not w or not absolute:
            continue
        nx, ny, nz = w.get("X", x), w.get("Y", y), w.get("Z", z)
        if x is not None and nx is not None and (nx, ny) != (x, y):
            from shapely.geometry import LineString
            if LineString([(x, y), (nx, ny)]).distance(box(30, 30, 50, 50)) < 2:
                assert min(z, nz) >= 40, ln
        x, y, z = nx, ny, nz
    assert "G0 Z25" in text                                       # ner till byteshöjden


def test_toolchange_block_unchanged_without_clamps(lib):
    p = _change_project()
    p.clamps = []
    block = toolchange_block(lib.get("flat2"), 2, p, "probe")
    assert [ln for ln in block if ln.startswith("G0 Z")] == ["G0 Z25", "G0 Z1", "G0 Z25"] or \
        block.count("G0 Z25") == 2
    assert block[-1] == "M0"


def test_toolchange_stays_high_beside_clamp(lib):
    p = _change_project()
    p.machine.change_x, p.machine.change_y = 40.0, 40.0           # mitt på spännjärnet
    block = toolchange_block(lib.get("flat2"), 2, p, "m6")
    assert not any(ln == "G0 Z25" for ln in block)


def test_spindle_without_max_rpm():
    p = Project()
    p.machine.max_rpm = 0
    assert spindle_s(10000, p) == p.machine.s_max


# ------------------------------------------------------------- sändaren
def test_restart_in_the_middle_stops_the_job(sender):
    g = FakeGrbl()
    sender.connect(g, wait_welcome=1)
    sender.start(Program.from_text("\n".join(f"G1X{i % 9}F100" for i in range(200_000))))
    wait(lambda: sender.acked > 20)
    with g.lock:                                                  # strömavbrott: allt glöms
        g.inbuf = b""
        g.out = b"\r\nGrbl 1.1h ['$' for help]\r\n"
    wait(lambda: not sender.streaming)
    time.sleep(0.1)
    n = len(g.lines)
    time.sleep(0.2)
    assert len(g.lines) == n                                      # inget mer skickas
    ev = [e for e in events(sender) if e.kind == "alarm"]
    assert ev and ev[0].data == "restart" and "startade om" in ev[0].text
    assert sender.program is not None                             # för Starta från rad


def test_error_on_last_line_still_finishes(sender):
    g = FakeGrbl()
    sender.connect(g, wait_welcome=1)
    sender.start(Program.from_text("G1X1F100\nBAD"))
    wait(lambda: sender.paused)
    assert not any(e.kind == "done" for e in events(sender))      # pausad: inte klar än
    sender.resume()
    wait(lambda: not sender.streaming)
    assert any(e.kind == "done" for e in events(sender))


def test_percent_lines_are_not_sent():
    assert Program.from_text("%\nG21\n%\n").lines == ["G21"]


def test_reconnect_forgets_the_old_machine(sender):
    sender.connect(FakeGrbl(), wait_welcome=1)
    sender.settings[22] = 1.0
    sender.need_reset = True
    sender.disconnect()
    sender.connect(FakeGrbl(welcome=False), wait_welcome=0.05)
    assert sender.version == "" and sender.settings == {} and not sender.need_reset


def test_resume_inside_modal_arc():
    t = "G21 G90\nG0 X0 Y0 Z5\nG1 Z-1 F100\nG2 X10 Y0 I5 J0\nX20 Y0 I5 J0\nG1 X30\n"
    text, _ = resume_text(t, 5)
    body = text.splitlines()[-2:]
    assert body == ["G2 X20 Y0 I5 J0", "G1 X30"]


# ------------------------------------------------------------- färdig G-kod
def test_g10_is_not_a_move():
    r = gcodeimport.parse("G21 G90\nG0 X0 Y0 Z5\nG10 L20 P1 Z15\nG0 X10\n")
    mv = r.all_moves()
    assert len(mv) == 2 and mv[-1].z == 15


def test_m6_line_drops_unsupported_words():
    text, _ = gcodeimport.to_grbl("G21 G90\nT1 M6\nG0 X1 Y1\nT2 M6 G43 H2\nG0 X2\n")
    assert "G43" not in text and "H2" not in text


def test_drill_cycle_rises_before_moving():
    src = "G21 G90\nG0 X0 Y0 Z-1\nG81 X10 Y0 Z-3 R2 F100\nG80\n"
    mv = gcodeimport.parse(src).all_moves()
    k = next(i for i, m in enumerate(mv) if m.x == 10)
    assert mv[k - 1].z == 2 and mv[k].z == 2
    lines = gcodeimport.to_grbl(src)[0].splitlines()
    i = lines.index("G0 X10Y0")
    assert lines[i - 1] == "G0 Z2"


# ------------------------------------------------------------- banor
def _op(lib, kind, shapes, tool="flat3175", stock=None, **kw):
    p = Project(stock=stock or Stock(60, 60, 6))
    op = Operation(kind, tool, shape_ids=list(range(len(shapes))), **kw)
    p.operations = [op]
    return generate(op, lib.get(tool), Drawing(shapes), p), p


def test_hole_almost_as_big_as_the_bit_is_drilled(lib):
    """Ø1,08 med Ø1: för trångt för spiralen. Förr hoppades hålet över utan varning."""
    tp, _ = _op(lib, DRILL, [_circle(20, 20, 0.54)], tool="flat1", depth=2)
    assert min(m.z for m in tp.moves) == pytest.approx(-2)


def test_open_lines_are_not_silently_skipped_when_drilling(lib):
    tp, _ = _op(lib, DRILL, [Shape(np.array([[1, 1], [9, 1]], float), False)], depth=2)
    assert any("öppna linjer" in w for w in tp.warnings)


def test_start_depth_below_depth_warns(lib):
    tp, _ = _op(lib, POCKET, [_rect(5, 5, 40, 40)], depth=1, start_depth=2)
    assert any("Startdjupet" in w for w in tp.warnings)


@pytest.mark.parametrize("width", [14.0, 14.6, 15.4])
def test_wide_stepover_leaves_no_ridge(lib, width):
    tp, p = _op(lib, POCKET, [_rect(5, 5, 45, 5 + width)], depth=0.5, stepover=0.9, ramp=False)
    from shapely.geometry import LineString
    from shapely.ops import unary_union
    r = lib.get("flat3175").diameter / 2
    cut = unary_union([LineString([(a.x, a.y), (b.x, b.y)]).buffer(r + 0.01)
                       for a, b in zip(tp.moves, tp.moves[1:])
                       if b.kind == FEED and min(a.z, b.z) < -0.4 and (a.x, a.y) != (b.x, b.y)])
    mid = box(5 + width / 2, 5 + width / 2 - 1.4, 45 - width / 2, 5 + width / 2 + 1.4)
    assert mid.difference(cut).area < 0.02                        # ingen ås i mitten


def test_final_travel_uses_last_tool(lib):
    """Hemresan räknades med första fräsen: en tjockare sista fräs kunde gå för nära."""
    p = Project(stock=Stock(100, 80, 6))
    p.machine.toolchange = "m6"
    p.clamps = [{"x": 40, "y": 44.8, "w": 10, "h": 10, "z": 12}]
    a, b = lib.get("flat1"), lib.get("vbit60")
    tps = []
    for t in (a, b):
        tp = Toolpath(Operation(PROFILE, t.id, depth=1), t, 10000)
        tp.moves = [Move(RAPID, 90, 79, 20), Move(RAPID, 90, 79, 5), Move(FEED, 90, 79, -1, 100)]
        tps.append(tp)
    d = clamps.clamp_box(p.clamps[0]).distance(
        __import__("shapely").geometry.LineString([(90, 79), (0, 0)]))
    p.clamp_margin = d - 2.0            # räcker för Ø1 (0,5) men inte för Ø6 (3)
    text = write_gcode(tps, p)
    assert "G0 Z15" in text.splitlines()[-4]


def test_exact_feed_without_adaptation():
    a, b = Move(FEED, 0, 0, -1, 15), Move(FEED, 10, 0, -1, 15)
    one = np.ones(4)
    out = feedadapt._rebuild([a, b], {1: (np.array([.1, .4, .6, .9]), one, 10.0)}, 1000)
    assert [m.f for m in out[1:]] == [15]
    out = feedadapt._rebuild([a, b], {1: (np.array([.1, .4, .6, .9]), one * 0.8, 10.0)}, 1000)
    assert [m.f for m in out[1:]] == [12]


def test_height_cache_never_mixes_models():
    from cnccam import toolpath3d as t3
    p = Project(stock=Stock(20, 20, 6))
    tri = np.array([[[0, 0, 0], [10, 0, 0], [0, 10, 5]]], float)
    t3.heightmap_for(tri, p, 0.5)
    assert t3._cache["model"] is tri                              # id:t kan inte återanvändas


def test_grow_does_not_wrap_around():
    from cnccam.toolpath3d import _grow_runs
    assert _grow_runs(np.array([True, False, False, False])).tolist() == [True, True, False, False]


# ------------------------------------------------------------- ritningar
def test_dxf_mirrored_circle_nested_blocks_and_feet(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 2                                   # fot
    msp = doc.modelspace()
    msp.add_circle((1, 0), 0.1, dxfattribs={"extrusion": (0, 0, -1)})     # ligger i x = -1
    inner = doc.blocks.new("INRE")
    inner.add_line((0, 0), (1, 0))
    outer = doc.blocks.new("YTTRE")
    outer.add_blockref("INRE", (0, 0))
    msp.add_blockref("YTTRE", (5, 5))
    f = tmp_path / "a.dxf"
    doc.saveas(f)
    d = load_drawing(f)
    c = next(s for s in d.shapes if s.circle)
    assert c.circle[0] == pytest.approx(-304.8)
    line = next(s for s in d.shapes if not s.circle)
    assert line.points[:, 0].tolist() == pytest.approx([5 * 304.8, 6 * 304.8])


def test_join_many_segments_is_fast_and_complete():
    n = 6000
    a = np.linspace(0, 2 * np.pi, n + 1)
    P = np.column_stack([500 * np.cos(a), 500 * np.sin(a)])
    P[-1] = P[0]
    segs = [Shape(P[i:i + 2] if i % 3 else P[i:i + 2][::-1], False) for i in range(n)]
    order = np.random.default_rng(1).permutation(n)
    t0 = time.time()
    out = join_open_shapes([segs[i] for i in order])
    assert time.time() - t0 < 5
    assert len(out) == 1 and out[0].closed and len(out[0].points) == n + 1


def test_closed_chain_does_not_swallow_a_line_from_its_corner():
    c = [(0, 0), (10, 0), (10, 10), (0, 0)]
    segs = [Shape(np.array([p, q], float), False) for p, q in zip(c, c[1:])]
    out = join_open_shapes(segs + [Shape(np.array([[0, 0], [-5, -5]], float), False)])
    assert sorted(s.closed for s in out) == [False, True]


# ------------------------------------------------------------- höjdkarta
def test_probe_compensation_matches_pointwise():
    g = probe.make_grid(0, 0, 40, 30, 10)
    g["z"] = np.random.default_rng(2).normal(0, .1, (g["ny"], g["nx"])).tolist()
    mv = [Move(RAPID, -3, 2, 5), Move(FEED, 33, 27, -1, 100), Move(FEED, 45, 5, -2, 100)]
    out = probe.compensate(mv, g)
    assert mv[1].z == -1                                          # originalet är orört
    assert out[-1].z == pytest.approx(-2 + probe.dz_at(g, 45, 5))
    assert len(out) > 10


# ------------------------------------------------------------- filer
def test_project_from_newer_version_opens():
    d = json.loads(Project().to_json())
    for k in ("stock", "machine", "model_placement"):
        d[k]["framtida_falt"] = 1
    assert Project.from_json(json.dumps(d)).stock.width == 100


def test_failed_save_keeps_the_old_file(tmp_path, monkeypatch):
    f = tmp_path / "a.cncp"
    Project().save(f)
    before = f.read_text(encoding="utf-8")
    from cnccam import fileio

    def full(*_):
        raise OSError("disken är full")
    monkeypatch.setattr(fileio.os, "fsync", full)
    with pytest.raises(OSError):
        Project(stock=Stock(1, 1, 1)).save(f)
    assert f.read_text(encoding="utf-8") == before
    assert [x.name for x in tmp_path.iterdir()] == ["a.cncp"]


def test_broken_tool_library_is_backed_up(tmp_path):
    f = tmp_path / "tools.json"
    f.write_text('{"tools": [{"name": "Min fräs"', encoding="utf-8")
    assert ToolLibrary(f).tools
    assert "Min fräs" in (tmp_path / "tools.json.bak").read_text(encoding="utf-8")


# ------------------------------------------------------------- fönstren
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


@pytest.fixture
def mw(win):
    from cnccam.gui.machine import MachineWindow
    m = MachineWindow(win)
    yield m
    m.sender.streaming = False
    m.shutdown()
    m.deleteLater()


def _two_ops(win):
    win.raw_drawing = Drawing([_rect(0, 0, 20, 20), _rect(30, 0, 50, 20)])
    win._apply_offset()
    for i in (0, 1):
        win.project.operations.append(Operation(PROFILE, "flat3175", shape_ids=[i], depth=1))
    win.panel.set_operations(win.project.operations)
    assert win.generate(wait=True)


def test_connect_keeps_opened_gcode(win, mw, monkeypatch):
    from pathlib import Path
    mw.load_external([(Path("fil.nc"), "G21\n", [])], "fil.nc")
    monkeypatch.setattr(mw, "_port_name", lambda: "x")
    monkeypatch.setattr(mw.sender, "connect", lambda port: None)
    mw.toggle_connect()
    assert mw.external == "fil.nc" and mw.jobs[0][1] == "G21\n"


def test_jobs_skip_disabled_operations(win, mw):
    _two_ops(win)
    win.project.operations[1].enabled = False
    mw.load_jobs()
    assert sum(len(tps) for _, _, tps in mw.jobs) == 1


def test_jobs_are_locked_while_running(win, mw):
    _two_ops(win)
    mw.load_jobs()
    jobs = mw.jobs
    mw.sender.streaming = True
    mw.load_jobs()
    mw.reload_jobs()
    assert mw.jobs is jobs


@pytest.mark.parametrize("yes", [False, True])
def test_stop_holds_before_asking(mw, monkeypatch, yes):
    from cnccam.gui import machine
    log = []
    mw.sender.status.state = "Run"
    monkeypatch.setattr(mw.sender, "hold", lambda: log.append("hold"))
    monkeypatch.setattr(mw.sender, "resume", lambda: log.append("resume"))
    monkeypatch.setattr(mw.sender, "stop", lambda: log.append("stop"))
    monkeypatch.setattr(machine.QMessageBox, "question", lambda *a, **k: log.append("fråga") or (
        machine.QMessageBox.Yes if yes else machine.QMessageBox.No))
    mw.stop()
    assert log == ["hold", "fråga", "stop" if yes else "resume"]


def test_goto_zero_clears_clamps(win, mw, monkeypatch):
    from cnccam.gui import machine
    win.project.clamps = [{"x": 5, "y": 5, "w": 10, "h": 10, "z": 30}]
    mw.sender.connected = True
    mw.sender.status.state = "Idle"
    sent = []
    monkeypatch.setattr(mw.sender, "send_line", sent.append)
    monkeypatch.setattr(machine.QMessageBox, "question", lambda *a, **k: machine.QMessageBox.Yes)
    mw.goto_zero()
    mw.sender.connected = False
    assert sent[0] == "G90G0Z33.000"


def test_rotary_text_names_the_bit(win, mw):
    from pathlib import Path
    from cnccam.sender import Event
    tp = Toolpath(Operation(PROFILE, "flat2"), win.library.get("flat2"), 10000)
    mw.jobs = [(Path("a_vy1.nc"), "", [tp]), (Path("a_vy2.nc"), "", [tp])]
    mw.mode = "job"
    mw._finished(Event("done", "a_vy1.nc"))
    assert "{" not in mw.notice.text() and win.library.get("flat2").name in mw.notice.text()


def test_unsaved_changes(win, tmp_path):
    assert not win.has_unsaved_changes()
    _two_ops(win)
    assert win.has_unsaved_changes()
    win.project_path = tmp_path / "a.cncp"
    assert win.save_project() and not win.has_unsaved_changes()
    win.project.operations[0].depth = 3
    assert win.has_unsaved_changes()
    win._ask_save = lambda: False                                 # Avbryt
    assert not win.close() and not win.open_path(str(tmp_path / "a.cncp"))
    assert win.project.operations[0].depth == 3
    del win._ask_save
    assert win.open_path(str(tmp_path / "a.cncp")) and not win.has_unsaved_changes()


@pytest.mark.parametrize("text, leave, saved", [("Spara", True, True), ("Spara inte", True, False),
                                                ("Avbryt", False, False)])
def test_save_question_buttons(win, tmp_path, text, leave, saved):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    _two_ops(win)
    win.project_path = tmp_path / "a.cncp"

    def press():
        box = QApplication.activeModalWidget()
        next(b for b in box.buttons() if b.text() == text).click()
    QTimer.singleShot(50, press)
    assert ASK_SAVE(win) is leave
    assert win.project_path.exists() is saved


def test_failed_save_is_reported(win, tmp_path):
    _two_ops(win)
    old = win.project_path = tmp_path / "finns_inte" / "a.cncp"
    assert win.save_project() is False
    assert win.project_path == old and win.has_unsaved_changes()


def test_guide_keeps_project_when_file_is_broken(win, tmp_path):
    from cnccam.gui.wizard import GuideDialog
    _two_ops(win)
    win.project_path = tmp_path / "a.cncp"
    bad = tmp_path / "trasig.dxf"
    bad.write_text("inte en dxf")
    g = GuideDialog(win)
    g._load(str(bad))
    assert len(win.project.operations) == 2 and win.drawing is not None
    svg = tmp_path / "ok.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="50mm" height="50mm">'
                   '<rect x="5" y="5" width="60" height="60"/></svg>')
    g._load(str(svg))
    assert not win.project.operations and win.project_path is None  # Spara skriver inte över a.cncp
    g.deleteLater()


def test_rest_diameter_without_matching_bit_survives(win):
    _two_ops(win)
    op = win.project.operations[0]
    op.rest_diameter = 7.77
    win.panel.set_operations(win.project.operations)
    win.panel.list.setCurrentRow(1)
    win.panel.list.setCurrentRow(0)
    assert win.panel.rest.currentData() == pytest.approx(7.77)


def test_stock_dialog_thick_stock_and_profile(win):
    from cnccam.gui.dialogs import StockDialog
    win.project.stock.thickness = 300
    d = StockDialog(win.project, None, win)
    assert d.t.value() == 300
    mp = d.profiles[d.prof.currentData()]
    d.tc.setCurrentIndex(d.tc.findData("m6"))
    d.cx.setValue(77)
    d.fa_on.setChecked(False)
    d.load_profile()
    assert (d.tc.currentData(), d.cx.value(), d.fa_on.isChecked()) == (
        mp.toolchange, mp.change_x, mp.feed_adapt)
    d.deleteLater()


def test_sideways_scroll_does_not_zoom(win):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    before = win.view2d.transform().m11()
    win.view2d.wheelEvent(QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(120, 0),
                                      Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
    assert win.view2d.transform().m11() == before


def test_new_texts_are_translated():
    from cnccam import i18n
    i18n.load_catalog("en")
    try:
        assert i18n.tr("3 öppna linjer borras inte: borrning kräver cirklar eller slutna former."
                       ).startswith("3 open lines")
        assert i18n.tr("Osparade ändringar") == "Unsaved changes"
        assert "unsaved" in i18n.tr("Projektet a.cncp har ändringar som inte är sparade. "
                                    "Vill du spara dem?")
        t = i18n.tr("Vy 1 klar. Lossa stången och vrid den ett kvarts varv MOT DIG (ovansidan rullar "
                    "mot framkanten). Spänn fast den mot samma anslag. Sätt i fräs Planfräs. Nolla "
                    "sedan X mot stångens vänstra ände och Y mot framkanten (Hjälp att sätta X/Y), "
                    "och Z med plattan. Tryck Starta för a.nc.")
        assert t.startswith("View 1 done") and t.endswith("Press Start for a.nc.")
    finally:
        i18n.load_catalog("sv")
