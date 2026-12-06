"""Språkstöd: svenska (källspråket) och engelska.

Alla texter i programmet är skrivna på svenska. När engelska är valt
översätts de i farten när de hamnar i ett Qt-fönster: setText, setToolTip,
setWindowTitle, konstruktorer för knappar och etiketter, comboboxar,
meddelanderutor och så vidare. Katalogen ligger i lang_en.json:

* "statics": exakta svenska strängar -> engelska
* "templates": f-strängar med {0}, {1} … där värdena fylls i vid körning

Språket sparas i QSettings("CNCCAM", "CNCCAM") under "language" och
gäller från nästa start (install() måste köras innan fönstren skapas).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

LANGUAGES = {"sv": "Svenska", "en": "English"}
SETTINGS_KEY = "language"

_lang = "sv"
_statics: dict[str, str] = {}
_templates: list[tuple[re.Pattern, str]] = []
_sub_re: re.Pattern | None = None
_upper: dict[str, str] = {}
_installed = False
_PREFIXES = ("⚠ ", "⟳ ", "★ ", "✖ ", "✓ ", "▶ ", "   ", "  ", " ")


def current() -> str:
    return _lang


def _template_regex(sv: str) -> re.Pattern:
    parts = re.split(r"(\{\d\})", sv)
    # Mallar som börjar eller slutar med ett värde ("{0} hål") får bara
    # matcha korta värden, annars tar de hela stycken av en längre text
    loose = re.match(r"\{\d\}", sv) or re.search(r"\{\d\}$", sv)
    grp = "[^\n<>]*?" if loose else ".*?"
    rx = ""
    for p in parts:
        m = re.fullmatch(r"\{(\d)\}", p)
        if m:
            rx += f"(?P<g{m.group(1)}>{grp})"
        else:
            rx += re.escape(p.replace("{{", "{").replace("}}", "}"))
    return re.compile(rx, re.S)


def load_catalog(lang: str):
    """Läs in katalogen för språket (sv = ingen översättning)."""
    global _lang, _statics, _templates, _sub_re
    _lang = lang if lang in LANGUAGES else "sv"
    _statics, _templates, _sub_re = {}, [], None
    _upper.clear()
    if _lang == "sv":
        return
    data = json.loads((Path(__file__).with_name(f"lang_{_lang}.json")).read_text(encoding="utf-8"))
    _statics = data["statics"]
    for sv, en in data["templates"]:
        _templates.append((_template_regex(sv), en))
    # Mest fast text först: "{0}  –  {1}, {2} mm" före "Ficka {0} mm"
    _templates.sort(key=lambda t: -len(re.sub(r"\(\?P<g\d>[^)]*\)", "", t[0].pattern)))
    # Långa texter kan sitta ihop med annat (t.ex. hjälptexten + versionsrad)
    long = sorted((k for k in _statics if len(k.strip()) >= 8), key=len, reverse=True)
    if long:
        _sub_re = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(k) for k in long) + r")(?!\w)")
    # Rubriker som skrivs med versaler (t.ex. "LÄGG TILL – 2D")
    _upper.update({k.upper(): v.upper() for k, v in _statics.items()})


def _fill(en: str, m: re.Match, depth: int) -> str:
    out = en.replace("{{", "\x00").replace("}}", "\x01")
    for name, val in m.groupdict().items():
        out = out.replace("{" + name[1:] + "}", _tr(val, depth + 1) if val else val)
    return out.replace("\x00", "{").replace("\x01", "}")


def _tr(s: str, depth: int = 0) -> str:
    if not s or depth > 3:
        return s
    hit = _statics.get(s)
    if hit is not None:
        return hit
    if not any(c.isalpha() for c in s):
        return s
    if s.isupper() and s in _upper:
        return _upper[s]
    for rx, en in _templates:
        m = rx.fullmatch(s)
        if m:
            return _fill(en, m, depth)
    # Flera rader: översätt rad för rad
    if "\n" in s:
        out = s
        if _sub_re is not None and depth == 0:
            out = _substitute(s)
        lines = out.split("\n")
        new = [_tr(x, depth + 1) for x in lines]
        return "\n".join(new)
    # Symbol eller mellanslag först: "⚠ Text", "   ·   Text"
    for p in _PREFIXES:
        if s.startswith(p) and len(s) > len(p):
            rest = _tr(s[len(p):], depth + 1)
            if rest != s[len(p):]:
                return p + rest
    if _sub_re is not None and depth == 0:
        return _substitute(s)
    return s


def _substitute(s: str) -> str:
    """Byt ut kända texter som sitter ihop med annat."""
    out = _sub_re.sub(lambda m: _statics[m.group(0)], s)
    for rx, en in _templates:
        if len(re.sub(r"\(\?P<g\d>[^)]*\)", "", rx.pattern)) >= 20 \
                and not rx.pattern.startswith("(?P") and not rx.pattern.endswith("?)"):
            out = rx.sub(lambda m, en=en: _fill(en, m, 1), out)
    return out


def tr(s):
    """Översätt en svensk text till valt språk (oförändrad på svenska)."""
    if _lang == "sv" or not isinstance(s, str):
        return s
    return _tr(s)


# ----------------------------------------------------------------- Qt-krokar
def _wrap(cls, name, positions=(0,), all_str=False, lists=()):
    orig = getattr(cls, name)

    def wrapper(*args, **kw):
        if len(args) > 1:
            a = list(args)
            for i in range(1, len(a)):
                v = a[i]
                if isinstance(v, str) and (all_str or (i - 1) in positions):
                    a[i] = tr(v)
                elif (i - 1) in lists and isinstance(v, (list, tuple)):
                    a[i] = [tr(x) if isinstance(x, str) else x for x in v]
            args = tuple(a)
        for k in ("text", "title", "caption", "filter", "label", "toolTip"):
            if isinstance(kw.get(k), str):
                kw[k] = tr(kw[k])
        return orig(*args, **kw)

    wrapper.__name__ = name
    wrapper._i18n_orig = orig
    setattr(cls, name, wrapper)


def _wrap_static(cls, name, positions):
    orig = getattr(cls, name)

    def wrapper(*args, **kw):
        a = list(args)
        for i in positions:
            if i < len(a) and isinstance(a[i], str):
                a[i] = tr(a[i])
        for k in ("title", "text", "caption", "filter", "label", "informativeText"):
            if isinstance(kw.get(k), str):
                kw[k] = tr(kw[k])
        return orig(*a, **kw)

    wrapper._i18n_orig = orig
    setattr(cls, name, staticmethod(wrapper))


def _wrap_init(cls):
    """Konstruktorer: första textargumentet (QLabel("Text"), QAction(ikon, "Text", …))."""
    orig = cls.__init__

    def __init__(self, *args, **kw):
        a = list(args)
        for i, v in enumerate(a):
            if isinstance(v, str):
                a[i] = tr(v)
                break
        for k in ("text", "title"):
            if isinstance(kw.get(k), str):
                kw[k] = tr(kw[k])
        orig(self, *a, **kw)

    __init__._i18n_orig = orig
    cls.__init__ = __init__


def _install_hooks():
    from PySide6 import QtGui, QtWidgets as W

    for c in (W.QLabel, W.QPushButton, W.QToolButton, W.QCheckBox, W.QRadioButton,
              W.QGroupBox, QtGui.QAction, W.QListWidgetItem, W.QMenu, W.QToolBar):
        _wrap_init(c)
    for c, names in (
        (W.QWidget, ("setToolTip", "setWindowTitle", "setStatusTip")),
        (W.QLabel, ("setText",)),
        (W.QAbstractButton, ("setText",)),
        (W.QGroupBox, ("setTitle",)),
        (W.QMenu, ("setTitle", "addMenu")),
        (W.QMenuBar, ("addMenu",)),
        (QtGui.QAction, ("setText", "setToolTip", "setStatusTip", "setIconText")),
        (W.QListWidgetItem, ("setText", "setToolTip")),
        (W.QLineEdit, ("setPlaceholderText",)),
        (W.QProgressBar, ("setFormat",)),
        (W.QStatusBar, ("showMessage",)),
        (W.QAbstractSpinBox, ("setSpecialValueText",)),
        (W.QSpinBox, ("setSuffix", "setPrefix")),
        (W.QDoubleSpinBox, ("setSuffix", "setPrefix")),
        (W.QMessageBox, ("setText", "setInformativeText", "setDetailedText")),
        (W.QPlainTextEdit, ("appendPlainText",)),
        (W.QTextEdit, ("append",)),
    ):
        for n in names:
            _wrap(c, n)
    # Text som första str-argument någonstans (ikon kan stå före)
    for c, names in (
        (W.QComboBox, ("addItem", "insertItem", "setItemText", "setItemData")),
        (W.QMenu, ("addAction",)),
        (W.QToolBar, ("addAction",)),
        (W.QTabWidget, ("addTab", "insertTab", "setTabText", "setTabToolTip")),
        (W.QFormLayout, ("addRow", "insertRow")),
        (W.QMessageBox, ("addButton",)),
        (W.QDialogButtonBox, ("addButton",)),
        (W.QListWidget, ("addItem",)),
    ):
        for n in names:
            _wrap_first_str(c, n)
    _wrap(W.QComboBox, "addItems", positions=(), lists=(0,))
    for n in ("information", "warning", "question", "critical", "about"):
        _wrap_static(W.QMessageBox, n, (1, 2))
    for n in ("getOpenFileName", "getSaveFileName", "getOpenFileNames"):
        _wrap_static(W.QFileDialog, n, (1, 3))
    _wrap_static(W.QFileDialog, "getExistingDirectory", (1,))
    for n in ("getText", "getDouble", "getInt", "getItem"):
        _wrap_static(W.QInputDialog, n, (1, 2))


def _wrap_first_str(cls, name):
    orig = getattr(cls, name)
    is_data = name == "setItemData"

    def wrapper(self, *args, **kw):
        a = list(args)
        if not is_data:
            for i, v in enumerate(a):
                if isinstance(v, str):
                    a[i] = tr(v)
                    break
        elif len(a) >= 3 and isinstance(a[1], str):
            # setItemData(i, text, Qt.ToolTipRole): bara verktygstips
            from PySide6.QtCore import Qt
            if a[2] == Qt.ToolTipRole:
                a[1] = tr(a[1])
        return orig(self, *a, **kw)

    wrapper._i18n_orig = orig
    setattr(cls, name, wrapper)


# ----------------------------------------------------------------- inställning
def saved_language(settings=None) -> str:
    """Sparat språk. Utan val: svenska (som programmet alltid har varit)."""
    from PySide6.QtCore import QSettings
    qs = settings or QSettings("CNCCAM", "CNCCAM")
    v = qs.value(SETTINGS_KEY, "", type=str)
    if v in LANGUAGES:
        return v
    return "sv"


def save_language(lang: str, settings=None):
    from PySide6.QtCore import QSettings
    qs = settings or QSettings("CNCCAM", "CNCCAM")
    qs.setValue(SETTINGS_KEY, lang)
    qs.sync()


def install(lang: str | None = None):
    """Välj språk och koppla in översättningen. Anropas innan fönstren skapas."""
    global _installed
    load_catalog(lang or saved_language())
    if _lang != "sv" and not _installed:
        _install_hooks()
        _installed = True
    return _lang
