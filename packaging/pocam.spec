# PyInstaller: en mapp med POcam och allt det behöver.  pyinstaller packaging/pocam.spec
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent
PKG = ROOT / "cnccam"
datas = [(str(ROOT / "examples"), "examples"), (str(ROOT / "README.md"), "."),
         (str(PKG / "gui" / "assets"), "cnccam/gui/assets"),
         (str(PKG / "gui" / "check.svg"), "cnccam/gui")]
datas = [d for d in datas if Path(d[0]).exists()]
datas += [(str(f), "cnccam") for f in PKG.glob("lang_*.json")]
a = Analysis([str(ROOT / "packaging" / "start.py")], pathex=[str(ROOT)], datas=datas,
             hiddenimports=collect_submodules("cnccam") + collect_submodules("serial.tools"),
             excludes=["tkinter", "pytest", "IPython", "matplotlib", "PySide6.QtQml",
                       "PySide6.QtQuick", "PySide6.QtWebEngineCore"])
# GTK-temat behövs inte (POcam har eget tema), och ett medskickat GTK krockar lätt
# med datorns eget
a.binaries = [b for b in a.binaries if "qgtk3" not in b[0] and not Path(b[0]).name.startswith(
    ("libgtk-3", "libgdk-3", "libstdc++.so", "libgcc_s.so"))]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="POcam" if sys.platform == "win32" else "pocam",
          console=False, icon=str(PKG / "gui" / "assets" / "pocam.ico"))
coll = COLLECT(exe, a.binaries, a.datas, name="POcam")
