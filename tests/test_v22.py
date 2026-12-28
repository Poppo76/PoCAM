"""2.2: inget gammalt ligger kvar i vyerna.

* En ny fil (STL, ritning, bild) ersätter den gamla helt: gamla former,
  3D-bilden i ritningen, bearbetningar som hörde till filen och deras banor
  försvinner. Egna texter och figurer (och deras bearbetningar) är kvar.
* Nytt projekt, öppna projekt och kretskort börjar utan gamla banor,
  signaturer eller simulering. En beräkning som pågick kastas.
* Ritningsvyn glömmer halvfärdiga drag och förhandsvisningar när den byggs om.
* Uppdatera vy (Ctrl+F5) bygger om allt från projektet.
"""
from pathlib import Path

import pytest

from cnccam.project import Operation, POCKET, PROFILE, VCARVE, ROUGH3D

EX = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def win(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    try:
        from cnccam.gui import main_window
    except ImportError as e:
        pytest.skip(str(e))
    monkeypatch.setattr(main_window.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)
    w = main_window.MainWindow()
    w.ask_stl_unit = lambda name, size, guess: "mm"
    yield w
    w.close()


def _pocket_model(w):
    n_file, n_model, _ = w._segments
    op = Operation(POCKET, "flat3175", shape_ids=list(range(n_file, n_file + n_model)), depth=1)
    w.project.operations.append(op)
    w.panel.set_operations(w.project.operations)
    return op


def test_drawing_replaces_stl(win):
    w = win
    assert w.load_model_file(str(EX / "wroom.stl"))
    op = _pocket_model(w)
    w.recompute()
    assert w.toolpaths and w.view2d.item_counts()["model"] == 1
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    assert w.model is None and w.placed_model is None and w.model_shapes == []
    assert w.project.model_path == ""
    n = len(w.raw_drawing.shapes)
    assert w._segments == (n, 0, 0)
    c = w.view2d.item_counts()
    assert c["shapes"] == n and c["model"] == 0          # inga gamla former eller 3D-bild
    assert op not in w.project.operations
    assert w.toolpaths == [] and op.id not in w._gen_sigs
    assert w._shown_toolpaths() == []


def test_stl_replaces_drawing(win):
    w = win
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    w.project.operations.append(Operation(PROFILE, "flat3175", shape_ids=[0, 1], depth=2))
    w.panel.set_operations(w.project.operations)
    w.recompute()
    assert w.toolpaths
    assert w.load_model_file(str(EX / "kupol.stl"))
    assert w.raw_drawing is None and w.project.drawing_path == ""
    assert w._segments[0] == 0 and w._segments[1] > 0
    assert w.view2d.item_counts()["shapes"] == w._segments[1]
    assert w.project.operations == [] and w.toolpaths == []


def test_text_and_its_operation_survive_file_switch(win):
    w = win
    assert w.load_model_file(str(EX / "wroom.stl"))
    w.place_text({"text": "Hej", "font": "Sans Serif", "height": 8, "bold": False})
    n_file, n_model, n_text = w._segments
    text_op = Operation(VCARVE, "vbit60", shape_ids=list(range(n_file + n_model, sum(w._segments))))
    w.project.operations += [text_op, Operation(ROUGH3D, "flat3175", depth=3)]
    w.panel.set_operations(w.project.operations)
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    n = len(w.raw_drawing.shapes)
    assert w.project.operations == [text_op]
    assert text_op.shape_ids == list(range(n, n + n_text))   # pekar på textens nya former
    assert w.project.texts


def test_new_project_forgets_results(win):
    w = win
    assert w.load_model_file(str(EX / "wroom.stl"))
    _pocket_model(w)
    w.recompute()
    assert w.toolpaths
    w._confirm_discard = lambda: True
    w.new_project()
    assert w.toolpaths == [] and w._gen_sigs == {} and w._gen_layout is None
    c = w.view2d.item_counts()
    assert c["shapes"] == 0 and c["model"] == 0 and c["tabs"] == 0
    assert w.simview.dirty


def test_open_project_forgets_results(win, tmp_path):
    w = win
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    w.project_path = tmp_path / "tom.cncp"
    w.project.save(w.project_path)                 # sparat utan bearbetningar
    w.project.operations.append(Operation(PROFILE, "flat3175", shape_ids=[0], depth=1))
    w.panel.set_operations(w.project.operations)
    w.recompute()
    assert w.toolpaths
    assert w.load_project_file(str(tmp_path / "tom.cncp"))
    assert w.toolpaths == [] and w._gen_sigs == {}


def test_finished_job_after_reset_is_ignored(win):
    w = win
    w._job_discard = True
    w._gen_done(object())                          # gammalt resultat: rörs inte
    assert w.toolpaths == []


def test_view_forgets_half_finished_drags(win):
    w = win
    v = w.view2d
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    from PySide6.QtCore import QPointF
    v.draw_mode = "rect"
    v._draw_preview(QPointF(0, 0), QPointF(10, 10))
    v._sel_drag = (QPointF(0, 0), True)
    v._move_start = QPointF(1, 1)
    v.draw_mode = None
    w.refresh_all()
    assert v._draw_item is None and v._sel_drag is None and v._move_start is None
    assert v.item_counts()["shapes"] == len(w.drawing.shapes)


def test_refresh_view(win):
    w = win
    a = w.view_acts["refresh"]
    assert a.shortcut().toString() == "Ctrl+F5"
    assert "refresh" in w.rotate_buttons
    assert w.load_model_file(str(EX / "wroom.stl"))
    _pocket_model(w)
    w.recompute()
    before = w.view2d.item_counts()
    # Något gammalt som inte hör till projektet: banor för en borttagen bearbetning
    w.project.operations.clear()
    w.refresh_view()
    after = w.view2d.item_counts()
    assert w.toolpaths == [] and after["shapes"] == before["shapes"] and after["model"] == 1
    assert w.simview.dirty
    assert "uppdaterad" in w.statusBar().currentMessage()
    a.trigger()                                    # går att köra flera gånger
    assert w.view2d.item_counts() == after
