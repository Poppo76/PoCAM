"""Tester för 0.18: banorna räknas när man trycker Generera (som i en slicer),
i en egen tråd med förloppsindikator och Avbryt."""
import os
import threading
import time
from pathlib import Path

import pytest

from cnccam import jobs, progress
from cnccam.geometry import load_drawing
from cnccam.model3d import load_stl
from cnccam.project import Operation, Project, Stock, POCKET, PROFILE, ROUGH3D, FINISH3D
from cnccam.tools import ToolLibrary

EX = Path(__file__).parent.parent / "examples"


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def _heart(lib):
    d = load_drawing(EX / "hjarta.svg")
    d.translate(5, 5)
    p = Project(stock=Stock(80, 80, 6))
    t = lib.get("flat3175")
    p.operations = [Operation(POCKET, t.id, shape_ids=[0], depth=3, strategy="adaptive"),
                    Operation(PROFILE, t.id, shape_ids=[0], depth=6, tabs=4)]
    return p, d


def test_compute_reports_progress_and_finishes(lib):
    p, d = _heart(lib)
    seen = []
    r = progress.Reporter(lambda f, t: seen.append((f, t)))
    progress.set_reporter(r)
    try:
        res = jobs.compute(jobs.snapshot(p, d, lib, None))
    finally:
        progress.set_reporter(None)
    assert len(res.toolpaths) == 2 and all(tp.moves for tp in res.toolpaths)
    fr = [f for f, _ in seen]
    assert fr == sorted(fr) and fr[-1] == pytest.approx(1.0)
    assert any("Matning efter ingrepp" in t for _, t in seen)


def test_snapshot_is_independent_of_later_edits(lib):
    p, d = _heart(lib)
    snap = jobs.snapshot(p, d, lib, None)
    p.operations[0].depth = 1          # användaren fortsätter ändra under beräkningen
    res = jobs.compute(snap)
    assert min(m.z for m in res.toolpaths[0].moves) == pytest.approx(-3)


def test_cancel_stops_3d_quickly(lib):
    model = load_stl(EX / "kupol.stl")
    p = Project(stock=Stock(60, 60, 12))
    p.model_placement.depth = 8
    t, b = lib.get("flat3175"), lib.get("ball3175")
    p.operations = [Operation(ROUGH3D, t.id, depth=12), Operation(FINISH3D, b.id, depth=12)]
    r = progress.Reporter()
    out = {}

    def run():
        progress.set_reporter(r)
        t0 = time.perf_counter()
        try:
            jobs.compute(jobs.snapshot(p, None, lib, model))
            out["result"] = "klar"
        except progress.Cancelled:
            out["result"] = "avbruten"
        out["t"] = time.perf_counter() - t0

    th = threading.Thread(target=run)
    th.start()
    time.sleep(0.3)
    t_cancel = time.perf_counter()
    r.cancel()
    th.join(30)
    assert out["result"] == "avbruten"
    assert time.perf_counter() - t_cancel < 3.0


def test_no_reporter_means_no_effect():
    progress.check()
    progress.step(0.5)     # inget händer utan reporter


def test_signatures_follow_edits(lib):
    p, d = _heart(lib)
    s0 = jobs.signatures(p, lib)
    p.operations[1].tabs = 2                     # bara utskärningen ändras
    s1 = jobs.signatures(p, lib)
    assert s1[p.operations[0].id] == s0[p.operations[0].id]
    assert s1[p.operations[1].id] != s0[p.operations[1].id]
    p.operations[0].depth = 2                     # fickan ändras: utskärningen efter
    s2 = jobs.signatures(p, lib)                  # påverkas (matning efter ingrepp)
    assert all(s2[o.id] != s1[o.id] for o in p.operations)
    p.stock.thickness = 8                          # materialet: allt
    s3 = jobs.signatures(p, lib)
    assert all(s3[o.id] != s2[o.id] for o in p.operations)
    assert jobs.signatures(p, lib, 1) != s3        # ny ritning/modell


# ---------------------------------------------------------------- gränssnittet

@pytest.fixture
def win(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        if not isinstance(app, QApplication):
            pytest.skip("Qt startades utan fönsterstöd")
        from cnccam.gui.main_window import MainWindow
    except ImportError as e:   # t.ex. saknade grafikbibliotek på en server
        pytest.skip(str(e))
    w = MainWindow()
    yield w
    w.close()
    app.processEvents()


def test_edits_do_not_compute_until_generate(win):
    w = win
    w.load_drawing_file(str(EX / "hjarta.svg"))
    t = w.library.get("flat3175")
    op = Operation(POCKET, t.id, shape_ids=[0], depth=3, strategy="adaptive")
    w.project.operations.append(op)
    w.panel.set_operations(w.project.operations)
    w.schedule_update()
    assert w.toolpaths == [] and w._dirty and op.id in w.panel.stale
    assert "Generera" in w.status.text()
    assert w.generate(wait=True)
    assert len(w.toolpaths) == 1 and not w._dirty and not w.panel.stale
    first = w.toolpaths
    op.depth = 2
    w.schedule_update()
    assert w._dirty and w.panel.stale == {op.id}
    assert w.toolpaths is first                     # inget räknades om
    op.enabled = False
    w.schedule_update()
    assert w._shown_toolpaths() == []               # avbockad visas inte
    op.enabled = True
    op.depth = 3
    w.schedule_update()
    assert not w._dirty                             # tillbaka som när det genererades


def test_cancel_in_window_keeps_old_paths(win):
    w = win
    w.load_model_file(str(EX / "kupol.stl"))
    t, b = w.library.get("flat3175"), w.library.get("ball3175")
    w.project.operations = [Operation(ROUGH3D, t.id, depth=12),
                            Operation(FINISH3D, b.id, depth=12)]
    w.panel.set_operations(w.project.operations)
    w.schedule_update()
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    assert w.generate()
    assert w.gen_bar.isVisibleTo(w) and w.gen_cancel.isVisibleTo(w)
    QTimer.singleShot(300, w.cancel_generate)
    t0 = time.perf_counter()
    while w.generating and time.perf_counter() - t0 < 30:
        QApplication.processEvents()
        time.sleep(0.01)
    assert not w.generating and w._dirty and w.toolpaths == []
    assert not w.gen_bar.isVisibleTo(w)


def test_export_generates_first(win, tmp_path, monkeypatch):
    w = win
    w.load_drawing_file(str(EX / "hjarta.svg"))
    t = w.library.get("flat3175")
    w.project.operations.append(Operation(PROFILE, t.id, shape_ids=[0], depth=2))
    w.panel.set_operations(w.project.operations)
    w.schedule_update()
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    out = tmp_path / "hjarta.nc"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    files = w.export_gcode()
    assert files and out.exists() and not w._dirty
