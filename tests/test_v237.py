"""2.3.7: chuckens (spännhylsmutterns) diameter och längd ställs in per verktyg.
Banornas avstånd till spännjärnen, simuleringens krockkontroll och bilden av
verktyget använder måtten."""
import pytest
from shapely.geometry import LineString, Point, box

from cnccam import clamps as clamps_mod
from cnccam.geometry import Drawing
from cnccam.project import POCKET, Operation, Project, Stock
from cnccam.simulation import HeightMap, build_steps
from cnccam.toolpath import FEED, RAPID, Move, Toolpath, generate
from cnccam.tools import FLAT, Tool, ToolLibrary, holder_radius

from test_v234 import min_clearance, rect


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def test_defaults_are_er11():
    t = Tool("x", FLAT, 3.175, shank=3.175)
    assert t.holder_dia() == 16.0 and t.holder_len() == 14.0
    assert holder_radius(t) == 8.0
    assert Tool("x", FLAT, 6, shank=8).holder_dia() == pytest.approx(22.4)   # bredare skaft
    t.holder_d, t.holder_length = 22.0, 30.0
    assert holder_radius(t) == 11.0 and t.holder_len() == 30.0


def test_tool_library_keeps_holder(tmp_path):
    lib = ToolLibrary(tmp_path / "tools.json")
    t = lib.get("flat3175")
    t.holder_d, t.holder_length = 25.0, 40.0
    lib.save()
    t2 = ToolLibrary(tmp_path / "tools.json").get("flat3175")
    assert (t2.holder_d, t2.holder_length) == (25.0, 40.0)


def test_wider_chuck_keeps_further_from_the_clamp(lib):
    c = {"x": -5, "y": 30, "w": 15, "h": 20, "z": 25}
    p = Project(stock=Stock(100, 80, 12))
    p.clamps, p.clamp_margin, p.clamp_z_margin = [dict(c)], 3.0, 3.0
    tool = lib.get("flat3175")
    d = Drawing([rect(5, 5, 90, 70)])
    op = Operation(POCKET, "flat3175", shape_ids=[0], depth=10, stepdown=2)
    near = min_clearance(generate(op, tool, d, p), c, -5)
    tool.holder_d = 30.0
    tp = generate(op, tool, d, p)
    assert clamps_mod.collisions(tp, p) == []
    far = min_clearance(tp, c, -5)
    assert far >= 15 + 3 - 2e-3 and far > near + 5
    assert clamps_mod.reach(tool, -6, c) == 15.0


def test_simulation_uses_chuck_diameter(lib):
    """Fräsen går 10 mm bredvid spännjärnet: ER11 (radie 8) klarar sig, en
    chuck med 30 mm diameter tar i."""
    c = {"x": -5, "y": 30, "w": 15, "h": 20, "z": 18}
    p = Project(stock=Stock(100, 80, 12))
    p.clamps = [dict(c)]
    tool = lib.get("flat3175")

    def run():
        tp = Toolpath(Operation(POCKET, "flat3175"), tool, 10000,
                      [Move(RAPID, 20, 10, 5), Move(FEED, 20, 10, -8, 100),
                       Move(FEED, 20, 70, -8, 400)])
        hm = HeightMap(p.stock)
        hm.clamps = clamps_mod.clamp_list(p)
        for s in build_steps([tp], 1000):
            hm.apply(s)
        return hm
    assert not run().clamp_hits
    tool.holder_d = 30.0
    hm = run()
    assert hm.clamp_hits and hm.clamp_hits[0].what.startswith("spännhylsan")


def test_tool_dialog_has_chuck_fields(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    try:
        from cnccam.gui.dialogs import ToolLibraryDialog
        from cnccam.gui.simview import tool_mesh
    except ImportError as e:
        pytest.skip(str(e))
    lib = ToolLibrary(tmp_path / "tools.json")
    dlg = ToolLibraryDialog(lib)
    dlg.list.setCurrentRow(0)
    assert dlg.holder_d.value() == 16.0 and dlg.holder_len.value() == 14.0
    dlg.holder_d.setValue(22)
    dlg.holder_len.setValue(35)
    t = dlg.current()
    assert (t.holder_d, t.holder_length) == (22, 35)
    assert (ToolLibrary(tmp_path / "tools.json").tools[0].holder_d) == 22    # sparat
    dlg.holder_d.setValue(2)                                     # smalare än skaftet
    assert "Chucken är smalare" in dlg.warn.text()
    dlg.holder_d.setValue(22)
    v = tool_mesh(t).vertexes()
    assert v[:, 2].max() == pytest.approx(t.stickout_len() + 35)
    assert abs(v[:, 0]).max() == pytest.approx(11, abs=0.01)


def test_english_catalog_has_the_new_texts():
    from cnccam import i18n
    try:
        i18n.load_catalog("en")
        assert i18n.tr("Chuckens diameter") == "Chuck diameter"
        assert i18n.tr("Chuckens längd") == "Chuck length"
    finally:
        i18n.load_catalog("sv")
