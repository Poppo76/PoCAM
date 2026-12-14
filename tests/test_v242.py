"""2.4.2: laddningsindikator (snurran) när POcam läser in filer, räknar banor
och när guiden arbetar."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EX = ROOT / "examples"


@pytest.fixture
def win(monkeypatch):
    qt = pytest.importorskip("PySide6.QtWidgets")
    if qt.QApplication.instance() is None:
        pytest.skip("Qt saknas")
    from cnccam.gui import main_window
    monkeypatch.setattr(main_window.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)
    w = main_window.MainWindow()
    yield w
    w._dirty = False
    w.close()
    w.deleteLater()


def test_busy_state_stack_and_background():
    pytest.importorskip("PySide6.QtWidgets")
    from cnccam.gui.busy import BusyBadge, BusyState
    st = BusyState()
    plain, detailed = BusyBadge(), BusyBadge(detailed=True)
    st.add(plain)
    st.add(detailed)
    assert not plain.active and not st.active
    st.set_background("Räknar fräsbanor …", "3D finish – 40 %")
    assert plain.active and plain.spinner.spinning
    assert plain.text == "Räknar fräsbanor …"
    assert detailed.text == "3D finish – 40 %"       # guiden visar hur långt det kommit
    st.push("Läser in kupol.stl …")                  # det senaste syns
    assert plain.text == detailed.text == "Läser in kupol.stl …"
    st.pop()
    assert detailed.text == "3D finish – 40 %"
    st.set_background(None)
    assert not plain.active and not detailed.active and not plain.spinner.spinning


def test_busy_sets_and_restores_wait_cursor(win):
    from PySide6.QtWidgets import QApplication
    from cnccam.gui.busy import busy
    before = QApplication.overrideCursor()
    seen = []
    with busy(win, "Testar …"):
        seen.append((win.busy_badge.active, win.busy_badge.text,
                     QApplication.overrideCursor() is not None))
    assert seen == [(True, "Testar …", True)]
    assert not win.busy_badge.active
    assert QApplication.overrideCursor() is before
    with pytest.raises(ValueError):                  # även när något går fel
        with busy(win, "Testar …"):
            raise ValueError
    assert not win.busy_badge.active and QApplication.overrideCursor() is before


def test_loading_a_file_shows_the_spinner(win, monkeypatch):
    from cnccam.gui import main_window
    texts = []
    orig = main_window.load_stl

    def spy(*a, **k):
        texts.append(win.busy_badge.text if win.busy_badge.active else None)
        return orig(*a, **k)
    monkeypatch.setattr(main_window, "load_stl", spy)
    assert win.load_model_file(str(EX / "kupol.stl"))
    assert texts == ["Läser in kupol.stl …"]
    assert not win.busy_badge.active


def test_generate_spins_until_done(win):
    from cnccam.project import PROFILE
    assert win.load_drawing_file(str(EX / "hjarta.svg"))
    win.view2d.select_ids([0])
    win.add_operation(PROFILE)
    seen = []
    assert win.generate()
    seen.append((win.busy_badge.active, win._gen_spin_timer.isActive(),
                 win.act_gen.isEnabled()))
    from PySide6.QtCore import QEventLoop
    loop = QEventLoop()
    win._job.finished.connect(loop.quit)
    if win._job.isRunning():
        loop.exec()
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    assert seen == [(True, True, False)]
    assert not win.busy_badge.active and not win._gen_spin_timer.isActive()
    assert win.act_gen.isEnabled()


def test_guide_shows_spinner_while_building(win):
    from cnccam.gui.wizard import GuideDialog
    g = GuideDialog(win)
    assert g.busy_badge in win.busy_state.badges and g.busy_badge.detailed
    g._load(str(EX / "kupol.stl"))
    g._apply_material()
    g._prepare_quality()
    g._prepare_tools()
    seen = []
    orig = win.generate

    def gen(*a, **k):
        seen.append(("ops", win.busy_badge.active))
        r = orig(*a, **k)
        return r
    win.generate = gen
    assert g._build()
    assert seen and not g.busy_badge.active and not g.btn_cancel.isVisible()
    assert g.btn_next.isEnabled() and g.btn_back.isEnabled()
    g.done(0)
    assert g.busy_badge not in win.busy_state.badges


def test_guide_cancel_stays_on_the_page(win):
    from cnccam.gui.wizard import GuideDialog
    g = GuideDialog(win)
    g._load(str(EX / "kupol.stl"))
    g._apply_material()
    g._prepare_quality()
    g._prepare_tools()
    orig = win.generate

    def gen(*a, **k):
        r = orig()                    # starta i bakgrunden …
        g._cancel_build()             # … och tryck Avbryt direkt
        return orig(*a, **k)
    win.generate = gen
    assert g._build() is False
    assert g.btn_next.isEnabled()
    g.done(0)


def test_spinner_icon_is_not_greyed_out():
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QIcon
    from cnccam.gui.busy import spinner_icon
    ic = spinner_icon(30, 20)
    a = ic.pixmap(QSize(20, 20), QIcon.Normal).toImage()
    b = ic.pixmap(QSize(20, 20), QIcon.Disabled).toImage()
    assert a == b


def test_english_catalog_has_the_new_texts():
    from cnccam import i18n
    i18n.load_catalog("en")
    try:
        assert i18n.tr("Räknar fräsbanor …") == "Calculating toolpaths …"
        assert i18n.tr("Läser in kupol.stl …") == "Loading kupol.stl …"
        assert i18n.tr("Avbryt beräkningen") == "Cancel calculation"
    finally:
        i18n.load_catalog("sv")
