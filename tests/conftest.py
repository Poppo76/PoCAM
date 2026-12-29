"""Gemensamt för testerna: en QApplication (utan fönster) skapas först, om Qt finns.

Texttesterna behöver bara en QGuiApplication, men finns en sådan redan kan
fönstertesterna (huvudfönstret) inte skapa sin QApplication. Därför en från början."""
import os
import sys
import tempfile

# Windows: den riktiga plattformen. "offscreen" har inga typsnitt där, så texter blir
# tomma rutor och alla bredder fel.
if sys.platform != "win32":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Egna inställningar (QSettings) för testerna: de ska varken läsa eller ändra
# användarens, och inte påverka varandra när de körs parallellt (Linux).
_config = tempfile.TemporaryDirectory(prefix="pocam-test-")
if sys.platform.startswith("linux"):
    os.environ["XDG_CONFIG_HOME"] = _config.name
try:
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
except Exception:      # Qt eller grafikbibliotek saknas: fönstertesterna hoppas över
    _app = None
else:
    import cnccam.gui  # noqa: F401  (väljer OpenGL, före testerna som laddar pyqtgraph)


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_settings():
    """Varje test börjar utan sparade val från testet innan."""
    if _app is not None and sys.platform.startswith("linux"):
        from PySide6.QtCore import QSettings
        for name in ("CNCCAM", "cnccam"):
            qs = QSettings(name, name)
            if qs.fileName().startswith(_config.name):
                qs.clear()
                qs.sync()


@pytest.fixture(autouse=True)
def _no_blocking_preflight(monkeypatch):
    """Kontrollen före körning (2.5) öppnar en dialog som väntar på svar. I testerna
    svarar den direkt "fortsätt", så att Spara G-kod och Skicka inte fastnar."""
    if _app is None:
        return
    try:
        from cnccam.gui import preflightdialog
    except Exception:
        return
    monkeypatch.setattr(preflightdialog.PreflightDialog, "exec", lambda self: 1)


@pytest.fixture(autouse=True)
def _no_blocking_save_question(monkeypatch):
    """Frågan om osparade ändringar (2.7) väntar på svar. I testerna: Spara inte."""
    if _app is None:
        return
    try:
        from cnccam.gui import main_window
    except Exception:
        return
    monkeypatch.setattr(main_window.MainWindow, "_ask_save", lambda self: True)


@pytest.fixture(autouse=True)
def _own_autosave(monkeypatch, tmp_path):
    """Automatisk sparning (2.9) i en egen mapp, inte i användarens."""
    from cnccam import autosave
    monkeypatch.setattr(autosave, "folder", lambda: tmp_path / "autosave")


@pytest.fixture(autouse=True)
def _mouse_without_real_cursor(monkeypatch):
    """Windows: QTest.mouseMove flyttar datorns riktiga muspekare, som testerna
    som körs samtidigt delar på. Skicka rörelsen direkt till fönstret i stället."""
    if _app is None or sys.platform != "win32":
        return
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest
    held = [Qt.NoButton]
    press, release = QTest.mousePress, QTest.mouseRelease

    def on_press(w, button, *a, **k):
        held[0] = button
        return press(w, button, *a, **k)

    def on_release(w, button, *a, **k):
        held[0] = Qt.NoButton
        return release(w, button, *a, **k)

    def move(w, pos, delay=-1):
        ev = QMouseEvent(QEvent.MouseMove, QPointF(pos), QPointF(w.mapToGlobal(pos)),
                         Qt.NoButton, held[0], Qt.NoModifier)
        _app.sendEvent(w, ev)
        _app.processEvents()

    monkeypatch.setattr(QTest, "mousePress", on_press)
    monkeypatch.setattr(QTest, "mouseRelease", on_release)
    monkeypatch.setattr(QTest, "mouseMove", move)
