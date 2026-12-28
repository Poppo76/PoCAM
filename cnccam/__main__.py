"""Starta programmet: python -m cnccam [ritning.dxf|projekt.cncp]"""
import sys


def main():
    # Kraschloggen först, så att även fel vid start hamnar i ~/.cnccam/logs
    from . import crashlog
    crashlog.install()
    try:
        from PySide6.QtCore import Qt, QCoreApplication
        from PySide6.QtWidgets import QApplication
        # Alla 3D-vyer delar OpenGL-kontext: undviker krascher i grafikdrivrutiner
        # (särskilt på Windows) när vyerna skapas, byts eller flyttas mellan fönster
        QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        app = QApplication(sys.argv)
        # Efter QApplication: då vet cnccam.gui vilken OpenGL Qt valde
        from .gui.main_window import MainWindow
    except Exception as e:
        crashlog.fatal_before_gui(e)
        sys.exit(1)
    crashlog.install(qt=True)
    app.setApplicationName("POcam")
    app.setApplicationDisplayName("POcam")
    app.setDesktopFileName("pocam")          # Linux: kopplar fönstret till startmenyns ikon
    from .gui.icons import app_icon
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")
    # Programmets eget tema (mörkt eller ljust, Inställningar > Tema), oavsett
    # om datorn kör mörkt läge, så att alla texter syns
    from .gui.theme import apply_theme
    apply_theme(app)
    # Språk (svenska/engelska) väljs med knappen i verktygsfältet och sparas
    from . import i18n
    lang = i18n.install()
    # Svenska texter på standardknappar (OK, Avbryt, Ja, Nej …)
    from PySide6.QtCore import QTranslator, QLibraryInfo, QLocale
    tr = QTranslator(app)
    if lang == "sv" and tr.load(QLocale("sv_SE"), "qtbase", "_", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(tr)
    w = MainWindow()
    w.show()
    from PySide6.QtCore import QTimer
    arg = sys.argv[1] if len(sys.argv) > 1 else None

    def after_start():
        # Först det viktigaste: arbetet som inte hann sparas
        restored = w.offer_recovery()
        if crashlog.install.previous:
            w.show_previous_crash(crashlog.install.previous)
        if restored:
            return
        if arg:
            w.open_path(arg)
        elif w.settings.value("guide_on_start", True, type=bool):
            w.show_guide()

    QTimer.singleShot(300, after_start)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
