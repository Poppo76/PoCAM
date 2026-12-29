"""2.3.5: klampbibliotek. Klamptyper med bredd, djup och höjd; man väljer en typ,
klickar där den sitter, drar spännjärnen dit man vill och ändrar dem i listan."""
from pathlib import Path

import pytest

from cnccam import clamps as cl
from cnccam.project import Project, Stock

EX = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture(autouse=True)
def fresh_types(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    cl.load_clamp_types(tmp_path / "none.json")
    yield
    cl.load_clamp_types(tmp_path / "none.json")


def test_builtin_types_and_place():
    t = cl.CLAMP_TYPES["k3018"]
    c = cl.place_clamp(t, 10, 20)
    assert c == {"x": 10 - t.w / 2, "y": 20 - t.h / 2, "w": t.w, "h": t.h, "z": t.z,
                 "type": "k3018", "name": t.name}
    r = cl.place_clamp(t, 10, 20, rotated=True)
    assert (r["w"], r["h"]) == (t.h, t.w) and cl.is_rotated(r, t)
    assert cl.matches_type(c, t) and cl.matches_type(r, t)
    # Bara siffrorna används för banorna
    p = Project(stock=Stock(100, 80, 6))
    p.clamps = [c]
    assert cl.clamp_list(p) == [{k: c[k] for k in ("x", "y", "w", "h", "z")}]


def test_rotate_and_move_keep_the_centre():
    c = {"x": 0, "y": 0, "w": 30, "h": 10, "z": 12, "type": "k3018"}
    r = cl.rotate_clamp(c)
    assert r == {"x": 10, "y": -10, "w": 10, "h": 30, "z": 12, "type": "k3018"}
    assert cl.rotate_clamp(r) == c
    assert cl.move_clamp(c, 5.5, -2)["x"] == 5.5 and cl.move_clamp(c, 5.5, -2)["y"] == -2
    assert c["x"] == 0                                  # originalet ändras inte


def test_library_save_load_and_order(tmp_path):
    path = tmp_path / "clamps.json"
    types = dict(cl.CLAMP_TYPES)
    mine = cl.ClampType("min", "Min klammer", 40, 20, 18, "egen")
    changed = cl.ClampType("k3018", "3018-klammer", 32, 12, 14)
    types = {"min": mine, **types, "k3018": changed}
    cl.save_clamp_types(types, path)
    cl.load_clamp_types(tmp_path / "none.json")
    assert "min" not in cl.CLAMP_TYPES
    cl.load_clamp_types(path)
    assert cl.CLAMP_TYPES["min"] == mine
    assert cl.CLAMP_TYPES["k3018"].w == 32
    assert list(cl.CLAMP_TYPES)[0] == "min"             # användarens ordning
    # Trasig fil: bara de inbyggda
    path.write_text("{inte json", encoding="utf-8")
    cl.load_clamp_types(path)
    assert cl.CLAMP_TYPES == cl.BUILTIN_CLAMP_TYPES


def test_type_changes_follow_to_placed_clamps():
    old = dict(cl.CLAMP_TYPES)
    t = old["k3018"]
    clamps = [cl.place_clamp(t, 50, 50), cl.place_clamp(t, 0, 0, rotated=True),
              {**cl.place_clamp(t, 80, 0), "w": 99.0},          # ändrad för hand
              cl.make_clamp(0, 0, 10, 10)]                      # ritad, utan typ
    new = dict(old)
    new["k3018"] = cl.ClampType("k3018", "Större", 40, 20, 16)
    assert cl.apply_type_changes(clamps, old, new) == 2
    assert clamps[0] == {"x": 30, "y": 40, "w": 40, "h": 20, "z": 16, "type": "k3018",
                         "name": "Större"}
    assert (clamps[1]["w"], clamps[1]["h"]) == (20, 40)          # vridet förblir vridet
    assert clamps[1]["x"] + clamps[1]["w"] / 2 == pytest.approx(0)
    assert clamps[2]["w"] == 99.0 and clamps[3].get("type") is None
    # Typen tas bort: spännjärnen blir egna men står kvar
    del new["k3018"]
    assert cl.apply_type_changes(clamps, {"k3018": cl.ClampType("k3018", "Större", 40, 20, 16)},
                                 new) == 0
    assert "type" not in clamps[0] and clamps[0]["w"] == 40


def test_project_file_keeps_type_and_name(tmp_path):
    p = Project(stock=Stock(100, 80, 6))
    p.clamps = [cl.place_clamp(cl.CLAMP_TYPES["lang"], 20, 30, True)]
    f = tmp_path / "p.cncproj"
    p.save(f) if hasattr(p, "save") else None
    from cnccam.project import Project as P
    q = P.load(f) if hasattr(P, "load") else P.from_dict(p.to_dict())
    assert q.clamps == p.clamps and q.clamps[0]["name"] == "Långt spännjärn"


def test_clamp_name():
    assert cl.clamp_name(cl.place_clamp(cl.CLAMP_TYPES["lag"], 0, 0), 1) == \
        "Spännjärn 2 (Låg klammer / skruvhuvud)"
    assert cl.clamp_name({"x": 0, "y": 0, "w": 1, "h": 1}, 0) == "Spännjärn 1"


# ---------------------------------------------------------------------- fönstret

@pytest.fixture
def win(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    try:
        from cnccam.gui import main_window
    except ImportError as e:
        pytest.skip(str(e))
    monkeypatch.setattr(main_window.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)
    w = main_window.MainWindow()
    w.resize(1200, 800)
    w.show()
    yield w
    w.close()


def _scene_to_view(w, x, y):
    from PySide6.QtCore import QPointF
    return w.view2d.mapFromScene(QPointF(x, y))


def test_place_and_drag_clamp_with_the_mouse(win):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    w = win
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    w.view2d.fit()
    assert w.start_place_clamp("k3018")
    assert w.view2d.draw_mode == "place_clamp" and w.draw_buttons["clamp"].isChecked()
    vp = w.view2d.viewport()
    pos = _scene_to_view(w, 20, 20)
    QTest.mouseMove(vp, pos)
    assert w.view2d._place_item is not None                 # skuggan följer musen
    QTest.keyClick(w.view2d, Qt.Key_R)                      # vrid 90°
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, pos)
    assert len(w.project.clamps) == 1
    c = w.project.clamps[0]
    t = cl.CLAMP_TYPES["k3018"]
    assert (c["w"], c["h"], c["z"], c["type"]) == (t.h, t.w, t.z, "k3018")
    sx, sy = w.view2d.mapToScene(pos).x(), w.view2d.mapToScene(pos).y()
    assert c["x"] + c["w"] / 2 == pytest.approx(round(sx, 1), abs=0.06)
    assert c["y"] + c["h"] / 2 == pytest.approx(round(sy, 1), abs=0.06)
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, _scene_to_view(w, 80, 20))
    assert len(w.project.clamps) == 2                        # flera klick: flera spännjärn
    QTest.keyClick(w.view2d, Qt.Key_Escape)
    assert w.view2d.draw_mode is None and w.view2d._place_item is None
    assert w.view2d.item_counts()["clamps"] == 2

    # Dra spännjärn 1 med musen
    before = dict(w.project.clamps[0])
    a = _scene_to_view(w, before["x"] + before["w"] / 2, before["y"] + before["h"] / 2)
    b = a + QPoint(60, -40)
    QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, a)
    QTest.mouseMove(vp, a + QPoint(30, -20))
    QTest.mouseMove(vp, b)
    QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, b)
    after = w.project.clamps[0]
    d = w.view2d.mapToScene(b) - w.view2d.mapToScene(a)
    assert after["x"] - before["x"] == pytest.approx(d.x(), abs=0.11)
    assert after["y"] - before["y"] == pytest.approx(d.y(), abs=0.11)
    assert after["x"] > before["x"] and after["y"] > before["y"]   # Y uppåt i ritningen
    assert (after["w"], after["h"], after["type"]) == (before["w"], before["h"], "k3018")
    assert w.view2d.active_clamp == 0 and w.view2d.clamp_items[0].active
    assert w.view2d.item_counts()["clamps"] == 2

    # R vrider det markerade, Delete tar bort det
    QTest.keyClick(w.view2d, Qt.Key_R)
    assert (w.project.clamps[0]["w"], w.project.clamps[0]["h"]) == (t.w, t.h)
    QTest.keyClick(w.view2d, Qt.Key_Delete)
    assert len(w.project.clamps) == 1 and w.view2d.item_counts()["clamps"] == 1


def test_toolbar_menu_lists_the_clamp_types(win):
    from cnccam.gui.main_window import QMenu
    w = win
    m = QMenu()
    w._fill_clamp_menu(m)
    texts = [a.text() for a in m.actions()]
    for t in cl.CLAMP_TYPES.values():
        assert cl.type_label(t) in texts
    assert "Klampbibliotek …" in texts and "Spännjärnlista …" in texts
    a = next(a for a in m.actions() if a.text() == cl.type_label(cl.CLAMP_TYPES["lang"]))
    a.trigger()
    assert w._place_type == "lang" and w.view2d.draw_mode == "place_clamp"
    w.set_draw_mode(None)


def test_clamp_list_types_rotate_duplicate(win, monkeypatch):
    from cnccam.gui import clampdialog
    w = win
    t = cl.CLAMP_TYPES["k3018"]
    w.project.clamps = [cl.place_clamp(t, 50, 50), {"x": 1, "y": 2, "w": 10, "h": 5, "z": 8}]

    def fake_exec(self):
        assert self._combo(0).currentData() == "k3018"
        assert self._combo(1).currentData() == ""            # eget mått
        # Byt typ på rad 2: typens mått med samma mitt
        self._combo(1).setCurrentIndex(self._combo(1).findData("lang"))
        # Ändra höjden på rad 1 för hand: blir eget mått
        self._spin(0, "z").setValue(20)
        assert self._combo(0).currentData() == ""
        self.table.selectRow(1)
        self._rotate_selected()
        self._duplicate_selected()
        self.new_type.setCurrentIndex(self.new_type.findData("lag"))
        self.add_of_type()
        return True
    monkeypatch.setattr(clampdialog.ClampDialog, "exec", fake_exec)
    assert w.edit_clamps()
    c = w.project.clamps
    assert len(c) == 4
    assert c[0]["z"] == 20 and "type" not in c[0] and c[0]["name"] == t.name
    lang = cl.CLAMP_TYPES["lang"]
    assert c[1]["type"] == "lang" and (c[1]["w"], c[1]["h"]) == (lang.h, lang.w)
    assert c[1]["x"] + c[1]["w"] / 2 == pytest.approx(6) and c[1]["y"] + c[1]["h"] / 2 == \
        pytest.approx(4.5)
    assert c[2]["x"] == pytest.approx(c[1]["x"] + 10) and c[2]["type"] == "lang"
    assert c[3]["type"] == "lag"
    assert w.view2d.item_counts()["clamps"] == 4


def test_clamp_library_dialog_updates_placed_clamps(win, monkeypatch, tmp_path):
    from cnccam.gui import librarydialogs
    w = win
    w.project.clamps = [cl.place_clamp(cl.CLAMP_TYPES["k3018"], 50, 50)]

    def fake_exec(self):
        self._fill("k3018")
        self.widgets["w"][0].setValue(44)
        self.widgets["z"][0].setValue(20)
        self.new_item()
        self.widgets["name"][0].setText("Min klammer")
        self.widgets["name"][0].textEdited.emit("Min klammer")
        self.save_and_close()
        return True
    monkeypatch.setattr(librarydialogs.ClampLibraryDialog, "exec", fake_exec)
    assert w.edit_clamp_library()
    c = w.project.clamps[0]
    assert (c["w"], c["z"]) == (44, 20) and c["x"] + c["w"] / 2 == pytest.approx(50)
    assert any(t.name == "Min klammer" for t in cl.CLAMP_TYPES.values())
    assert (tmp_path / ".cnccam" / "clamps.json").exists()
    cl.load_clamp_types()
    assert cl.CLAMP_TYPES["k3018"].w == 44


def test_english_catalog_has_the_new_texts():
    from cnccam import i18n
    try:
        i18n.load_catalog("en")
        assert i18n.tr("Klampbibliotek") == "Clamp library"
        assert i18n.tr("Klamptyp") == "Clamp type"
        assert i18n.tr("Placera spännjärn") == "Place clamp"
        assert i18n.tr("Spännjärn 3 vridet 90°.") == "Clamp 3 rotated 90°."
    finally:
        i18n.load_catalog("sv")


# ---------------------------------------------------------------------- 2.3.6

def _hover(vp, p):
    """Musen till p (första förflyttningen in i ett nytt fönster når inte fram)."""
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    QTest.mouseMove(vp, p + QPoint(1, 1))
    QTest.mouseMove(vp, p)


def _drag(vp, a, b):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, a)
    QTest.mouseMove(vp, a + (b - a) / 2)
    QTest.mouseMove(vp, b)
    QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, b)


def test_grab_a_placed_clamp_while_still_placing(win):
    """Direkt efter placeringen (fortfarande i placeringsläget) tar ett drag på
    spännjärnet tag i det och flyttar det, i stället för att lägga ett nytt."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    w = win
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    w.view2d.fit()
    w.start_place_clamp("lang")
    vp = w.view2d.viewport()
    a = _scene_to_view(w, 30, 40)
    QTest.mouseMove(vp, a)
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, a)
    assert len(w.project.clamps) == 1
    before = dict(w.project.clamps[0])
    QTest.mouseMove(vp, a + QPoint(1, 0))
    assert vp.cursor().shape() == Qt.OpenHandCursor        # handen: här tar man tag
    assert not w.view2d._place_item.isVisible()
    _drag(vp, a, a + QPoint(50, 30))
    assert len(w.project.clamps) == 1                       # inget nytt spännjärn
    after = w.project.clamps[0]
    assert after["x"] > before["x"] and after["y"] < before["y"]
    assert (after["w"], after["h"], after["type"]) == (before["w"], before["h"], "lang")
    assert w.view2d.draw_mode == "place_clamp"              # fortfarande placeringsläget
    # Klick utanför: ett nytt spännjärn
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, _scene_to_view(w, 80, 60))
    assert len(w.project.clamps) == 2
    w.set_draw_mode(None)


def test_drag_edges_and_corners_to_resize(win):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    w = win
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    w.view2d.fit()
    w._place_type = "k3018"
    w.place_clamp_at(50, 40)                                # 30 × 12, x 35..65, y 34..46
    w.view2d.set_active_clamp(-1)
    vp = w.view2d.viewport()
    c = dict(w.project.clamps[0])
    # Högerkanten
    a = _scene_to_view(w, c["x"] + c["w"], c["y"] + c["h"] / 2)
    _hover(vp, a)
    assert vp.cursor().shape() == Qt.SizeHorCursor
    b = a + QPoint(40, 0)
    _drag(vp, a, b)
    n = w.project.clamps[0]
    dx = (w.view2d.mapToScene(b) - w.view2d.mapToScene(a)).x()
    assert n["x"] == c["x"] and n["w"] == pytest.approx(c["w"] + dx, abs=0.15)
    assert (n["y"], n["h"]) == (c["y"], c["h"])
    assert "type" not in n and n["name"] == cl.CLAMP_TYPES["k3018"].name   # eget mått
    assert w.view2d.clamp_items[0].active and len(w.view2d.clamp_items[0]._handles) == 8
    # Nedre vänstra hörnet: x och y flyttas, storleken växer
    c = dict(n)
    a = _scene_to_view(w, c["x"], c["y"])
    _hover(vp, a)
    assert vp.cursor().shape() in (Qt.SizeBDiagCursor, Qt.SizeFDiagCursor)
    _drag(vp, a, a + QPoint(-20, 20))                        # åt vänster och nedåt
    n = w.project.clamps[0]
    assert n["x"] < c["x"] and n["y"] < c["y"]
    assert n["x"] + n["w"] == pytest.approx(c["x"] + c["w"])
    assert n["y"] + n["h"] == pytest.approx(c["y"] + c["h"])
    # Mindre än 1 mm går inte
    c = dict(n)
    a = _scene_to_view(w, c["x"] + c["w"], c["y"] + c["h"] / 2)
    _drag(vp, a, _scene_to_view(w, c["x"] - 50, c["y"] + c["h"] / 2))
    assert w.project.clamps[0]["w"] == pytest.approx(1.0)
    # Mitt i: flyttas (storleken är kvar)
    c = dict(w.project.clamps[0])
    w.resize_clamp(0, c["x"], c["y"], 30, 20)
    c = dict(w.project.clamps[0])
    a = _scene_to_view(w, c["x"] + 15, c["y"] + 10)
    _drag(vp, a, a + QPoint(0, -30))
    n = w.project.clamps[0]
    assert (n["w"], n["h"], n["x"]) == (30, 20, c["x"]) and n["y"] > c["y"]
