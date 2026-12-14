"""Gemensamt för testerna: en QApplication (utan fönster) skapas först, om Qt finns.

Texttesterna behöver bara en QGuiApplication, men finns en sådan redan kan
fönstertesterna (huvudfönstret) inte skapa sin QApplication. Därför en från början."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
except Exception:      # Qt eller grafikbibliotek saknas: fönstertesterna hoppas över
    _app = None


import pytest  # noqa: E402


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
