"""Gränssnittet. På Windows utan grafikdrivrutin (virtuella datorer, fjärrskrivbord,
mycket gamla datorer) byter Qt till sin egen OpenGL i programvara, opengl32sw.dll.
PyOpenGL måste använda samma fil, annars blir 3D-vyn och simuleringen tomma."""
import sys


def _same_opengl_as_qt() -> bool:
    """Peka PyOpenGL på Qt:s programvaru-OpenGL om Qt använder den. True = bytt.
    Ska köras när QApplication finns men innan OpenGL.GL laddas."""
    import ctypes
    from PySide6.QtGui import QGuiApplication, QOpenGLContext
    if QGuiApplication.instance() is None:
        return False
    QOpenGLContext().create()           # först nu väljer Qt vilken OpenGL den laddar
    find = ctypes.windll.kernel32.GetModuleHandleW
    find.restype, find.argtypes = ctypes.c_void_p, [ctypes.c_wchar_p]
    if not find("opengl32sw.dll"):
        return False
    if "OpenGL.GL" in sys.modules:      # för sent, funktionerna är redan hämtade
        return False
    from OpenGL import platform
    dll = ctypes.WinDLL("opengl32sw.dll")
    plat = platform.PLATFORM
    # Importen har redan slagit upp några funktioner i Windows egen fil: glöm dem
    for name in ("GetCurrentContext", "CurrentContextIsValid", "getExtensionProcedure", "WGL"):
        vars(plat).pop(name, None)
    plat.GL = plat.OpenGL = dll
    plat.install(vars(platform))
    return True


software_gl = False
if sys.platform == "win32":
    try:
        software_gl = _same_opengl_as_qt()
    except Exception as e:              # 3D-vyn får klara sig med det den har
        from .. import crashlog
        crashlog.write(f"Kunde inte välja OpenGL: {e!r}")
