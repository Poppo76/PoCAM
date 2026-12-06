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
