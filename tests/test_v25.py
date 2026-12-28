"""POcam 2.5: kontroll före körning, hållflikar med flikavstånd och förhandsvisning,
planfräsning av offerskivan och materialförinställningar med smart matning."""
import re
from pathlib import Path

import numpy as np
import pytest

from cnccam.geometry import Drawing, Shape
from cnccam.materials import MATERIALS, BUILTIN_MATERIALS, cutting_data, get_material, material_guide
from cnccam.preflight import ERROR, INFO, WARNING, job_extents, preflight, worst
from cnccam.project import Machine, OUTSIDE, PROFILE, Operation, Project, Stock
from cnccam.surfacing import (SurfaceJob, default_job, surface_gcode, surface_moves,
                              surface_problems, surface_seconds)
from cnccam.tools import FLAT, Tool, ToolLibrary, default_tools
from cnccam.toolpath import RAPID, generate, has_tabs, tab_count, display_toolpath

from tests import gcode_check
from tests.fake_grbl import FakeGrbl


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def rect(x0, y0, w, h):
    return Shape(np.array([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h), (x0, y0)],
                          float), True)


def profile_tp(lib, project, shape, **kw):
    tool = lib.tools[0]
    op = Operation(PROFILE, tool.id, shape_ids=[0], depth=kw.pop("depth", 6.0), side=OUTSIDE,
                   stepdown=2.0, feed=800, plunge=200, rpm=12000, **kw)
    return generate(op, tool, Drawing([shape]), project)


# ------------------------------------------------------------ 2: kontroll före körning

def test_preflight_ok_job(lib):
    p = Project(stock=Stock(100, 80, 6))
    tp = profile_tp(lib, p, rect(20, 20, 40, 30), tabs=4)
    f = preflight([tp], p)
    assert worst(f) == INFO
    assert any("Ryms i arbetsområdet" in x.title for x in f)
    ext = job_extents([tp], p)
    r = lib.tools[0].diameter / 2
    # Banan går runt utsidan: fräsens kant når rektangelns kant plus en fräsdiameter
    assert ext[0] == pytest.approx(20 - 2 * r, abs=0.05)
    assert ext[1] == pytest.approx(60 + 2 * r, abs=0.05)


def test_preflight_through_cut_without_tabs_warns(lib):
    p = Project(stock=Stock(100, 80, 6))
    tp = profile_tp(lib, p, rect(20, 20, 40, 30), tabs=0)
    f = preflight([tp], p)
    assert worst(f) == WARNING
    assert any("utan hållflikar" in x.title for x in f)
    # Med flikavstånd räknas det som flikar
    tp2 = profile_tp(lib, p, rect(20, 20, 40, 30), tabs=0, tab_spacing=50)
    assert not any("utan hållflikar" in x.title for x in preflight([tp2], p))


def test_preflight_job_larger_than_machine(lib):
    p = Project(stock=Stock(400, 80, 6))
    p.machine = Machine(work_x=300, work_y=180)
    tp = profile_tp(lib, p, rect(10, 10, 350, 40), tabs=4)
    f = preflight([tp], p)
    assert worst(f) == ERROR
    assert any("större än maskinens arbetsområde" in x.title for x in f)


def test_preflight_origin_on_machine(lib):
    p = Project(stock=Stock(100, 80, 6))
    p.machine = Machine(work_x=300, work_y=180)
    tp = profile_tp(lib, p, rect(20, 20, 40, 30), tabs=4)
    p.origin_on_machine = [270.0, 10.0]          # nollan långt till höger: banan går utanför
    f = preflight([tp], p)
    hit = [x for x in f if "utanför maskinens arbetsområde" in x.title]
    assert hit and "för långt åt höger" in hit[0].text
    assert worst(f) == ERROR
    p.origin_on_machine = [20.0, 20.0]
    assert worst(preflight([tp], p)) == INFO
    # Sparas i projektet
    q = Project.from_json(p.to_json())
    assert q.origin_on_machine == [20.0, 20.0]


def test_preflight_clamp_collision(lib):
    p = Project(stock=Stock(100, 80, 6))
    tp = profile_tp(lib, p, rect(20, 20, 40, 30), tabs=4)
    # Spännjärnet ligger mitt på banan (lagt efter generering, så banan går rakt igenom)
    p.clamps = [{"x": 35, "y": 15, "w": 10, "h": 10, "z": 12}]
    f = preflight([tp], p)
    assert worst(f) == ERROR
    assert any(x.title == "Krock med spännjärn 1" for x in f)
    p.clamps = [{"x": 85, "y": 65, "w": 10, "h": 10, "z": 12}]
    f = preflight([tp], p)
    assert any("Inga krockar med spännjärnen" in x.title for x in f)


def test_preflight_feed_too_high_and_empty(lib):
    p = Project(stock=Stock(100, 80, 6))
    p.machine = Machine(rapid_rate=1000, rapid_y=1000)
    tool = lib.tools[0]
    op = Operation(PROFILE, tool.id, shape_ids=[0], depth=1.0, side=OUTSIDE, stepdown=1,
                   feed=3000, plunge=100, rpm=20000)
    tp = generate(op, tool, Drawing([rect(20, 20, 40, 30)]), p)
    f = preflight([tp], p)
    assert any("matningen är för hög" in x.title for x in f)
    assert any("varvtalet är högre" in x.title for x in f)
    assert preflight([], p)[0].title == "Inga verktygsbanor"


# ------------------------------------------------------------ 3: hållflikar

def test_tab_spacing_gives_more_tabs_on_big_parts(lib):
    p = Project(stock=Stock(300, 180, 6))
    op = Operation(PROFILE, "x", tabs=2, tab_spacing=60)
    ring = np.array([(0, 0), (200, 0), (200, 100), (0, 100), (0, 0)], float)    # 600 mm
    assert has_tabs(op) and tab_count(op, ring) == 10
    small = np.array([(0, 0), (20, 0), (20, 10), (0, 10), (0, 0)], float)       # 60 mm
    assert tab_count(op, small) == 2
    assert tab_count(Operation(PROFILE, "x", tabs=0, tab_spacing=0), ring) == 0
    assert not has_tabs(Operation(PROFILE, "x"))
    tp = profile_tp(lib, p, rect(20, 20, 200, 100), tabs=2, tab_spacing=60)
    # Banan går en fräsradie utanför: lite längre än 600 mm, alltså 11 flikar
    assert len(tp.tabs_xy) == 11 and len(tp.tab_zones) >= 11
    # Flikarnas kropp ligger på banan och är minst så bred som fliken
    for poly, top in tp.tab_zones:
        assert top == pytest.approx(-6 + 1.0)
        assert poly.area > 0
    # Fräsen går upp över flikarna: högsta skärhöjden på djupaste varvet = flikens ovansida
    feeds = [m.z for m in tp.moves if m.kind != RAPID]
    assert min(feeds) == pytest.approx(-6.0) and any(abs(z + 5.0) < 1e-6 for z in feeds)


def test_tab_zones_follow_face_two(lib):
    p = Project(stock=Stock(100, 80, 6))
    p.two_sided = True
    tp = profile_tp(lib, p, rect(10, 20, 30, 30), tabs=4, face=2)
    shown = display_toolpath(tp, p)
    a = [poly.centroid.x for poly, _ in tp.tab_zones]
    b = [poly.centroid.x for poly, _ in shown.tab_zones]
    assert sorted(b) == pytest.approx(sorted(100 - x for x in a), abs=1e-6)


# ------------------------------------------------------------ 5: planfräsa offerskivan

def test_surface_default_fits_machine():
    m = Machine(work_x=300, work_y=180, max_rpm=12000, s_max=12000)
    lib_tools = default_tools() + [Tool("Ytfräs 22 mm", FLAT, 22.0, 2)]
    job = default_job(m, lib_tools)
    assert job.tool_d == 22.0
    assert job.width + job.tool_d <= m.work_x and job.height + job.tool_d <= m.work_y
    assert surface_problems(job, m) == []
    big = SurfaceJob(width=300, height=180, tool_d=22)
    assert any("större än maskinens arbetsområde" in t for t in surface_problems(big, m))


def test_surface_moves_cover_area():
    job = SurfaceJob(width=100, height=50, tool_d=20, stepover=0.7, depth=0.6, stepdown=0.3)
    mv = surface_moves(job)
    cuts = [m for m in mv if m.kind != RAPID]
    zs = sorted({round(m.z, 3) for m in cuts if m.z < 0})
    assert zs == [-0.6, -0.3]
    # Inget avstånd mellan raderna är större än sidsteget
    ys = sorted({round(m.y, 3) for m in cuts if m.z == -0.3})
    assert ys[0] == 0 and ys[-1] == 50
    assert max(np.diff(ys)) <= 20 * 0.7 + 1e-6
    xs = [m.x for m in cuts]
    assert min(xs) == 0 and max(xs) == 100
    # Längs Y
    job.direction = "y"
    cuts = [m for m in surface_moves(job) if m.kind != RAPID and m.z == -0.3]
    xs = sorted({round(m.x, 3) for m in cuts})
    assert max(np.diff(xs)) <= 14 + 1e-6 and xs[-1] == 100


def test_surface_gcode_runs_on_fake_grbl():
    m = Machine(work_x=300, work_y=180, max_rpm=12000, s_max=1000)
    job = default_job(m, default_tools())
    g = surface_gcode(job, m)
    assert "M3 S1000" in g and g.rstrip().endswith("M2")
    pts, errors = gcode_check.run(g)
    assert errors == []
    xs = [p[0] for p in pts]
    assert min(xs) == 0 and max(xs) == pytest.approx(job.width)
    lines = g.splitlines()
    assert all(len(ln) <= 80 for ln in lines)
    assert all(a != b for a, b in zip(lines, lines[1:]))
    t = surface_seconds(job, m)
    assert 60 < t < 3600
    # Skicka till låtsas-GRBL: hela filen körs, utan fel och utan överfull buffert
    import time
    from cnccam.sender import GrblSender, Program
    s = GrblSender()
    g_ = FakeGrbl()
    try:
        s.connect(g_, wait_welcome=1)
        s.start(Program.from_text(g, "planfrasning"))
        t0 = time.time()
        while s.streaming and time.time() - t0 < 10:
            time.sleep(0.01)
        assert not s.streaming and not g_.overflow
        assert g_.lines[-1] == "M2" and not any(ln == "BAD" for ln in g_.lines)
        assert sum(ln.startswith("G1") for ln in g_.lines) == sum(
            ln.startswith("G1") for ln in lines)
    finally:
        s.disconnect()


# ------------------------------------------------------------ 7: material och smart matning

def test_new_materials_exist():
    for k in ("wood", "hardwood", "plywood", "plastic", "hdpe", "foam", "pcb", "aluminium", "brass"):
        assert k in BUILTIN_MATERIALS
    assert BUILTIN_MATERIALS["plastic"].best_flutes == 1
    assert BUILTIN_MATERIALS["wood"].min_rpm_frac == 1.0


def test_smart_feed_lowers_rpm_for_plastic_on_slow_machine():
    gen = Machine(max_rpm=10000, feed_factor=1.0)
    t1 = Tool("1-skär 3.175", FLAT, 3.175, 1)
    t2 = Tool("2-skär 3.175", FLAT, 3.175, 2)
    wood = cutting_data(t2, get_material("wood"), gen)
    assert wood["rpm"] == 10000 and not wood["notes"]
    acr = cutting_data(t2, get_material("plastic"), gen)
    # 0,03 mm × 2 skär × 10 000 = 600 mm/min ryms under 700: inget behöver sänkas
    assert acr["rpm"] == 10000
    alu = cutting_data(t2, get_material("aluminium"), gen)
    # 0,008 × 2 × 10 000 = 160 mm/min, under taket 300: fullt varv
    assert alu["rpm"] == 10000 and any("1 skär" in n for n in alu["notes"])
    hd = cutting_data(t2, get_material("hdpe"), gen)
    # 0,05 × 2 × 10 000 = 1000 mm/min = taket: rätt spåna vid fullt varv
    assert hd["chipload"] == pytest.approx(0.05, abs=1e-3)
    fast = Machine(max_rpm=24000, feed_factor=1.0)
    acr = cutting_data(t2, get_material("plastic"), fast)
    # 0,03 × 2 × 24 000 = 1440 > 700: varvtalet sänks så att spånan blir rätt
    assert acr["rpm"] < 24000 and acr["rpm"] >= 24000 * 0.6
    assert acr["chipload"] >= 0.03 * 0.6
    assert any("Varvtalet sänks" in n for n in acr["notes"])
    # Trä sänks aldrig
    assert cutting_data(t2, get_material("wood"), fast)["rpm"] == 24000
    assert not any("skär ger" in n for n in cutting_data(t1, get_material("plastic"), gen)["notes"])


def test_material_guide_rows():
    rows = material_guide(default_tools(), get_material("hardwood"), Machine())
    assert len(rows) == len(default_tools())
    for r in rows:
        assert r["feed"] > 0 and r["rpm"] > 0 and r["stepdown"] > 0 and "notes" in r


def test_user_material_with_new_fields(tmp_path, monkeypatch):
    from cnccam import library as lib_mod
    from dataclasses import replace
    path = tmp_path / "materials.json"
    items = dict(MATERIALS)
    mine = replace(BUILTIN_MATERIALS["plastic"], key="pet", name="PETG", min_rpm_frac=0.5,
                   tips="Testtips")
    items["pet"] = mine
    lib_mod.save_materials(items, path)
    loaded = lib_mod.load_materials(path)
    try:
        assert loaded["pet"].min_rpm_frac == 0.5 and loaded["pet"].tips == "Testtips"
    finally:
        MATERIALS.clear()
        MATERIALS.update(BUILTIN_MATERIALS)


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


def test_window_menus_and_dialogs(win):
    from PySide6.QtGui import QAction
    texts = {a.text() for a in win.findChildren(QAction)}
    assert "Kontroll före körning …" in texts
    assert "Planfräsa offerskivan …" in texts
    assert "Materialguide (skärdata) …" in texts
    from cnccam.gui.surfacedialog import SurfaceDialog
    d = SurfaceDialog(win.project.machine, win.library.tools, win)
    assert d.job().width > 0 and "Beräknad tid" in d.info.text()
    d.w.setValue(400)
    assert "⚠" in d.info.text()
    d._full_area()
    assert "⚠" not in d.info.text()
    sent = {}
    win.send_external_jobs = lambda jobs, name: sent.update(jobs=jobs, name=name) or True
    assert d.send() and sent["name"] == "planfrasning"
    assert "M2" in sent["jobs"][0][1]
    from cnccam.gui.materialguide import MaterialGuideDialog
    g = MaterialGuideDialog(win.project, win.library.tools, win)
    assert g.table.rowCount() == len(win.library.tools)
    g.combo.setCurrentIndex(g.combo.findData("aluminium"))
    assert "WD-40" in g.desc.text()
    g.close()


def test_window_preflight_and_tab_preview(win, tmp_path, monkeypatch):
    from cnccam.gui import preflightdialog
    from PySide6.QtWidgets import QFileDialog
    win.drawing = Drawing([rect(20, 20, 40, 30)])
    win.project.stock = Stock(100, 80, 6)
    win.refresh_all()
    win._use_selection_ids = None
    tool = win.library.tools[0]
    op = Operation(PROFILE, tool.id, shape_ids=[0], depth=6.0, side=OUTSIDE, stepdown=2,
                   feed=800, plunge=200, rpm=10000, tabs=0)
    win.project.operations.append(op)
    win.panel.refresh_list()
    win.schedule_update()
    assert win.generate(wait=True)
    # Genomskärning utan flikar: dialogen visas, och Avbryt stoppar sparningen
    asked = []
    monkeypatch.setattr(preflightdialog.PreflightDialog, "exec", lambda self: asked.append(
        [f.title for f in self.findings]) or 0)
    out = tmp_path / "del.nc"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    assert win.export_gcode() is None and not out.exists()
    assert any("utan hållflikar" in t for t in asked[0])
    # Med flikar: inga problem, ingen dialog, filen sparas
    op.tabs = 4
    win.schedule_update()
    assert win.generate(wait=True)
    assert win.view2d.tab_zone_count >= 4
    files = win.export_gcode()
    assert files and out.exists() and len(asked) == 1
    # Avstängd kontroll: ingen dialog
    op.tabs = 0
    win.schedule_update()
    assert win.generate(wait=True)
    win.settings.setValue("preflight", "false")
    try:
        assert win.export_gcode()
        assert len(asked) == 1
    finally:
        win.settings.setValue("preflight", "true")


def test_english_catalog_has_new_texts():
    import json
    from cnccam import i18n
    data = json.loads((Path(i18n.__file__).with_name("lang_en.json")).read_text(encoding="utf-8"))
    for sv in ("Kontroll före körning", "Planfräsa offerskivan", "Materialguide: skärdata för din maskin",
               "Flikavstånd", "Skärdata", "Hårt trä", "Mässing", "Mjuk plast",
               "Jag vet var nollpunkten ligger på maskinen", "Inga krockar med spännjärnen"):
        assert sv in data["statics"], sv
    i18n.load_catalog("en")
    try:
        assert i18n.tr("Krock med spännjärn 2") == "Collision with clamp 2"
        assert i18n.tr("Kontroll före körning …") == "Pre-run check …"
    finally:
        i18n.load_catalog("sv")
