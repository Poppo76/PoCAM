"""POcam 2.3.3: nollpunkt mitt på valfri kant och förskjuten nollpunkt."""
import pytest

from cnccam.gcode import write_gcode
from cnccam.geometry import Drawing, Shape
from cnccam.project import (ORIGIN_XY_NAMES, Operation, Project, Stock, PROFILE, ON)
from cnccam.sender import center_zero_command, edge_zero_command
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def square(x0, y0, size):
    return Shape([(x0, y0), (x0 + size, y0), (x0 + size, y0 + size), (x0, y0 + size)], True)


@pytest.mark.parametrize("key,xy", [
    ("bl", (0, 0)), ("b", (50, 0)), ("br", (100, 0)),
    ("l", (0, 40)), ("c", (50, 40)), ("r", (100, 40)),
    ("tl", (0, 80)), ("t", (50, 80)), ("tr", (100, 80)),
])
def test_all_nine_points(key, xy):
    s = Stock(100, 80, 6, origin_xy=key)
    assert s.origin()[:2] == xy
    assert key in ORIGIN_XY_NAMES


def test_offset_moves_origin_and_text():
    s = Stock(100, 80, 6, origin_xy="tr", origin_dx=-10, origin_dy=-5, origin_z="bottom")
    assert s.origin() == (90, 75, -6)
    assert "förskjuten X-10 Y-5" in s.origin_text()
    assert "undersida" in s.origin_text()
    assert "förskjuten" not in Stock().origin_text()


def test_edge_origin_moves_gcode(lib):
    d = Drawing([square(10, 10, 20)])
    tool = lib.get("flat3175")
    p = Project(stock=Stock(40, 40, 6, origin_xy="b", origin_dy=2))
    tp = generate(Operation(PROFILE, tool.id, shape_ids=[0], depth=1, side=ON), tool, d, p)
    g = write_gcode([tp], p)
    assert "X-10 Y8" in g           # hörnet (10,10) relativt (20, 2)
    head = [ln for ln in g.splitlines() if ln.startswith("( Nollpunkt")]
    assert len(head) == 2 and all(len(ln) <= 80 for ln in head)
    assert "nedre [framre] kanten" in head[0] and "Z0" in head[1]


def test_project_roundtrip(tmp_path):
    p = Project(stock=Stock(70, 50, 6, origin_xy="l", origin_dx=3, origin_dy=-4))
    p.save(tmp_path / "p.json")
    q = Project.load(tmp_path / "p.json")
    assert (q.stock.origin_xy, q.stock.origin_dx, q.stock.origin_dy) == ("l", 3, -4)
    assert q.stock.origin() == p.stock.origin()


def test_edge_touch_off_for_edge_origins():
    # Nollpunkt mitt på vänstra kanten: nudda vänster kant sätter X = -radien
    s = Stock(100, 80, 6, origin_xy="l")
    assert edge_zero_command("X", "low", s, 3.0) == "G10L20P1X-1.5"
    # Y sätts mitt emellan kanterna: mitten blir Y0
    assert center_zero_command("Y", 10, 90, 50, s) == "G10L20P1Y0"
    s = Stock(100, 80, 6, origin_xy="t", origin_dx=5)
    assert edge_zero_command("Y", "high", s, 3.0) == "G10L20P1Y1.5"
    assert edge_zero_command("X", "low", s, 3.0) == "G10L20P1X-56.5"


def test_corner_edges_for_edges():
    pytest.importorskip("PySide6")
    try:
        from cnccam.gui.machine import corner_edges
    except ImportError as e:
        pytest.skip(str(e))
    assert corner_edges("l") == {"X": "low", "Y": None}
    assert corner_edges("t") == {"X": None, "Y": "high"}
    assert corner_edges("br") == {"X": "high", "Y": "low"}
    assert corner_edges("c") is None


def test_stock_dialog_picker(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    try:
        from PySide6.QtWidgets import QApplication
        from cnccam.gui.dialogs import StockDialog
    except ImportError as e:
        pytest.skip(str(e))
    QApplication.instance() or QApplication([])
    p = Project(stock=Stock(100, 80, 6, origin_xy="r"))
    dlg = StockDialog(p, section="material")
    assert dlg.oxy.currentData() == "r"
    dlg.oxy.buttons["t"].click()
    dlg.odx.setValue(4)
    dlg.ody.setValue(-2)
    dlg.apply()
    assert (p.stock.origin_xy, p.stock.origin_dx, p.stock.origin_dy) == ("t", 4, -2)
    assert p.stock.origin()[:2] == (54, 78)
