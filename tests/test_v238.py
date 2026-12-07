"""2.3.8: gemensam, tätare stilmall för båda teman, guiden och ritverktygen."""
import pytest


def test_theme_template_both_themes():
    from cnccam.gui import theme
    for css in (theme.DARK_CSS, theme.LIGHT_CSS):
        assert "$" not in css and "{ASSETS}" not in css
        assert "QPushButton {" in css and "QMenu {" in css and "QScrollBar:vertical" in css
    assert "#3d8bfd" in theme.DARK_CSS and "#2e7d32" in theme.LIGHT_CSS
    assert set(theme._EXTRA["dark"]) == set(theme._EXTRA["light"])


def test_guide_css_from_theme():
    from cnccam.gui import wizard
    assert "$" not in wizard.CSS and "$" not in wizard.CSS_DARK
    assert "#3d8bfd" in wizard.CSS_DARK and "#2e7d32" in wizard.CSS


def test_rotate_bar_fits_view():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from cnccam.gui.main_window import MainWindow
    w = MainWindow()
    w.show()
    for width, expect_text in ((1600, True), (900, False)):
        w.resize(width, 800)
        for _ in range(10):
            app.processEvents()
        assert w.rotate_bar.sizeHint().width() <= max(w.view2d.width() - 16, 0) or \
            w._rotate_bar_compact == 2
        assert w._rotate_bar_compact in (0, 1, 2)
    # Brett fönster: verktygsfältet täcker hela bredden
    w.resize(1600, 800)
    for _ in range(10):
        app.processEvents()
    assert w.toolbar.width() >= w.width() - 2
    w.close()
