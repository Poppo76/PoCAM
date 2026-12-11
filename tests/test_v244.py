"""POcam 2.4.4: materialet får STL-modellens storlek när en STL läses in,
i stället för att bli kvar i en storlek från förut (det krymper också)."""
from pathlib import Path

import pytest

from cnccam.model3d import model_size, stock_for_model
from cnccam.project import Stock

EX = Path(__file__).resolve().parents[1] / "examples"


def test_stock_follows_model_both_ways():
    big = Stock(width=200, height=150, thickness=20)
    changed = stock_for_model(big, (40.2, 30, 7.3), margin=5)
    assert (big.width, big.height, big.thickness) == (51, 40, 7.5)
    assert len(changed) == 3
    small = Stock(width=40, height=30, thickness=3)
    stock_for_model(small, (60.2, 20, 7.3), margin=5)
    assert (small.width, small.height, small.thickness) == (71, 30, 7.5)
    # Redan rätt storlek: inget ändras
    assert stock_for_model(small, (60.2, 20, 7.3), margin=5) == []


@pytest.fixture
def win(monkeypatch):
    qt = pytest.importorskip("PySide6.QtWidgets")
    if qt.QApplication.instance() is None:
        pytest.skip("Qt saknas")
    from cnccam.gui import main_window
    monkeypatch.setattr(main_window.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)
    w = main_window.MainWindow()
    yield w
    w._dirty = False
    w.close()
    w.deleteLater()


def _expected(size):
    x, y, z = size
    import math
    return (math.ceil(x + 10 - 1e-9), math.ceil(y + 10 - 1e-9),
            max(0.5, math.ceil(z * 2 - 1e-9) / 2))


def test_loading_stl_sizes_stock_to_model(win):
    s = win.project.stock
    s.width, s.height, s.thickness = 300, 250, 40      # stort från förut
    assert win.load_model_file(str(EX / "kupol.stl"))
    assert (s.width, s.height, s.thickness) == pytest.approx(_expected(model_size(win.model)))
    # En ny, annan modell: materialet följer den, oavsett vad som var förut
    assert win.load_model_file(str(EX / "trappa.stl"))
    assert (s.width, s.height, s.thickness) == pytest.approx(_expected(model_size(win.model)))
    # Modellen ligger mitt på materialet med 5 mm runt om, toppen i ovansidan
    pm = win.placed_model
    assert pm[:, :, 0].min() >= 5 - 0.6 and pm[:, :, 1].min() >= 5 - 0.6
    assert pm[:, :, 2].max() == pytest.approx(0, abs=1e-6)


def test_fit_stock_to_stl_can_be_turned_off(win):
    """2.5.1: kryssrutan Anpassa storleken efter STL-modellen. Av = materialet
    behåller sin storlek (görs bara större om modellen inte ryms)."""
    assert win.panel.chk_fit_stl.isChecked()          # på som standard
    s = win.project.stock
    try:
        win.panel.chk_fit_stl.setChecked(False)
        assert not win.fit_stock_to_stl()
        s.width, s.height, s.thickness = 300, 250, 40
        assert win.load_model_file(str(EX / "kupol.stl"))
        assert (s.width, s.height, s.thickness) == (300, 250, 40)
        # För litet material görs ändå större, så att modellen ryms i 1:1
        s.width, s.height, s.thickness = 20, 20, 2
        assert win.load_model_file(str(EX / "kupol.stl"))
        assert (s.width, s.height, s.thickness) == (60, 60, 30)
        assert "gjordes större" in win.statusBar().currentMessage()
        # På igen: materialet följer modellen
        win.panel.chk_fit_stl.setChecked(True)
        s.width, s.height, s.thickness = 300, 250, 40
        assert win.load_model_file(str(EX / "kupol.stl"))
        assert (s.width, s.height, s.thickness) == (60, 60, 30)
    finally:
        win.set_fit_stock_to_stl(True)
