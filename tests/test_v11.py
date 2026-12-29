"""1.1: maskin och material i vänsterpanelen, CNC-fräs-ikon, svenska/engelska."""
import json
import re
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QSettings

from cnccam import i18n
from cnccam import library as lib
from cnccam.materials import BUILTIN_MATERIALS, MATERIALS


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    lib.load_materials()
    yield tmp_path
    i18n.load_catalog("sv")          # resten av testerna körs på svenska
    MATERIALS.clear()
    MATERIALS.update(BUILTIN_MATERIALS)


def test_catalog_is_complete_and_consistent():
    data = json.loads((Path(i18n.__file__).with_name("lang_en.json")).read_text(encoding="utf-8"))
    assert len(data["statics"]) > 700 and len(data["templates"]) > 100
    for sv, en in data["statics"].items():
        assert en.strip() or not sv.strip(), sv
    for sv, en in data["templates"]:
        assert sorted(re.findall(r"\{\d\}", sv)) == sorted(re.findall(r"\{\d\}", en)), sv


def test_swedish_is_untouched():
    i18n.load_catalog("sv")
    assert i18n.tr("Spara G-kod") == "Spara G-kod"


def test_english_translation():
    i18n.load_catalog("en")
    tr = i18n.tr
    assert tr("Spara G-kod") == "Save G-code"
    assert tr("⚠ Fräsen är för smal på det djupet: öka djupet.") == \
        "⚠ The bit is too narrow at that depth: increase the depth."
    assert tr("Ficka  –  Planfräs 3.175 mm 2-skär, 1 mm") == "Pocket  –  Flat end mill 3.175 mm 2-flute, 1 mm"
    assert tr("Steg 2 av 5") == "Step 2 of 5"
    assert tr("LÄGG TILL – 2D") == "ADD – 2D"
    assert tr("Höjd\nBredd") == "Height\nWidth"
    assert tr("/home/per/ritning.dxf") == "/home/per/ritning.dxf"
    assert tr("12.5") == "12.5"


def test_language_setting_persists(tmp_path):
    qs = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    i18n.save_language("en", qs)
    assert i18n.saved_language(QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)) == "en"
    i18n.save_language("sv", qs)
    assert i18n.saved_language(qs) == "sv"


def test_main_window_in_english():
    from PySide6.QtGui import QAction
    from cnccam.gui.main_window import MainWindow
    i18n.install("en")
    w = MainWindow()
    texts = {a.text() for a in w.findChildren(QAction)}
    assert {"Open", "Save", "Material", "CNC machine", "Simulate", "Help"} <= texts
    assert "Öppna" not in texts
    assert w.lang_button.text() == "English"
    w.close()


def test_left_panel_machine_and_material():
    from PySide6.QtGui import QAction
    from cnccam.gui.main_window import MainWindow
    w = MainWindow()
    p = w.panel
    assert p.machine_combo.count() >= 2 and p.material_combo.count() >= 5
    assert p.material_combo.currentData() == w.project.material
    # Välj ett annat material i panelen: projektet följer med
    key = next(k for k in MATERIALS if k != w.project.material)
    w.select_material(key)
    assert w.project.material == key
    assert p.material_combo.currentData() == key
    texts = {a.text() for a in w.findChildren(QAction)}
    assert {"Material", "CNC-fräs"} <= texts
    w.close()
