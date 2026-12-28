"""Kraschlogg: skriver ner allt som går fel, så att sporadiska krascher går att hitta.

* Ohanterade Python-fel i huvudtråden, i trådar (beräkning, sändning) och i Qt-slots
  hamnar i ``~/.cnccam/logs/pocam.log`` och visas i en ruta med var loggen ligger.
* Hårda krascher (t.ex. i grafikdrivrutinen eller ett C-bibliotek) fångas av
  ``faulthandler`` i ``crash.log``. Nästa start märker att programmet inte avslutades
  ordentligt och visar det.
* Qt:s egna varningar och fel (qWarning, qCritical, qFatal) loggas också.
* Under pythonw (Windows-genvägen) finns inget konsolfönster: stdout och stderr
  skrivs då till loggen i stället för att försvinna.
* ``note()`` skriver korta händelser (generera, simulera, anslut …), så att loggen
  visar vad som hände precis före en krasch.
"""
from __future__ import annotations

import datetime as _dt
import faulthandler
import os
import platform
import sys
import threading
import traceback
from pathlib import Path

MAX_BYTES = 1_000_000

_log_file = None
_crash_file = None
_lock = threading.Lock()
_bridge = None
_last_dialog = 0.0
_installed = False


def log_dir() -> Path:
    return Path.home() / ".cnccam" / "logs"


def log_path() -> Path:
    return log_dir() / "pocam.log"


def crash_path() -> Path:
    return log_dir() / "crash.log"


def _marker() -> Path:
    return log_dir() / "running"


def _stamp() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _rotate(p: Path):
    try:
        if p.exists() and p.stat().st_size > MAX_BYTES:
            old = p.with_suffix(p.suffix + ".1")
            if old.exists():
                old.unlink()
            p.rename(old)
    except OSError:
        pass


def write(text: str):
    """Skriv en rad (eller flera) till loggen. Får aldrig själv krascha."""
    try:
        with _lock:
            f = _log_file
            if f is None:
                return
            f.write(text if text.endswith("\n") else text + "\n")
            f.flush()
    except Exception:
        pass


def note(msg: str):
    """Kort händelse med tid och tråd."""
    th = threading.current_thread().name
    write(f"{_stamp()} [{th}] {msg}")


class _Stream:
    """Ersätter sys.stdout/sys.stderr när de saknas (pythonw) eller speglar dem."""

    def __init__(self, orig, prefix):
        self.orig, self.prefix, self._buf = orig, prefix, ""

    def write(self, s):
        if self.orig is not None:
            try:
                self.orig.write(s)
            except Exception:
                pass
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if line.strip():
                write(f"{self.prefix}{line}")
        return len(s)

    def flush(self):
        if self.orig is not None:
            try:
                self.orig.flush()
            except Exception:
                pass

    def isatty(self):
        return False

    def fileno(self):
        if self.orig is not None:
            return self.orig.fileno()
        raise OSError("ingen konsol")


def _report(kind: str, exc_type, exc, tb, thread_name: str | None = None):
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    th = thread_name or threading.current_thread().name
    write(f"\n{_stamp()} ==== {kind} i tråden {th} ====\n{text}")
    _show_dialog(f"{exc_type.__name__}: {exc}")


def _excepthook(exc_type, exc, tb):
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    _report("Ohanterat fel", exc_type, exc, tb)


def _thread_excepthook(args):
    if args.exc_type is SystemExit:
        return
    _report("Ohanterat fel", args.exc_type, args.exc_value, args.exc_traceback,
            args.thread.name if args.thread else None)


def _unraisable(u):
    try:
        write(f"{_stamp()} (fel som inte kunde visas) {u.err_msg or ''} {u.object!r}\n"
              + "".join(traceback.format_exception(u.exc_type, u.exc_value, u.exc_traceback)))
    except Exception:
        pass


def _qt_message(mode, ctx, msg):
    try:
        from PySide6.QtCore import QtMsgType
        names = {QtMsgType.QtDebugMsg: "debug", QtMsgType.QtInfoMsg: "info",
                 QtMsgType.QtWarningMsg: "varning", QtMsgType.QtCriticalMsg: "fel",
                 QtMsgType.QtFatalMsg: "FATALT"}
        level = names.get(mode, str(mode))
        if mode == QtMsgType.QtDebugMsg:
            return
        where = f" ({ctx.file}:{ctx.line})" if ctx is not None and ctx.file else ""
        write(f"{_stamp()} Qt {level}: {msg}{where}")
        if mode == QtMsgType.QtFatalMsg:
            write("".join(traceback.format_stack()))
    except Exception:
        pass


def _show_dialog(summary: str):
    """Visa felet i en ruta. Från en annan tråd skickas det till huvudtråden."""
    global _last_dialog
    import time
    if _bridge is None:
        return
    now = time.monotonic()
    if now - _last_dialog < 3:        # inte en ruta per fel om samma fel upprepas
        return
    _last_dialog = now
    try:
        _bridge.error.emit(summary)
    except Exception:
        pass


def _make_bridge():
    from PySide6.QtCore import QObject, Signal, Qt

    class Bridge(QObject):
        error = Signal(str)

    b = Bridge()
    b.error.connect(_error_box, Qt.QueuedConnection)
    return b


def _error_box(summary: str):
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    parent = QApplication.activeWindow()
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle("POcam: ett fel uppstod")
    box.setText("Något gick fel i POcam. Programmet försöker fortsätta, men spara gärna "
                "projektet under ett nytt namn.")
    box.setInformativeText(f"{summary}\n\nAllt står i loggfilen:\n{log_path()}\n\n"
                           "Skicka gärna loggfilen, så går felet att rätta.")
    open_btn = box.addButton("Öppna loggmappen", QMessageBox.ActionRole)
    box.addButton(QMessageBox.Ok)
    box.exec()
    if box.clickedButton() is open_btn:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_dir())))


def system_info() -> str:
    from . import __version__
    lines = [f"POcam {__version__}", f"Python {sys.version.split()[0]} ({sys.executable})",
             f"System {platform.platform()}"]
    for mod in ("PySide6", "numpy", "shapely", "pyqtgraph", "OpenGL", "serial"):
        try:
            m = __import__(mod)
            lines.append(f"{mod} {getattr(m, '__version__', '?')}")
        except Exception as e:
            lines.append(f"{mod} saknas ({e.__class__.__name__})")
    return "\n".join(lines)


def previous_crash() -> str | None:
    """Text om förra körningen inte avslutades ordentligt, annars None."""
    p = _marker()
    if not p.exists():
        return None
    detail = ""
    try:
        c = crash_path()
        if c.exists():
            detail = c.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        pass
    return detail or "(ingen detalj sparad: programmet stängdes av utifrån eller låste sig)"


def install(qt: bool = False):
    """Starta loggningen. Anropas så tidigt som möjligt; med ``qt=True`` när
    QApplication finns, så att Qt-meddelanden och felrutor kopplas in."""
    global _log_file, _crash_file, _installed, _bridge
    if not _installed:
        _installed = True
        try:
            log_dir().mkdir(parents=True, exist_ok=True)
            _rotate(log_path())
            _log_file = open(log_path(), "a", encoding="utf-8", errors="replace")
        except OSError:
            _log_file = None
        crashed = previous_crash()
        if crashed:
            write(f"\n{_stamp()} ==== FÖRRA KÖRNINGEN AVSLUTADES INTE ORDENTLIGT ====\n{crashed}")
        install.previous = crashed
        write(f"\n{_stamp()} ==== Start ====\n{system_info()}")
        try:
            # Ny crash.log för den här körningen; den gamla finns kvar i pocam.log
            _crash_file = open(crash_path(), "w", encoding="utf-8")
            faulthandler.enable(file=_crash_file, all_threads=True)
            _marker().write_text(str(os.getpid()))
        except OSError:
            pass
        sys.stdout = _Stream(sys.stdout, "")
        sys.stderr = _Stream(sys.stderr, "stderr: ")
        sys.excepthook = _excepthook
        threading.excepthook = _thread_excepthook
        sys.unraisablehook = _unraisable
        import atexit
        atexit.register(clean_exit)
    if qt and _bridge is None:
        from PySide6.QtCore import qInstallMessageHandler
        qInstallMessageHandler(_qt_message)
        _bridge = _make_bridge()


install.previous = None


def clean_exit():
    """Programmet stängdes som det ska: ingen kraschvarning nästa gång."""
    write(f"{_stamp()} ==== Avslutat ====")
    try:
        faulthandler.disable()
        if _crash_file is not None:
            _crash_file.close()
        if crash_path().exists() and crash_path().stat().st_size == 0:
            crash_path().unlink()
        _marker().unlink(missing_ok=True)
    except OSError:
        pass


def fatal_before_gui(exc: BaseException):
    """Fel innan fönstret finns (t.ex. PySide6 saknas): logga och visa en enkel ruta."""
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    write(f"\n{_stamp()} ==== Fel vid start ====\n{text}")
    msg = (f"POcam kunde inte starta:\n\n{exc}\n\nLoggfil: {log_path()}\n\n"
           + ("Installera POcam igen om felet är kvar." if getattr(sys, "frozen", False) else
              "Kör installera igen, eller felsok_windows.bat för att se mer."))
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg, "POcam", 0x10)
            return
        except Exception:
            pass
    try:
        sys.__stderr__.write(msg + "\n")
    except Exception:
        pass
