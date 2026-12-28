"""v0.22: material- och maskinbibliotek (lägga till, klona, ändra, ta bort)."""
from dataclasses import replace

import pytest

from cnccam import library as lib
from cnccam.materials import BUILTIN_MATERIALS, MATERIALS, get_material, cutting_data
from cnccam.project import Project, builtin_machine_profiles, machine_profiles


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))      # hemkatalogen på Windows
    lib.load_materials()
    yield tmp_path
    MATERIALS.clear()
    MATERIALS.update(BUILTIN_MATERIALS)


def test_clone_edit_and_persist_material():
    items = dict(MATERIALS)
    ek = lib.clone_material(items["wood"], items)
    assert ek.key != "wood" and ek.name.endswith("(kopia)")
    ek = replace(ek, name="Ek", chipload=0.02)
    items[ek.key] = ek
    items["plastic"] = replace(items["plastic"], max_feed=500)   # ändrat inbyggt
    lib.save_materials(items)
    assert MATERIALS[ek.key].name == "Ek"
    # Läses in igen (nästa gång programmet startar)
    MATERIALS.clear()
    MATERIALS.update(BUILTIN_MATERIALS)
    lib.load_materials()
    assert MATERIALS[ek.key].chipload == 0.02
    assert MATERIALS["plastic"].max_feed == 500
    assert BUILTIN_MATERIALS["plastic"].max_feed != 500
    # Ta bort det egna: borta efter sparning
    del items[ek.key]
    lib.save_materials(items)
    lib.load_materials()
    assert ek.key not in MATERIALS and "wood" in MATERIALS


def test_unknown_material_falls_back():
    assert get_material("finns_inte").key == "wood"
    from cnccam.tools import ToolLibrary
    t = ToolLibrary(lib.data_dir() / "t.json").get("flat3175")
    assert cutting_data(t, get_material("finns_inte"))["feed"] > 0


def test_machine_library_roundtrip():
    profiles = machine_profiles()
    mine = lib.clone_machine(profiles["lunyee_ultra"], profiles)
    mine.name, mine.max_rpm, mine.work_x = "Min 3018", 9000, 280
    profiles[mine.profile] = mine
    lib.save_machines(profiles)
    again = machine_profiles()
    assert again[mine.profile].max_rpm == 9000 and again[mine.profile].name == "Min 3018"
    assert set(builtin_machine_profiles()) <= set(again)
    # Projekt med maskinen sparas och läses som förut
    p = Project()
    p.machine = again[mine.profile]
    f = lib.data_dir() / "p.cncp"
    p.save(f)
    assert Project.load(f).machine.work_x == 280


def test_library_dialogs(home):
    from PySide6.QtWidgets import QApplication
    from cnccam.gui.librarydialogs import MaterialLibraryDialog, MachineLibraryDialog
    d = MaterialLibraryDialog("wood")
    assert d.current_key() == "wood"
    assert not d.bdel.isEnabled()                 # inbyggt kan inte tas bort
    d.clone_item()
    k = d.current_key()
    assert k != "wood" and d.bdel.isEnabled()
    d.widgets["name"][0].setText("Björk")
    d.widgets["name"][0].textEdited.emit("Björk")
    d.widgets["depth_factor"][0].setValue(20)     # procent
    d.save_and_close()
    assert MATERIALS[k].name == "Björk"
    assert MATERIALS[k].depth_factor == pytest.approx(0.2)

    m = MachineLibraryDialog("generic")
    m.new_item()
    k2 = m.current_key()
    m.widgets["max_rpm"][0].setValue(24000)
    m.save_and_close()
    assert machine_profiles()[k2].max_rpm == 24000
    QApplication.processEvents()


def test_stock_dialog_lists_user_entries(home):
    from cnccam.gui.main_window import MainWindow
    from cnccam.gui.dialogs import StockDialog
    items = dict(MATERIALS)
    items["mdf_tunn"] = replace(items["wood"], key="mdf_tunn", name="Tunn MDF")
    lib.save_materials(items)
    w = MainWindow()
    try:
        d = StockDialog(w.project, None, w)
        assert d.mat.findData("mdf_tunn") >= 0
        d.safe.setValue(7.5)
        d.save_machine_as.__func__  # finns
        prof = machine_profiles()
        n = len(prof)
        # Spara nuvarande inställningar som ny maskin (utan namnfråga)
        from PySide6.QtWidgets import QInputDialog
        import unittest.mock as um
        with um.patch.object(QInputDialog, "getText", return_value=("Verkstan", True)):
            d.save_machine_as()
        prof = machine_profiles()
        assert len(prof) == n + 1
        new = next(m for m in prof.values() if m.name == "Verkstan")
        assert new.safe_z == 7.5
        assert d.prof.currentData() == new.profile
        d.apply()
        assert w.project.machine.profile == new.profile
    finally:
        w.close()


# ------------------------------------------------------------- 1.0: POcam

def test_version_and_name():
    import cnccam
    assert int(cnccam.__version__.split(".")[0]) >= 1 and "POcam" in cnccam.__doc__


def test_logo_and_icon_files():
    from pathlib import Path
    from cnccam.gui.icons import app_icon
    base = Path(__import__("cnccam").__file__).parent / "gui" / "assets"
    for n in ("pocam.svg", "pocam.png", "pocam.ico"):
        assert (base / n).stat().st_size > 1000
    assert not app_icon().isNull()


def test_corner_needs_one_x_and_one_y_edge():
    from cnccam.gui.machine import corner_edges
    assert corner_edges("bl") == {"X": "low", "Y": "low"}
    assert corner_edges("tr") == {"X": "high", "Y": "high"}
    assert corner_edges("tl") == {"X": "low", "Y": "high"}
    assert corner_edges("c") is None


def test_deps_stamp(tmp_path, monkeypatch):
    import sys
    import subprocess
    from cnccam import deps
    calls = []
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(subprocess, "call", lambda a: calls.append(a) or 0)
    assert deps.main() == 0 and len(calls) == 1          # första gången: pip
    assert deps.main() == 0 and len(calls) == 1          # sedan inte igen
    assert (tmp_path / ".requirements").exists()


def test_installers_present_and_valid():
    import subprocess
    from pathlib import Path
    root = Path(__import__("cnccam").__file__).parent.parent
    # På Windows är "bash" WSL, som inte alltid är installerat: använd den i Git
    git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    bash = str(git_bash) if git_bash.exists() else "bash"
    for f in ("installera_linux.sh", "avinstallera_linux.sh", "starta_linux.sh"):
        assert subprocess.call([bash, "-n", str(root / f)]) == 0
    ps = (root / "installera_windows.ps1").read_bytes()
    assert ps.startswith(b"\xef\xbb\xbf")      # UTF-8 med BOM: å, ä, ö blir rätt i PowerShell
    for f in ("installera_windows.bat", "avinstallera_windows.bat", "starta_windows.bat"):
        b = (root / f).read_bytes()
        assert b"\r\n" in b and all(c < 128 for c in b)   # ren ASCII, Windows-radslut
