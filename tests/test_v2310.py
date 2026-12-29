"""2.3.10: rita en figur när ett spännjärn är markerat kraschade (0xc0000374)."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

SCRIPT = r'''
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1])
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
app = QApplication([])
from cnccam.gui import main_window
main_window.QMessageBox.warning = lambda *a, **k: None
main_window.QMessageBox.information = lambda *a, **k: None
w = main_window.MainWindow(); w.resize(1200, 800); w.show()
assert w.load_drawing_file(os.path.join(sys.argv[1], "examples", "skylt.dxf"))
v = w.view2d; vp = v.viewport()
assert w.start_place_clamp("k3018")
p = v.mapFromScene(QPointF(20, 20))
QTest.mouseMove(vp, p); QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, p)
QTest.keyClick(v, Qt.Key_Escape)
v.set_active_clamp(0)                       # markerat: handtag i hörnen
n = len(w.drawing.shapes)
for kind in ("rect", "circle", "rect"):
    v.draw_mode = kind
    a = v.mapFromScene(QPointF(30, 30)); b = a + QPoint(40, -30)
    QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, a)
    QTest.mouseMove(vp, b)
    QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, b)
    app.processEvents()
assert len(w.drawing.shapes) > n
assert v.item_counts()["clamps"] == 1
print("OK")
'''


def test_draw_figure_with_active_clamp_does_not_crash():
    pytest.importorskip("PySide6")
    try:
        from cnccam.gui import main_window  # noqa: F401
    except ImportError as e:
        pytest.skip(str(e))
    r = subprocess.run([sys.executable, "-X", "faulthandler", "-c", SCRIPT, str(ROOT)],
                       capture_output=True, text=True, timeout=240)
    assert r.returncode == 0 and "OK" in r.stdout, r.stderr[-2000:]
