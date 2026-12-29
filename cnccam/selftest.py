"""Självtest av ett installerat POcam: ``POcam --sjalvtest resultat.txt``.

Öppnar programmet på riktigt, läser filerna i examples, räknar banor, placerar delar,
simulerar och skriver G-kod. Körs när installationsprogrammen byggs, så att en
fil eller modul som saknas i paketet märks där och inte hos användaren.
"""
from __future__ import annotations

import sys
import tempfile
import time
import traceback
from pathlib import Path


def _check_gl(page, name, app, log):
    """3D-vyn ska ha ritat något: inte en enda färg över hela bilden."""
    from PySide6.QtOpenGLWidgets import QOpenGLWidget
    if app.platformName() == "offscreen":        # ingen riktig grafik där
        return
    for v in ([page] if isinstance(page, QOpenGLWidget) else page.findChildren(QOpenGLWidget)):
        if not v.isVisible():
            continue
        v.makeCurrent()
        from OpenGL import GL
        who = (GL.glGetString(GL.GL_RENDERER) or b"?").decode(errors="replace")
        v.doneCurrent()
        im = v.grabFramebuffer()
        seen = {im.pixel(x, y) for x in range(0, im.width(), 5) for y in range(0, im.height(), 5)}
        log(f"{name}: {len(seen)} färger, {who}")
        assert len(seen) > 5, f"{name} är tom"


def _run(log):
    from PySide6.QtCore import QCoreApplication, Qt
    from PySide6.QtWidgets import QApplication
    QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    from . import __version__, autosave, nesting, selection as sel
    log(f"POcam {__version__}, Python {sys.version.split()[0]}, {sys.platform}, "
        f"Qt-plattform {app.platformName()}, paket: {bool(getattr(sys, 'frozen', False))}")
    # Fel i Qt-händelser (t.ex. när 3D-vyn ritas) stoppar inget av sig själva: samla dem
    errors = []
    sys.excepthook = lambda t, e, tb: errors.append("".join(traceback.format_exception(t, e, tb)))
    from pyqtgraph import debug              # fel i enskilda 3D-objekt skrivs bara ut där
    debug.printExc = lambda *a, **k: errors.append(traceback.format_exc())
    tmp = Path(tempfile.mkdtemp(prefix="pocam-sjalvtest-"))
    autosave.folder = lambda: tmp / "autosave"
    from .gui.theme import apply_theme
    apply_theme(app)
    from .gui.main_window import MainWindow
    from .gui.wizard import EXAMPLES
    from .project import FINISH3D, OUTSIDE, PROFILE, ROUGH3D, Operation
    w = MainWindow()
    w._ask_save = lambda: True
    w.show()
    app.processEvents()
    log("fönstret: ok")
    tool = min((t for t in w.library.tools if t.type == "flat"), key=lambda t: abs(t.diameter - 2))

    for name in ("hjarta.svg", "skylt.dxf"):
        assert w.open_path(str(EXAMPLES / name)), name
        w.project.operations[:] = [Operation(PROFILE, tool.id, side=OUTSIDE, depth=3, tabs=2,
                                             shape_ids=sel.outer_contours(w.drawing))]
        w.project.stock.width, w.project.stock.height = 400, 300
        w.refresh_all()
        parts, _ = w.nest_parts()
        res = nesting.nest(parts, [3] * len(parts), 400, 300, 6, 5)
        assert w.apply_nest(parts, res) and w.generate(wait=True), name
        log(f"{name}: ok ({len(res.placed)} delar, {len(w.toolpaths[0].moves)} rörelser)")
    w.autosave_now()
    assert w.autosave.file.exists()
    log("automatisk sparning: ok")
    from .gcode import build_jobs
    jobs = build_jobs(w.toolpaths, w.project, "sjalvtest.nc")
    assert jobs and "G1" in jobs[0][1]
    log("G-kod: ok")
    new_ids = w.place_text({"kind": "text", "text": "POcam", "font": "Sans Serif", "height": 12,
                            "x": 5, "y": 5, "bold": False})
    assert new_ids
    log("text: ok")

    assert w.open_path(str(EXAMPLES / "trappa.stl"))
    w.project.operations[:] = [Operation(ROUGH3D, tool.id), Operation(FINISH3D, tool.id)]
    w.refresh_all()
    assert w.generate(wait=True) and len(w.toolpaths) == 2
    for i in range(w.tabs.count()):
        w.tabs.setCurrentIndex(i)
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        assert not errors, "".join(errors[:3])
        _check_gl(w.tabs.currentWidget(), w.tabs.tabText(i), app, log)
    log("3D och simulering: ok")
    import serial.tools.list_ports
    log(f"serieportar: ok ({len(list(serial.tools.list_ports.comports()))} hittade)")
    from .image import VECTOR  # noqa: F401  (Pillow och contourpy)
    import PIL.Image, contourpy  # noqa: E401,F401
    w.close()


def main(args) -> int:
    lines = []
    out = Path(args[0]) if args else None

    def log(text):
        lines.append(text)
        if sys.stdout is not None:
            print(text, flush=True)
        if out:
            out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        _run(log)
    except BaseException:
        log("FEL:\n" + traceback.format_exc())
        return 1
    log("ALLT OK")
    return 0
