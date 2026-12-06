"""Färgteman: mörkt (standard, skarp CAD-stil) och ljust.

Temat väljs under Inställningar > Tema och sparas i QSettings("CNCCAM", "CNCCAM")
under "theme". Det gäller från nästa start, som språket.

Programmet sätter alltid sin egen palett, oavsett datorns läge. Annars kan Qt
ta vit text från ett mörkt systemtema och rita den på en ljus bakgrund (eller
tvärtom), så att texten inte syns.
"""
from PySide6.QtGui import QColor, QPalette

THEMES = {"dark": "Mörkt", "light": "Ljust"}
SETTINGS_KEY = "theme"
DEFAULT = "dark"

# Färger som widgetar och vyer hämtar med col(). Samma nycklar i båda teman.
COLORS = {
    "dark": {
        "bg": "#1b1f24", "panel": "#22272e", "raised": "#2a3038", "input": "#16191e",
        "border": "#343b45", "border_hi": "#4b5563", "text": "#e3e7ec", "muted": "#98a2ae",
        "accent": "#3d8bfd", "accent_hi": "#5b9dff", "accent_bg": "#1d3352",
        "ink": "#c8d0da", "warn": "#ffa94d", "error": "#ff6b6b", "ok": "#4ade80",
        "view_bg": "#2b3038", "view_grid": "#3a414b", "shape": "#d5dbe3",
        "selected": "#ffa94d", "op": "#4ade80", "hover": "#5b9dff",
        "stock": "#c9a56b", "stock_edge": "#e0c08a", "note_bg": "#1f3a2a", "note_border": "#2f6b45",
    },
    "light": {
        "bg": "#f3f4f1", "panel": "#ffffff", "raised": "#f7f7f5", "input": "#ffffff",
        "border": "#d6dbd3", "border_hi": "#a5c9a7", "text": "#1d2327", "muted": "#607d8b",
        "accent": "#2e7d32", "accent_hi": "#388e3c", "accent_bg": "#e3f2e4",
        "ink": "#37474f", "warn": "#b35c00", "error": "#c62828", "ok": "#2e7d32",
        "view_bg": "#f4f4f2", "view_grid": "#dcdcd6", "shape": "#2b2b2b",
        "selected": "#e07b00", "op": "#1f7a3a", "hover": "#1565c0",
        "stock": "#dec496", "stock_edge": "#a08050", "note_bg": "#e8f5e9", "note_border": "#a5d6a7",
    },
}

_current: str | None = None


def current() -> str:
    """Valt tema. Läses från inställningarna första gången (även före QApplication)."""
    global _current
    if _current is None:
        try:
            from PySide6.QtCore import QSettings
            v = QSettings("CNCCAM", "CNCCAM").value(SETTINGS_KEY, DEFAULT)
        except Exception:
            v = DEFAULT
        _current = v if v in THEMES else DEFAULT
    return _current


def set_current(name: str) -> None:
    """Byt tema för färger som hämtas härefter (fönstret ritas om vid nästa start)."""
    global _current
    _current = name if name in THEMES else DEFAULT


def save_theme(name: str, settings=None) -> None:
    from PySide6.QtCore import QSettings
    (settings or QSettings("CNCCAM", "CNCCAM")).setValue(SETTINGS_KEY, name)


def is_dark() -> bool:
    return current() == "dark"


def col(key: str) -> str:
    """En färg ur det valda temat, t.ex. col("muted") för hjälptexter."""
    return COLORS[current()][key]


def palette(name: str | None = None) -> QPalette:
    c = COLORS[name or current()]
    dark = (name or current()) == "dark"
    pal = QPalette()
    for role, color in ((QPalette.Window, c["bg"]), (QPalette.WindowText, c["text"]),
                        (QPalette.Base, c["input"]), (QPalette.AlternateBase, c["panel"]),
                        (QPalette.Text, c["text"]), (QPalette.Button, c["raised"]),
                        (QPalette.ButtonText, c["text"]),
                        (QPalette.ToolTipBase, "#2a3038" if dark else "#ffffe0"),
                        (QPalette.ToolTipText, c["text"]), (QPalette.Highlight, c["accent"]),
                        (QPalette.HighlightedText, "#ffffff"),
                        (QPalette.PlaceholderText, "#6b7480" if dark else "#888888"),
                        (QPalette.BrightText, "#ffffff"), (QPalette.Link, c["accent_hi"] if dark else "#1565c0"),
                        (QPalette.Light, "#3a414b" if dark else "#ffffff"),
                        (QPalette.Midlight, "#30363f" if dark else "#e4e4e0"),
                        (QPalette.Mid, "#262b32" if dark else "#b8b8b2"),
                        (QPalette.Dark, "#121418" if dark else "#8a8a84"),
                        (QPalette.Shadow, "#000000" if dark else "#505050")):
        pal.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor("#5d6672" if dark else "#9a9a9a"))
    return pal


def light_palette() -> QPalette:
    return palette("light")


def apply_theme(app, name: str | None = None) -> None:
    """Sätt paletten (och färgschemat) för hela programmet."""
    if name:
        set_current(name)
    app.setPalette(palette())
    try:
        from PySide6.QtCore import Qt
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark if is_dark() else Qt.ColorScheme.Light)
    except Exception:
        pass


def apply_light_theme(app) -> None:
    apply_theme(app, "light")


def css() -> str:
    """Stilmallen för huvudfönstret i det valda temat."""
    return DARK_CSS if is_dark() else LIGHT_CSS


LIGHT_CSS = """
QMainWindow { background: #f3f4f1; }
QToolBar#mainbar { background: #ffffff; border: none; border-bottom: 1px solid #dfe3dc;
    padding: 4px 6px; spacing: 2px; }
QToolBar#mainbar QToolButton { border: 1px solid transparent; border-radius: 8px;
    padding: 4px 6px; min-width: 58px; color: #37474f; font-size: 12px; }
QToolBar#mainbar[compact="true"] { spacing: 0px; padding: 2px 2px; }
QToolBar#mainbar[compact="true"] QToolButton { min-width: 0px; padding: 3px 2px; font-size: 11px; }
QToolBar#mainbar QToolButton:hover { background: #eef6ee; border-color: #cfe3cf; }
QToolBar#mainbar QToolButton:pressed { background: #dcefdc; }
QToolBar#mainbar QToolButton:disabled { color: #b0b5b0; }
QToolBar#mainbar QToolButton#guidebtn { background: #2e7d32; color: white; font-weight: bold; }
QToolBar#mainbar QToolButton#genbtn { background: #e3f2fd; border-color: #90caf9; font-weight: bold; }
QToolBar#mainbar QToolButton#genbtn[dirty="true"] { background: #ef6c00; color: white;
    border-color: #e65100; }
QToolBar#mainbar QToolButton#genbtn[dirty="true"]:hover { background: #f57c00; }
QToolBar#mainbar QToolButton#guidebtn:hover { background: #388e3c; }
QToolBar#mainbar QToolButton#exportbtn { background: #e8f5e9; border-color: #a5d6a7;
    font-weight: bold; color: #1b5e20; }
QToolBar::separator { background: #e3e6e0; width: 1px; margin: 8px 6px; }
QTabWidget::pane { border: none; background: #ffffff; }
QTabBar::tab { background: transparent; padding: 8px 16px; margin-right: 2px; color: #607d8b;
    border-bottom: 3px solid transparent; font-size: 13px; }
QTabBar::tab:selected { color: #1b5e20; border-bottom: 3px solid #2e7d32; font-weight: bold; }
QTabBar::tab:hover { color: #2e7d32; }
QScrollArea { border: none; background: #f3f4f1; }
QLabel#section { color: #607d8b; font-size: 11px; font-weight: bold; letter-spacing: 1px;
    padding: 8px 2px 2px 2px; }
QToolButton[tile="true"] { background: #ffffff; border: 1px solid #e1e5de; border-radius: 8px;
    padding: 4px 2px; color: #37474f; font-size: 11px; }
QToolButton[tile="true"]:hover { border-color: #66bb6a; background: #f1f8f1; }
QToolButton[tile="true"]:pressed { background: #dcefdc; }
QToolButton[tile="true"]:disabled { color: #b8bdb8; background: #f7f7f5; }
QListWidget#oplist { background: #ffffff; border: 1px solid #e1e5de; border-radius: 8px;
    padding: 3px; font-size: 12px; }
QListWidget#oplist::item { padding: 4px 4px; border-radius: 5px; }
QListWidget#oplist::item:selected { background: #e3f2e4; color: #1b5e20; }
QGroupBox { background: #ffffff; border: 1px solid #e1e5de; border-radius: 8px;
    margin-top: 14px; padding: 10px 6px 6px 6px; font-weight: bold; color: #37474f; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
QComboBox, QAbstractSpinBox, QLineEdit { background: #ffffff; border: 1px solid #d6dbd3;
    border-radius: 6px; padding: 3px 6px; color: #263238;
    selection-background-color: #c8e6c9; selection-color: #1b5e20; }
QComboBox:hover, QAbstractSpinBox:hover, QLineEdit:hover { border-color: #a5c9a7; }
QComboBox:focus, QAbstractSpinBox:focus, QLineEdit:focus { border-color: #43a047; }
QComboBox:disabled, QAbstractSpinBox:disabled, QLineEdit:disabled { background: #f5f5f3;
    color: #a0a4a0; border-color: #e3e6e0; }
QComboBox { padding-right: 20px; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right;
    width: 18px; border: none; }
QComboBox::down-arrow { image: url({ASSETS}/chevron-down.svg); width: 10px; height: 10px; }
QComboBox QAbstractItemView { background: #ffffff; border: 1px solid #d6dbd3;
    selection-background-color: #e3f2e4; selection-color: #1b5e20; outline: none; padding: 2px; }
QAbstractSpinBox { padding-right: 16px; }
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button { subcontrol-origin: border;
    width: 14px; border: none; background: transparent; }
QAbstractSpinBox::up-button { subcontrol-position: top right; margin-top: 2px; }
QAbstractSpinBox::down-button { subcontrol-position: bottom right; margin-bottom: 2px; }
QAbstractSpinBox::up-arrow { image: url({ASSETS}/chevron-up.svg); width: 8px; height: 8px; }
QAbstractSpinBox::down-arrow { image: url({ASSETS}/chevron-down.svg); width: 8px; height: 8px; }
QToolButton#sectionhdr { border: none; background: transparent; color: #607d8b;
    font-size: 11px; font-weight: bold; letter-spacing: 1px; padding: 6px 0px 2px 0px;
    text-align: left; }
QToolButton#sectionhdr:hover { color: #2e7d32; }
QLabel#dim { color: #90a4ae; }
QGroupBox#opbox { margin-top: 0px; padding: 6px; }
QCheckBox { spacing: 6px; }
QStatusBar { background: #ffffff; border-top: 1px solid #dfe3dc; color: #455a64; }
QToolButton[small="true"] { border: 1px solid #dfe3dc; border-radius: 6px; background: white;
    padding: 3px; }
QToolButton[small="true"]:hover { border-color: #66bb6a; }
"""

# Mörk, skarp stil i CAD-anda: tät, raka hörn (4 px), blå accent.
DARK_CSS = """
QMainWindow, QDialog { background: #1b1f24; }
QWidget { color: #e3e7ec; }
QMenuBar { background: #16191e; color: #c8d0da; border-bottom: 1px solid #2a3038; padding: 1px 4px; }
QMenuBar::item { padding: 4px 10px; background: transparent; border-radius: 3px; }
QMenuBar::item:selected { background: #2a3038; color: #ffffff; }
QMenu { background: #22272e; border: 1px solid #343b45; padding: 4px; color: #e3e7ec; }
QMenu::item { padding: 5px 22px 5px 24px; border-radius: 3px; }
QMenu::item:selected { background: #1d3352; color: #ffffff; }
QMenu::item:disabled { color: #5d6672; }
QMenu::separator { height: 1px; background: #343b45; margin: 4px 6px; }
QToolTip { background: #2a3038; color: #e3e7ec; border: 1px solid #4b5563; padding: 4px 6px; }
QToolBar#mainbar { background: #22272e; border: none; border-bottom: 1px solid #343b45;
    padding: 4px 6px; spacing: 1px; }
QToolBar#mainbar QToolButton { border: 1px solid transparent; border-radius: 4px;
    padding: 4px 6px; min-width: 58px; color: #c8d0da; font-size: 12px; }
QToolBar#mainbar[compact="true"] { spacing: 0px; padding: 2px 2px; }
QToolBar#mainbar[compact="true"] QToolButton { min-width: 0px; padding: 3px 2px; font-size: 11px; }
QToolBar#mainbar QToolButton:hover { background: #2a3038; border-color: #3a424d; color: #ffffff; }
QToolBar#mainbar QToolButton:pressed { background: #1d3352; border-color: #3d8bfd; }
QToolBar#mainbar QToolButton:disabled { color: #5d6672; }
QToolBar#mainbar QToolButton#guidebtn { background: #3d8bfd; color: white; font-weight: bold;
    border-color: #3d8bfd; }
QToolBar#mainbar QToolButton#guidebtn:hover { background: #5b9dff; }
QToolBar#mainbar QToolButton#genbtn { background: #1d3352; border-color: #2f5b94; font-weight: bold;
    color: #ffffff; }
QToolBar#mainbar QToolButton#genbtn[dirty="true"] { background: #e8590c; color: white;
    border-color: #fd7e14; }
QToolBar#mainbar QToolButton#genbtn[dirty="true"]:hover { background: #fd7e14; }
QToolBar#mainbar QToolButton#exportbtn { background: #173b26; border-color: #2f7a4b;
    font-weight: bold; color: #8ff0b0; }
QToolBar#mainbar QToolButton#exportbtn:hover { background: #1e4d31; }
QToolBar::separator { background: #343b45; width: 1px; margin: 8px 6px; }
QToolBar { background: #22272e; border: none; }
QTabWidget::pane { border: none; background: #2b3038; }
QTabBar { background: #1b1f24; }
QTabBar::tab { background: transparent; padding: 8px 16px; margin-right: 2px; color: #98a2ae;
    border-bottom: 2px solid transparent; font-size: 13px; }
QTabBar::tab:selected { color: #ffffff; border-bottom: 2px solid #3d8bfd; font-weight: bold; }
QTabBar::tab:hover { color: #ffffff; }
QScrollArea { border: none; background: #1b1f24; }
QScrollArea > QWidget > QWidget { background: #1b1f24; }
QLabel#section { color: #98a2ae; font-size: 11px; font-weight: bold; letter-spacing: 1px;
    padding: 8px 2px 2px 2px; }
QToolButton[tile="true"] { background: #22272e; border: 1px solid #343b45; border-radius: 4px;
    padding: 4px 2px; color: #c8d0da; font-size: 11px; }
QToolButton[tile="true"]:hover { border-color: #3d8bfd; background: #262d36; color: #ffffff; }
QToolButton[tile="true"]:pressed { background: #1d3352; }
QToolButton[tile="true"]:disabled { color: #5d6672; background: #1e2228; border-color: #2a3038; }
QListWidget#oplist { background: #16191e; border: 1px solid #343b45; border-radius: 4px;
    padding: 3px; font-size: 12px; }
QListWidget#oplist::item { padding: 4px 4px; border-radius: 3px; }
QListWidget#oplist::item:hover { background: #22272e; }
QListWidget#oplist::item:selected { background: #1d3352; color: #ffffff; }
QListWidget, QTreeWidget, QTableWidget, QTableView, QListView, QTreeView, QTextEdit,
QPlainTextEdit, QTextBrowser { background: #16191e; border: 1px solid #343b45; border-radius: 4px;
    alternate-background-color: #1b1f24; selection-background-color: #1d3352;
    selection-color: #ffffff; gridline-color: #2a3038; }
QHeaderView::section { background: #22272e; color: #98a2ae; border: none;
    border-right: 1px solid #343b45; border-bottom: 1px solid #343b45; padding: 4px 6px; }
QTableCornerButton::section { background: #22272e; border: none; }
QGroupBox { background: #22272e; border: 1px solid #343b45; border-radius: 4px;
    margin-top: 14px; padding: 10px 6px 6px 6px; font-weight: bold; color: #c8d0da; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #98a2ae; }
QComboBox, QAbstractSpinBox, QLineEdit { background: #16191e; border: 1px solid #343b45;
    border-radius: 4px; padding: 3px 6px; color: #e3e7ec; min-height: 18px;
    selection-background-color: #3d8bfd; selection-color: #ffffff; }
QComboBox:hover, QAbstractSpinBox:hover, QLineEdit:hover { border-color: #4b5563; }
QComboBox:focus, QAbstractSpinBox:focus, QLineEdit:focus { border-color: #3d8bfd; }
QComboBox:disabled, QAbstractSpinBox:disabled, QLineEdit:disabled { background: #1e2228;
    color: #5d6672; border-color: #2a3038; }
QComboBox { padding-right: 20px; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right;
    width: 18px; border: none; }
QComboBox::down-arrow { image: url({ASSETS}/chevron-down-light.svg); width: 10px; height: 10px; }
QComboBox QAbstractItemView { background: #22272e; border: 1px solid #343b45; color: #e3e7ec;
    selection-background-color: #1d3352; selection-color: #ffffff; outline: none; padding: 2px; }
QAbstractSpinBox { padding-right: 16px; }
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button { subcontrol-origin: border;
    width: 14px; border: none; background: transparent; }
QAbstractSpinBox::up-button { subcontrol-position: top right; margin-top: 2px; }
QAbstractSpinBox::down-button { subcontrol-position: bottom right; margin-bottom: 2px; }
QAbstractSpinBox::up-arrow { image: url({ASSETS}/chevron-up-light.svg); width: 8px; height: 8px; }
QAbstractSpinBox::down-arrow { image: url({ASSETS}/chevron-down-light.svg); width: 8px; height: 8px; }
QPushButton { background: #2a3038; border: 1px solid #3a424d; border-radius: 4px;
    padding: 5px 12px; color: #e3e7ec; }
QPushButton:hover { background: #323944; border-color: #4b5563; }
QPushButton:pressed { background: #1d3352; border-color: #3d8bfd; }
QPushButton:default { border-color: #3d8bfd; }
QPushButton:disabled { color: #5d6672; background: #1e2228; border-color: #2a3038; }
QToolButton { color: #e3e7ec; }
QToolButton#sectionhdr { border: none; background: transparent; color: #98a2ae;
    font-size: 11px; font-weight: bold; letter-spacing: 1px; padding: 6px 0px 2px 0px;
    text-align: left; }
QToolButton#sectionhdr:hover { color: #ffffff; }
QLabel#dim { color: #7d8794; }
QGroupBox#opbox { margin-top: 0px; padding: 6px; }
QCheckBox, QRadioButton { spacing: 6px; color: #e3e7ec; }
QCheckBox::indicator, QRadioButton::indicator { width: 14px; height: 14px; }
QCheckBox::indicator { border: 1px solid #4b5563; border-radius: 3px; background: #16191e; }
QCheckBox::indicator:hover { border-color: #3d8bfd; }
QCheckBox::indicator:checked { background: #3d8bfd; border-color: #3d8bfd;
    image: url({ASSETS}/check-white.svg); }
QCheckBox::indicator:disabled { background: #1e2228; border-color: #2a3038; }
QStatusBar { background: #16191e; border-top: 1px solid #2a3038; color: #98a2ae; }
QStatusBar QLabel { color: #98a2ae; }
QToolButton[small="true"] { border: 1px solid #343b45; border-radius: 4px; background: #22272e;
    padding: 3px; }
QToolButton[small="true"]:hover { border-color: #3d8bfd; }
QSplitter::handle { background: #2a3038; }
QSplitter::handle:hover { background: #3d8bfd; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #3a424d; border-radius: 4px; min-height: 30px; margin: 2px; }
QScrollBar::handle:horizontal { background: #3a424d; border-radius: 4px; min-width: 30px; margin: 2px; }
QScrollBar::handle:hover { background: #4b5563; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QProgressBar { background: #16191e; border: 1px solid #343b45; border-radius: 4px; text-align: center;
    color: #e3e7ec; }
QProgressBar::chunk { background: #3d8bfd; border-radius: 3px; }
QSlider::groove:horizontal { height: 4px; background: #343b45; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #3d8bfd; border-radius: 2px; }
QSlider::handle:horizontal { background: #e3e7ec; width: 12px; height: 12px; margin: -5px 0;
    border-radius: 6px; }
QFrame#rotatebar { background: rgba(34, 39, 46, 230); border: 1px solid #343b45; border-radius: 4px; }
"""

from pathlib import Path as _Path
_ASSETS = (_Path(__file__).parent / "assets").as_posix()
LIGHT_CSS = LIGHT_CSS.replace("{ASSETS}", _ASSETS)
DARK_CSS = DARK_CSS.replace("{ASSETS}", _ASSETS)
MODERN_CSS = LIGHT_CSS          # äldre namn
