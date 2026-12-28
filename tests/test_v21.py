"""2.1: rensa den inlästa filen, och STL alltid i 1:1.

* "Rensa fil" tar bort STL/ritning/bild men behåller material, maskin, verktyg
  och egna texter. Bearbetningar som bara hörde till filen tas bort.
* En STL hamnar i 1:1 direkt: ingen skalning, inget tillplattat djup.
  Materialet görs större (aldrig mindre) så att modellen ryms.
* STL har ingen enhet: en misstänkt liten modell ger en fråga (tum, meter …),
  och enheten kan bytas efteråt. Modellen räknas om lika mycket åt alla håll.
"""
from pathlib import Path

import numpy as np
import pytest
import trimesh

from cnccam.model3d import (ModelPlacement, guess_unit, load_stl, machine_warnings,
                            model_size, stock_for_model, unit_factor)
from cnccam.project import Operation, Project, Stock, PROFILE, ROUGH3D, FINISH3D, VCARVE

EX = Path(__file__).resolve().parents[1] / "examples"


def _box_stl(path, x, y, z):
    m = trimesh.creation.box(extents=(x, y, z))
    m.apply_translation((x / 2, y / 2, z / 2))
    m.export(path)
    return path


# ------------------------------------------------------------------ utan fönster

def test_units_scale_uniformly(tmp_path):
    fn = _box_stl(tmp_path / "tum.stl", 2.0, 1.0, 0.5)
    mm = load_stl(fn)
    inch = load_stl(fn, unit="inch")
    assert model_size(mm) == pytest.approx((2.0, 1.0, 0.5))
    assert model_size(inch) == pytest.approx((50.8, 25.4, 12.7))
    assert unit_factor("m") == 1000 and unit_factor(None) == 1 and unit_factor("okänd") == 1


def test_guess_unit():
    assert guess_unit((50, 30, 10)) is None          # vanlig mm-modell
    assert guess_unit((3.5, 2, 1)) is None           # liten men rimlig
    assert guess_unit((2.5, 1.0, 0.4)) == "inch"
    assert guess_unit((0.12, 0.08, 0.02)) == "m"
    assert guess_unit((0, 0, 0)) is None


def test_stock_grows_never_shrinks():
    s = Stock(width=40, height=30, thickness=3)
    changed = stock_for_model(s, (60.2, 20, 7.3), margin=5, grow_only=True)
    assert s.width == 71 and s.height == 30 and s.thickness == 7.5
    assert len(changed) == 2
    big = Stock(width=200, height=150, thickness=20)
    assert stock_for_model(big, (10, 10, 5), grow_only=True) == []
    assert (big.width, big.height, big.thickness) == (200, 150, 20)


def test_machine_warnings():
    p = Project()
    m = p.machine
    assert machine_warnings((50, 50, 10), m) == []
    w = machine_warnings((m.work_x + 1, 50, m.work_z + 1), m)
    assert len(w) == 2


def test_unit_saved_in_project(tmp_path):
    p = Project()
    p.model_placement.unit = "inch"
    p.save(tmp_path / "a.cncp")
    assert Project.load(tmp_path / "a.cncp").model_placement.unit == "inch"
    assert ModelPlacement().unit == "mm"                 # äldre projekt: mm


# ------------------------------------------------------------------ fönstret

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
    yield w
    w.close()


def test_stl_loads_true_scale_and_stock_grows(win):
    w = win
    s = w.project.stock
    s.width, s.height, s.thickness = 20, 20, 2       # alldeles för litet
    pl = w.project.model_placement
    pl.scale, pl.depth = 0.37, 3.0                   # rester från en tidigare modell
    assert w.load_model_file(str(EX / "kupol.stl"))
    raw = model_size(load_stl(EX / "kupol.stl"))
    assert pl.scale == 1.0 and pl.depth == 0.0 and pl.is_true_scale()
    assert model_size(w.placed_model) == pytest.approx(raw, abs=1e-6)   # inte tillplattad
    assert s.width >= raw[0] and s.height >= raw[1] and s.thickness >= raw[2]
    assert w.scale_status()[0].startswith("✓ 1:1")
    assert "Materialet anpassades efter modellen" in w.statusBar().currentMessage()


def test_big_stock_follows_model(win):
    # Sedan 2.4.4 får materialet modellens storlek även när det var större förut
    w = win
    s = w.project.stock
    s.width, s.height, s.thickness = 250, 160, 40
    assert w.load_model_file(str(EX / "kupol.stl"))
    assert (s.width, s.height, s.thickness) == (60, 60, 30)
    assert w.project.model_placement.is_true_scale()


def test_inch_stl_asks_and_can_change_unit(win, tmp_path):
    w = win
    fn = _box_stl(tmp_path / "liten.stl", 2.0, 1.0, 0.5)
    asked = []
    w.ask_stl_unit = lambda name, size, guess: asked.append(guess) or guess
    assert w.load_model_file(str(fn))
    assert asked == ["inch"]
    pl = w.project.model_placement
    assert pl.unit == "inch" and pl.is_true_scale()
    assert model_size(w.placed_model) == pytest.approx((50.8, 25.4, 12.7))
    assert w.project.stock.thickness >= 12.7
    # Sparat och öppnat igen: fortfarande i tum
    w.project_path = tmp_path / "p.cncp"
    w.project.save(w.project_path)
    assert w.load_project_file(str(w.project_path))
    assert model_size(w.model) == pytest.approx((50.8, 25.4, 12.7))
    # Byt tillbaka till mm
    assert w.set_model_unit("mm")
    assert model_size(w.placed_model) == pytest.approx((2.0, 1.0, 0.5))
    assert w.project.model_placement.unit == "mm"


def test_mm_stl_does_not_ask(win):
    w = win
    w.ask_stl_unit = lambda *a: pytest.fail("ska inte fråga för en vanlig mm-modell")
    assert w.load_model_file(str(EX / "trappa.stl"))
    assert w.project.model_placement.unit == "mm"


def test_clear_loaded_stl_keeps_project(win):
    w = win
    w.project.material = "plastic" if w.project.material != "plastic" else "plywood"
    mat = w.project.material
    assert w.load_model_file(str(EX / "trappa.stl"))
    w.place_text({"text": "Hej", "font": "Sans Serif", "height": 8, "bold": False})
    stock = (w.project.stock.width, w.project.stock.height, w.project.stock.thickness)
    n_file, n_model, n_text = w._segments
    assert n_model and n_text
    text_ids = list(range(n_file + n_model, n_file + n_model + n_text))
    model_ids = list(range(n_file, n_file + n_model))
    ops = [Operation(ROUGH3D, "flat3175", depth=5), Operation(FINISH3D, "ball3175", depth=5),
           Operation(PROFILE, "flat3175", shape_ids=model_ids[:1]),
           Operation(VCARVE, "vbit60", shape_ids=text_ids)]
    w.project.operations.extend(ops)
    w.panel.set_operations(w.project.operations)
    assert w.clear_loaded_file()
    assert w.model is None and w.placed_model is None and w.project.model_path == ""
    assert w.project.model_placement == ModelPlacement()
    # Bara textens bearbetning är kvar, och pekar på textens (nya) former
    assert [op.kind for op in w.project.operations] == [VCARVE]
    assert w.project.operations[0].shape_ids == list(range(n_text))
    assert len(w.drawing.shapes) == n_text
    assert (w.project.stock.width, w.project.stock.height, w.project.stock.thickness) == stock
    assert w.project.material == mat
    assert w.project.texts
    assert "Tog bort trappa.stl" in w.statusBar().currentMessage()
    # En ny fil kan läsas in direkt efteråt
    assert w.load_model_file(str(EX / "kupol.stl"))
    assert w.project.model_placement.is_true_scale()


def test_clear_drawing_and_nothing_loaded(win):
    w = win
    assert not w.clear_loaded_file()                 # inget att ta bort
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    w.project.operations.append(Operation(PROFILE, "flat3175", shape_ids=[0, 1]))
    assert w.clear_loaded_file()
    assert w.raw_drawing is None and w.drawing is None
    assert w.project.drawing_path == "" and w.project.operations == []


def test_clear_action_in_toolbar_and_menu(win):
    w = win
    a = w.acts["clearfile"]
    assert a.shortcut().toString() == "Ctrl+W"
    arkiv = w.menuBar().actions()[0].menu()
    assert a in arkiv.actions()


def test_wizard_keeps_true_scale_with_thin_stock(win):
    from cnccam.gui.wizard import GuideDialog
    w = win
    g = GuideDialog(w)
    g._load(str(EX / "kupol.stl"))
    x, y, z = model_size(w.model)
    assert g.thick.value() >= z                       # guiden föreslår material som ryms
    g.thick.setValue(2.0)                             # men användaren har tunnare
    g._apply_material()
    g._prepare_quality()
    assert g.m_width.value() == pytest.approx(round(x, 2))
    assert g.m_depth.value() == pytest.approx(round(z, 2))   # inte tillplattad till 2 mm
    assert "⚠" in g.m_info.text()
    g._prepare_tools()
    g._build()
    pl = w.project.model_placement
    assert pl.scale == 1.0 and pl.depth == 0.0
    g.close()


def test_model_dialog_unit_and_true_scale(win):
    from cnccam.gui.dialogs import ModelDialog
    w = win
    assert w.load_model_file(str(EX / "kupol.stl"))
    pl = w.project.model_placement
    d = ModelDialog(w.project, model_size(w.model), w)
    d.scale.setValue(50)
    d.depth.setValue(2)
    d.true_scale()
    assert d.scale.value() == 100 and d.depth.value() == 0
    w.project.stock.width = w.project.stock.height = 10
    d.fit()
    assert d.depth.value() == 0                      # passa in plattar inte till
    d.unit.setCurrentIndex(d.unit.findData("cm"))
    assert d.chosen_unit() == "cm"
    assert "⚠" in d.info.text() or "1:1" not in d.info.text()
    d.close()
    assert pl.unit == "mm"
