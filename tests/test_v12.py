"""1.2: storlek i vänsterpanelen, hopfällbara sektioner, slimmare stil."""
import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication

from cnccam import library as lib
from cnccam.materials import BUILTIN_MATERIALS, MATERIALS


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    lib.load_materials()
    yield tmp_path
    MATERIALS.clear()
    MATERIALS.update(BUILTIN_MATERIALS)


def test_stock_size_in_panel_only_changes_project(home):
    from cnccam.gui.main_window import MainWindow
    w = MainWindow()
    p = w.panel
    st = w.project.stock
    assert (p.stock_w.value(), p.stock_h.value(), p.stock_t.value()) == \
        (st.width, st.height, st.thickness)
    before = repr(MATERIALS[w.project.material])
    p.stock_w.setValue(155)
    p.stock_t.setValue(12.5)
    p.stock_w.editingFinished.emit()
    assert (w.project.stock.width, w.project.stock.thickness) == (155, 12.5)
    # Materialbiblioteket rörs inte, och inget sparas till fil
    assert repr(MATERIALS[w.project.material]) == before
    assert not (home / ".cnccam" / "materials.json").exists()
    w.close()


def test_sections_collapse_and_remember(home):
    from cnccam.gui.main_window import MainWindow
    w = MainWindow()
    w.show()
    sec = w.panel.sec_add2d
    assert sec.is_open() and sec.body.isVisible()
    sec.set_open(False)
    QApplication.processEvents()
    assert not sec.body.isVisible()
    w.close()
    w2 = MainWindow()
    assert not w2.panel.sec_add2d.is_open()       # läget sparas
    w2.panel.sec_add2d.set_open(True)
    w2.close()


def test_settings_section_title_follows_operation(home):
    from cnccam.gui.main_window import MainWindow
    from cnccam.project import PROFILE
    w = MainWindow()
    w.open_path(str(__import__("pathlib").Path(__file__).resolve().parents[1] / "examples" / "skylt.dxf"))
    w.view2d.select_all()
    w.add_operation(PROFILE)
    w.panel.list.setCurrentRow(0)
    assert w.panel.sec_settings.title().startswith("Inställningar – ")
    w.close()


# ------------------------------------------------------------- 1.3: flytta
def _win_with_drawing():
    from pathlib import Path
    from cnccam.gui.main_window import MainWindow
    w = MainWindow()
    w.open_path(str(Path(__file__).resolve().parents[1] / "examples" / "skylt.dxf"))
    return w


def test_move_layout_and_keys(home):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    w = _win_with_drawing()
    x0, y0, x1, y1 = w.drawing.bounds()
    assert w.move_layout(10, -2)
    assert w.drawing.bounds()[:2] == pytest.approx((x0 + 10, y0 - 2))
    # Piltangenter i flyttläget: 1 mm, Skift 10 mm, Ctrl 0,1 mm
    w._toggle_move()
    assert w.view2d.move_mode
    w.view2d.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Right, Qt.NoModifier))
    w.view2d.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Up, Qt.ShiftModifier))
    w.view2d.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Left, Qt.ControlModifier))
    assert w.drawing.bounds()[:2] == pytest.approx((x0 + 10.9, y0 + 8))
    w._toggle_move()
    assert not w.view2d.move_mode
    w.close()


def test_drag_moves_everything(home):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    w = _win_with_drawing()
    w.show()
    QApplication.processEvents()
    v = w.view2d
    x0, y0, _, _ = w.drawing.bounds()
    v.set_move_mode(True)
    a, b = v.mapFromScene(20, 20), v.mapFromScene(40, 30)

    def ev(t, p, btn, btns):
        return QMouseEvent(t, QPointF(p), QPointF(v.viewport().mapToGlobal(p)), btn, btns, Qt.NoModifier)
    v.mousePressEvent(ev(QEvent.MouseButtonPress, a, Qt.LeftButton, Qt.LeftButton))
    v.mouseMoveEvent(ev(QEvent.MouseMove, b, Qt.NoButton, Qt.LeftButton))
    v.mouseReleaseEvent(ev(QEvent.MouseButtonRelease, b, Qt.LeftButton, Qt.NoButton))
    nx, ny, _, _ = w.drawing.bounds()
    assert nx - x0 == pytest.approx(20, abs=0.6) and ny - y0 == pytest.approx(10, abs=0.6)
    w.close()


def test_center_layout(home):
    w = _win_with_drawing()
    assert w.center_layout()
    x0, y0, x1, y1 = w.drawing.bounds()
    s = w.project.stock
    assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx((s.width / 2, s.height / 2))
    w.close()


def test_panel_never_wider_than_its_scroll_area(home):
    from cnccam.project import PROFILE
    w = _win_with_drawing()
    w.resize(1280, 800)
    w.show()
    w.view2d.select_all()
    w.add_operation(PROFILE)
    w.panel.list.setCurrentRow(0)
    QApplication.processEvents()
    assert w.panel.minimumSizeHint().width() <= w.panel_scroll.viewport().width()
    w.close()
