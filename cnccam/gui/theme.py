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
        "bg": "#f4f5f2", "panel": "#ffffff", "raised": "#f8f9f7", "input": "#ffffff",
        "border": "#dde1da", "border_hi": "#b4c2b2", "text": "#1d2327", "muted": "#607d8b",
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
    # Stilmallen på hela programmet: även fristående dialoger (filval, frågor)
    # får samma täta, platta stil som huvudfönstret
    app.setStyleSheet(css())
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


# Extra färger och mått som bara stilmallen använder. Ljust: luftigt, rundare
# hörn och grön accent. Mörkt: skarpare CAD-stil med blå accent. Båda teman
# delar samma mall (_TEMPLATE) så att täthet, ramar och storlekar är lika.
_EXTRA = {
    "dark": {
        "r": "4px", "r_sm": "3px", "bar": "#22272e", "menubar": "#16191e", "hover_bg": "#2a3038",
        "press_bg": "#1d3352", "sel_text": "#ffffff", "disabled": "#5d6672",
        "disabled_bg": "#1e2228", "disabled_border": "#2a3038", "tile_hover": "#262d36",
        "scroll": "#3a424d", "scroll_hi": "#4b5563", "tab_sel": "#ffffff", "on_accent": "#ffffff",
        "gen_bg": "#1d3352", "gen_border": "#2f5b94", "gen_text": "#ffffff",
        "exp_bg": "#173b26", "exp_border": "#2f7a4b", "exp_text": "#8ff0b0", "exp_hover": "#1e4d31",
        "dirty": "#e8590c", "dirty_hi": "#fd7e14", "tooltip": "#2a3038", "section": "#8b95a1",
        "chevron": "-light",
    },
    "light": {
        "r": "6px", "r_sm": "4px", "bar": "#ffffff", "menubar": "#ffffff", "hover_bg": "#eef4ee",
        "press_bg": "#dcefdc", "sel_text": "#1b5e20", "disabled": "#a7aca7",
        "disabled_bg": "#f5f5f3", "disabled_border": "#e6e8e3", "tile_hover": "#f3f8f3",
        "scroll": "#cfd4cc", "scroll_hi": "#a9b1a6", "tab_sel": "#1b5e20", "on_accent": "#ffffff",
        "gen_bg": "#e8f1fb", "gen_border": "#9cc3ea", "gen_text": "#0d47a1",
        "exp_bg": "#e8f5e9", "exp_border": "#a5d6a7", "exp_text": "#1b5e20", "exp_hover": "#d7eed9",
        "dirty": "#ef6c00", "dirty_hi": "#f57c00", "tooltip": "#ffffff", "section": "#78909c",
        "chevron": "",
    },
}

_TEMPLATE = """
QMainWindow, QDialog { background: $bg; }
QWidget { color: $text; }
QMenuBar { background: $menubar; color: $ink; border-bottom: 1px solid $border; padding: 0px 4px; }
QMenuBar::item { padding: 3px 9px; background: transparent; border-radius: $r_sm; }
QMenuBar::item:selected { background: $hover_bg; color: $text; }
QMenu { background: $panel; border: 1px solid $border; padding: 4px; color: $text; }
QMenu::item { padding: 4px 20px 4px 22px; border-radius: $r_sm; }
QMenu::item:selected { background: $accent_bg; color: $sel_text; }
QMenu::item:disabled { color: $disabled; }
QMenu::separator { height: 1px; background: $border; margin: 3px 6px; }
QMenu::icon { padding-left: 4px; }
QToolTip { background: $tooltip; color: $text; border: 1px solid $border_hi; padding: 3px 6px; }

/* Verktygsfältet: platt, tätt, små ikoner */
QToolBar { background: $bar; border: none; }
QToolBar#mainbar { background: $bar; border: none; border-bottom: 1px solid $border;
    padding: 2px 4px; spacing: 1px; }
QToolBar#mainbar QToolButton { border: 1px solid transparent; border-radius: $r;
    padding: 2px 4px; min-width: 46px; color: $ink; font-size: 11px; }
QToolBar#mainbar[compact="true"] { spacing: 0px; padding: 2px 2px; }
QToolBar#mainbar[compact="true"] QToolButton { min-width: 0px; padding: 2px 2px; font-size: 11px; }
QToolBar#mainbar QToolButton:hover { background: $hover_bg; border-color: $border; color: $text; }
QToolBar#mainbar QToolButton:pressed { background: $press_bg; border-color: $accent; }
QToolBar#mainbar QToolButton:disabled { color: $disabled; }
QToolBar#mainbar QToolButton::menu-indicator { image: none; width: 0px; }
QToolBar#mainbar QToolButton#guidebtn { background: $accent; color: $on_accent; font-weight: 600;
    border-color: $accent; }
QToolBar#mainbar QToolButton#guidebtn:hover { background: $accent_hi; }
QToolBar#mainbar QToolButton#genbtn { background: $gen_bg; border-color: $gen_border;
    font-weight: 600; color: $gen_text; }
QToolBar#mainbar QToolButton#genbtn[dirty="true"] { background: $dirty; color: white;
    border-color: $dirty_hi; }
QToolBar#mainbar QToolButton#genbtn[dirty="true"]:hover { background: $dirty_hi; }
QToolBar#mainbar QToolButton#exportbtn { background: $exp_bg; border-color: $exp_border;
    font-weight: 600; color: $exp_text; }
QToolBar#mainbar QToolButton#exportbtn:hover { background: $exp_hover; }
QToolBar::separator { background: $border; width: 1px; margin: 6px 4px; }

/* Flikar */
QTabWidget::pane { border: none; background: $view_bg; }
QTabBar { background: $bg; }
QTabBar::tab { background: transparent; padding: 6px 14px; margin-right: 1px; color: $muted;
    border-bottom: 2px solid transparent; font-size: 12px; }
QTabBar::tab:selected { color: $tab_sel; border-bottom: 2px solid $accent; font-weight: 600; }
QTabBar::tab:hover:!selected { color: $text; background: $hover_bg; }
QDialog QTabWidget::pane { border: 1px solid $border;
    border-radius: $r; background: $panel; top: -1px; }

/* Vänsterpanelen */
QScrollArea { border: none; background: $bg; }
QScrollArea > QWidget > QWidget { background: $bg; }
QLabel#section { color: $section; font-size: 10px; font-weight: bold; letter-spacing: 1px;
    padding: 6px 2px 1px 2px; }
QToolButton#sectionhdr { border: none; background: transparent; color: $section;
    font-size: 10px; font-weight: bold; letter-spacing: 1px; padding: 6px 0px 1px 0px;
    text-align: left; }
QToolButton#sectionhdr:hover { color: $accent_hi; }
QToolButton[tile="true"] { background: $panel; border: 1px solid $border; border-radius: $r;
    padding: 3px 6px; color: $ink; font-size: 11px; text-align: left; }
QToolButton[tile="true"]:hover { border-color: $accent; background: $tile_hover; color: $text; }
QToolButton[tile="true"]:pressed { background: $press_bg; }
QToolButton[tile="true"]:disabled { color: $disabled; background: $disabled_bg;
    border-color: $disabled_border; }
QListWidget#oplist { background: $input; border: 1px solid $border; border-radius: $r;
    padding: 2px; font-size: 12px; }
QListWidget#oplist::item { padding: 3px 4px; border-radius: $r_sm; }
QListWidget#oplist::item:hover { background: $hover_bg; }
QListWidget#oplist::item:selected { background: $accent_bg; color: $sel_text; }
QLabel#dim { color: $muted; }
QGroupBox { background: $panel; border: 1px solid $border; border-radius: $r;
    margin-top: 12px; padding: 8px 6px 6px 6px; font-weight: 600; color: $ink; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: $muted; }
QGroupBox#opbox { margin-top: 0px; padding: 6px; }

/* Listor och tabeller */
QListWidget, QTreeWidget, QTableWidget, QTableView, QListView, QTreeView, QTextEdit,
QPlainTextEdit, QTextBrowser { background: $input; border: 1px solid $border; border-radius: $r;
    alternate-background-color: $raised; selection-background-color: $accent_bg;
    selection-color: $sel_text; gridline-color: $border; outline: none; }
QListWidget::item, QListView::item, QTreeView::item { padding: 2px 4px; }
QHeaderView::section { background: $raised; color: $muted; border: none;
    border-right: 1px solid $border; border-bottom: 1px solid $border; padding: 3px 6px;
    font-weight: 600; }
QTableCornerButton::section { background: $raised; border: none; }

/* Inmatning */
QComboBox, QAbstractSpinBox, QLineEdit { background: $input; border: 1px solid $border;
    border-radius: $r_sm; padding: 2px 6px; color: $text; min-height: 18px;
    selection-background-color: $accent; selection-color: #ffffff; }
QComboBox:hover, QAbstractSpinBox:hover, QLineEdit:hover { border-color: $border_hi; }
QComboBox:focus, QAbstractSpinBox:focus, QLineEdit:focus { border-color: $accent; }
QComboBox:disabled, QAbstractSpinBox:disabled, QLineEdit:disabled { background: $disabled_bg;
    color: $disabled; border-color: $disabled_border; }
QComboBox { padding-right: 20px; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right;
    width: 18px; border: none; }
QComboBox::down-arrow { image: url({ASSETS}/chevron-down$chevron.svg); width: 9px; height: 9px; }
QComboBox QAbstractItemView { background: $panel; border: 1px solid $border; color: $text;
    selection-background-color: $accent_bg; selection-color: $sel_text; outline: none; padding: 2px; }
QAbstractSpinBox { padding-right: 16px; }
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button { subcontrol-origin: border;
    width: 14px; border: none; background: transparent; }
QAbstractSpinBox::up-button { subcontrol-position: top right; margin-top: 2px; }
QAbstractSpinBox::down-button { subcontrol-position: bottom right; margin-bottom: 2px; }
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover { background: $hover_bg;
    border-radius: 2px; }
QAbstractSpinBox::up-arrow { image: url({ASSETS}/chevron-up$chevron.svg); width: 7px; height: 7px; }
QAbstractSpinBox::down-arrow { image: url({ASSETS}/chevron-down$chevron.svg); width: 7px; height: 7px; }

/* Knappar */
QPushButton { background: $raised; border: 1px solid $border; border-radius: $r_sm;
    padding: 4px 12px; color: $text; min-height: 16px; }
QPushButton:hover { background: $hover_bg; border-color: $border_hi; }
QPushButton:pressed { background: $press_bg; border-color: $accent; }
QPushButton:default { border-color: $accent; }
QPushButton:checked { background: $accent_bg; border-color: $accent; color: $sel_text; }
QPushButton:disabled { color: $disabled; background: $disabled_bg; border-color: $disabled_border; }
QDialogButtonBox QPushButton { min-width: 72px; }
QToolButton { color: $text; }
QToolButton[small="true"] { border: 1px solid $border; border-radius: $r_sm; background: $panel;
    padding: 2px 4px; }
QToolButton[small="true"]:hover { border-color: $accent; background: $hover_bg; }
QToolButton[small="true"]:disabled { color: $disabled; border-color: $disabled_border; }

QCheckBox, QRadioButton { spacing: 6px; color: $text; }
QCheckBox:disabled, QRadioButton:disabled { color: $disabled; }
QCheckBox::indicator, QRadioButton::indicator { width: 13px; height: 13px; }
QCheckBox::indicator { border: 1px solid $border_hi; border-radius: 3px; background: $input; }
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked { background: $accent; border-color: $accent;
    image: url({ASSETS}/check-white.svg); }
QCheckBox::indicator:disabled { background: $disabled_bg; border-color: $disabled_border; }

/* Statusrad, delare, rullningslister */
QStatusBar { background: $menubar; border-top: 1px solid $border; color: $muted; }
QStatusBar::item { border: none; }
QStatusBar QLabel { color: $muted; padding: 0 4px; }
QSplitter::handle { background: $bg; }
QSplitter::handle:horizontal { width: 4px; }
QSplitter::handle:vertical { height: 4px; }
QSplitter::handle:hover { background: $accent; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 0; }
QScrollBar:horizontal { background: transparent; height: 9px; margin: 0; }
QScrollBar::handle:vertical { background: $scroll; border-radius: 3px; min-height: 30px; margin: 2px; }
QScrollBar::handle:horizontal { background: $scroll; border-radius: 3px; min-width: 30px; margin: 2px; }
QScrollBar::handle:hover { background: $scroll_hi; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QProgressBar { background: $input; border: 1px solid $border; border-radius: $r_sm;
    text-align: center; color: $text; max-height: 16px; }
QProgressBar::chunk { background: $accent; border-radius: 2px; }
QSlider::groove:horizontal { height: 4px; background: $border; border-radius: 2px; }
QSlider::sub-page:horizontal { background: $accent; border-radius: 2px; }
QSlider::handle:horizontal { background: $panel; border: 1px solid $border_hi; width: 12px;
    height: 12px; margin: -5px 0; border-radius: 7px; }
QSlider::handle:horizontal:hover { border-color: $accent; }

/* Ritverktygen uppe i ritningen */
QWidget#rotatebar { background: $panel; border: 1px solid $border; border-radius: $r; }
QWidget#rotatebar QToolButton { border: 1px solid transparent; border-radius: $r_sm;
    padding: 2px 4px; color: $ink; font-size: 11px; }
QWidget#rotatebar QToolButton:hover { background: $hover_bg; border-color: $border; color: $text; }
QWidget#rotatebar QToolButton:checked { background: $accent_bg; border-color: $accent;
    color: $sel_text; }
QWidget#rotatebar QToolButton::menu-indicator { image: none; width: 0px; }
QWidget#rotatebar QLabel { color: $muted; font-size: 10px; font-weight: bold;
    letter-spacing: 1px; }
QFrame#view3dbar, QFrame#view3dfoot { background: $panel; border: none; }
"""


def _build(name: str) -> str:
    from string import Template
    return Template(_TEMPLATE).substitute({**COLORS[name], **_EXTRA[name]})


LIGHT_CSS = _build("light")
DARK_CSS = _build("dark")

from pathlib import Path as _Path
_ASSETS = (_Path(__file__).parent / "assets").as_posix()
LIGHT_CSS = LIGHT_CSS.replace("{ASSETS}", _ASSETS)
DARK_CSS = DARK_CSS.replace("{ASSETS}", _ASSETS)
MODERN_CSS = LIGHT_CSS          # äldre namn
