"""1.4: sidsteg i procent eller mm."""
import numpy as np
import pytest

from cnccam.geometry import Drawing, Shape
from cnccam.project import Operation, Project, POCKET, FINISH3D, ISOLATE
from cnccam.tools import ToolLibrary, Tool
from cnccam.toolpath import generate, stepover_reference, isolation_width, RAPID

EX = __import__("pathlib").Path(__file__).parent.parent / "examples"


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def _square(size):
    pts = np.array([(0, 0), (size, 0), (size, size), (0, size), (0, 0)], float)
    return Shape(pts, True)


def _cut_length(tp):
    pts = [(m.x, m.y) for m in tp.moves if m.kind != RAPID]
    return float(np.sum(np.hypot(*np.diff(np.array(pts), axis=0).T)))


def test_mm_wins_over_percent_and_tool(lib):
    t = lib.get("flat3175")
    op = Operation(POCKET, t.id, stepover=0.4)
    assert op.stepover_distance(t, t.diameter) == pytest.approx(0.4 * 3.175)
    op.stepover_mm = 0.3
    assert op.stepover_distance(t, t.diameter) == pytest.approx(0.3)
    # Utan värde i bearbetningen gäller verktygets (procent eller mm)
    op2 = Operation(POCKET, t.id)
    assert op2.stepover_distance(t, t.diameter) == pytest.approx(t.stepover * t.diameter)
    t.stepover_mm = 0.25
    assert op2.stepover_distance(t, t.diameter) == pytest.approx(0.25)


def test_positional_tool_fields_unchanged(lib):
    # Nya fältet får inte flytta på vinkel och spets för V-fräsar
    v = lib.get("vbit30")
    assert v.angle == 30 and v.tip == pytest.approx(0.1) and v.stepover_mm is None


def test_pocket_uses_mm_stepover(lib):
    t = lib.get("flat3175")
    d = Drawing([_square(30)])
    pct = generate(Operation(POCKET, t.id, shape_ids=[0], depth=1, stepdown=1, stepover=0.4),
                   t, d, Project())
    small = generate(Operation(POCKET, t.id, shape_ids=[0], depth=1, stepdown=1, stepover=0.4,
                               stepover_mm=0.4), t, d, Project())
    # 0.4 mm i stället för 1.27 mm: ungefär tre gånger så lång bana
    assert _cut_length(small) > 2.5 * _cut_length(pct)


def test_reference_diameter(lib):
    v = lib.get("vbit30")
    assert stepover_reference(Operation(POCKET, v.id), v) == pytest.approx(v.tip)
    assert stepover_reference(Operation(FINISH3D, v.id), v) == pytest.approx(v.diameter)
    iso = Operation(ISOLATE, v.id, depth=0.1)
    assert stepover_reference(iso, v) == pytest.approx(isolation_width(v, 0.1))


def test_project_and_library_save_mm(tmp_path, lib):
    p = Project()
    p.operations.append(Operation(POCKET, "flat3175", stepover=0.1, stepover_mm=0.3175))
    p.save(tmp_path / "a.cncproj")
    q = Project.load(tmp_path / "a.cncproj")
    assert q.operations[0].stepover_mm == pytest.approx(0.3175)
    lib.get("ball3175").stepover_mm = 0.2
    lib.save()
    lib2 = ToolLibrary(tmp_path / "tools.json")
    assert lib2.get("ball3175").stepover_mm == pytest.approx(0.2)
    # Äldre projekt utan fältet: procent som förut
    assert Operation.from_dict({"kind": POCKET, "tool_id": "x", "stepover": 0.4}).stepover_mm is None


# ---------------------------------------------------------------- gränssnitt

@pytest.fixture
def app():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_stepover_edit_switches_unit(app):
    from cnccam.gui.widgets import StepoverEdit
    w = StepoverEdit(40)
    w.set_reference(3.175)
    got = []
    w.valueChanged.connect(lambda: got.append(1))
    assert w.mm() is None and w.fraction() == pytest.approx(0.4)
    # Byt till mm: samma sidsteg, nu i mm
    w.unit.setCurrentIndex(1)
    assert w.mm() == pytest.approx(1.27, abs=1e-3) and got
    w.spin.setValue(0.1)
    assert w.fraction() == pytest.approx(0.1 / 3.175)
    assert "%" in w.hint.text()
    # Tillbaka till procent
    w.unit.setCurrentIndex(0)
    assert w.spin.value() == pytest.approx(3.1)
    # Under 5 % går bra nu, och halva procent
    w.spin.setValue(2.5)
    assert w.fraction() == pytest.approx(0.025)
    assert "mm" in w.hint.text()


def test_panel_keeps_mm_when_tool_changes(app, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    from cnccam.gui.main_window import MainWindow
    w = MainWindow()
    try:
        assert w.load_drawing_file(str(EX / "skylt.dxf"))
        op = w.add_operation(POCKET)
        assert op is not None
        p = w.panel
        p.advanced = True
        p._show(op)
        p.stepover.unit.setCurrentIndex(1)
        p.stepover.spin.setValue(0.5)
        assert op.stepover_mm == pytest.approx(0.5)
        t = w.library.get(op.tool_id) if hasattr(w, "library") else p.lib.get(op.tool_id)
        assert op.stepover == pytest.approx(0.5 / t.cutting_diameter())
        # Annat verktyg: sidsteget räknas om men stannar i mm
        other = next(x for x in p.lib.tools if x.type != "vbit" and x.id != op.tool_id)
        p.tool.setCurrentIndex(p.tool.findData(other.id))
        assert op.tool_id == other.id
        assert op.stepover_mm is not None and p.stepover.is_mm()
        # Tillbaka till procent
        p.stepover.unit.setCurrentIndex(0)
        assert op.stepover_mm is None
    finally:
        w.close()
