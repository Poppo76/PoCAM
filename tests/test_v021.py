"""v0.21: vrida allt i ritningsfönstret (ritning, bilder, texter, 3D-modell)."""
import numpy as np
import pytest

from cnccam.geometry import Drawing, Shape, rotate_point, rotate_shapes
from cnccam.project import Project

EX = __import__("pathlib").Path(__file__).parent.parent / "examples"


def test_rotate_point_and_shapes_exact_quarter_turn():
    assert rotate_point(2, 0, 90, 0, 0) == (0, 2)
    sq = Shape(np.array([(0, 0), (4, 0), (4, 2), (0, 2)]), True)
    c = Shape(np.array([(3, 1), (3.5, 1)]), False, circle=(3, 1, 0.5))
    rotate_shapes([sq, c], 90, 2, 1)
    x0, y0, x1, y1 = sq.bounds()
    assert (x0, y0, x1, y1) == pytest.approx((1, -1, 3, 3))
    assert c.circle == pytest.approx((2, 2, 0.5))


def test_drawing_rotate_keeps_center():
    d = Drawing([Shape(np.array([(0, 0), (10, 0), (10, 4), (0, 4)]), True)])
    d.rotate(-90)
    assert d.bounds() == pytest.approx((3, -3, 7, 7))


def test_project_saves_rotation(tmp_path):
    p = Project()
    p.drawing_rotation = 30.0
    p.texts = [{"text": "A", "x": 1, "y": 2, "angle": 90}]
    f = tmp_path / "p.cncp"
    p.save(f)
    q = Project.load(f)
    assert q.drawing_rotation == 30.0 and q.texts[0]["angle"] == 90


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    from cnccam.gui.main_window import MainWindow
    w = MainWindow()
    yield w
    w.close()


def test_rotate_layout_gui(win, tmp_path):
    w = win
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    w.place_text({"text": "Hej", "font": "Sans Serif", "height": 8, "bold": False})
    n = len(w.drawing.shapes)
    b0 = w.drawing.bounds()
    hole0 = next(s.circle for s in w.drawing.shapes if s.circle)
    assert w.rotate_layout(90)
    b1 = w.drawing.bounds()
    # Bredd och höjd byter plats, inget hamnar utanför materialet
    assert b1[2] - b1[0] == pytest.approx(b0[3] - b0[1], abs=1e-3)
    assert b1[3] - b1[1] == pytest.approx(b0[2] - b0[0], abs=1e-3)
    s = w.project.stock
    assert b1[0] >= -1e-6 and b1[1] >= -1e-6 and b1[2] <= s.width + 1e-6 \
        and b1[3] <= s.height + 1e-6
    assert len(w.drawing.shapes) == n
    assert w.project.drawing_rotation == 90
    assert w.project.texts[0]["angle"] == 90
    # Fyra kvartsvarv: tillbaka där det började (om inget behövde flyttas in)
    for _ in range(3):
        w.rotate_layout(90)
    hole1 = next(s.circle for s in w.drawing.shapes if s.circle)
    assert w.project.drawing_rotation == 0
    assert hole1[2] == pytest.approx(hole0[2])
    # Sparas och läses in vriden
    w.rotate_layout(-90)
    bounds = w.drawing.bounds()
    f = tmp_path / "v.cncp"
    w.project_path = f
    w.save_project()
    w.load_project_file(str(f))
    assert w.drawing.bounds() == pytest.approx(bounds, abs=1e-3)


def test_rotate_grows_stock_when_needed(win):
    w = win
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    s = w.project.stock
    x0, y0, x1, y1 = w.drawing.bounds()
    s.width, s.height = x1 - x0 + 10, y1 - y0 + 10      # tätt runt en avlång skylt
    w.refresh_all()
    w.rotate_layout(90)
    x0, y0, x1, y1 = w.drawing.bounds()
    assert x0 >= -1e-6 and y0 >= -1e-6 and x1 <= s.width + 1e-6 and y1 <= s.height + 1e-6
    assert "rotatebar" == w.rotate_bar.objectName()


# ------------------------------------------------- v0.21.1: panel och simulering

def test_playback_downsample_does_not_exaggerate_thin_grooves():
    from cnccam.gui.simview import _block_mean
    z = np.zeros((12, 12), np.float32)
    z[:, 5] = -0.1                       # ett smalt spår, en ruta brett
    small = _block_mean(z, 3)
    assert small.shape == (4, 4)
    # Med det djupaste värdet per ruta såg en tredjedel av ytan bortfräst ut
    assert small.min() == pytest.approx(-0.1 / 3)
    assert (small == 0).sum() == 12


def test_stock_dialog_scrolls_instead_of_squeezing(win):
    from PySide6.QtWidgets import QScrollArea
    from cnccam.gui.dialogs import StockDialog
    d = StockDialog(win.project, None, win)
    assert isinstance(d.scroll, QScrollArea)
    d.resize(900, 450)                   # liten skärm
    d.show()
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    assert d.wz.height() >= d.wz.sizeHint().height() - 1   # raderna trycks inte ihop
    assert d.scroll.verticalScrollBar().maximum() > 0        # det går att rulla
    d.close()


# ------------------------------------------- v0.21.2: gamla banor efter vridning

def _path_elements(w):
    return [it.path().elementCount() for it in w.view2d.path_items]


def test_old_toolpaths_hidden_after_rotate_and_faded_after_edit(win):
    from cnccam.project import PROFILE
    w = win
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    op = w.add_operation(PROFILE)
    assert op is not None
    w.generate(wait=True)
    assert len(w.view2d.path_items) == 2 and max(_path_elements(w)) > 0   # matning + snabb
    # Ändrat djup: banan ritas svagt (3 lager: gammal, matning, snabb) men finns kvar
    op.depth = 2.0
    w.schedule_update()
    assert op.id in w.panel.stale
    assert len(w.view2d.path_items) == 3 and _path_elements(w)[0] > 0
    w.generate(wait=True)
    assert len(w.view2d.path_items) == 2
    # Vridet: den gamla banan ligger fel och visas inte alls
    w.rotate_layout(90)
    assert sum(_path_elements(w)) == 0
    w.generate(wait=True)
    assert sum(_path_elements(w)) > 0
    tp = w.toolpaths[-1]
    xs = [m.x for m in tp.moves]
    x0, y0, x1, y1 = w.drawing.bounds()
    assert min(xs) < x0 and max(xs) > x1          # den nya banan går runt den vridna skylten


# --------------------------- v0.21.3: former från en stängd modell, modellformer

def test_guide_new_drawing_drops_old_model_shapes(win):
    from cnccam.gui.wizard import GuideDialog
    w = win
    assert w.load_model_file(str(EX / "trappa.stl"))
    assert any(s.layer.startswith("STL") for s in w.drawing.shapes)
    g = GuideDialog(w)
    g._load(str(EX / "skylt.dxf"))
    # Den gamla modellens former låg kvar och vreds inte med
    assert not any(s.layer.startswith("STL") for s in w.drawing.shapes)
    before = w.drawing.bounds()
    w.rotate_layout(90)
    x0, y0, x1, y1 = w.drawing.bounds()
    assert x1 - x0 == pytest.approx(before[3] - before[1], abs=1e-3)
    g.close()


def test_model_shapes_keep_their_operations_when_rotated(win):
    from cnccam.project import Operation, PROFILE
    from cnccam.gui.main_window import _shape_key
    w = win
    assert w.load_model_file(str(EX / "trappa.stl"))
    assert w.load_drawing_file(str(EX / "skylt.dxf"))
    n_file, n_model, _ = w._segments
    ids = list(range(n_file, n_file + n_model))
    keys = {i: _shape_key(w.drawing.shapes[i]) for i in ids}
    ops = [Operation(PROFILE, "flat3175", shape_ids=[i]) for i in ids]
    w.project.operations.extend(ops)
    for _ in range(2):
        w.rotate_layout(90)
        for op, i in zip(ops, ids):
            k = _shape_key(w.drawing.shapes[op.shape_ids[0]])
            assert k[0] == keys[i][0]
            assert k[1] == pytest.approx(keys[i][1], rel=0.02)
