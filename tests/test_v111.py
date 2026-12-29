"""1.1.1: kraschlogg (ohanterade fel, fel i trådar och Qt-slots, hårda krascher)."""
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from cnccam import crashlog

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def log(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    f = open(tmp_path / "pocam.log", "w", encoding="utf-8")
    monkeypatch.setattr(crashlog, "_log_file", f)
    monkeypatch.setattr(crashlog, "_bridge", None)
    yield tmp_path / "pocam.log"
    f.close()


def test_thread_exception_is_logged(log, monkeypatch):
    monkeypatch.setattr(threading, "excepthook", crashlog._thread_excepthook)

    def boom():
        raise ValueError("fel i sändartråden")
    t = threading.Thread(target=boom, name="sändare")
    t.start()
    t.join()
    text = log.read_text(encoding="utf-8")
    assert "fel i sändartråden" in text and "sändare" in text and "Traceback" in text


def test_qt_slot_exception_is_logged(log, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QObject, Signal

    class O(QObject):
        sig = Signal()
    monkeypatch.setattr(sys, "excepthook", crashlog._excepthook)
    o = O()

    def slot():
        raise RuntimeError("fel i en slot")
    o.sig.connect(slot)
    o.sig.emit()
    assert "fel i en slot" in log.read_text(encoding="utf-8")


def test_note_and_stream(log):
    crashlog.note("Generera: 3 bearbetningar")
    s = crashlog._Stream(None, "stderr: ")     # pythonw: ingen konsol
    s.write("varning från ett bibliotek\n")
    text = log.read_text(encoding="utf-8")
    assert "Generera: 3 bearbetningar" in text and "stderr: varning från ett bibliotek" in text


def test_hard_crash_is_reported_next_start(tmp_path):
    env = dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path), PYTHONPATH=str(ROOT))
    code = "from cnccam import crashlog; crashlog.install(); import faulthandler; faulthandler._sigsegv()"
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True)
    assert r.returncode != 0
    logs = tmp_path / ".cnccam" / "logs"
    assert (logs / "running").exists()
    # Nästa start: förra körningen syns, med var den kraschade
    code2 = ("from cnccam import crashlog; crashlog.install(); "
             "print('PREV', bool(crashlog.install.previous)); crashlog.clean_exit()")
    r2 = subprocess.run([sys.executable, "-c", code2], env=env, capture_output=True, text=True)
    assert "PREV True" in r2.stdout
    text = (logs / "pocam.log").read_text(encoding="utf-8")
    assert "FÖRRA KÖRNINGEN" in text and "Segmentation fault" in text
    assert not (logs / "running").exists()
    # Och en vanlig körning efter det ger ingen varning
    r3 = subprocess.run([sys.executable, "-c", code2], env=env, capture_output=True, text=True)
    assert "PREV False" in r3.stdout


def test_windows_scripts():
    bat = (ROOT / "felsok_windows.bat").read_bytes()
    assert b"\r\n" in bat and b"-X faulthandler -m cnccam" in bat and b"pause" in bat
    ps = (ROOT / "installera_windows.ps1").read_text(encoding="utf-8-sig")
    assert "felsok_windows.bat" in ps
    assert b"errorlevel" in (ROOT / "starta_windows.bat").read_bytes()


def test_toolbar_fits_narrow_windows():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from cnccam.gui.main_window import MainWindow
    w = MainWindow()
    w.show()
    # Bredderna beror på datorns typsnitt: mät dem i stället för att gissa
    full, tight = w._tb_widths
    assert tight < full < 1700
    for width, mode in ((1700, 0), (full + 8, 0), (full - 2, 1), (tight + 8, 1), (tight - 2, 2),
                        (min(1000, tight - 2), 2)):
        w.setFixedSize(width, 700)       # resize() begränsas av skärmen på Windows
        QApplication.processEvents()
        assert w._tb_compact == mode
        # Språkknappen och Hjälp ska alltid få plats
        assert w.toolbar.sizeHint().width() <= max(w.width(), 1000)
        assert w.lang_button.isVisible()
    w.close()


def test_menubar_has_everything():
    pytest.importorskip("PySide6")
    from cnccam.gui.main_window import MainWindow
    w = MainWindow()
    menus = {m.text(): [a.text() for a in m.menu().actions()] for m in w.menuBar().actions()}
    assert list(menus) == ["Arkiv", "Redigera", "Visa", "Projekt", "Bearbetning", "Maskin",
                           "Inställningar", "Hjälp"]
    assert {"Ny", "Öppna", "Spara", "Spara som …", "Spara G-kod", "Avsluta"} <= set(menus["Arkiv"])
    assert {"Material", "CNC-fräs", "Verktyg", "Sond"} <= set(menus["Projekt"])
    assert {"Profil", "Ficka", "Borra", "Text", "Simulera"} <= set(menus["Bearbetning"])
    assert "Språk / Language" in menus["Inställningar"]
    # Varje knapp i verktygsfältet finns också i en meny
    in_menus = {a for m in w.menuBar().actions() for a in m.menu().actions()}
    for a in w.toolbar.actions():
        if a.text() and not a.isSeparator() and a in w.acts.values():
            assert a in in_menus, a.text()
    w.close()
