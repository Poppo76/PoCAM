"""1.9: tre kontroller (idéer från MitCAD:s CAM).

* Simuleringen jämförs med 3D-modellen: material kvar ovanför modellen och
  inskärningar i den (rosa) räknas och färgas.
* Skaftet (ovanför skärlängden) och spännhylsan (ovanför utsticket) kontrolleras
  mot materialet som finns kvar.
* G-koden för alla sorters jobb körs genom låtsas-CNC:n som en sändare: inga
  error/ALARM, och det den fräser är samma sak som simuleringen visar.
"""
from pathlib import Path

import numpy as np
import pytest
from scipy.ndimage import maximum_filter, minimum_filter

from cnccam.gcode import build_jobs
from cnccam.geometry import Drawing, Shape, load_drawing
from cnccam.model3d import load_stl, place
from cnccam.project import (CHAMFER, DRILL, FINISH3D, POCKET, PROFILE, ROUGH3D, VCARVE,
                            Operation, Project, Stock)
from cnccam.simulation import HeightMap, Step, simulate
from cnccam.tools import Tool, ToolLibrary, holder_radius
from cnccam.toolpath import FEED, PLUNGE, RAPID, Move, Toolpath, generate, generate_all

from grbl_run import stream

EX = Path(__file__).parent.parent / "examples"


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def _plate():
    """En platta 2 mm under ovansidan, X 10–50, Y 10–30."""
    return np.array([[[10, 10, -2], [50, 10, -2], [50, 30, -2]],
                     [[10, 10, -2], [50, 30, -2], [10, 30, -2]]], float)


def _tp(tool, moves, kind=POCKET):
    return Toolpath(Operation(kind, tool.id), tool, 10000, moves)


def _kupol(lib):
    model = load_stl(EX / "kupol.stl")
    p = Project(stock=Stock(60, 60, 12))
    p.model_placement.depth = 8
    flat, ball = lib.get("flat3175"), lib.get("ball3175")
    r = Operation(ROUGH3D, flat.id, depth=12, stepdown=2, allowance=0.3, stepover=0.4,
                  boundary="stock")
    f = Operation(FINISH3D, ball.id, depth=12, stepover=0.15, boundary="stock")
    tps = [generate(r, flat, None, p, model), generate(f, ball, None, p, model)]
    return p, tps, place(model, p.model_placement, p.stock)


# ------------------------------------------------------------------ jämförelse med modellen
def test_gouge_into_model_is_found():
    t = Tool("f", diameter=3.0)
    mv = [Move(RAPID, 5, 20, 5), Move(PLUNGE, 5, 20, -2.5, 100), Move(FEED, 55, 20, -2.5, 400)]
    hm = simulate([_tp(t, mv)], Stock(60, 40, 10), resolution=0.25, model=_plate())
    assert list(hm.gouges) == [0]
    g = hm.gouges[0]
    assert g.worst == pytest.approx(0.5, abs=0.05)
    assert 10 < g.x < 50 and hm.gouge_marks
    left = hm.leftover()
    assert np.nanmax(left) == pytest.approx(2.0, abs=0.01)     # orört ovanför plattan
    assert np.nanmin(left) == pytest.approx(-0.5, abs=0.05)
    assert np.isnan(left[0, 0])                                 # utanför modellen


def test_cut_down_to_model_is_not_a_gouge():
    t = Tool("f", diameter=3.0)
    mv = [Move(RAPID, 5, 20, 5), Move(PLUNGE, 5, 20, -2, 100), Move(FEED, 55, 20, -2, 400)]
    hm = simulate([_tp(t, mv)], Stock(60, 40, 10), resolution=0.25, model=_plate())
    assert not hm.gouges
    left = hm.leftover()
    assert abs(left[80, 120]) < 1e-3                            # Y 20, X 30: precis på plattan


def test_no_model_no_comparison():
    t = Tool("f", diameter=3.0)
    hm = simulate([_tp(t, [Move(RAPID, 5, 20, 5), Move(PLUNGE, 5, 20, -3, 100)])],
                  Stock(60, 40, 10), resolution=0.25)
    assert hm.leftover() is None and not hm.gouges


def test_kupol_rough_and_finish_clean(lib):
    p, tps, P = _kupol(lib)
    hm = simulate(tps, p.stock, resolution=0.2, model=P)
    assert not hm.gouges and not hm.holder and not hm.collisions
    left = hm.leftover()
    inside = np.isfinite(left)
    assert inside.sum() > 1000
    # Efter finfräsning är nästan allt färdigt (resten är i branta kanter vid foten)
    assert np.percentile(left[inside], 90) < 0.1
    # Bara grovfräsning: tillägget (0,3 mm) och trappstegen är kvar
    hm1 = simulate(tps[:1], p.stock, resolution=0.2, model=P)
    assert not hm1.gouges
    assert np.median(hm1.leftover()[inside]) > 0.25


def test_state_with_comparison_survives_snapshots():
    t = Tool("f", diameter=3.0)
    hm = HeightMap(Stock(60, 40, 10), 0.25)
    hm.set_model(_plate())
    s0 = hm.copy_state()
    hm.apply(Step(t, 5, 20, -2.5, 55, 20, -2.5, FEED, 0, 1.0))
    assert hm.gouges
    s1 = hm.copy_state()
    hm.set_state(s0)
    assert not hm.gouges and not hm.gouge_marks
    hm.set_state(s1)
    assert hm.gouges[0].count == 1


# ------------------------------------------------------------------ skaft och spännhylsa
def test_collet_into_material():
    t = Tool("f", diameter=3.175, shank=3.175, flute_length=12, stickout=8)
    mv = [Move(RAPID, 20, 20, 5), Move(PLUNGE, 20, 20, -9, 100), Move(FEED, 40, 20, -9, 300)]
    hm = simulate([_tp(t, mv)], Stock(60, 40, 12), resolution=0.25)
    h = hm.holder[0]
    assert h.what == "hylsa" and h.worst == pytest.approx(1.0, abs=0.05)
    assert holder_radius(t) == 8.0
    # Med längre utstick går det bra
    t2 = Tool("f", diameter=3.175, shank=3.175, flute_length=12, stickout=20)
    hm2 = simulate([_tp(t2, mv)], Stock(60, 40, 12), resolution=0.25)
    assert not hm2.holder


def test_collet_only_where_material_is_left():
    """En djup ficka i en stor urfräst yta: hylsan är nere under ovansidan men
    det finns inget material inom hylsans radie, så det är ingen krock."""
    t = Tool("f", diameter=3.175, shank=3.175, flute_length=12, stickout=8)
    mv = [Move(RAPID, -2, -2, 5)]
    for z in (-3, -6, -9):
        for y in np.arange(-2, 43, 1.2):                 # hela ytan, nivå för nivå
            mv += [Move(FEED, -2, y, z, 300), Move(FEED, 62, y, z, 300)]
    hm = simulate([_tp(t, mv)], Stock(60, 40, 12), resolution=0.25)
    assert not hm.holder
    # Mitt i materialet (inga urfrästa ytor runt om) blir det en krock
    hm2 = simulate([_tp(t, [Move(RAPID, 30, 20, 5), Move(PLUNGE, 30, 20, -9, 100)])],
                   Stock(60, 40, 12), resolution=0.25)
    assert hm2.holder[0].what == "hylsa"


def test_wide_shank_rubs_in_deep_narrow_slot():
    """1 mm fräs med 3,175 mm skaft och 4 mm skär, spår 6 mm djupt."""
    t = Tool("f1", diameter=1.0, shank=3.175, flute_length=4, stickout=20)
    mv = [Move(RAPID, 10, 20, 5)]
    for z in (-1, -2, -3, -4, -5, -6):
        mv += [Move(PLUNGE, 10, 20, z, 60), Move(FEED, 40, 20, z, 200), Move(RAPID, 40, 20, 2),
               Move(RAPID, 10, 20, 2)]
    hm = simulate([_tp(t, mv)], Stock(60, 40, 12), resolution=0.1)
    h = hm.holder[0]
    assert h.what == "skaft" and h.worst > 0.5
    # 4 mm djupt (lika med skärlängden) går bra
    mv4 = [m for m in mv if m.z >= -4]
    assert not simulate([_tp(t, mv4)], Stock(60, 40, 12), resolution=0.1).holder


def test_normal_2d_job_has_no_holder_hits(lib):
    d = load_drawing(EX / "skylt.dxf")
    p = Project(stock=Stock(70, 50, 6, origin_xy="c"))
    flat = lib.get("flat3175")
    tps = [generate(Operation(DRILL, flat.id, shape_ids=list(range(len(d.shapes))), depth=6),
                    flat, d, p),
           generate(Operation(POCKET, flat.id, shape_ids=[6], depth=2, stepdown=1), flat, d, p),
           generate(Operation(PROFILE, flat.id, shape_ids=[0], depth=6, tabs=4, stepdown=2),
                    flat, d, p)]
    hm = simulate(tps, p.stock, resolution=0.2)
    assert not hm.holder


# ------------------------------------------------------------------ G-koden genom "GRBL"
def _close(a: np.ndarray, b: np.ndarray, tol=0.02) -> float:
    """Andel rutor där a ligger utanför b:s värden i rutan och grannarna (en rutas
    marginal i sidled: en punkt precis på en rutkant kan hamna på vilken sida som helst)."""
    lo = minimum_filter(b, size=3, mode="nearest") - tol
    hi = maximum_filter(b, size=3, mode="nearest") + tol
    return float(((a < lo) | (a > hi)).mean())


def _replay(run, stock, tool, origin, res):
    """Höjdkartan som låtsas-CNC:ns verkliga rörelser ger."""
    ox, oy, oz = origin
    hm = HeightMap(stock, res)
    for x0, y0, z0, x1, y1, z1, rapid in run.moves:
        hm.apply(Step(tool, x0 + ox, y0 + oy, z0 + oz, x1 + ox, y1 + oy, z1 + oz,
                      RAPID if rapid else FEED, 0, 0.0))
    return hm


def _check_jobs(tps, p, tmp_path, compare=True, res=0.2, for_sender=False):
    jobs = build_jobs(tps, p, tmp_path / "del.nc", for_sender=for_sender)
    assert jobs
    for path, code, group in jobs:
        run = stream(code, plate=p.machine.probe_plate)
        assert not run.errors, (path.name, run.errors[:5])
        assert not run.alarms, (path.name, run.alarms[:5])
        assert run.moves
        if not compare:
            continue
        assert len({tp.tool.id for tp in group}) == 1
        want = simulate(group, p.stock, resolution=res)
        got = _replay(run, p.stock, group[0].tool, p.stock.origin(), res)
        bad = max(_close(got.z, want.z), _close(want.z, got.z))
        assert bad < 0.002, (path.name, bad)
        assert len(got.collisions) == len(want.collisions) == 0
    return jobs


def test_grbl_2d_operations(lib, tmp_path):
    d = load_drawing(EX / "skylt.dxf")
    p = Project(stock=Stock(70, 50, 6, origin_xy="c"))
    flat, v60, v90 = lib.get("flat3175"), lib.get("vbit60"), lib.get("vbit90")
    all_ids = list(range(len(d.shapes)))
    tps = [generate(Operation(DRILL, flat.id, shape_ids=all_ids, depth=6), flat, d, p),
           generate(Operation(POCKET, flat.id, shape_ids=[6], depth=2, stepdown=1,
                              strategy="adaptive"), flat, d, p),
           generate(Operation(PROFILE, flat.id, shape_ids=[0], depth=6, tabs=4, stepdown=2),
                    flat, d, p),
           generate(Operation(VCARVE, v60.id, shape_ids=[6], depth=2), v60, d, p),
           generate(Operation(CHAMFER, v90.id, shape_ids=[0], chamfer_width=1.0), v90, d, p)]
    assert all(tp.moves for tp in tps)
    jobs = _check_jobs(tps, p, tmp_path)
    assert len(jobs) == 3                       # en fil per fräs


def test_grbl_3d(lib, tmp_path):
    p, tps, _ = _kupol(lib)
    _check_jobs(tps, p, tmp_path)


def test_grbl_pcb(lib, tmp_path):
    from cnccam import pcb
    from test_v019 import DRILL_TXT, OUTLINE, TOP
    d = tmp_path / "kort"
    d.mkdir()
    (d / "kort-F_Cu.gtl").write_text(TOP)
    (d / "kort-Edge_Cuts.gm1").write_text(OUTLINE)
    (d / "kort.drl").write_text(DRILL_TXT)
    b = pcb.load_board(pcb.find_files(d))
    p, dw, _ = pcb.make_project(b, lib, pcb.PcbOptions(sides="top", tabs=2))
    tps = generate_all(p, dw, lib)
    _check_jobs(tps, p, tmp_path, res=0.1)


@pytest.mark.parametrize("mode", ["probe", "m6"])
def test_grbl_tool_change_modes(lib, tmp_path, mode):
    """En fil med paus och touch plate går igenom GRBL; T/M6 delas i en fil per
    fräs när den skickas direkt (GRBL förstår inte M6)."""
    d = load_drawing(EX / "skylt.dxf")
    p = Project(stock=Stock(70, 50, 6, origin_xy="c"))
    p.machine.toolchange = mode
    flat, v60 = lib.get("flat3175"), lib.get("vbit60")
    tps = [generate(Operation(POCKET, flat.id, shape_ids=[6], depth=1), flat, d, p),
           generate(Operation(VCARVE, v60.id, shape_ids=[6], depth=1), v60, d, p)]
    if mode == "probe":
        jobs = _check_jobs(tps, p, tmp_path, compare=False)
        assert len(jobs) == 1 and stream(jobs[0][1], plate=p.machine.probe_plate).pauses >= 2
    else:
        jobs = _check_jobs(tps, p, tmp_path, for_sender=True)
        assert len(jobs) == 2
        # Filen för en sändare med T/M6 skulle ge error:20 i GRBL
        one = build_jobs(tps, p, tmp_path / "x.nc")[0][1]
        assert any("error:20" in e for e in stream(one).errors)


def test_grbl_two_sided(tmp_path):
    from test_v18 import _two_sided
    p, lib2, d = _two_sided(tmp_path, "y")
    tps = generate_all(p, d, lib2)
    jobs = _check_jobs(tps, p, tmp_path, compare=False)
    assert any("sida2" in j[0].name for j in jobs)


def test_grbl_rotary(tmp_path):
    import trimesh
    m = trimesh.creation.capsule(height=26, radius=7).apply_transform(
        trimesh.transformations.rotation_matrix(np.pi / 2, [0, 1, 0]))
    path = tmp_path / "kapsel.stl"
    m.export(path)
    model = load_stl(path)
    lib = ToolLibrary(tmp_path / "tools.json")
    p = Project(stock=Stock(70, 20, 20))
    pl = p.model_placement
    pl.rotary, pl.sides, pl.overlap = True, 2, 0.5
    flat = lib.get("flat3175")
    p.operations = [Operation(ROUGH3D, flat.id, depth=20, stepdown=3, allowance=0.3,
                              stepover=0.5)]
    tps = generate_all(p, None, lib, model)
    jobs = _check_jobs(tps, p, tmp_path, compare=False)
    assert any("_vy2" in j[0].name for j in jobs)


def test_grbl_rejects_too_long_lines_and_bad_arcs():
    run = stream("G21 G90\nM3 S10000\nG1 X1 F100 (" + "x" * 90 + ")\n"
                 "G1 X10.0000000000000 Y10.0000000000000 Z-1.000000000000 F100.000000000000 "
                 "S1000.000000000000\n"
                 "G1 X10 Y10\nG2 X20 Y10 I3 J0 F100\n")
    assert any("error:11" in e for e in run.errors)
    assert any("error:33" in e for e in run.errors)
    assert not any("rad 3:" in e for e in run.errors)      # kommentarer räknas inte


# ------------------------------------------------------------------ simuleringsfönstret
def test_simulation_view_compares_with_model():
    from PySide6.QtWidgets import QApplication
    from cnccam.gui.simview import SimulationView
    QApplication.instance() or QApplication([])
    t = Tool("f", diameter=3.0, flute_length=12, stickout=8)
    mv = [Move(RAPID, 5, 20, 5), Move(PLUNGE, 5, 20, -2.5, 100), Move(FEED, 55, 20, -2.5, 400),
          Move(RAPID, 55, 20, 5), Move(RAPID, 30, 35, 5), Move(PLUNGE, 30, 35, -9, 100)]
    tps = [_tp(t, mv)]
    v = SimulationView()
    if v.view is None:
        return
    v.set_data(Stock(60, 40, 10), tps, 1000, model=_plate())
    assert v.compare.isVisibleTo(v)
    assert v.legend.isVisibleTo(v) and "Kvar ovanför modellen" in v.legend.text()
    w = v.warn.text()
    assert "skär in i modellen" in w and "Spännhylsan" in w
    # Inskärningen är rosa i ytan
    cols = v._colors()
    hm = v.hm
    i, j = int(30 / (60 / hm.nx)), int(20 / (40 / hm.ny))
    r, g, b = cols[i, j, :3]
    assert b > g and r > g              # rosa (trä: blått minst)
    assert len(v.gouge_item.pos) > 0 and len(v.holder_item.pos) > 0
    # Av: vanliga färger, ingen förklaring
    v.compare.setChecked(False)
    assert not v.legend.isVisibleTo(v)
    # Utan modell syns inte rutan
    v.set_data(Stock(60, 40, 10), tps, 1000)
    assert not v.compare.isVisibleTo(v) and not v.legend.isVisibleTo(v)
