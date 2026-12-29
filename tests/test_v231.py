"""POcam 2.3.1: lägg 3D-modellen på materialets botten."""
from pathlib import Path

import pytest

from cnccam.model3d import model_size, place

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
    yield w
    w.close()


def test_model_to_bottom_and_top(win):
    from cnccam.gui.dialogs import ModelDialog
    w = win
    assert w.load_model_file(str(EX / "kupol.stl"))
    p = w.project
    p.stock.thickness = max(p.stock.thickness, model_size(w.model)[2] + 7)
    d = ModelDialog(p, model_size(w.model), w)
    d.to_bottom()
    assert "botten" in d.info.text()
    d.apply()
    P = place(w.model, p.model_placement, p.stock)
    assert P[:, :, 2].min() == pytest.approx(-p.stock.thickness, abs=0.01)
    d = ModelDialog(p, model_size(w.model), w)
    d.top.setValue(0)
    assert "mm material blir kvar" in d.info.text()
    d.apply()
    P = place(w.model, p.model_placement, p.stock)
    assert P[:, :, 2].max() == pytest.approx(0, abs=0.01)


def test_buttons_visible_in_dialog(win):
    from PySide6.QtWidgets import QPushButton
    from cnccam.gui.dialogs import ModelDialog
    w = win
    assert w.load_model_file(str(EX / "kupol.stl"))
    d = ModelDialog(w.project, model_size(w.model), w)
    d.show()
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    b = [x for x in d.findChildren(QPushButton) if x.text() == "Lägg på botten"]
    assert b and b[0].isVisibleTo(d) and b[0].isEnabled()
    d.close()


def test_click_menu_model_to_bottom(win):
    w = win
    assert w.load_model_file(str(EX / "kupol.stl"))
    p = w.project
    p.stock.thickness = max(p.stock.thickness, model_size(w.model)[2] + 5)
    w._apply_model()
    w.model_to_bottom()
    assert w.placed_model[:, :, 2].min() == pytest.approx(-p.stock.thickness, abs=0.01)
    w.model_to_top()
    assert w.placed_model[:, :, 2].max() == pytest.approx(0, abs=0.01)
