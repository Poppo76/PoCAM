"""Guiden: steg för steg från fil till färdig G-kod, med stora knappar.

Tanken är att någon som aldrig använt en CNC ska klara sig: varje sida
ställer en enkel fråga, och allt tekniskt (matning, varvtal, skärdjup)
räknas ut från materialet.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout,
                               QWidget, QMessageBox)

from .. import selection as sel
from ..materials import MATERIALS
from ..model3d import model_size
from ..project import (PROFILE, POCKET, DRILL, ROUGH3D, FINISH3D, VCARVE, OUTSIDE, ON)
from ..tools import FLAT, BALL, VBIT
from .widgets import dspin
from .theme import col

EXAMPLES = Path(__file__).resolve().parent.parent.parent / "examples"

# Guiden får samma täta, platta stil som huvudfönstret (färger ur temat), men
# med större, tydliga val. Fasta färger, så att den ser likadan ut även när
# datorn har mörkt läge.
_CSS = """
QDialog { background: $bg; color: $text; }
QWidget { color: $text; }
QLabel { color: $text; background: transparent; }
QCheckBox { color: $text; background: transparent; }
QCheckBox:disabled { color: $disabled; }
QLabel#title { font-size: 19px; font-weight: 600; color: $text; }
QLabel#sub { font-size: 13px; color: $muted; }
QPushButton { color: $text; background: $raised; border: 1px solid $border;
    border-radius: $r_sm; padding: 4px 12px; }
QPushButton:hover { border-color: $border_hi; background: $hover_bg; }
QPushButton[big="true"] { font-size: 13px; text-align: left; padding: 8px 14px;
    border: 1px solid $border; border-radius: $r; background: $panel; }
QPushButton[big="true"]:hover { border-color: $accent; background: $tile_hover; }
QPushButton[big="true"]:checked { border: 1px solid $accent; background: $accent_bg;
    color: $sel_text; }
QPushButton[big="true"]:disabled { color: $disabled; border-color: $disabled_border;
    background: $disabled_bg; }
QPushButton#next { font-size: 13px; font-weight: 600; padding: 6px 20px; background: $accent;
    color: white; border-radius: $r_sm; border: 1px solid $accent; }
QPushButton#next:hover { background: $accent_hi; }
QPushButton#next:disabled { background: $disabled_bg; color: $disabled;
    border-color: $disabled_border; }
QPushButton#back { font-size: 13px; padding: 6px 14px; border-radius: $r_sm; }
QDoubleSpinBox, QComboBox, QLineEdit { font-size: 13px; padding: 3px 6px; background: $input;
    border: 1px solid $border; border-radius: $r_sm; color: $text; }
QDoubleSpinBox { min-width: 100px; }
QDoubleSpinBox:focus, QComboBox:focus, QLineEdit:focus { border-color: $accent; }
QComboBox QAbstractItemView { background: $panel; color: $text;
    selection-background-color: $accent_bg; selection-color: $sel_text; }
QFrame#navline { background: $border; max-height: 1px; border: none; }
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
"""


def guide_css(name: str) -> str:
    from string import Template
    from .theme import COLORS, _EXTRA
    return Template(_CSS).substitute({**COLORS[name], **_EXTRA[name]})


CSS = guide_css("light")
CSS_DARK = guide_css("dark")


class ToggleCard(QPushButton):
    """Av/på-val som en stor knapp med ✅/⬜.

    Ersätter kryssrutor i guiden: en QCheckBox med stilmall, flera rader text
    och utfyllnad räknar ut ett för litet klickområde på vissa datorer, så att
    det inte gick att kryssa i. En knapp är klickbar på hela ytan.
    """

    def __init__(self, text: str, sub: str = "", small: bool = False):
        super().__init__()
        self.setCheckable(True)
        self.setProperty("big", True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(34 if small or not sub else 54)
        self._label = (text, sub)
        self.toggled.connect(self._render)
        self._render()

    def set_label(self, text: str, sub: str = ""):
        self._label = (text, sub)
        self._render()

    def _render(self, *_):
        text, sub = self._label
        mark = "✅" if self.isChecked() else "⬜"
        super().setText(f"{mark}  {text}" + (f"\n{sub}" if sub else ""))


def big_button(text: str, sub: str = "", checkable: bool = False) -> QPushButton:
    b = QPushButton(f"{text}\n{sub}" if sub else text)
    b.setProperty("big", True)
    b.setCheckable(checkable)
    b.setMinimumHeight(50)
    b.setCursor(Qt.PointingHandCursor)
    return b


def title(text: str, sub: str = "") -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 6)
    t = QLabel(text)
    t.setObjectName("title")
    lay.addWidget(t)
    if sub:
        s = QLabel(sub)
        s.setObjectName("sub")
        s.setWordWrap(True)
        lay.addWidget(s)
    return w


class GuideDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Guide – fräs något på några minuter")
        from .theme import palette, is_dark
        self.setPalette(palette())
        self.setStyleSheet(CSS_DARK if is_dark() else CSS)
        self.resize(760, 620)
        self.kind = None             # "2d" eller "3d"
        self.stack = QStackedWidget()

        self.p_file = self._page_file()
        self.p_text = self._page_text()
        self.p_material = self._page_material()
        self.p_what = self._page_what()
        self.p_quality = self._page_quality()
        self.p_tool = self._page_tool()
        self.p_done = self._page_done()
        # Varje sida i en rullningsyta: får texten inte plats (liten skärm, stor
        # text, engelska) rullar man i stället för att den klipps av
        from .widgets import scroll_area
        self._wrap = {}
        for p in (self.p_file, self.p_text, self.p_material, self.p_what, self.p_quality, self.p_tool, self.p_done):
            sa = scroll_area(p)
            self._wrap[p] = sa
            self.stack.addWidget(sa)

        self.step_label = QLabel()
        self.step_label.setStyleSheet(f"color: {col('muted')}; font-size: 12px")
        self.btn_back = QPushButton("← Tillbaka")
        self.btn_back.setObjectName("back")
        self.btn_next = QPushButton("Nästa →")
        self.btn_next.setObjectName("next")
        self.btn_back.clicked.connect(self.back)
        self.btn_next.clicked.connect(self.next)
        # Snurran: syns när guiden läser in filen och räknar fram banorna
        from .busy import BusyBadge
        self.busy_badge = BusyBadge(18, detailed=True)
        self.busy_badge.setObjectName("guidebusy")
        self.btn_cancel = QPushButton("Avbryt beräkningen")
        self.btn_cancel.setObjectName("back")
        self.btn_cancel.clicked.connect(self._cancel_build)
        self.btn_cancel.hide()
        nav = QHBoxLayout()
        nav.addWidget(self.step_label)
        nav.addSpacing(12)
        nav.addWidget(self.busy_badge)
        nav.addStretch()
        nav.addWidget(self.btn_cancel)
        nav.addWidget(self.btn_back)
        nav.addWidget(self.btn_next)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 12)
        lay.setSpacing(8)
        lay.addWidget(self.stack, 1)
        line = QFrame()
        line.setObjectName("navline")
        line.setFrameShape(QFrame.NoFrame)
        line.setFixedHeight(1)
        lay.addWidget(line)
        lay.addLayout(nav)
        self.history = [self.p_file]
        self._show(self.p_file)
        st = getattr(win, "busy_state", None)
        if st is not None:
            st.add(self.busy_badge)
            self.finished.connect(lambda *_: st.remove(self.busy_badge))

    # ------------------------------------------------------------- sidor
    def _page_file(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        from .icons import app_icon
        head = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(44, 44))
        head.addWidget(logo)
        head.addWidget(title("Vad vill du fräsa?", "Välj en fil från datorn eller prova ett exempel."), 1)
        lay.addLayout(head)
        b2d = big_button("📐  En ritning (DXF eller SVG)",
                         "Platta saker: skyltar, figurer, namnbrickor, delar att skära ut")
        b3d = big_button("🗿  En 3D-modell (STL)",
                         "Reliefer och former, t.ex. ett ansikte, ett djur eller en logga i 3D")
        bim = big_button("🖼  En bild (foto eller logga)",
                         "Foto blir relief eller litofan i 3D, logga blir konturer att V-carva")
        bim.clicked.connect(self._choose_image)
        btx = big_button("✍  Skriv en text",
                         "Ett namn eller ord, t.ex. en namnskylt eller dörrskylt")
        btx.clicked.connect(self._start_text)
        bpcb = big_button("🟩  Ett kretskort (Gerber från KiCad, EasyEDA …)",
                          "Isolering runt ledarna, borrning och utskärning med flikar")
        bpcb.clicked.connect(self._choose_pcb)
        bex = big_button("🎁  Prova med ett exempel", "En liten skylt med hål och en urfräsning")
        b2d.clicked.connect(lambda: self._choose_file("Ritningar (*.dxf *.svg)"))
        b3d.clicked.connect(lambda: self._choose_file("3D-modeller (*.stl)"))
        bex.clicked.connect(lambda: self._load(str(EXAMPLES / "skylt.dxf")))
        for b in (btx, b2d, b3d, bim, bpcb, bex):
            lay.addWidget(b)
        lay.addStretch()
        self.chk_start = ToggleCard("Visa guiden när programmet startar", small=True)
        self.chk_start.setChecked(self.win.settings.value("guide_on_start", True, type=bool))
        self.chk_start.toggled.connect(lambda on: self.win.settings.setValue("guide_on_start", on))
        lay.addWidget(self.chk_start)
        return w

    def _page_text(self):
        from PySide6.QtGui import QFont
        from PySide6.QtWidgets import QLineEdit, QFontComboBox
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(title("Vad ska det stå?", "Skriv texten och välj hur den ska se ut."))
        self.t_edit = QLineEdit()
        self.t_edit.setPlaceholderText("T.ex. ditt namn")
        f = self.t_edit.font()
        f.setPointSize(16)
        self.t_edit.setFont(f)
        self.t_edit.setMinimumHeight(38)
        self.t_edit.setStyleSheet(f"color: {col('text')}; background: {col('input')};")
        lay.addWidget(self.t_edit)
        row = QHBoxLayout()
        self.t_font = QFontComboBox()
        self.t_font.setCurrentFont(QFont("DejaVu Sans"))
        self.t_height = dspin(15, 3, 200, 1, 0)
        self.t_bold = ToggleCard("Fet stil", small=True)
        self.t_bold.setChecked(True)
        for lab, wd in (("Typsnitt", self.t_font), ("Höjd", self.t_height)):
            l = QLabel(lab)
            l.setStyleSheet("font-size: 13px")
            row.addWidget(l)
            row.addWidget(wd)
        row.addWidget(self.t_bold)
        lay.addLayout(row)
        self.t_preview = QLabel()
        self.t_preview.setMinimumHeight(90)
        self.t_preview.setStyleSheet(f"background: {col('input')}; border: 1px solid {col('border')};"
                                     f" padding: 8px; color: {col('text')}")
        lay.addWidget(self.t_preview)
        for sig in (self.t_edit.textChanged, self.t_font.currentFontChanged, self.t_bold.toggled):
            sig.connect(self._text_preview)
        self._text_preview()
        lay.addStretch()
        return w

    def _text_preview(self, *_):
        from PySide6.QtGui import QFont
        f = QFont(self.t_font.currentFont())
        f.setPointSize(32)
        f.setBold(self.t_bold.isChecked())
        self.t_preview.setFont(f)
        self.t_preview.setText(self.t_edit.text() or "Abc")

    def _may_replace(self) -> bool:
        """Guiden börjar ett nytt jobb: fråga en gång om osparade ändringar."""
        if not getattr(self, "_replace_ok", False):
            self._replace_ok = self.win._confirm_discard()
        return self._replace_ok

    def _new_job(self):
        """Det gamla projektet är ersatt: Spara ska inte skriva över dess fil."""
        w = self.win
        w.project.operations.clear()
        w.panel.set_operations(w.project.operations)
        w._prune_results()
        w.project_path = None
        w._update_title()

    def _start_text(self):
        if not self._may_replace():
            return
        w = self.win
        self._new_job()
        w.project.texts.clear()
        w.raw_drawing = w.drawing = None
        w.model = w.placed_model = None
        w.model_shapes = []
        w.project.drawing_path = w.project.model_path = ""
        w.project.nest = None
        self.kind = "text"
        self._show(self.p_text)
        self.t_edit.setFocus()

    def _apply_text(self) -> bool:
        w = self.win
        if not self.t_edit.text().strip():
            QMessageBox.information(self, "Skriv något", "Skriv in en text först.")
            return False
        w.project.texts.clear()
        w.project.stock.width = w.project.stock.height = 1   # växer till texten + 5 mm runt om
        spec = {"text": self.t_edit.text().strip(), "font": self.t_font.currentFont().family(),
                "height": self.t_height.value(), "bold": self.t_bold.isChecked(), "x": 5, "y": 5}
        return w.place_text(spec) is not None

    def _page_material(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(title("Vilket material ska du fräsa i?",
                            "Programmet räknar ut hur fort och hur djupt fräsen ska gå."))
        grid = QGridLayout()
        self.mat_group = QButtonGroup(self)
        for n, (key, m) in enumerate(MATERIALS.items()):
            b = big_button(m.name, m.description, checkable=True)
            b.setStyleSheet(
                f"QPushButton {{ border: 1px solid {col('border')}; border-left: 6px solid {m.color}; }}"
                f"QPushButton:hover {{ border-color: {col('accent')}; border-left: 6px solid {m.color}; }}"
                f"QPushButton:checked {{ border: 1px solid {col('accent')}; border-left: 6px solid {m.color};"
                f" background: {col('accent_bg')}; }}")
            b.setProperty("key", key)
            self.mat_group.addButton(b)
            grid.addWidget(b, n // 2, n % 2)
            if key == self.win.project.material:
                b.setChecked(True)
        lay.addLayout(grid)
        row = QHBoxLayout()
        self.thick = dspin(self.win.project.stock.thickness, 0.2, 500, 0.5, 1)
        lab = QLabel("Hur tjockt är materialet?")
        lab.setStyleSheet("font-size: 13px")
        row.addWidget(lab)
        row.addWidget(self.thick)
        row.addStretch()
        lay.addSpacing(10)
        lay.addLayout(row)
        mach = QLabel(f"Maskin: <b>{self.win.project.machine.name}</b> (byt under Material)")
        mach.setObjectName("sub")
        lay.addWidget(mach)
        hint = QLabel("Mät med ett skjutmått eller linjal. Bredd och längd räknas ut från filen, "
                      "men kan ändras senare under Material.")
        hint.setObjectName("sub")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch()
        return w

    def _page_what(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(title("Vad ska fräsen göra?", "Bocka i det du vill ha. Du kan välja flera."))
        self.what = {}
        self.what_text = {}
        self.what_depth = {}
        items = [
            ("drill", "🔩  Borra hålen", "Borrar alla runda hål rakt igenom"),
            ("pocket", "⬇  Gröp ur ytor", "Fräser bort materialet inuti de inre formerna"),
            ("vcarve", "✨  V-carve", "Gravyr med V-fräs där djupet följer bredden. Snyggast för text."),
            ("engrave", "✏  Gravera linjerna", "Fräser en grund linje längs alla linjer"),
            ("cut", "✂  Skär ut delen", "Skär runt den yttre kanten, rakt igenom. Små flikar håller kvar delen."),
        ]
        for key, text, sub in items:
            row = QHBoxLayout()
            cb = ToggleCard(text, sub)
            row.addWidget(cb, 1)
            self.what[key] = cb
            self.what_text[key] = (text, sub)
            if key in ("pocket", "engrave", "vcarve"):
                d = dspin({"pocket": 2.0, "engrave": 0.5, "vcarve": 3.0}[key], 0.1, 50, 0.5, 1)
                row.addWidget(QLabel("max djup" if key == "vcarve" else "djup"))
                row.addWidget(d)
                self.what_depth[key] = d
            lay.addLayout(row)
        self.what_info = QLabel()
        self.what_info.setObjectName("sub")
        lay.addWidget(self.what_info)
        lay.addStretch()
        return w

    def _page_quality(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(title("Hur stor och hur fin ska den bli?",
                            "Först fräses det mesta bort snabbt, sedan fräses ytan slät."))
        row = QHBoxLayout()
        lab = QLabel("Bredd på modellen")
        lab.setStyleSheet("font-size: 13px")
        self.m_width = dspin(50, 0.1, 5000, 5, 2)
        lab2 = QLabel("Djup (höjd på reliefen)")
        lab2.setStyleSheet("font-size: 13px")
        self.m_depth = dspin(5, 0.05, 1000, 0.5, 2)
        self._m_base = None             # (x, z, skala) när sidan visades
        self.m_width.valueChanged.connect(self._width_changed)
        self.m_depth.valueChanged.connect(self._update_size_warning)
        row.addWidget(lab)
        row.addWidget(self.m_width)
        row.addSpacing(20)
        row.addWidget(lab2)
        row.addWidget(self.m_depth)
        row.addStretch()
        lay.addLayout(row)
        self.m_info = QLabel()
        self.m_info.setWordWrap(True)
        self.m_info.setObjectName("sub")
        lay.addWidget(self.m_info)
        lay.addSpacing(10)
        self.q_group = QButtonGroup(self)
        for key, text, sub in (("fast", "🐇  Snabb", "Grova linjer, bra för att prova"),
                               ("normal", "🙂  Normal", "Bra balans mellan tid och yta"),
                               ("fine", "💎  Fin", "Slät yta, tar längre tid")):
            b = big_button(text, sub, checkable=True)
            b.setProperty("key", key)
            self.q_group.addButton(b)
            lay.addWidget(b)
            if key == "normal":
                b.setChecked(True)
        lay.addSpacing(6)
        # En stor av/på-knapp (lättare att träffa än en kryssruta)
        self.cut3d = ToggleCard("Skär loss delen efteråt",
                                "Rakt igenom längs konturen. Små hållflikar håller kvar varje del.")
        self.cut3d.setChecked(True)
        lay.addWidget(self.cut3d)
        lay.addStretch()
        return w

    def _page_tool(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.tool_title = title("Vilken fräs sitter i maskinen?",
                                "Välj den du har. ★ = rekommenderas för det här jobbet.")
        lay.addWidget(self.tool_title)
        self.tool_box = QVBoxLayout()
        lay.addLayout(self.tool_box)
        self.tool2_label = QLabel("Fräs för den släta ytan (finfräsning):")
        self.tool2_label.setStyleSheet("font-size: 13px; margin-top: 10px")
        lay.addWidget(self.tool2_label)
        self.tool2_box = QVBoxLayout()
        lay.addLayout(self.tool2_box)
        lay.addStretch()
        self.tool_group = QButtonGroup(self)
        self.tool2_group = QButtonGroup(self)
        return w

    def _page_done(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(title("Klart! 🎉", "Titta på simuleringen först, spara sedan G-koden."))
        self.done_info = QLabel()
        self.done_info.setWordWrap(True)
        self.done_info.setStyleSheet("font-size: 13px")
        lay.addWidget(self.done_info)
        b_sim = big_button("▶  Titta på simuleringen", "Se hur fräsen tar bort materialet")
        b_save = big_button("💾  Spara G-kod", "Filen som du öppnar i Candle eller UGS")
        b_close = big_button("🔧  Justera själv", "Stäng guiden och ändra detaljer i programmet")
        b_sim.clicked.connect(self._simulate)
        b_save.clicked.connect(self._save)
        b_close.clicked.connect(self.accept)
        for b in (b_sim, b_save, b_close):
            lay.addWidget(b)
        safety = QLabel("⚠ Använd skyddsglasögon. Barn ska alltid ha en vuxen med när maskinen kör.")
        safety.setStyleSheet(f"color: {col('warn')}; font-size: 13px; margin-top: 8px")
        safety.setWordWrap(True)
        lay.addWidget(safety)
        lay.addStretch()
        return w

    # ------------------------------------------------------------- navigering
    def _pages_in_order(self):
        if self.kind == "3d":
            return [self.p_file, self.p_material, self.p_quality, self.p_tool, self.p_done]
        if self.kind == "text":
            return [self.p_file, self.p_text, self.p_material, self.p_what, self.p_tool, self.p_done]
        return [self.p_file, self.p_material, self.p_what, self.p_tool, self.p_done]

    def _current_page(self):
        w = self.stack.currentWidget()
        return next((p for p, sa in self._wrap.items() if sa is w), w)

    def _show(self, page):
        self.stack.setCurrentWidget(self._wrap.get(page, page))
        pages = self._pages_in_order()
        n = pages.index(page) + 1 if page in pages else 1
        self.step_label.setText(f"Steg {n} av {len(pages)}")
        self.btn_back.setVisible(page is not self.p_file)
        self.btn_next.setVisible(page not in (self.p_file, self.p_done))
        self.btn_next.setText("Skapa fräsbanor ✓" if page is self.p_tool else "Nästa →")
        if page is self.p_what:
            self._prepare_what()
        elif page is self.p_tool:
            self._prepare_tools()
        elif page is self.p_quality:
            self._prepare_quality()

    def next(self):
        pages = self._pages_in_order()
        cur = self._current_page()
        if cur is self.p_text and not self._apply_text():
            return
        if cur is self.p_material:
            self._apply_material()
        if cur is self.p_what and not any(cb.isChecked() for cb in self.what.values()):
            QMessageBox.information(self, "Välj något", "Bocka i minst en sak som fräsen ska göra.")
            return
        if cur is self.p_tool:
            if not self._build():
                return
        i = pages.index(cur)
        self._show(pages[i + 1])

    def back(self):
        pages = self._pages_in_order()
        i = pages.index(self._current_page())
        self._show(pages[max(0, i - 1)])

    # ------------------------------------------------------------- logik
    def _choose_file(self, filt):
        start = self.win.settings.value("last_dir", str(Path.home()))
        fn, _ = QFileDialog.getOpenFileName(self, "Välj fil", start, filt)
        if fn:
            self._load(fn)

    def _choose_pcb(self):
        """Kretskort har en egen guide: den skapar hela projektet direkt."""
        w = self.win
        self.hide()
        if w.open_pcb():
            self.accept()
            w.generate()
        else:
            self.show()

    def _choose_image(self):
        start = self.win.settings.value("last_dir", str(Path.home()))
        fn, _ = QFileDialog.getOpenFileName(
            self, "Välj bild", start, "Bilder (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp)")
        if not fn:
            return
        w = self.win
        if not self._may_replace() or not w.open_image(fn):
            return
        self._new_job()
        self.kind = "3d" if w.model is not None else "2d"
        self.thick.setValue(w.project.stock.thickness)
        self._show(self.p_material)

    def _load(self, fn: str):
        w = self.win
        if not self._may_replace():
            return
        # Läs in först: går filen inte att läsa är det öppna projektet orört
        is3d = fn.lower().endswith(".stl")
        ok = w.load_model_file(fn) if is3d else w.load_drawing_file(fn)
        if not ok:
            return
        self._new_job()
        self.kind = "3d" if is3d else "2d"
        if is3d:
            self.thick.setValue(w.project.stock.thickness)   # så att modellen ryms
        self._show(self.p_material)

    def _apply_material(self):
        w = self.win
        b = self.mat_group.checkedButton()
        if b:
            w.project.material = b.property("key")
        s = w.project.stock
        s.thickness = self.thick.value()
        if self.kind == "text":
            w._apply_offset()
        if self.kind == "2d" and w.raw_drawing:
            # Materialet = ritningen + 5 mm runt om, ritningen centrerad
            x0, y0, x1, y1 = w.raw_bounds()
            s.width = round(x1 - x0 + 10, 1)
            s.height = round(y1 - y0 + 10, 1)
            w.project.drawing_offset = (5 - x0, 5 - y0)
            w._apply_offset()
        w.refresh_all(fit=True)

    def _prepare_what(self):
        d = self.win.drawing
        if d is None:
            return
        depth = sel.nesting_depth(d)
        outer = [i for i, n in depth.items() if n == 0]
        # Små runda hål direkt i delen borras, allt annat inuti gröps ur
        holes = [i for i in sel.circles(d)
                 if depth.get(i) == 1 and d.shapes[i].circle[2] * 2 <= 8.0]
        inner = sorted(i for i, n in depth.items() if n >= 1 and i not in holes)
        # Gravera: öppna linjer, eller alla former om ritningen bara har slutna former
        lines = sel.open_lines(d) or list(range(len(d.shapes)))
        closed = [i for i, s in enumerate(d.shapes) if s.closed]
        if self.kind == "text":
            # Text: bokstäverna är formerna. Skär ut = runt varje bokstav, gröp ur = bokstäverna.
            outer = [i for i, n in depth.items() if n == 0]
            holes = []
            inner = closed
        self._sets = {"cut": outer, "drill": holes, "pocket": inner, "engrave": lines,
                      "vcarve": closed}
        counts = {"cut": f"{len(outer)} yttre kontur(er)", "drill": f"{len(holes)} hål",
                  "pocket": f"{len(inner)} former", "engrave": f"{len(lines)} former",
                  "vcarve": f"{len(closed)} former"}
        for key, cb in self.what.items():
            cb.setEnabled(bool(self._sets[key]))
            if not self._sets[key]:
                cb.setChecked(False)
            text, sub = self.what_text[key]
            cb.set_label(f"{text}  ({counts[key]})", sub)
        # Förval: text = V-carve. Annars borra hål och skär ut, om det finns
        if self.kind == "text":
            for k, cb in self.what.items():
                cb.setChecked(k == "vcarve")
        elif not any(cb.isChecked() for cb in self.what.values()):
            self.what["drill"].setChecked(bool(holes))
            self.what["cut"].setChecked(bool(outer))
            self.what["engrave"].setChecked(not outer and bool(lines))
        self.what_info.setText("Ordningen blir: borra, gröpa ur, V-carve, gravera och sist skära ut, "
                               "så att delen sitter fast så länge som möjligt.")

    def _prepare_quality(self):
        w = self.win
        if w.model is None:
            return
        x, y, z = model_size(w.model)
        pl = w.project.model_placement
        # Modellen visas i 1:1 (eller den storlek den redan har). Djupet följer
        # bredden i samma proportion; det plattas aldrig till efter materialet.
        self._m_base = (x, z, pl.scale)
        for wd in (self.m_width, self.m_depth):
            wd.blockSignals(True)
        self.m_width.setValue(round(x * pl.scale, 2))
        self.m_depth.setValue(round(pl.depth or z * pl.scale, 2))
        for wd in (self.m_width, self.m_depth):
            wd.blockSignals(False)
        self._update_size_warning()

    def _quality_scale(self) -> float:
        """Skalan som bredden i guiden ger. Oförändrad bredd = samma skala som förut
        (rutan avrundar, och 1:1 ska förbli exakt 1:1)."""
        if self._m_base is None:
            return 1.0
        x, z, k = self._m_base
        if abs(self.m_width.value() - round(x * k, 2)) < 1e-6:
            return k
        return self.m_width.value() / max(x, 1e-6)

    def _width_changed(self, _v=None):
        if self._m_base is None:
            return
        x, z, k = self._m_base
        self.m_depth.blockSignals(True)
        self.m_depth.setValue(round(z * self._quality_scale(), 2))
        self.m_depth.blockSignals(False)
        self._update_size_warning()

    def _update_size_warning(self, _v=None):
        if self._m_base is None or not hasattr(self, "m_info"):
            return
        x, z, k = self._m_base
        k = self._quality_scale()
        s = self.win.project.stock
        d = self.m_depth.value()
        txt = "✓ 1:1, samma mått som i STL-filen." if abs(k - 1) < 1e-9 and \
            abs(d - round(z, 2)) < 0.006 else f"Storlek {k * 100:.4g} % av STL-filen."
        if d > s.thickness + 1e-6:
            txt += (f"\n⚠ Modellen är {d:.2f} mm djup men materialet bara {s.thickness:g} mm. "
                    "Bara den översta delen fräses. Gå tillbaka och ange tjockare material, "
                    "eller gör modellen mindre.")
        self.m_info.setText(txt)

    def _tool_buttons(self, box, group, recommended, filt=None):
        while box.count():
            it = box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for b in group.buttons():
            group.removeButton(b)
        for t in self.win.library.tools:
            if filt and not filt(t):
                continue
            star = "★ " if t.id == recommended else ""
            b = big_button(f"{star}{t.name}", "", checkable=True)
            b.setMinimumHeight(44)
            b.setProperty("tid", t.id)
            group.addButton(b)
            box.addWidget(b)
            if t.id == recommended:
                b.setChecked(True)
        if group.checkedButton() is None and group.buttons():
            group.buttons()[0].setChecked(True)

    def _prepare_tools(self):
        lib = self.win.library
        if self.kind == "3d":
            self.tool_title.findChildren(QLabel)[0].setText("Vilka fräsar har du?")
            self.tool_title.findChildren(QLabel)[1].setText(
                "Grovfräs: tar bort det mesta (planfräs). Finfräs: gör ytan slät (kulfräs).")
            self._tool_buttons(self.tool_box, self.tool_group, "flat3175",
                               lambda t: t.type in (FLAT, BALL))
            self._tool_buttons(self.tool2_box, self.tool2_group, "ball3175",
                               lambda t: t.type in (BALL, FLAT, VBIT))
            self.tool2_label.show()
        else:
            others = any(self.what[k].isChecked() for k in ("cut", "drill", "pocket", "engrave"))
            vc = self.what["vcarve"].isChecked()
            only_engrave = self.what["engrave"].isChecked() and not any(
                self.what[k].isChecked() for k in ("cut", "drill", "pocket", "vcarve"))
            labels = self.tool_title.findChildren(QLabel)
            labels[0].setText("Vilken fräs sitter i maskinen?")
            labels[1].setText("Välj den du har. ★ = rekommenderas för det här jobbet.")
            if vc and not others:
                rec = "vbit60" if lib.get("vbit60") else "vbit30"
                self._tool_buttons(self.tool_box, self.tool_group, rec, lambda t: t.type == VBIT)
            else:
                rec = "vbit30" if only_engrave else "flat3175"
                if lib.get(rec) is None:
                    rec = lib.tools[0].id
                self._tool_buttons(self.tool_box, self.tool_group, rec)
            if vc and others:
                self.tool2_label.setText("V-fräs för V-carve (byt fräs när den filen ska köras):")
                rec2 = "vbit60" if lib.get("vbit60") else "vbit30"
                self._tool_buttons(self.tool2_box, self.tool2_group, rec2, lambda t: t.type == VBIT)
                self.tool2_label.show()
            else:
                self._tool_buttons(self.tool2_box, self.tool2_group, "", lambda t: False)
                self.tool2_label.hide()

    def _build(self) -> bool:
        tb = self.tool_group.checkedButton()
        if tb is None:
            return False
        self._building = True
        self._build_cancelled = False
        self.btn_next.setEnabled(False)
        self.btn_back.setEnabled(False)
        try:
            return self._build_inner(tb)
        finally:
            self._building = False
            self.btn_next.setEnabled(True)
            self.btn_back.setEnabled(True)
            self.btn_cancel.hide()

    def _cancel_build(self):
        self._build_cancelled = True
        self.btn_cancel.setEnabled(False)
        self.win.cancel_generate()

    def reject(self):
        # Esc eller krysset medan banorna räknas: avbryt beräkningen först
        if getattr(self, "_building", False):
            self._cancel_build()
            return
        super().reject()

    def _build_inner(self, tb) -> bool:
        from .busy import busy
        w = self.win
        with busy(w, "Skapar bearbetningarna …"):
            self._make_operations(tb)
        self.btn_cancel.setEnabled(True)
        self.btn_cancel.show()
        ok = w.generate(wait=True)     # guiden visar tiden, så banorna behövs nu
        if not ok and self._build_cancelled:
            return False                # stanna på sidan, banorna räknas inte
        m = w.project.machine
        total = sum(tp.estimate_seconds(m.rapid_rate, m.accel, m.limits()) for tp in w.toolpaths)
        from .main_window import fmt_time
        ops = "".join(f"<li>{op.display_name()} – {w.library.get(op.tool_id).name}</li>"
                      for op in w.project.operations)
        warn = "".join(f"<li style='color:{col('warn')}'>{m}</li>"
                       for msgs in w.panel.warnings.values() for m in msgs)
        self.done_info.setText(
            f"Fräsningen tar ungefär <b>{fmt_time(total)}</b>.<ol>{ops}</ol>"
            + (f"<b>Bra att veta:</b><ul>{warn}</ul>" if warn else ""))
        return True

    def _make_operations(self, tb):
        w = self.win
        w.project.operations.clear()
        tool = w.library.get(tb.property("tid"))
        w.settings.setValue("last_tool", tool.id)
        s = w.project.stock
        if self.kind == "3d":
            from ..model3d import model_size as msize
            x, y, z = msize(w.model)
            pl = w.project.model_placement
            pl.scale = self._quality_scale()
            # Samma proportioner som filen om djupet inte ändrats för hand
            # (det plattas aldrig till för att materialet är tunnare)
            prop = round(z * pl.scale, 2)
            pl.depth = 0.0 if abs(self.m_depth.value() - prop) < 0.006 else self.m_depth.value()
            pl.rot_x = pl.rot_z = 0
            pl.x = pl.y = None
            # Materialet = modellen + 5 mm runt om
            s.width = round(x * pl.scale + 10, 1)
            s.height = round(y * pl.scale + 10, 1)
            q = self.q_group.checkedButton().property("key")
            w._apply_model()
            rough = w._add_3d_operation(ROUGH3D, tool)
            t2 = w.library.get(self.tool2_group.checkedButton().property("tid")) \
                if self.tool2_group.checkedButton() else tool
            fin = w._add_3d_operation(FINISH3D, t2)
            fin.stepover = {"fast": 0.3, "normal": 0.15, "fine": 0.08}[q]
            rough.stepover = {"fast": 0.6, "normal": 0.45, "fine": 0.4}[q]
            if q == "fast":
                rough.allowance = 0.5
            if q == "fine":
                fin.direction = "xw"     # höjdkurvor på de branta väggarna
            if self.cut3d.isChecked():
                # Skär ut med en fräs som når genom hela materialet (förr samma fräs
                # som grovfräsningen: en 2 mm-fräs med 8 mm skär i 10 mm material
                # lät skaftet gnida mot delens kant)
                from ..tools import reaching_tool, FLAT as _F
                cut_tool = reaching_tool(w.library.tools, tool if tool.type == _F else None,
                                         s.thickness)
                w.add_operation(PROFILE, select=False, tool=cut_tool, model_outline=True)
        else:
            order = [("drill", DRILL), ("pocket", POCKET), ("vcarve", VCARVE), ("engrave", PROFILE),
                     ("cut", PROFILE)]
            vtool = tool
            if self.tool2_group.checkedButton() is not None:
                vtool = w.library.get(self.tool2_group.checkedButton().property("tid")) or tool
            for key, kind in order:
                if not self.what[key].isChecked():
                    continue
                use = vtool if key == "vcarve" else tool
                if key == "cut" and tool.type != VBIT:
                    from ..tools import reaching_tool
                    use = reaching_tool(w.library.tools, tool, s.thickness + 0.3) or tool
                w.view2d.select_ids(self._sets[key])
                op = w.add_operation(kind, tool=use)
                if op is None:
                    continue
                op.tool_id = use.id
                from .operations import apply_tool_defaults
                apply_tool_defaults(op, use, w.project.material, w.project.machine)
                if key == "drill":
                    op.name = "Borra hål"
                    op.depth = s.thickness + 0.3
                elif key == "pocket":
                    op.name = "Gröp ur"
                    op.depth = min(self.what_depth["pocket"].value(), s.thickness)
                elif key == "vcarve":
                    op.name = "V-carve"
                    op.depth = min(self.what_depth["vcarve"].value(), s.thickness)
                    op.stepdown = max(op.stepdown or 0.5, 1.0)
                elif key == "engrave":
                    op.name = "Gravera"
                    op.side = ON
                    op.depth = min(self.what_depth["engrave"].value(), s.thickness)
                    op.tabs = 0
                else:
                    op.name = "Skär ut"
                    op.side = OUTSIDE
                    op.depth = s.thickness + 0.3     # lite djupare så att den går igenom
                    op.tabs = 4
                    op.tab_height = max(0.6, round(s.thickness * 0.3, 1))
            w.panel.refresh_list(0)
        w.refresh_all(fit=True)

    def _simulate(self):
        self.win.tabs.setCurrentWidget(self.win.simview)
        self.accept()
        self.win.simview.seek(0)
        self.win.simview.toggle_play()

    def _save(self):
        files = self.win.export_gcode()
        if files:
            self.accept()
