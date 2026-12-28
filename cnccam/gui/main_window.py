"""Huvudfönstret."""
from __future__ import annotations

import copy
import math
import sys

import numpy as np
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QSettings, QSize, QThread, Signal, QEventLoop, QEvent
from PySide6.QtGui import QAction, QKeySequence, QIcon
from PySide6.QtWidgets import QWidget, QSizePolicy, QProgressBar, QPushButton
from PySide6.QtWidgets import (QApplication, QMenu, QToolButton, QFileDialog, QLabel, QMainWindow, QMessageBox, QSplitter,
                               QTabWidget, QToolBar, QScrollArea, QHBoxLayout)

from .. import __version__
from ..i18n import tr
from .. import autosave, crashlog
from ..gcode import export
from ..geometry import Drawing, load_drawing
from ..project import (Operation, Project, PROFILE, POCKET, DRILL, OUTSIDE, ON, ROUGH3D,
                       OPS_3D, VCARVE, CHAMFER, ISOLATE, CLEAR_COPPER)
from ..tools import VBIT
from ..materials import get_material
from ..model3d import (load_stl, model_size, place, Grid, rasterize, ModelPlacement, UNITS,
                       UNIT_NAMES, unit_factor, guess_unit, stock_for_model, machine_warnings)
from .. import selection as sel
from ..tools import ToolLibrary
from .dialogs import StockDialog, ToolLibraryDialog, ModelDialog
from .operations import OperationPanel, apply_tool_defaults
from .view2d import DrawingView
from ..model3d import model_shapes
from .icons import icon
from .theme import css as theme_css
from .view3d import ToolpathView3D
from .stlclick import StlClickMixin
from .nestdialog import NestMixin
from .simview import SimulationView
from .busy import busy
from .. import jobs, progress

def _shape_key(s):
    """Lager, yta och omkrets: ändras inte när formen vrids eller flyttas."""
    pts = s.points
    d = np.diff(pts, axis=0)
    length = float(np.hypot(d[:, 0], d[:, 1]).sum())
    x, y = pts[:, 0], pts[:, 1]
    area = float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2) if s.closed else 0.0
    return (s.layer, round(area, 3), round(length, 3))


def _center(shapes):
    b = [s.bounds() for s in shapes]
    return ((min(v[0] for v in b) + max(v[2] for v in b)) / 2,
            (min(v[1] for v in b) + max(v[3] for v in b)) / 2)


GCODE_GLOB = "*.nc *.gcode *.ngc *.tap *.cnc *.gc"
GCODE_EXT = (".nc", ".gcode", ".ngc", ".tap", ".cnc", ".gc")
GERBER_GLOB = "*.gbr *.gtl *.gbl *.gko *.gm1 *.gml *.drl *.xln *.exc"


class GenerateWorker(QThread):
    """Räknar banorna i en egen tråd, så att programmet inte hänger sig."""
    progressed = Signal(float, str)
    finished_ok = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, snap, parent=None):
        super().__init__(parent)
        self.snap = snap
        self.reporter = progress.Reporter(lambda f, t: self.progressed.emit(f, t))

    def cancel(self):
        self.reporter.cancel()

    def run(self):
        progress.set_reporter(self.reporter)
        try:
            res = jobs.compute(self.snap)
        except progress.Cancelled:
            self.cancelled.emit()
        except Exception as e:      # ska inte hända, men visa felet i stället för att krascha
            import traceback
            crashlog.write("Fel i beräkningen:\n" + traceback.format_exc())
            self.failed.emit(str(e))
        else:
            self.finished_ok.emit(res)
        finally:
            progress.set_reporter(None)


def fmt_time(seconds: float) -> str:
    m, s = divmod(int(round(seconds)), 60)
    h, m = divmod(m, 60)
    return f"{h} h {m} min" if h else f"{m} min {s} s"


class MainWindow(StlClickMixin, NestMixin, QMainWindow):
    def __init__(self):
        super().__init__()
        self.resize(1280, 800)
        self.settings = QSettings("CNCCAM", "CNCCAM")
        self.library = ToolLibrary()
        from ..library import load_materials
        load_materials()                          # egna material (~/.cnccam/materials.json)
        from ..clamps import load_clamp_types
        load_clamp_types()                        # egna klamptyper (~/.cnccam/clamps.json)
        self._place_type = ""                     # klamptypen som placeras
        self.project = Project()
        self._machine_defaults(self.project)
        self.project_path: Path | None = None
        self.raw_drawing: Drawing | None = None   # ritningen som den lästes in
        self.drawing: Drawing | None = None       # ritningen förflyttad till sin plats
        self.model = None                         # STL-trianglar (originalläge)
        self.model_shapes = []                    # 2D-former ur modellen (kontur, plana ytor)
        self._segments = None
        self.placed_model = None                  # STL-trianglar placerade i materialet
        self.toolpaths = []

        # --- vyer
        self.view2d = DrawingView()
        self.view3d = ToolpathView3D()
        self.tabs = QTabWidget()
        self.tabs.setIconSize(QSize(16, 16))
        self.tabs.addTab(self.view2d, icon("tab2d"), "Ritning")
        self.tabs.addTab(self.view3d, icon("tab3d"), "Verktygsbanor 3D")
        self.simview = SimulationView()
        self.tabs.addTab(self.simview, icon("tabsim"), "Simulering")
        self.tabs.setDocumentMode(True)
        self.setStyleSheet(theme_css())
        self.tabs.currentChanged.connect(self._tab_changed)
        self._build_rotate_bar()
        self._init_stl_click()

        from .widgets import install_scroll_dialogs
        install_scroll_dialogs(QApplication.instance())
        self.panel = OperationPanel(self.library)
        self.panel.set_advanced(self.settings.value("advanced", False, type=bool))
        self.panel.chk_adv.toggled.connect(lambda on: self.settings.setValue("advanced", on))
        self.panel.chk_fit_stl.setChecked(self.fit_stock_to_stl())
        self.panel.chk_fit_stl.toggled.connect(self.set_fit_stock_to_stl)
        scroll = QScrollArea()
        scroll.setWidget(self.panel)
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(380)
        self.panel_scroll = scroll

        split = QSplitter()
        split.addWidget(scroll)
        split.addWidget(self.tabs)
        split.setStretchFactor(1, 1)
        self.setCentralWidget(split)

        self.status = QLabel()
        self.statusBar().addPermanentWidget(self.status)
        self.sel_label = QLabel()
        self.statusBar().addWidget(self.sel_label)

        # --- händelser
        self.panel.changed.connect(self.schedule_update)
        self.panel.current_changed.connect(self._op_selected)
        self.panel.use_selection.connect(self._use_selection)
        self.panel.add_text.connect(self.add_text)
        self.panel.cut_gaps.connect(self.add_gap_pass)
        self.panel.machine_selected.connect(self.select_machine)
        self.panel.material_selected.connect(self.select_material)
        self.panel.material_guide.connect(self.show_material_guide)
        self.panel.stock_size_changed.connect(self.set_stock_size)
        for kind, b in self.panel.btn_add.items():
            b.clicked.connect(lambda _=False, k=kind: self.add_operation(k))
        self.view2d.selection_changed.connect(self._selection_changed)
        self.view2d.layout_moved.connect(self.move_selection)
        self.view2d.tabs_moved.connect(self.move_tabs)
        self.view2d.selection_moved.connect(self.move_selection)
        self.view2d.figure_drawn.connect(self.add_figure)
        self.view2d.item_double_clicked.connect(self.edit_item_at)
        self.view2d.clamp_double_clicked.connect(self.edit_clamps)
        self.view2d.clamp_moved.connect(self.move_clamp)
        self.view2d.clamp_placed.connect(self.place_clamp_at)
        self.view2d.clamp_rotate.connect(self.rotate_clamp)
        self.view2d.clamp_delete.connect(self.delete_clamp)
        self.view2d.clamp_resized.connect(self.resize_clamp)
        self.view2d.delete_pressed.connect(self.delete_selected_items)
        self.view2d.draw_cancelled.connect(lambda: self.set_draw_mode(None))
        self.view2d.can_drag = self.can_drag_selection

        # Som i en slicer: ändringar räknar inte om banorna, det gör knappen Generera
        self._geom_version = 0          # ökas när ritning, modell eller material ändras
        self._gen_sigs: dict = {}       # signaturer för banorna som visas
        self._dirty = False
        # Ångra/gör om: projektet sparas en kort stund efter varje ändring
        from ..history import History
        self.history = History()
        self._restoring = False
        self._undo_timer = QTimer(self)
        self._undo_timer.setSingleShot(True)
        self._undo_timer.setInterval(400)
        self._undo_timer.timeout.connect(self._checkpoint)
        # Automatisk sparning: högst en gång var tredje sekund medan man arbetar
        self.autosave = autosave.AutoSave()
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.setInterval(3000)
        self._autosave_timer.timeout.connect(self.autosave_now)
        self._job: GenerateWorker | None = None
        self._job_ok = False
        self.dowel_warnings = []
        self.gen_bar = QProgressBar()
        self.gen_bar.setRange(0, 1000)
        self.gen_bar.setFixedWidth(260)
        self.gen_bar.setTextVisible(True)
        self.gen_bar.hide()
        self.gen_cancel = QPushButton("Avbryt")
        self.gen_cancel.setToolTip("Avbryt beräkningen. Banorna från förra gången ligger kvar.")
        self.gen_cancel.clicked.connect(self.cancel_generate)
        self.gen_cancel.hide()
        # Laddningsindikatorn: snurran längst ned till höger (och på Generera-knappen)
        from .busy import BusyBadge, BusyState
        self.busy_state = BusyState()
        self.busy_badge = BusyBadge(16)
        self.busy_badge.setObjectName("busybadge")
        self.statusBar().addPermanentWidget(self.busy_badge)
        self.busy_state.add(self.busy_badge)
        self._gen_spin_angle = 0.0
        self._gen_spin_timer = QTimer(self)
        self._gen_spin_timer.setInterval(40)
        self._gen_spin_timer.timeout.connect(self._spin_gen_button)
        self.statusBar().addPermanentWidget(self.gen_bar)
        self.statusBar().addPermanentWidget(self.gen_cancel)

        self._build_toolbar()
        self._build_menubar()
        self.panel.set_operations(self.project.operations)
        self._update_title()
        self.refresh_all(fit=True)
        self.reset_history()
        self._mark_saved()

    # ------------------------------------------------------------- meny
    def _build_toolbar(self):
        tb = QToolBar("Verktyg")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        tb.setIconSize(QSize(20, 20))
        tb.setObjectName("mainbar")
        self.addToolBar(tb)
        self.toolbar = tb
        self._tb_compact = None
        self.acts = {}

        def act(text, slot, key=None, tip=None, ic=None):
            text, tip = tr(text), tr(tip)
            a = QAction(icon(ic) if ic else QIcon(), text, self)
            a.triggered.connect(slot)
            if key:
                a.setShortcut(QKeySequence(key))
            if tip:
                a.setToolTip(f"{text}: {tip}" if key is None else f"{text} ({key}): {tip}")
            tb.addAction(a)
            if ic:
                self.acts[ic] = a
            return a

        guide = act("Guide", self.show_guide, "Ctrl+G",
                    "Steg för steg: från fil till färdig G-kod", "guide")
        tb.widgetForAction(guide).setObjectName("guidebtn")
        tb.addSeparator()
        act("Ny", self.new_project, "Ctrl+N", "Börja om med ett tomt projekt", "new")
        act("Öppna", self.open_any, "Ctrl+O", "Ritning (DXF, SVG), 3D-modell (STL), bild, Gerber eller projekt", "open")
        act("Spara", self.save_project, "Ctrl+S", "Spara projektet", "save")
        act("Rensa fil", self.clear_loaded_file, "Ctrl+W",
            "Ta bort den inlästa filen (STL, ritning, bild eller kretskort) och börja om. "
            "Material, maskin, verktyg och egna texter är kvar.", "clearfile")
        tb.addSeparator()
        act("Material", lambda: self.edit_stock("material"), None,
            "Material, storlek, tjocklek och nollpunkt", "material")
        act("CNC-fräs", lambda: self.edit_stock("machine"), None,
            "Maskinen: GRBL-inställningar, arbetsområde, verktygsbyte och glapp", "machine")
        self.act_model = act("3D-modell", self.edit_model, None,
                             "Storlek, djup och vridning på 3D-modellen", "model")
        act("Verktyg", self.edit_tools, "Ctrl+T", "Verktygsbiblioteket", "tools")
        act("Tvåsidig", self.edit_two_sided, None,
            "Fräsa från båda sidor: styrhål och spegling", "flip")
        act("Runt om", self.edit_rotary, None,
            "Fräsa en 3D-modell runt om: stången vrids för hand ett kvarts varv per sida", "rotate")
        act("Sond", self.edit_probe, None,
            "Höjdkarta: mät ytan med sonden och låt G-koden följa den (PCB, gravyr)", "probe")
        tb.addSeparator()
        self._build_select_menu(tb)
        tb.addSeparator()
        self.act_gen = act("Generera", self.generate, "Ctrl+R",
                           "Räkna fram verktygsbanorna (som Slice i en 3D-skrivare). "
                           "Ändringar räknas inte om förrän du trycker här.", "generate")
        tb.widgetForAction(self.act_gen).setObjectName("genbtn")
        act("Simulera", lambda: self.tabs.setCurrentWidget(self.simview), "F5",
            "Visa hur materialet fräses bort", "simulate")
        exp = act("Spara G-kod", self.export_gcode, "Ctrl+E", "Filen som maskinen kör", "export")
        tb.widgetForAction(exp).setObjectName("exportbtn")
        act("Skicka", self.show_machine, "Ctrl+M",
            "Skicka G-koden direkt till maskinen via USB (i stället för att spara fil)", "send")
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        self._build_language_button(tb)
        act("Hjälp", self.show_help, "F1", "Så här gör du", "help")

    def _build_menubar(self):
        """Menyraden: allt som finns i verktygsfältet och panelerna, samt språk."""
        from .. import i18n
        mb = self.menuBar()
        A = self.acts

        def add(menu, text, slot, key=None, ic=None):
            a = QAction(icon(ic) if ic else QIcon(), text, self)
            if key:
                a.setShortcut(QKeySequence(key))
            a.triggered.connect(slot)
            menu.addAction(a)
            return a

        m = mb.addMenu("Arkiv")
        for k in ("new", "open", "save"):
            m.addAction(A[k])
        m.addAction(A["clearfile"])
        add(m, "Spara som …", self.save_project_as, "Ctrl+Shift+S")
        add(m, "Ta tillbaka osparat arbete …", lambda: self.offer_recovery(ask_empty=True))
        add(m, "Öppna kretskort (Gerber) …", self.open_pcb, None, "pcb")
        add(m, "Öppna G-kod (simulera och skicka) …", lambda: self.open_gcode(), "Ctrl+Shift+O", "simulate")
        m.addSeparator()
        m.addAction(A["export"])
        m.addSeparator()
        add(m, "Avsluta", self.close, "Ctrl+Q")

        m = mb.addMenu("Redigera")
        self.act_undo = add(m, "Ångra", self.undo, "Ctrl+Z")
        self.act_redo = add(m, "Gör om", self.redo, "Ctrl+Y")
        self.act_redo.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        m.aboutToShow.connect(self._update_undo_actions)
        m.addSeparator()
        m.addMenu(self.select_menu)
        self.select_menu.setTitle("Markera")
        m.addSeparator()
        p = self.panel
        self.menu_op_acts = [
            add(m, "Flytta upp bearbetningen", p.btn_up.click, None, "up"),
            add(m, "Flytta ner bearbetningen", p.btn_down.click, None, "down"),
            add(m, "Ta bort bearbetningen", p.btn_del.click, None, "delete")]
        m.aboutToShow.connect(lambda: [a.setEnabled(b.isEnabled()) for a, b in
                                       zip(self.menu_op_acts, (p.btn_up, p.btn_down, p.btn_del))])

        m = mb.addMenu("Visa")
        for i in range(self.tabs.count()):
            add(m, self.tabs.tabText(i), lambda _=False, i=i: self.tabs.setCurrentIndex(i))
        m.addSeparator()
        V = self.view_acts
        V["move"].setCheckable(True)
        for k, text in (("fit", "Zooma (visa allt)"), ("ccw", "Vrid 90° moturs"),
                        ("cw", "Vrid 90° medurs"), ("any", "Vrid en valfri vinkel …"),
                        ("move", "Flytta allt (dra med musen)"), ("center", "Centrera på materialet"),
                        ("refresh", "Uppdatera vy")):
            V[k].setText(text)
            m.addAction(V[k])

        m = mb.addMenu("Projekt")
        for k in ("material", "machine", "model", "tools", "flip", "rotate", "probe"):
            m.addAction(A[k])
        add(m, "Placera delar tätt …", self.nest_layout, "Ctrl+D", "nest")
        add(m, "Materialguide (skärdata) …", self.show_material_guide, None, "material")
        m.addSeparator()
        pm = m.addMenu(icon("draw_clamp"), "Placera spännjärn")
        pm.aboutToShow.connect(lambda pm=pm: self._fill_clamp_menu(pm, full=False))
        add(m, "Rita spännjärn", lambda: self.set_draw_mode("clamp"), None, "draw_clamp")
        self.act_clamps = add(m, "Spännjärn …", lambda: self.edit_clamps(), None, "draw_clamp")
        add(m, "Klampbibliotek …", self.edit_clamp_library, None, "draw_clamp")

        m = mb.addMenu("Bearbetning")
        op_acts = []
        for kind, b in p.btn_add.items():
            op_acts.append((add(m, b.text(), lambda _=False, k=kind: self.add_operation(k)), b))
            op_acts[-1][0].setIcon(b.icon())
        m.addSeparator()
        a = add(m, p.btn_text.text(), self.add_text)
        a.setIcon(p.btn_text.icon())
        m.aboutToShow.connect(lambda: [a.setEnabled(b.isEnabled()) for a, b in op_acts])
        m.addSeparator()
        m.addAction(A["generate"])
        m.addAction(A["simulate"])

        m = mb.addMenu("Maskin")
        add(m, "Kontroll före körning …", self.show_preflight, "F6", "generate")
        m.addAction(A["send"])
        m.addAction(A["machine"])
        m.addSeparator()
        add(m, "Planfräsa offerskivan …", self.surface_spoilboard, None, "pocket")

        m = mb.addMenu("Inställningar")
        lm = m.addMenu(icon("language"), "Språk / Language")
        self.lang_menu_acts = {}
        from PySide6.QtGui import QActionGroup
        group = QActionGroup(lm)
        group.setExclusive(True)          # bara ett språk kan vara valt
        chosen = self._chosen_language()
        for code, name in i18n.LANGUAGES.items():
            a = lm.addAction(name)
            a.setCheckable(True)
            group.addAction(a)
            a.setChecked(code == chosen)
            a.triggered.connect(lambda _=False, c=code: self.set_language(c))
            self.lang_menu_acts[code] = a
        from . import theme
        tm = m.addMenu("Tema")
        self.theme_menu_acts = {}
        tgroup = QActionGroup(tm)
        tgroup.setExclusive(True)
        for code, name in theme.THEMES.items():
            a = tm.addAction(name)
            a.setCheckable(True)
            tgroup.addAction(a)
            a.setChecked(code == theme.current())
            a.triggered.connect(lambda _=False, c=code: self.set_theme(c))
            self.theme_menu_acts[code] = a

        m = mb.addMenu("Hjälp")
        m.addAction(A["help"])
        m.addAction(A["guide"])
        add(m, "Öppna loggmappen", self.open_log_folder)

    def save_project_as(self):
        return self.save_project(ask_name=True)

    def _build_language_button(self, tb):
        """Språkval: Svenska / English. Sparas och gäller efter omstart."""
        from .. import i18n
        btn = QToolButton()
        btn.setObjectName("langbtn")
        btn.setIcon(icon("language"))
        btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        btn.setPopupMode(QToolButton.InstantPopup)
        btn.setText(i18n.LANGUAGES[i18n.current()])
        btn.setToolTip("Språk / Language")
        menu = QMenu(btn)
        from PySide6.QtGui import QActionGroup
        group = QActionGroup(menu)
        group.setExclusive(True)          # bara ett språk kan vara valt
        self.lang_button_acts = {}
        chosen = self._chosen_language()
        for code, name in i18n.LANGUAGES.items():
            a = menu.addAction(name)
            a.setCheckable(True)
            group.addAction(a)
            a.setChecked(code == chosen)
            a.triggered.connect(lambda _=False, c=code: self.set_language(c))
            self.lang_button_acts[code] = a
        btn.setMenu(menu)
        self.lang_button = btn
        tb.addWidget(btn)

    # Verktygsfältet anpassar sig till fönstrets bredd: text under ikonerna när
    # det får plats, annars bara ikoner (texten syns som verktygstips). Får inte
    # ens ikonerna plats visar Qt en »-knapp med resten.
    def _toolbar_width(self, mode: int) -> int:
        """0 = stora knappar med text, 1 = tätare med text, 2 = bara ikoner."""
        tb = self.toolbar
        tb.setProperty("compact", mode > 0)
        for w in [tb] + tb.findChildren(QToolButton):
            w.style().unpolish(w)
            w.style().polish(w)
        tb.setToolButtonStyle(Qt.ToolButtonIconOnly if mode == 2 else Qt.ToolButtonTextUnderIcon)
        tb.setIconSize(QSize(20, 20) if mode == 0 else QSize(18, 18))
        for b in tb.findChildren(QToolButton):
            b.setToolButtonStyle(tb.toolButtonStyle())
        g = tb.geometry()
        tb.adjustSize()
        width = tb.sizeHint().width()
        tb.setGeometry(g)          # fönstret lägger ut fältet över hela bredden
        return width

    def _fit_toolbar(self):
        if not hasattr(self, "_tb_widths"):
            self._tb_widths = [self._toolbar_width(m) for m in (0, 1)]
            self._tb_compact = 1
        mode = next((m for m, w in enumerate(self._tb_widths) if self.width() >= w + 8), 2)
        if mode != self._tb_compact:
            self._tb_compact = mode
            self._toolbar_width(mode)

    def showEvent(self, ev):
        super().showEvent(ev)
        if not getattr(self, "_fields_fixed", False):
            # Med stilmallen kan fälten tryckas ihop under sin naturliga höjd när
            # vänsterpanelen är lång: lås dem vid den höjd de själva vill ha
            self._fields_fixed = True
            from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QLineEdit
            from .widgets import StepoverEdit   # sköter sina egna bredder
            self.panel.ensurePolished()
            fields = [w for cls in (QAbstractSpinBox, QComboBox, QLineEdit)
                      for w in self.panel.findChildren(cls)]
            for w in fields:
                if not isinstance(w.parent(), (QAbstractSpinBox, QComboBox)):
                    w.setMinimumHeight(w.sizeHint().height())
                if not isinstance(w.parent(), (QAbstractSpinBox, QComboBox, StepoverEdit)) \
                        and not isinstance(w, QLineEdit):
                    # Långa namn och texter (verktyg, "Hela djupet …") ska inte göra
                    # panelen bredare än fönstret: fälten tar den bredd som finns
                    sp = w.sizePolicy()
                    sp.setHorizontalPolicy(QSizePolicy.Ignored)
                    w.setSizePolicy(sp)
                    # Smalare än så klipps texten: då rullar panelen i sidled i stället
                    w.setMinimumWidth(max(w.minimumWidth(), 150 if isinstance(w, QComboBox) else 70))
            # Avklippt text i en listruta: hela texten syns när musen hålls över den
            for c in self.panel.findChildren(QComboBox):
                if not c.toolTip():
                    c.setToolTip(c.currentText())
                    c.currentTextChanged.connect(c.setToolTip)
            # Panelen ska följa rullningsytans bredd även efter ändringen
            QTimer.singleShot(0, lambda: self.panel.resize(
                self.panel_scroll.viewport().width(), self.panel.height()))

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if getattr(self, "toolbar", None) is not None:
            self._fit_toolbar()

    def set_theme(self, code: str):
        """Mörkt eller ljust tema. Sparas och gäller efter omstart (som språket)."""
        from . import theme
        theme.save_theme(code, self.settings)
        for c, a in getattr(self, "theme_menu_acts", {}).items():
            a.setChecked(c == code)
        if code != theme.current():
            self.statusBar().showMessage("Temat byts nästa gång POcam startas.", 8000)

    def _chosen_language(self) -> str:
        """Språket som är valt (sparat), även om det gäller först efter omstart."""
        from .. import i18n
        try:
            return i18n.saved_language(self.settings)
        except Exception:
            return i18n.current()

    def set_language(self, code: str):
        """Välj språk. Precis ett språk är markerat, i verktygsfältet och i menyn."""
        from .. import i18n
        before = self._chosen_language()
        i18n.save_language(code, self.settings)
        # Markeringen uppdateras alltid, även när man väljer tillbaka det språk som
        # gäller nu (förr kunde både Svenska och English då vara markerade)
        for acts in (getattr(self, "lang_button_acts", {}), getattr(self, "lang_menu_acts", {})):
            for c, a in acts.items():
                a.setChecked(c == code)
        self.lang_button.setText(i18n.LANGUAGES[code])
        if code == before:
            return
        if code == i18n.current():
            msg = ("POcam fortsätter på svenska." if code == "sv"
                   else "POcam stays in English.")
        else:
            msg = ("Språket blir svenska nästa gång POcam startar." if code == "sv"
                   else "The language will be English the next time POcam starts.")
        # Texten står redan på det nya språket och finns inte i katalogen
        QMessageBox.information(self, "Språk / Language", msg)

    def _build_select_menu(self, tb):
        btn = QToolButton()
        btn.setText("Markera")
        btn.setIcon(icon("select"))
        btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        btn.setToolTip("Markera former: yttre konturer, hål, cirklar, lager …")
        btn.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(btn)
        self.select_menu = menu

        def add(text, fn, key=None, tip=None):
            a = menu.addAction(text)
            a.triggered.connect(fn)
            if key:
                a.setShortcut(QKeySequence(key))
                self.addAction(a)   # så att kortkommandot fungerar även när menyn är stängd
            if tip:
                a.setToolTip(tip)
            return a

        add("Allt", self.view2d.select_all, "Ctrl+A")
        add("Bara yttre konturer", lambda: self._select_by(sel.outer_contours), "Ctrl+Shift+Y",
            "Slutna former som inte ligger inuti någon annan form")
        add("Bara inre konturer (hål)", lambda: self._select_by(sel.inner_contours), "Ctrl+Shift+I")
        add("Alla cirklar", lambda: self._select_by(sel.circles), "Ctrl+Shift+C")
        add("Öppna linjer", lambda: self._select_by(sel.open_lines))
        add("Liknande som markerade", self._select_similar, "Ctrl+Shift+L",
            "Samma typ och storlek, t.ex. alla hål med samma diameter")
        self.layer_menu = menu.addMenu("Lager")
        menu.addSeparator()
        add("Invertera markering", self._select_invert, "Ctrl+I")
        add("Avmarkera", lambda: self.view2d.select_ids([]), "Esc")
        menu.aboutToShow.connect(self._fill_layer_menu)
        btn.setMenu(menu)
        tb.addWidget(btn)

    def _select_by(self, fn, add=False):
        if self.drawing is None:
            return
        ids = fn(self.drawing)
        if QApplication.keyboardModifiers() & Qt.ShiftModifier:
            ids = sorted(set(ids) | set(self.view2d.selected_ids()))
        self.view2d.select_ids(ids)

    def _select_similar(self):
        if self.drawing is None:
            return
        cur = self.view2d.selected_ids()
        if not cur:
            QMessageBox.information(self, "Liknande", "Markera först en form, t.ex. ett hål.")
            return
        self.view2d.select_ids(sel.similar(self.drawing, cur))

    def _select_invert(self):
        if self.drawing is None:
            return
        cur = set(self.view2d.selected_ids())
        self.view2d.select_ids([i for i in range(len(self.drawing.shapes)) if i not in cur])

    def _fill_layer_menu(self):
        self.layer_menu.clear()
        if self.drawing is None:
            return
        for layer in sel.layers(self.drawing):
            a = self.layer_menu.addAction(layer)
            a.triggered.connect(lambda _=False, l=layer: self._select_by(
                lambda d: sel.on_layer(d, l)))

    # ------------------------------------------------------------- projekt
    def _machine_defaults(self, project):
        """Glappet hör till maskinen, inte projektet: nya projekt får det senast inställda."""
        for k in ("backlash_x", "backlash_y"):
            if not self.settings.contains(k):
                continue
            try:
                setattr(project.machine, k, float(self.settings.value(k, 0.0)))
            except (TypeError, ValueError):
                pass

    def new_project(self):
        if not self._confirm_discard():
            return
        self.project = Project()
        self._machine_defaults(self.project)
        self.project_path = None
        self.raw_drawing = self.drawing = None
        self.model = self.placed_model = None
        self.model_shapes = []
        self._segments = None
        self._reset_results()
        self.panel.set_operations(self.project.operations)
        self._update_title()
        self.refresh_all(fit=True)
        self.reset_history()
        self._mark_saved()

    def _mark_saved(self):
        """Projektet är likadant som på disken (eller nytt och tomt)."""
        self._saved_state = self.project.to_json()
        self._autosave_timer.stop()
        self.autosave.clear()

    def has_unsaved_changes(self) -> bool:
        """Finns det arbete som inte sparats? En bara inläst fil räknas inte."""
        p = self.project
        if not (p.operations or p.texts or p.clamps or p.nest):
            return False
        return p.to_json() != getattr(self, "_saved_state", None)

    # ------------------------------------------------------------- automatisk sparning
    def autosave_now(self):
        """Skriv osparat arbete till ~/.cnccam/autosave (aldrig till projektfilen)."""
        self._autosave_timer.stop()
        if not self.has_unsaved_changes():
            self.autosave.clear()
            return
        warned = bool(self.autosave.error)
        if not self.autosave.write(self.project.to_json(), self.project_path or "") and not warned:
            crashlog.note(f"Automatisk sparning misslyckades: {self.autosave.error}")
            self.statusBar().showMessage(
                f"⚠ Automatisk sparning fungerar inte: {self.autosave.error}", 15000)

    def offer_recovery(self, ask_empty: bool = False) -> bool:
        """Finns osparat arbete från en körning som kraschade? Fråga om det ska tas
        tillbaka. True = ett projekt togs tillbaka."""
        found = autosave.find()
        if not found and ask_empty:
            QMessageBox.information(self, "Osparat arbete", "Det finns inget osparat arbete "
                                    "att ta tillbaka.")
        for saved in found:
            choice = self._ask_recover(saved)
            if choice == "later":
                return False
            if choice == "drop":
                autosave.discard(saved)
            elif self._confirm_discard() and self.recover(saved):
                return True
            else:
                return False
        return False

    def _ask_recover(self, saved) -> str:
        box = QMessageBox(QMessageBox.Question, "Osparat arbete",
                          f"POcam stängdes innan {saved.name} var sparat. Arbetet från "
                          f"{saved.when()} finns kvar. Vill du ta tillbaka det?",
                          QMessageBox.NoButton, self)
        back = box.addButton("Ta tillbaka", QMessageBox.AcceptRole)
        drop = box.addButton("Kasta", QMessageBox.DestructiveRole)
        later = box.addButton("Fråga nästa gång", QMessageBox.RejectRole)
        box.setDefaultButton(back)
        box.setEscapeButton(later)
        box.exec()
        return {back: "restore", drop: "drop"}.get(box.clickedButton(), "later")

    def recover(self, saved) -> bool:
        """Öppna det osparade arbetet. Det räknas som osparat tills man trycker Spara."""
        try:
            project = Project.from_json(saved.project)
            self._machine_defaults(project)
        except Exception as e:
            QMessageBox.warning(self, "Kunde inte öppna projektet", str(e))
            return False
        path = Path(saved.project_path) if saved.project_path else None
        self._adopt_project(project, path, path.parent if path else Path.home())
        self._saved_state = None
        self.autosave_now()                  # skriv det som vårt eget innan det gamla tas bort
        if not self.autosave.error:
            autosave.discard(saved)
        self.statusBar().showMessage("Arbetet är tillbaka. Spara det med Ctrl+S.", 10000)
        return True

    def _ask_save(self) -> bool:
        """Spara / Spara inte / Avbryt. True = det går bra att lämna projektet."""
        name = self.project_path.name if self.project_path else "Nytt projekt"
        box = QMessageBox(QMessageBox.Question, "Osparade ändringar",
                          f"Projektet {name} har ändringar som inte är sparade. Vill du spara dem?",
                          QMessageBox.NoButton, self)
        save = box.addButton("Spara", QMessageBox.AcceptRole)
        drop = box.addButton("Spara inte", QMessageBox.DestructiveRole)
        cancel = box.addButton("Avbryt", QMessageBox.RejectRole)
        box.setDefaultButton(save)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is save:
            return self.save_project()
        return box.clickedButton() is drop

    def _confirm_discard(self) -> bool:
        """Fråga om osparade ändringar innan projektet byts eller programmet stängs."""
        return not self.has_unsaved_changes() or self._ask_save()

    def open_any(self):
        start = self.settings.value("last_dir", str(Path.home()))
        fn, _ = QFileDialog.getOpenFileName(
            self, "Öppna", start,
            f"Allt som kan öppnas (*.dxf *.svg *.stl *.cncp *.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp {GERBER_GLOB} {GCODE_GLOB});;"
            "Ritningar (*.dxf *.svg);;3D-modeller (*.stl);;"
            f"Färdig G-kod: simulera och skicka ({GCODE_GLOB});;"
            f"Kretskort: Gerber och borrfiler ({GERBER_GLOB});;"
            "Bilder: relief, litofan eller logga (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp);;"
            "Projekt (*.cncp)")
        if fn:
            self.open_path(fn)

    def open_path(self, fn: str) -> bool:
        crashlog.note(f"Öppnar {fn}")
        ext = Path(fn).suffix.lower()
        if ext == ".cncp":
            return self._confirm_discard() and self.load_project_file(fn)
        if ext == ".stl":
            return self.load_model_file(fn)
        if ext in GCODE_EXT:
            return self.open_gcode(fn)
        from ..pcb import is_gerber_path
        if is_gerber_path(fn) or Path(fn).is_dir():
            return self.open_pcb(fn)
        from ..image import IMAGE_EXT
        if ext in IMAGE_EXT:
            return self.open_image(fn)
        return self.load_drawing_file(fn)

    def open_gcode(self, fn: str | None = None) -> bool:
        """Färdig G-kod (från POcam eller ett annat CAM-program): visa, simulera
        och skicka den. Projektet som är öppet påverkas inte."""
        if fn is None:
            start = self.settings.value("last_dir", str(Path.home()))
            fn, _ = QFileDialog.getOpenFileName(self, "Öppna G-kod", start,
                                                f"G-kod ({GCODE_GLOB});;Alla filer (*)")
            if not fn:
                return False
        from .gcodewindow import GcodeWindow
        try:
            with busy(self, f"Läser in {Path(fn).name} …"):
                win = GcodeWindow(self, fn)
        except Exception as e:
            QMessageBox.warning(self, "Kunde inte läsa G-koden", str(e))
            return False
        self.settings.setValue("last_dir", str(Path(fn).parent))
        self.gcode_win = win
        win.show()
        win.raise_()
        return True

    def send_external_jobs(self, jobs, name: str):
        """Skicka färdig G-kod (från fönstret Öppna G-kod) i stället för projektets banor."""
        from .machine import MachineWindow
        if getattr(self, "machine_win", None) is None:
            self.machine_win = MachineWindow(self)
            self.machine_win.position.connect(self._machine_pos)
            self.machine_win.probe_map_ready.connect(self._update_status)
        if self.machine_win.sender.streaming:
            QMessageBox.information(self, "Ett jobb körs", "Vänta tills jobbet som körs är klart.")
            return False
        self.machine_win.load_external(jobs, name)
        self.machine_win.show()
        self.machine_win.raise_()
        return True

    def open_pcb(self, fn: str | None = None) -> bool:
        """Kretskortsguiden: Gerber och borrfiler blir ett nytt projekt."""
        from .pcbdialog import PcbDialog
        from .. import pcb
        if not fn:
            start = self.settings.value("last_dir", str(Path.home()))
            fn, _ = QFileDialog.getOpenFileName(
                self, "Kretskort: välj en Gerber-fil (de andra lagren hittas själv)", start,
                f"Gerber och borrfiler ({GERBER_GLOB});;Alla filer (*)")
            if not fn:
                return False
        if not self._confirm_discard():
            return False
        dlg = PcbDialog(fn, self.library, self)
        if not dlg.exec() or dlg.board is None:
            return False
        self.settings.setValue("last_dir", str(dlg.folder))
        with busy(self, "Skapar kretskortsprojektet …"):
            project, drawing, warnings = pcb.make_project(dlg.board, self.library, dlg.options,
                                                          machine=self.project.machine)
        try:
            self.library.save()       # borrar som lades till för hålen
        except Exception:
            pass
        self.panel.lib = self.library
        self.project = project
        self.project_path = None
        self.raw_drawing = drawing
        self.model = self.placed_model = None
        self.model_shapes = []
        self._segments = None
        self._reset_results()
        with busy(self, "Förbereder kretskortet …"):
            self._apply_offset()
            self.panel.set_operations(self.project.operations)
            self._update_title()
            self.refresh_all(fit=True)
        if warnings:
            QMessageBox.information(self, "Kretskortet", "\n\n".join(warnings[:8]))
        self.statusBar().showMessage(
            f"Kretskort: {len(project.operations)} bearbetningar. Tryck Generera (Ctrl+R).", 8000)
        return True

    def open_image(self, fn: str) -> bool:
        """Bild → relief/litofan (3D-modell) eller konturer (ritning)."""
        from .imagedialog import ImageDialog
        from .. import image as ci
        try:
            dlg = ImageDialog(fn, self.project.stock, self)
        except Exception as e:
            QMessageBox.warning(self, "Kunde inte läsa bilden", str(e))
            return False
        if not dlg.exec():
            return False
        self.settings.setValue("last_dir", str(Path(fn).parent))
        out = dlg.out_path
        if dlg.result_mode == ci.VECTOR:
            return self.load_drawing_file(out, place=True)
        tris = load_stl(out)
        x, y, z = model_size(tris)
        s = self.project.stock
        s.width = max(s.width, math.ceil(x + 10))
        s.height = max(s.height, math.ceil(y + 10))
        if s.thickness < z:
            s.thickness = math.ceil(z * 2) / 2
        pl = self.project.model_placement
        pl.scale, pl.rot_x, pl.rot_z, pl.depth, pl.top_offset = 1.0, 0, 0, 0.0, 0.0
        pl.orient = None
        pl.unit = "mm"
        pl.x = pl.y = None
        if dlg.result_mode == ci.LITHOPHANE:
            # Litofanens baksida är materialets plana undersida, så materialet ska
            # vara precis så tjockt som litofanen.
            s.thickness = round(z, 2)
        ok = self.load_model_file(out, fit=False)
        if ok:
            self.statusBar().showMessage(
                f"{Path(out).name}: {x:.1f} × {y:.1f} mm, {z:.2f} mm djup. Lägg till "
                "3D grov och 3D finish (eller kör guiden).", 8000)
        return ok

    def load_model_file(self, fn: str, fit: bool = True) -> bool:
        """Läs in en STL-fil. Modellen hamnar alltid i 1:1 (aldrig skalad eller
        tillplattad), och materialet får modellens storlek plus 5 mm runt om.

        ``fit=False``: behåll placeringen och materialet som de är (används när
        bilddialogen redan har ställt in allt)."""
        try:
            with busy(self, f"Läser in {Path(fn).name} …"):
                raw = load_stl(fn)
        except Exception as e:
            QMessageBox.warning(self, "Kunde inte läsa 3D-modellen", str(e))
            return False
        # En ny fil ersätter den gamla (ritning, modell, kretskort) helt.
        # Utan fit har bilddialogen redan ställt in placeringen: behåll den.
        self._drop_loaded_file(keep_placement=not fit)
        pl = self.project.model_placement
        unit = "mm"
        if fit:
            guess = guess_unit(model_size(raw))
            if guess:
                unit = self.ask_stl_unit(Path(fn).name, model_size(raw), guess)
        else:
            unit = pl.unit if pl.unit in UNITS else "mm"
        self.settings.setValue("last_dir", str(Path(fn).parent))
        k = unit_factor(unit)
        tris = raw * k if k != 1.0 else raw
        self.model = tris
        pl.unit = unit
        self.project.model_path = str(Path(fn).resolve())
        with busy(self, "Förbereder 3D-modellen …"):
            grew = self.place_model_true_scale() if fit else []
            self._apply_model()
            self.refresh_all(fit=True)
        x, y, z = model_size(tris)
        msg = (f"Läste in {Path(fn).name}: {len(tris)} trianglar, "
               f"{x:.1f} × {y:.1f} × {z:.1f} mm")
        if unit != "mm":
            msg += f" (filen var i {UNIT_NAMES[unit]})"
        msg += f". {self.scale_status()[0]}."
        if grew:
            msg += ((" Materialet anpassades efter modellen: " if self.fit_stock_to_stl()
                    else " Materialet gjordes större så att modellen ryms: ")
                   + ", ".join(grew) + ".")
        msg += " Klicka på modellen i 3D-fliken för att fräsa en ficka, ett hål eller en yta."
        self.statusBar().showMessage(msg, 12000)
        if fit:
            warn = machine_warnings((x, y, z), self.project.machine)
            if warn:
                QMessageBox.warning(self, "Modellen är större än maskinen",
                                    "\n".join(warn) + "\n\nModellen är kvar i 1:1. Ändra "
                                    "storleken under 3D-modell om du vill göra den mindre.")
        return True

    def ask_stl_unit(self, name: str, size, guess: str) -> str:
        """Fråga vilken enhet STL-filen är i, när den ser ut att inte vara i mm."""
        x, y, z = size
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Vilken enhet är filen i?")
        k = unit_factor(guess)
        box.setText(f"{name} är bara {x:.3g} × {y:.3g} × {z:.3g} om det är millimeter.\n\n"
                    f"STL-filer säger inte vilken enhet de har. Är den kanske ritad i "
                    f"{UNIT_NAMES[guess]}? Då blir den {x * k:.1f} × {y * k:.1f} × "
                    f"{z * k:.1f} mm.\n\nDu kan ändra det senare under 3D-modell.")
        buttons = {}
        for u in (guess, "mm") + tuple(v for v in UNITS if v not in (guess, "mm")):
            b = box.addButton(UNIT_NAMES[u].capitalize(), QMessageBox.AcceptRole)
            buttons[b] = u
        box.setDefaultButton(next(iter(buttons)))
        box.exec()
        return buttons.get(box.clickedButton(), "mm")

    def set_model_unit(self, unit: str) -> bool:
        """Byt enhet på den inlästa STL-filen (t.ex. tum → mm). Modellen räknas om
        i alla led lika mycket, och materialet anpassas efter den nya storleken."""
        if self.model is None or unit not in UNITS:
            return False
        pl = self.project.model_placement
        old = pl.unit if pl.unit in UNITS else "mm"
        if old == unit:
            return False
        with busy(self, "Räknar om 3D-modellen …"):
            self.model = self.model * (unit_factor(unit) / unit_factor(old))
            pl.unit = unit
            pl.x = pl.y = None
            self._apply_model()
            grew = stock_for_model(self.project.stock, model_size(self.placed_model),
                                   grow_only=not self.fit_stock_to_stl())
            self._apply_model()
            self.refresh_all(fit=True)
        x, y, z = model_size(self.model)
        msg = f"Filen räknas nu i {UNIT_NAMES[unit]}: {x:.1f} × {y:.1f} × {z:.1f} mm."
        if grew:
            msg += ((" Materialet anpassades efter modellen: " if self.fit_stock_to_stl()
                    else " Materialet gjordes större så att modellen ryms: ")
                   + ", ".join(grew) + ".")
        self.statusBar().showMessage(msg, 10000)
        return True

    def fit_stock_to_stl(self) -> bool:
        """Ska materialet få STL-modellens storlek vid inläsning? (Standard: ja.)
        Av: materialet behåller sin storlek och görs bara större om modellen
        inte ryms."""
        return str(self.settings.value("fit_stock_to_stl", "true")).lower() != "false"

    def set_fit_stock_to_stl(self, on: bool):
        self.settings.setValue("fit_stock_to_stl", "true" if on else "false")
        if self.panel.chk_fit_stl.isChecked() != bool(on):
            self.panel.chk_fit_stl.setChecked(bool(on))

    def place_model_true_scale(self, margin: float = 5.0) -> list[str]:
        """Lägg en nyss inläst modell i 1:1 mitt på materialet: ingen skalning,
        inget eget djup, ingen vridning. Med "Anpassa storleken efter STL-modellen"
        (standard) får materialet modellens storlek plus ``margin`` mm runt om och
        modellens höjd; utan den behålls materialet och görs bara större om
        modellen inte ryms. Returnerar det som ändrades på materialet."""
        if self.model is None:
            return []
        pl = self.project.model_placement
        pl.rot_x = pl.rot_z = 0
        pl.orient = None
        pl.top_offset = 0.0
        pl.x = pl.y = None
        pl.scale = 1.0
        pl.depth = 0.0
        if getattr(pl, "rotary", False):
            return []                 # Runt om: stången ställs in under Runt om
        return stock_for_model(self.project.stock, model_size(self.model), margin,
                               grow_only=not self.fit_stock_to_stl())

    # Äldre namn (modellen skalas inte längre om, den läggs i 1:1)
    fit_model_to_stock = place_model_true_scale

    def clear_loaded_file(self) -> bool:
        """Ta bort den inlästa filen (STL, ritning, bild, kretskort) men behåll
        resten av projektet: material, maskin, verktyg, egna texter och figurer.
        Bearbetningar som bara hörde till filen tas bort."""
        if self.model is None and self.raw_drawing is None:
            self.statusBar().showMessage("Ingen fil är inläst.", 5000)
            return False
        p = self.project
        names = [Path(n).name for n in (p.drawing_path, p.model_path) if n]
        removed = self._drop_loaded_file()
        self._update_title()
        self.refresh_all(fit=True)
        msg = f"Tog bort {', '.join(names) or 'filen'}."
        if removed:
            msg += f" {removed} bearbetning{'ar' if removed != 1 else ''} som hörde till filen togs bort."
        msg += " Material, maskin och verktyg är kvar. Öppna en ny fil med Ctrl+O."
        self.statusBar().showMessage(msg, 10000)
        return True

    def _drop_loaded_file(self, keep_placement: bool = False) -> int:
        """Glöm den inlästa filen (ritning, STL, bild, kretskort) helt: dess former,
        3D-bilden i ritningen, bearbetningarna som bara hörde till den och deras
        banor. Texter, figurer och deras bearbetningar är kvar. Används av Rensa
        fil och när en ny fil öppnas, så att inget gammalt ligger kvar i vyerna.
        Ger antalet bearbetningar som togs bort."""
        p = self.project
        had_shapes = {op.id for op in p.operations if op.shape_ids}
        self.raw_drawing = None
        self.model = self.placed_model = None
        self.model_shapes = []
        p.drawing_path = p.model_path = ""
        p.drawing_offset = (0.0, 0.0)
        p.drawing_rotation = 0.0
        p.pcb = None
        p.nest = None
        if not keep_placement:
            # Nollställ på plats: dialoger och tester kan hålla samma objekt
            from dataclasses import fields
            fresh = ModelPlacement()
            for f in fields(fresh):
                setattr(p.model_placement, f.name, getattr(fresh, f.name))
        self.view2d.set_model_image(None, None)
        self._apply_offset()          # texternas former får nya nummer, filens försvinner
        keep = [op for op in p.operations
                if op.kind not in OPS_3D
                and not (op.id in had_shapes and not op.shape_ids)]
        removed = len(p.operations) - len(keep)
        p.operations[:] = keep
        self._prune_results()
        self.panel.set_operations(p.operations)
        return removed

    def _prune_results(self):
        """Släng banor (och deras signaturer) för bearbetningar som inte finns längre."""
        ids = {op.id for op in self.project.operations}
        self.toolpaths = [tp for tp in self.toolpaths
                          if getattr(tp, "operation", None) is not None and tp.operation.id in ids]
        self._gen_sigs = {k: v for k, v in self._gen_sigs.items() if k in ids}
        if not self.toolpaths:
            self._gen_layout = None
            self.dowel_warnings = []
        self.simview.invalidate()

    def _reset_results(self):
        """Nytt projekt eller kretskort: inga banor, varningar eller simulering
        från förut. En beräkning som pågår avbryts och dess resultat kastas."""
        if self._job is not None:
            self._job_discard = True
            self._job.cancel()
        self.toolpaths = []
        self._gen_sigs = {}
        self._gen_layout = None
        self._pending_layout = None
        self._shown_stale = None
        self.dowel_warnings = []
        try:
            self.panel.set_warnings({})
        except Exception:
            pass
        self.view2d.set_tabs(None)
        self.simview.invalidate()

    def refresh_view(self):
        """Uppdatera vy (Ctrl+F5): bygg om allt som visas från projektet. Ritningen,
        3D-bilden, banorna, 3D-vyn och simuleringen ritas om från början, så att
        inget gammalt kan ligga kvar."""
        crashlog.note("Uppdatera vy")
        if self.view2d.draw_mode:
            self.set_draw_mode(None)
        self._prune_results()
        self._apply_model(rebuild=True)     # former ur filen, modellen och texterna
        sel = self.view2d.selected_ids()
        self.refresh_all(fit=False)
        n = len(self.drawing.shapes) if self.drawing else 0
        self.view2d.select_ids([i for i in sel if i < n])
        cur = self.tabs.currentWidget()
        if cur is self.view3d:
            self.view3d.set_highlight([])
        if cur is self.simview:
            self.simview.invalidate()
            self._update_views(changed=False)
        self.view2d.repaint_all()
        self.statusBar().showMessage("Vyn är uppdaterad.", 3000)

    def _view_stock(self):
        """Materialet så som det ligger i den vy som visas. Runt om med en
        rektangulär stång byter Y och Z plats i vy 2 och 4."""
        from ..model3d import side_stock
        return side_stock(self.project.stock, self.project.model_placement)

    def _apply_model(self, rebuild: bool = True):
        if self.model is None:
            self.placed_model = None
            self.model_shapes = []
            self.view2d.set_model_image(None, None)
        else:
            self.placed_model = place(self.model, self.project.model_placement, self._view_stock())
            try:
                self.model_shapes = model_shapes(self.placed_model)
            except Exception:
                self.model_shapes = []
        if rebuild:
            self._apply_offset()

    def open_drawing(self):
        start = self.settings.value("last_dir", str(Path.home()))
        fn, _ = QFileDialog.getOpenFileName(self, "Öppna ritning", start,
                                            "Ritningar (*.dxf *.svg);;Alla filer (*)")
        if fn:
            self.load_drawing_file(fn, place=True)

    def load_drawing_file(self, fn: str, place: bool = True) -> bool:
        try:
            with busy(self, f"Läser in {Path(fn).name} …"):
                drawing = load_drawing(fn)
        except Exception as e:  # visa felet i klartext
            QMessageBox.warning(self, "Kunde inte läsa ritningen", str(e))
            return False
        if not drawing.shapes:
            QMessageBox.information(self, "Tom ritning", "Hittade inga linjer eller kurvor i filen.")
            return False
        self.settings.setValue("last_dir", str(Path(fn).parent))
        # En ny fil ersätter den gamla helt: en STL eller ritning som var öppen
        # (former, 3D-bild, bearbetningar och banor) ska inte ligga kvar
        self._drop_loaded_file()
        self.raw_drawing = drawing
        self.project.drawing_path = str(Path(fn).resolve())
        self.project.pcb = None
        self.project.drawing_rotation = 0.0
        if place:
            # Lägg ritningen 5 mm in från materialets hörn, och gör materialet större vid behov
            x0, y0, x1, y1 = drawing.bounds()
            self.project.drawing_offset = (5 - x0, 5 - y0)
            s = self.project.stock
            s.width = max(s.width, math.ceil(x1 - x0 + 10))
            s.height = max(s.height, math.ceil(y1 - y0 + 10))
        with busy(self, "Förbereder ritningen …"):
            self._apply_offset()
            self.refresh_all(fit=True)
        self.statusBar().showMessage(f"Läste in {len(drawing.shapes)} former från {Path(fn).name}", 5000)
        return True

    def _apply_offset(self):
        """Bygg ritningen som bearbetningarna använder: filens former (förflyttade)
        följda av texterna. Texternas former kommer alltid sist, så att filens
        former behåller sina nummer."""
        texts = self._text_shapes()
        # Bara formerna från en modell som faktiskt är öppen (gamla former från en
        # stängd modell låg annars kvar, och följde inte med när man vred)
        mshapes = list(getattr(self, "model_shapes", [])) if self.model is not None else []
        if self.raw_drawing is not None:
            file_shapes = copy.deepcopy(self.raw_drawing)
            rot = getattr(self.project, "drawing_rotation", 0.0) or 0.0
            if rot % 360:
                file_shapes.rotate(rot)          # runt ritningens egen mitt
            file_shapes.translate(*self.project.drawing_offset)
            n_file = len(file_shapes.shapes)
        else:
            file_shapes, n_file = None, 0
        segs = (n_file, len(mshapes), len(texts))
        old = getattr(self, "_segments", None)
        if old is not None and old != segs:
            self._remap_shape_ids(old, segs)
        self._segments = segs
        if file_shapes is None and not texts and not mshapes:
            self.drawing = None
            return
        self.drawing = file_shapes or Drawing(shapes=[], source="")
        # Ordning: filens former, formerna ur 3D-modellen, texterna
        self.drawing.shapes.extend(mshapes)
        self.drawing.shapes.extend(texts)

    def _remap_shape_ids(self, old, new):
        """Formernas nummer flyttas när någon del (fil, modell, text) ändrar antal.
        Behåll bearbetningarnas val inom varje del."""
        starts_old = [0, old[0], old[0] + old[1]]
        starts_new = [0, new[0], new[0] + new[1]]
        for op in self.project.operations:
            ids = []
            for i in op.shape_ids:
                for k in (2, 1, 0):
                    if i >= starts_old[k]:
                        local = i - starts_old[k]
                        if local < old[k] and local < new[k]:
                            ids.append(starts_new[k] + local)
                        break
            op.shape_ids = ids

    def _text_shapes(self):
        """Former för texterna och de ritade figurerna, i projektets ordning.
        ``self._item_ranges`` får (första formen, antal former) för varje objekt,
        räknat inom den delen av ritningen."""
        from ..sketch import item_shapes
        out = []
        self._item_ranges = []
        for t in self.project.texts:
            try:
                sh = item_shapes(t)
            except Exception:
                sh = []
            self._item_ranges.append((len(out), len(sh)))
            out += sh
        return out

    # ------------------------------------------------------------- egna objekt
    def _items_for_ids(self, ids) -> list[int] | None:
        """Vilka texter/figurer formerna hör till. None om någon form kommer från
        filen eller 3D-modellen (de flyttas bara tillsammans)."""
        if not ids or not self._segments:
            return None
        start = self._segments[0] + self._segments[1]
        ranges = getattr(self, "_item_ranges", [])
        out = set()
        for i in ids:
            local = i - start
            k = next((n for n, (a, c) in enumerate(ranges) if a <= local < a + c), None)
            if k is None:
                return None
            out.add(k)
        return sorted(out)

    def _item_ids(self, items) -> list[int]:
        start = self._segments[0] + self._segments[1] if self._segments else 0
        ranges = getattr(self, "_item_ranges", [])
        return [start + a + j for k in items if k < len(ranges)
                for a, c in [ranges[k]] for j in range(c)]

    def can_drag_selection(self, ids) -> bool:
        return self._items_for_ids(ids) is not None

    def move_selection(self, dx: float, dy: float) -> bool:
        """Flytta bara de markerade texterna/figurerna. Är något annat markerat
        (filens former, 3D-modellen) flyttas allt, som förut."""
        ids = self.view2d.selected_ids()
        items = self._items_for_ids(ids)
        if items is None:
            return self.move_layout(dx, dy)
        if not (dx or dy):
            return False
        for k in items:
            t = self.project.texts[k]
            t["x"] = round(float(t.get("x", 5)) + dx, 4)
            t["y"] = round(float(t.get("y", 5)) + dy, 4)
        self._apply_offset()
        self.refresh_all(fit=False)
        self.view2d.select_ids(self._item_ids(items))
        from ..sketch import describe
        names = ", ".join(describe(self.project.texts[k]) for k in items[:3])
        self.statusBar().showMessage(f"Flyttade {names} X {dx:+g} mm, Y {dy:+g} mm. "
                                     "Tryck Generera (Ctrl+R).", 6000)
        return True

    def delete_selected_items(self) -> bool:
        """Ta bort markerade texter/figurer (Delete)."""
        ids = self.view2d.selected_ids()
        items = self._items_for_ids(ids)
        if not items:
            if ids:
                self.statusBar().showMessage("Bara texter och ritade figurer kan tas bort här. "
                                             "Former från filen tas bort i ritprogrammet.", 6000)
            return False
        start = self._segments[0] + self._segments[1]
        ranges = list(self._item_ranges)
        # Bearbetningarnas val: ta bort de borttagna formerna, flytta ner de efter
        removed = set(self._item_ids(items))
        shift = {}
        n = 0
        for k, (a, c) in enumerate(ranges):
            for j in range(c):
                g = start + a + j
                if k in items:
                    n += 1
                else:
                    shift[g] = g - n
        for op in self.project.operations:
            op.shape_ids = [shift.get(i, i) for i in op.shape_ids if i not in removed]
        for k in sorted(items, reverse=True):
            del self.project.texts[k]
        self._apply_offset()
        self.refresh_all(fit=False)
        self.statusBar().showMessage(f"Tog bort {len(items)} objekt.", 5000)
        return True

    def set_draw_mode(self, kind: str | None):
        """Rita linje, rektangel eller cirkel genom att dra i ritningen."""
        for k, b in getattr(self, "draw_buttons", {}).items():
            b.setChecked(k == kind or (k == "clamp" and kind == "place_clamp"))
        if kind and self.view2d.move_mode:
            self._toggle_move()
        if kind == "place_clamp":
            from ..clamps import CLAMP_TYPES
            t = CLAMP_TYPES.get(self._place_type)
            if t is None:
                return self.set_draw_mode(None)
            self.view2d.set_place_clamp(t.w, t.h, t.name)
        else:
            self.view2d.set_draw_mode(kind)
        if kind:
            self.tabs.setCurrentWidget(self.view2d)
            if kind == "place_clamp":
                self.statusBar().showMessage(
                    f"{t.name} ({t.w:g} × {t.h:g} × {t.z:g} mm): klicka där spännjärnet "
                    "sitter. Du kan lägga flera. R vrider 90°, Esc avslutar. Dra ett "
                    "spännjärn för att flytta det.", 10000)
                return
            if kind == "clamp":
                self.statusBar().showMessage(
                    "Spännjärn: dra med musen från hörn till hörn där spännjärnet sitter. "
                    "Dubbelklicka på ett spännjärn för höjd och mått. Esc avslutar.", 10000)
                return
            from ..sketch import KIND_NAMES
            how = "från mitten och ut" if kind == "circle" else "från hörn till hörn" \
                if kind == "rect" else "från start till slut"
            self.statusBar().showMessage(f"{KIND_NAMES[kind]}: dra med musen {how}. "
                                         "Dubbelklicka på en figur för exakta mått. Esc avslutar.",
                                         10000)

    # ------------------------------------------------------------- spännjärn
    def _sync_clamps(self):
        self.view2d.set_clamps(self.project.clamps, self.project.clamp_margin)

    def add_clamp(self, x0: float, y0: float, x1: float, y1: float) -> int | None:
        """Ett nytt spännjärn från ett drag i ritningen. Returnerar dess nummer (0, 1, …)."""
        from ..clamps import make_clamp
        c = make_clamp(x0, y0, x1, y1)
        if c is None:
            self.statusBar().showMessage("Spännjärnet blev för litet (minst 1 × 1 mm).", 5000)
            return None
        self.project.clamps.append(c)
        self._sync_clamps()
        self._mark_dirty()
        n = len(self.project.clamps)
        self.statusBar().showMessage(
            f"Spännjärn {n}: {c['w']:g} × {c['h']:g} mm, {c['z']:g} mm högt. Dubbelklicka "
            "på det för att ändra höjden. Tryck Generera för att räkna om banorna.", 10000)
        return n - 1

    def start_place_clamp(self, key: str) -> bool:
        """Välj en klamptyp ur biblioteket och placera den genom att klicka i ritningen."""
        from ..clamps import CLAMP_TYPES
        if key not in CLAMP_TYPES:
            return False
        self._place_type = key
        self.settings.setValue("last_clamp_type", key)
        self.set_draw_mode("place_clamp")
        return True

    def place_clamp_at(self, cx: float, cy: float, rotated: bool = False) -> int | None:
        """Lägg ett spännjärn av vald typ med mitten i (cx, cy). Ger dess nummer."""
        from ..clamps import CLAMP_TYPES, place_clamp
        t = CLAMP_TYPES.get(self._place_type)
        if t is None:
            return None
        c = place_clamp(t, cx, cy, rotated)
        self.project.clamps.append(c)
        n = len(self.project.clamps)
        self.view2d.active_clamp = n - 1
        self._sync_clamps()
        self._mark_dirty()
        self.statusBar().showMessage(
            f"Spännjärn {n} ({t.name}) placerat. Klicka för fler, Esc avslutar. Dra det för "
            "att flytta det. Tryck Generera för att räkna om banorna.", 10000)
        return n - 1

    def move_clamp(self, index: int, dx: float, dy: float) -> bool:
        from ..clamps import move_clamp
        if not 0 <= index < len(self.project.clamps) or not (dx or dy):
            return False
        c = self.project.clamps[index] = move_clamp(self.project.clamps[index], dx, dy)
        self.view2d.active_clamp = index
        self._sync_clamps()
        self._mark_dirty()
        self.statusBar().showMessage(
            f"Spännjärn {index + 1} flyttat till X {c['x']:g} Y {c['y']:g}. Tryck Generera "
            "för att räkna om banorna.", 8000)
        return True

    def resize_clamp(self, index: int, x: float, y: float, w: float, h: float) -> bool:
        """Spännjärnet drogs i en kant eller ett hörn: nytt läge och ny storlek.
        Stämmer måtten inte längre med klamptypen blir det eget mått (namnet behålls)."""
        from ..clamps import CLAMP_TYPES, matches_type
        if not 0 <= index < len(self.project.clamps) or w < 1 or h < 1:
            return False
        c = dict(self.project.clamps[index])
        c.update(x=round(x, 3), y=round(y, 3), w=round(w, 3), h=round(h, 3))
        t = CLAMP_TYPES.get(c.get("type") or "")
        if t is not None and not matches_type(c, t):
            c.pop("type", None)
            c.setdefault("name", t.name)
        self.project.clamps[index] = c
        self.view2d.active_clamp = index
        self._sync_clamps()
        self._mark_dirty()
        self.statusBar().showMessage(
            f"Spännjärn {index + 1}: {c['w']:g} × {c['h']:g} mm. Tryck Generera för att "
            "räkna om banorna.", 8000)
        return True

    def rotate_clamp(self, index: int) -> bool:
        from ..clamps import rotate_clamp
        if not 0 <= index < len(self.project.clamps):
            return False
        self.project.clamps[index] = rotate_clamp(self.project.clamps[index])
        self.view2d.active_clamp = index
        self._sync_clamps()
        self._mark_dirty()
        self.statusBar().showMessage(f"Spännjärn {index + 1} vridet 90°.", 5000)
        return True

    def delete_clamp(self, index: int) -> bool:
        if not 0 <= index < len(self.project.clamps):
            return False
        del self.project.clamps[index]
        self.view2d.active_clamp = -1
        self._sync_clamps()
        self._mark_dirty()
        self.statusBar().showMessage(f"Tog bort spännjärn {index + 1}.", 5000)
        return True

    def edit_clamp_library(self, current: str | None = None) -> bool:
        """Klampbiblioteket: typer med namn, bredd, djup och höjd. Spännjärn av
        en ändrad typ får de nya måtten."""
        from .. import clamps
        from .librarydialogs import ClampLibraryDialog
        old = copy.deepcopy(clamps.CLAMP_TYPES)
        dlg = ClampLibraryDialog(current, self)
        if not dlg.exec():
            return False
        n = clamps.apply_type_changes(self.project.clamps, old, clamps.CLAMP_TYPES)
        if n:
            self._sync_clamps()
            self._mark_dirty()
            self.statusBar().showMessage(f"{n} spännjärn fick klamptypens nya mått.", 8000)
        return True

    def _fill_clamp_menu(self, menu: QMenu, full: bool = True):
        """Menyn under knappen Spännjärn: klamptyperna att placera och resten."""
        from ..clamps import CLAMP_TYPES, type_label
        menu.clear()
        if full:
            menu.addSection(tr("Placera (klicka i ritningen)"))
        for k, t in CLAMP_TYPES.items():
            a = menu.addAction(icon("draw_clamp"), type_label(t))
            a.setToolTip(t.description)
            a.triggered.connect(lambda _=False, k=k: self.start_place_clamp(k))
        if not full:
            return
        menu.addSeparator()
        menu.addAction(tr("Rita eget (dra från hörn till hörn)"),
                       lambda: self.set_draw_mode("clamp"))
        menu.addAction(tr("Spännjärnlista …"), lambda: self.edit_clamps())
        menu.addAction(tr("Klampbibliotek …"), lambda: self.edit_clamp_library())
        if self.view2d.draw_mode in ("clamp", "place_clamp"):
            menu.addSeparator()
            menu.addAction(tr("Sluta placera (Esc)"), lambda: self.set_draw_mode(None))

    def edit_clamps(self, select: int = -1) -> bool:
        """Lista med spännjärnen: mått, höjd och avstånd. Tar bort med knapparna."""
        from .clampdialog import ClampDialog
        dlg = ClampDialog(self.project.clamps, self.project.clamp_margin,
                          self.project.clamp_z_margin, select, self)
        if not dlg.exec():
            return False
        self.project.clamps = dlg.result_clamps()
        self.project.clamp_margin = dlg.margin.value()
        self.project.clamp_z_margin = dlg.z_margin.value()
        self._sync_clamps()
        self._mark_dirty()
        return True

    def add_figure(self, kind: str, x0: float, y0: float, x1: float, y1: float):
        if kind == "clamp":
            return self.add_clamp(x0, y0, x1, y1)
        from ..sketch import figure_from_drag, describe
        spec = figure_from_drag(kind, x0, y0, x1, y1)
        if spec is None:
            return None
        before = len(self.drawing.shapes) if self.drawing else 0
        self.project.texts.append(spec)
        self._apply_offset()
        self.refresh_all(fit=False)
        new_ids = list(range(before, len(self.drawing.shapes)))
        self.view2d.select_ids(new_ids)
        self.statusBar().showMessage(f"Ritade {describe(spec)} – den är markerad. Välj t.ex. "
                                     "+ Profil, Ficka eller Gravera (profil på linjen).", 8000)
        return new_ids

    def edit_item_at(self, ids) -> bool:
        """Dubbelklick på en figur: ändra mått och läge exakt."""
        items = self._items_for_ids(ids)
        if not items or len(items) != 1:
            return False
        k = items[0]
        t = self.project.texts[k]
        from ..sketch import kind as item_kind, KIND_NAMES
        if item_kind(t) in ("text", "poly"):
            return False
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout
        from .widgets import dspin
        dlg = QDialog(self)
        dlg.setWindowTitle(KIND_NAMES[item_kind(t)])
        form = QFormLayout(dlg)
        fields = {}
        spec = {"rect": [("x", "X (vänster)"), ("y", "Y (nederkant)"), ("w", "Bredd"),
                         ("h", "Höjd"), ("r", "Hörnradie")],
                "circle": [("cx", "Mitt X"), ("cy", "Mitt Y"), ("d", "Diameter")],
                "line": [("x", "Start X"), ("y", "Start Y"), ("x2", "Slut X"), ("y2", "Slut Y")]}
        vals = dict(t)
        if item_kind(t) == "circle":
            vals["cx"] = t["x"] + t["d"] / 2
            vals["cy"] = t["y"] + t["d"] / 2
        if item_kind(t) == "line":
            vals["x2"] = t["x"] + t["dx"]
            vals["y2"] = t["y"] + t["dy"]
        for key, label in spec[item_kind(t)]:
            lo = 0.0 if key in ("w", "h", "d", "r") else -10000.0
            f = dspin(float(vals.get(key, 0.0) or 0.0), lo, 10000.0, 0.5, 2)
            fields[key] = f
            form.addRow(label, f)
        ang = dspin(float(t.get("angle", 0.0) or 0.0), -360, 360, 15, 1, " °")
        form.addRow("Vinkel", ang)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if not dlg.exec():
            return False
        v = {key: round(f.value(), 4) for key, f in fields.items()}
        if item_kind(t) == "circle":
            t.update(d=v["d"], x=v["cx"] - v["d"] / 2, y=v["cy"] - v["d"] / 2)
        elif item_kind(t) == "line":
            t.update(x=v["x"], y=v["y"], dx=v["x2"] - v["x"], dy=v["y2"] - v["y"])
        else:
            t.update(v)
        t["angle"] = round(ang.value(), 4)
        self._apply_offset()
        self.refresh_all(fit=False)
        self.view2d.select_ids(self._item_ids([k]))
        return True

    def _build_rotate_bar(self):
        """Små knappar uppe till vänster i ritningsfönstret: vrid allt."""
        bar = QWidget(self.view2d)
        bar.setObjectName("rotatebar")
        bar.setAttribute(Qt.WA_StyledBackground, True)   # stilen kommer från temat
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(1)
        self.rotate_buttons = {}
        self.view_acts = {}

        def btn(key, text, ic, tip, slot, shortcut=None):
            b = QToolButton(bar)
            b.setText(text)
            b.setIcon(icon(ic))
            b.setIconSize(QSize(16, 16))
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setAutoRaise(True)
            b.setToolTip(tip + (f" ({shortcut})" if shortcut else ""))
            b.clicked.connect(slot)
            lay.addWidget(b)
            self.rotate_buttons[key] = b
            a = QAction(icon(ic), tip, self)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
                self.addAction(a)
            a.triggered.connect(slot)
            self.view_acts[key] = a
        btn("ccw", "90°", "rotl", "Vrid allt 90° moturs (åt vänster)",
            lambda: self.rotate_layout(90), "Shift+R")
        btn("cw", "90°", "rotr", "Vrid allt 90° medurs (åt höger)",
            lambda: self.rotate_layout(-90), "R")
        btn("any", "Vinkel …", "rotany", "Vrid allt en valfri vinkel", self.ask_rotate)
        btn("fit", "Zooma", "fit", "Visa allt", self._fit, "F")
        btn("move", "Flytta", "move", "Flytta allt på materialet: dra med musen eller använd "
            "piltangenterna (Skift = 10 mm, Ctrl = 0,1 mm). Är en text eller figur markerad "
            "flyttas bara den. Markerade texter och figurer kan också dras direkt",
            self._toggle_move, "M")
        self.rotate_buttons["move"].setCheckable(True)
        btn("center", "Centrera", "center", "Lägg allt mitt på materialet", self.center_layout)
        btn("refresh", "Uppdatera", "refresh", "Uppdatera vy: rita om allt (ritning, banor, 3D och "
            "simulering) från början, så att inget gammalt ligger kvar", self.refresh_view, "Ctrl+F5")
        btn("nest", "Placera tätt", "nest", "Placera delar tätt: gör många kopior och lägg "
            "dem så att så lite material som möjligt går åt", self.nest_layout)
        sep = QLabel("Rita")
        sep.setStyleSheet("padding-left: 8px; padding-right: 2px")
        lay.addWidget(sep)
        self.draw_buttons = {}
        for k, text, tip in (("line", "Linje", "Rita en linje: dra från start till slut"),
                             ("rect", "Rektangel", "Rita en rektangel: dra från hörn till hörn"),
                             ("circle", "Cirkel", "Rita en cirkel: dra från mitten och ut"),
                             ("clamp", "Spännjärn", "Rita ut ett spännjärn (hinder): dra från "
                              "hörn till hörn där det sitter. Banorna håller avstånd och "
                              "programmet varnar vid krock")):
            b = QToolButton(bar)
            b.setText(text)
            b.setIcon(icon("draw_" + k))
            b.setIconSize(QSize(16, 16))
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setAutoRaise(True)
            b.setCheckable(True)
            b.setToolTip(tip + (". Dubbelklicka på ett spännjärn för höjd och mått."
                                if k == "clamp" else
                                ". Dubbelklicka på en figur för exakta mått, Delete tar bort."))
            if k == "clamp":
                # Spännjärn: en meny med klamptyperna (placera), rita eget, listan
                # och biblioteket
                b.setToolTip("Spännjärn: välj en klamptyp och klicka där den sitter, dra "
                             "sedan spännjärnen dit du vill. Rita eget, ändra listan eller "
                             "klampbiblioteket finns också i menyn.")
                cm = QMenu(b)
                cm.aboutToShow.connect(lambda cm=cm: self._fill_clamp_menu(cm))
                b.setMenu(cm)
                b.setPopupMode(QToolButton.InstantPopup)
            else:
                b.clicked.connect(lambda on, kk=k: self.set_draw_mode(kk if on else None))
            lay.addWidget(b)
            self.draw_buttons[k] = b
        lbl = QLabel("Vrid")
        lbl.setStyleSheet("padding-left: 4px; padding-right: 2px")
        lay.insertWidget(0, lbl)
        self._rotate_labels = (lbl, sep)
        bar.adjustSize()
        bar.move(8, 8)
        bar.show()
        self.rotate_bar = bar
        self._rotate_bar_compact = False
        self.view2d.installEventFilter(self)

    def eventFilter(self, obj, ev):
        # Ritverktygen: text bredvid ikonerna när det får plats, annars bara
        # ikoner (texten syns som verktygstips), så att inget hamnar utanför kanten
        if obj is getattr(self, "view2d", None) and ev.type() == QEvent.Resize:
            self._fit_rotate_bar()
        return super().eventFilter(obj, ev)

    def _fit_rotate_bar(self):
        """0 = text på alla, 1 = bara ikon på vyknapparna, 2 = bara ikoner."""
        bar = getattr(self, "rotate_bar", None)
        if bar is None:
            return
        room = self.view2d.width() - 16
        rb, db = self.rotate_buttons, self.draw_buttons
        minor = [rb[k] for k in ("any", "fit", "center", "refresh", "nest") if k in rb]
        rest = [b for k, b in rb.items() if k not in ("ccw", "cw") and b not in minor] + list(db.values())

        def set_level(level):
            for b in minor:
                b.setToolButtonStyle(Qt.ToolButtonIconOnly if level >= 1 else Qt.ToolButtonTextBesideIcon)
            for b in rest:
                b.setToolButtonStyle(Qt.ToolButtonIconOnly if level >= 2 else Qt.ToolButtonTextBesideIcon)
            for lab in self._rotate_labels:
                lab.setVisible(level < 2)
            bar.layout().activate()
            bar.adjustSize()

        for level in (0, 1, 2):
            set_level(level)
            if bar.sizeHint().width() <= room:
                break
        self._rotate_bar_compact = level

    def raw_bounds(self):
        """Filens ritning vriden men inte flyttad (drawing_offset läggs till efteråt)."""
        if self.raw_drawing is None or not self.raw_drawing.shapes:
            return None
        rot = getattr(self.project, "drawing_rotation", 0.0) or 0.0
        if not rot % 360:
            return self.raw_drawing.bounds()
        d = copy.deepcopy(self.raw_drawing)
        d.rotate(rot)
        return d.bounds()

    # ------------------------------------------------------------- vrida
    def _toggle_move(self, *_):
        b = self.rotate_buttons["move"]
        on = b.isChecked() if self.sender() is b else not self.view2d.move_mode
        b.setChecked(on)
        self.view_acts["move"].setChecked(on)
        self.view2d.set_move_mode(on)
        if on:
            self.tabs.setCurrentWidget(self.view2d)
            self.statusBar().showMessage("Flytta: dra med musen eller använd piltangenterna "
                                         "(Skift = 10 mm, Ctrl = 0,1 mm). Tryck Flytta eller M igen för att avsluta.", 8000)

    def _can_move(self) -> bool:
        if self.drawing is None or not self.drawing.shapes:
            self.statusBar().showMessage("Det finns inget att flytta.", 4000)
            return False
        if getattr(self.project.model_placement, "rotary", False):
            QMessageBox.information(self, "Runt om", "Stäng av Runt om först: där ligger "
                                    "modellen alltid mitt i stången.")
            return False
        return True

    def move_layout(self, dx: float, dy: float) -> bool:
        """Flytta allt på materialet (ritning, texter och 3D-modell) dx, dy mm."""
        if not (dx or dy) or not self._can_move():
            return False
        self._translate_layout(dx, dy)
        self.refresh_all(fit=False)
        x0, y0, x1, y1 = self.drawing.bounds()
        s = self.project.stock
        out = x0 < -1e-6 or y0 < -1e-6 or x1 > s.width + 1e-6 or y1 > s.height + 1e-6
        self.statusBar().showMessage(
            f"Flyttade allt X {dx:+g} mm, Y {dy:+g} mm. Nu {x0:.1f}–{x1:.1f} × {y0:.1f}–{y1:.1f} mm."
            + ("  ⚠ Något ligger utanför materialet." if out else "  Tryck Generera (Ctrl+R)."),
            8000)
        return True

    def center_layout(self) -> bool:
        if self.drawing is None or not self.drawing.shapes:
            self.statusBar().showMessage("Det finns inget att flytta.", 4000)
            return False
        x0, y0, x1, y1 = self.drawing.bounds()
        s = self.project.stock
        return self.move_layout(round(s.width / 2 - (x0 + x1) / 2, 3),
                                round(s.height / 2 - (y0 + y1) / 2, 3))

    def rotate_layout(self, angle: float) -> bool:
        """Vrid allt på materialet (ritning, bilder, texter och 3D-modell)
        ``angle`` grader moturs runt mitten av det som ligger där. Hamnar något
        utanför materialet flyttas allt in, och materialet görs större vid behov."""
        from ..geometry import rotate_point
        if self.drawing is None or not self.drawing.shapes:
            self.statusBar().showMessage("Det finns inget att vrida.", 4000)
            return False
        if getattr(self.project.model_placement, "rotary", False):
            QMessageBox.information(self, "Runt om", "Stängs av Runt om först: där vrids "
                                    "modellen med knappen Runt om.")
            return False
        x0, y0, x1, y1 = self.drawing.bounds()
        c = ((x0 + x1) / 2, (y0 + y1) / 2)
        p = self.project
        # Formerna ur 3D-modellen räknas fram på nytt och kan komma i en annan
        # ordning: kom ihåg dem för att bearbetningarna ska behålla rätt former
        seg = self._segments or (0, 0, 0)
        old_model = [_shape_key(s) for s in self.drawing.shapes[seg[0]:seg[0] + seg[1]]]
        if self.raw_drawing is not None and self.raw_drawing.shapes:
            rx0, ry0, rx1, ry1 = self.raw_drawing.bounds()
            rc = ((rx0 + rx1) / 2, (ry0 + ry1) / 2)
            ox, oy = p.drawing_offset
            nx, ny = rotate_point(rc[0] + ox, rc[1] + oy, angle, *c)
            p.drawing_offset = (round(nx - rc[0], 4), round(ny - rc[1], 4))
            p.drawing_rotation = round(((p.drawing_rotation or 0.0) + angle) % 360, 6)
        for op in p.operations:
            if getattr(op, "tab_positions", None):
                op.tab_positions = [list(rotate_point(x, y, angle, *c)) for x, y in op.tab_positions]
        from ..sketch import item_shapes
        for t in p.texts:
            try:
                sh = item_shapes(t, rotate=False)
            except Exception:
                continue
            if not sh:
                continue
            tc = _center(sh)
            dx, dy = tc[0] - float(t.get("x", 5)), tc[1] - float(t.get("y", 5))
            nx, ny = rotate_point(tc[0], tc[1], angle, *c)
            t["x"], t["y"] = round(nx - dx, 4), round(ny - dy, 4)
            t["angle"] = round((float(t.get("angle", 0.0) or 0.0) + angle) % 360, 6)
        if self.model is not None:
            pl = p.model_placement
            s = p.stock
            mx = s.width / 2 if pl.x is None else pl.x
            my = s.height / 2 if pl.y is None else pl.y
            pl.x, pl.y = (round(v, 4) for v in rotate_point(mx, my, angle, *c))
            pl.rot_z = round((pl.rot_z + angle) % 360, 6)
        with busy(self, "Vrider …"):
            if self.model is not None:
                self._apply_model(rebuild=False)
            self._apply_offset()
            self._fit_layout_in_stock()
            if old_model and self._segments and self._segments[1]:
                self._remap_model_shapes(old_model, seg[0])
            self.refresh_all(fit=True)
        self.statusBar().showMessage(
            f"Vred allt {abs(angle):g}° {'moturs' if angle > 0 else 'medurs'}. "
            "Tryck Generera (Ctrl+R).", 6000)
        return True

    def _remap_model_shapes(self, old_keys, start_old):
        """Para ihop modellens former före och efter vridningen (samma lager, yta och
        omkrets) och flytta bearbetningarnas val till rätt form."""
        start = self._segments[0]
        new_keys = [_shape_key(s) for s in
                    self.drawing.shapes[start:start + self._segments[1]]]
        mapping, used = {}, set()
        for i, (layer, area, length) in enumerate(old_keys):
            best, cost = None, None
            for j, (l2, a2, n2) in enumerate(new_keys):
                if j in used or l2 != layer:
                    continue
                c = abs(a2 - area) / max(area, 1e-6) + abs(n2 - length) / max(length, 1e-6)
                if cost is None or c < cost:
                    best, cost = j, c
            if best is not None:
                mapping[start_old + i] = start + best
                used.add(best)
        n_old = len(old_keys)
        for op in self.project.operations:
            op.shape_ids = [mapping.get(i, i) if start_old <= i < start_old + n_old else i
                            for i in op.shape_ids]

    def ask_rotate(self):
        from PySide6.QtWidgets import QInputDialog
        a, ok = QInputDialog.getDouble(self, "Vrid", "Vrid allt så här många grader "
                                       "(plus = moturs, minus = medurs):", 45.0, -360, 360, 1)
        if ok and a:
            self.rotate_layout(a)

    def _translate_layout(self, dx: float, dy: float):
        p = self.project
        for op in p.operations:
            if getattr(op, "tab_positions", None):
                op.tab_positions = [[x + dx, y + dy] for x, y in op.tab_positions]
        if self.raw_drawing is not None:
            ox, oy = p.drawing_offset
            p.drawing_offset = (round(ox + dx, 4), round(oy + dy, 4))
        for t in p.texts:
            t["x"] = round(float(t.get("x", 5)) + dx, 4)
            t["y"] = round(float(t.get("y", 5)) + dy, 4)
        if self.model is not None:
            pl, s = p.model_placement, p.stock
            pl.x = round((s.width / 2 if pl.x is None else pl.x) + dx, 4)
            pl.y = round((s.height / 2 if pl.y is None else pl.y) + dy, 4)
            self._apply_model(rebuild=False)
        self._apply_offset()

    def _fit_layout_in_stock(self, margin: float = 5.0):
        """Flytta in allt på materialet om något hamnat utanför (t.ex. efter en
        vridning), och gör materialet större om det inte får plats."""
        if self.drawing is None or not self.drawing.shapes:
            return
        s = self.project.stock
        x0, y0, x1, y1 = self.drawing.bounds()
        dx = dy = 0.0
        if x0 < -1e-6 or x1 > s.width + 1e-6:
            if x1 - x0 > s.width:
                s.width = math.ceil(x1 - x0 + 2 * margin)
                dx = margin - x0
            else:
                m = min(margin, (s.width - (x1 - x0)) / 2)
                dx = m - x0 if x0 < 0 else s.width - m - x1
        if y0 < -1e-6 or y1 > s.height + 1e-6:
            if y1 - y0 > s.height:
                s.height = math.ceil(y1 - y0 + 2 * margin)
                dy = margin - y0
            else:
                m = min(margin, (s.height - (y1 - y0)) / 2)
                dy = m - y0 if y0 < 0 else s.height - m - y1
        if dx or dy:
            self._translate_layout(dx, dy)

    def add_text(self):
        from .textdialog import TextDialog
        dlg = TextDialog(self.project.stock, self)
        if not dlg.exec():
            return
        spec = dlg.spec()
        if not spec["text"].strip():
            return
        self.place_text(spec)

    def place_text(self, spec: dict, center: bool = True, grow_stock: bool = True):
        """Lägg till en text. Den centreras på materialet, som görs större vid behov."""
        from ..text import text_shapes
        shapes = text_shapes(spec["text"], spec["font"], spec["height"], 0, 0, spec["bold"])
        if not shapes:
            QMessageBox.information(self, "Ingen text", "Typsnittet gav inga former.")
            return None
        w = max(s.bounds()[2] for s in shapes)
        h = max(s.bounds()[3] for s in shapes)
        s = self.project.stock
        if grow_stock and (w + 10 > s.width or h + 10 > s.height):
            s.width = max(s.width, math.ceil(w + 10))
            s.height = max(s.height, math.ceil(h + 10))
        if center:
            spec["x"] = round((s.width - w) / 2, 2)
            spec["y"] = round((s.height - h) / 2, 2)
            if self.drawing is not None and self.drawing.shapes:
                # Inte ovanpå det som redan finns: lägg den nya texten ovanför
                x0, y0, x1, y1 = self.drawing.bounds()
                if spec["x"] < x1 and spec["x"] + w > x0 and spec["y"] < y1 and spec["y"] + h > y0:
                    spec["x"] = round(max(5.0, (x0 + x1 - w) / 2), 2)
                    spec["y"] = round(y1 + 5, 2)
                    if grow_stock and spec["y"] + h + 5 > s.height:
                        s.height = math.ceil(spec["y"] + h + 5)
                    if grow_stock and spec["x"] + w + 5 > s.width:
                        s.width = math.ceil(spec["x"] + w + 5)
        before = len(self.drawing.shapes) if self.drawing else 0
        self.project.texts.append(spec)
        self._apply_offset()
        self.refresh_all(fit=True)
        new_ids = list(range(before, len(self.drawing.shapes)))
        self.view2d.select_ids(new_ids)
        self.statusBar().showMessage(f"La till texten \"{spec['text']}\" – den är markerad. "
                                     "Välj t.ex. + V-carve.", 8000)
        return new_ids

    def open_project(self):
        start = self.settings.value("last_dir", str(Path.home()))
        fn, _ = QFileDialog.getOpenFileName(self, "Öppna projekt", start, "POcam-projekt (*.cncp)")
        if fn and self._confirm_discard():
            self.load_project_file(fn)

    def load_project_file(self, fn: str):
        try:
            project = Project.load(fn)
            self._machine_defaults(project)
        except Exception as e:
            QMessageBox.warning(self, "Kunde inte öppna projektet", str(e))
            return False
        self._adopt_project(project, Path(fn), Path(fn).parent)
        return True

    def _adopt_project(self, project: Project, path: Path | None, folder: Path):
        """Byt till ``project`` och läs in dess filer. Finns en fil inte kvar på sin
        plats letas den upp i ``folder``."""
        self.project = project           # först nu: ett fel ovan lämnar allt som det var
        self.project_path = path
        self.raw_drawing = None
        self.model = None
        self.model_shapes = []
        self._segments = None
        self._reset_results()
        if self.project.model_path:
            p = Path(self.project.model_path)
            if not p.exists():
                p = folder / p.name
            try:
                with busy(self, f"Läser in {p.name} …"):
                    self.model = load_stl(p, unit=self.project.model_placement.unit)
            except Exception as e:
                QMessageBox.warning(self, "Kunde inte läsa 3D-modellen", str(e))
        with busy(self, "Förbereder 3D-modellen …"):
            self._apply_model(rebuild=False)
        if self.project.pcb:
            from ..pcb import drawing_for_project
            try:
                with busy(self, "Läser in kretskortet …"):
                    self.raw_drawing = drawing_for_project(self.project, folder)
            except Exception as e:
                QMessageBox.warning(self, "Kunde inte läsa kretskortet", str(e))
        elif self.project.drawing_path:
            p = Path(self.project.drawing_path)
            if not p.exists():
                p = folder / p.name   # leta bredvid projektfilen
            if p.exists():
                try:
                    with busy(self, f"Läser in {p.name} …"):
                        self.raw_drawing = load_drawing(p)
                except Exception as e:
                    QMessageBox.warning(self, "Kunde inte läsa ritningen", str(e))
            else:
                QMessageBox.warning(self, "Ritningen saknas",
                                    f"Hittar inte {self.project.drawing_path}")
        nest, d = self.project.nest, self._file_drawing
        if nest and d is not None and nest.get("count") != len(d.shapes):
            QMessageBox.warning(self, "Ritningen har ändrats", "Ritningen har fått fler eller färre "
                                "former sedan delarna placerades. Kopiorna går inte att visa. "
                                "Kontrollera bearbetningarnas former och placera delarna igen.")
            self.project.nest = None
        with busy(self, "Öppnar projektet …"):
            self._apply_offset()
            self.panel.set_operations(self.project.operations)
            self._update_title()
            self.refresh_all(fit=True)
            self.reset_history()
            self._mark_saved()

    def save_project(self, *_, ask_name: bool = False) -> bool:
        """Spara projektet. False = avbrutet eller misslyckat."""
        path = self.project_path
        if path is None or ask_name:
            start = self.settings.value("last_dir", str(Path.home()))
            fn, _ = QFileDialog.getSaveFileName(self, "Spara projekt", start, "POcam-projekt (*.cncp)")
            if not fn:
                return False
            if not fn.lower().endswith(".cncp"):
                fn += ".cncp"
            path = Path(fn)
        try:
            self.project.save(path)
        except OSError as e:
            QMessageBox.warning(self, "Kunde inte spara projektet",
                                f"{e}\n\nProjektet är inte sparat. Välj en annan mapp med "
                                "Spara som.")
            return False
        self.project_path = path
        self._mark_saved()
        self._update_title()
        self.statusBar().showMessage(f"Sparade {path.name}", 4000)
        return True

    def _update_title(self):
        name = self.project_path.name if self.project_path else "Nytt projekt"
        self.setWindowTitle(f"{name} – POcam {__version__}")

    # ------------------------------------------------------------- dialoger
    def select_machine(self, key: str):
        """Byt maskin från listrutan i vänstermenyn."""
        from ..project import machine_profiles
        prof = machine_profiles().get(key)
        if prof is None or key == self.project.machine.profile:
            return
        m = copy.deepcopy(prof)
        if not (m.backlash_x or m.backlash_y):
            self._machine_defaults_into(m)
        self.project.machine = m
        self._ask_recalc_feeds("Ny maskin")
        self.refresh_all()

    def set_stock_size(self, w: float, h: float, t: float):
        """Storlek från vänsterpanelen: gäller bara projektet, inte materialbiblioteket."""
        st = self.project.stock
        if (round(st.width, 3), round(st.height, 3), round(st.thickness, 3)) == \
                (round(w, 3), round(h, 3), round(t, 3)):
            return
        st.width, st.height, st.thickness = w, h, t
        crashlog.note(f"Materialstorlek {w:g} × {h:g} × {t:g} mm")
        self._apply_model()
        self.refresh_all(fit=True)

    def select_material(self, key: str):
        if not key or key == self.project.material:
            return
        self.project.material = key
        self._ask_recalc_feeds("Nytt material")
        self._apply_model()
        self.refresh_all()

    def _ask_recalc_feeds(self, title: str):
        if not self.project.operations:
            return
        r = QMessageBox.question(
            self, title,
            f"Vill du räkna om matning och skärdjup för "
            f"{get_material(self.project.material).name.lower()} i alla bearbetningar?")
        if r == QMessageBox.Yes:
            self.apply_material_to_all()

    def _machine_defaults_into(self, m):
        for k in ("backlash_x", "backlash_y"):
            if self.settings.contains(k):
                try:
                    setattr(m, k, float(self.settings.value(k, 0.0)))
                except (TypeError, ValueError):
                    pass

    def edit_stock(self, section: str | None = None):
        bounds = self.raw_bounds()
        dlg = StockDialog(self.project, bounds, self, section=section)
        if dlg.exec():
            if (getattr(dlg, "material_changed", False) or getattr(dlg, "machine_changed", False)) \
                    and self.project.operations:
                r = QMessageBox.question(
                    self, "Nytt material",
                    f"Vill du räkna om matning och skärdjup för "
                    f"{get_material(self.project.material).name.lower()} i alla bearbetningar?")
                if r == QMessageBox.Yes:
                    self.apply_material_to_all()
            self._apply_model()
            self.refresh_all(fit=True)

    # ------------------------------------------------------ kontroll före körning
    def preflight_enabled(self) -> bool:
        return str(self.settings.value("preflight", "true")).lower() != "false"

    def run_preflight(self, action: str) -> bool:
        """Kontroll före körning (2.5). True = fortsätt. Dialogen visas bara när
        något behöver kontrolleras; annars står resultatet i statusraden."""
        from ..preflight import INFO, preflight, worst
        if not self.preflight_enabled():
            return True
        findings = preflight(self._shown_toolpaths_all(), self.project)
        self.last_preflight = findings
        w = worst(findings)
        if w in (None, INFO):
            self.statusBar().showMessage("Kontroll före körning: inga problem hittades.", 6000)
            return True
        return self._preflight_prompt(action)

    def _preflight_prompt(self, action: str | None) -> bool:
        from .preflightdialog import PreflightDialog
        dlg = PreflightDialog(self._shown_toolpaths_all(), self.project, self, action=action,
                              settings=self.settings)
        self.preflight_dialog = dlg
        try:
            return bool(dlg.exec())
        finally:
            self.preflight_dialog = None
            self._update_status()

    def show_preflight(self) -> bool:
        """Menyn: kör kontrollen och visa alltid resultatet."""
        if not self.ensure_generated():
            return False
        return self._preflight_prompt(None)

    def surface_spoilboard(self):
        """Planfräsa offerskivan (2.5): en egen fil, oberoende av projektet."""
        from .surfacedialog import SurfaceDialog
        crashlog.note("Planfräsa offerskivan")
        dlg = SurfaceDialog(self.project.machine, self.library.tools, self)
        self.surface_dialog = dlg
        dlg.exec()
        self.surface_dialog = None

    def show_material_guide(self):
        """Materialguiden: skärdata för alla fräsar i ett material (2.5)."""
        from .materialguide import MaterialGuideDialog
        dlg = MaterialGuideDialog(self.project, self.library.tools, self)
        self.material_guide = dlg
        if dlg.exec() and dlg.chosen:
            if dlg.chosen != self.project.material:
                self.project.material = dlg.chosen
                self._apply_model()
            self.apply_material_to_all()
            self.refresh_all()
            self.statusBar().showMessage(
                f"Skärdata för {get_material(self.project.material).name.lower()} "
                "används i alla bearbetningar.", 8000)
        self.material_guide = None

    def apply_material_to_all(self):
        for op in self.project.operations:
            tool = self.library.get(op.tool_id)
            if tool:
                apply_tool_defaults(op, tool, self.project.material, self.project.machine)
        self.panel.refresh_list()

    def closeEvent(self, ev):
        mw = getattr(self, "machine_win", None)
        if mw is not None and mw.sender.connected and mw.sender.streaming:
            if QMessageBox.question(self, "Jobbet körs", "Ett jobb skickas till maskinen. "
                                    "Avsluta ändå? Maskinen stannar.") != QMessageBox.Yes:
                ev.ignore()
                return
        if not self._confirm_discard():
            ev.ignore()
            return
        # Först när det är klart att programmet ska stängas: avbryt beräkningen
        if self._job is not None:
            self._job.cancel()
            self._job.wait(5000)
        if mw is not None:
            mw.shutdown()
        self._autosave_timer.stop()
        self.autosave.close()
        super().closeEvent(ev)

    def show_machine(self):
        from .machine import MachineWindow
        if not self.ensure_generated():
            return
        if any(tp.moves for tp in self._shown_toolpaths_all()) and \
                not self.run_preflight("Öppna Skicka"):
            return
        if getattr(self, "machine_win", None) is None:
            self.machine_win = MachineWindow(self)
            self.machine_win.position.connect(self._machine_pos)
            self.machine_win.probe_map_ready.connect(self._update_status)
        self.machine_win.load_jobs()
        self.machine_win.show()
        self.machine_win.raise_()

    def _machine_pos(self, x, y, z):
        ox, oy, oz = self.project.stock.origin()
        if self.tabs.currentWidget() is self.simview:
            self.simview.show_machine(x + ox, y + oy, z + oz)

    def edit_two_sided(self):
        from .extras import TwoSidedDialog
        pl = self.project.model_placement
        was_rotary = getattr(pl, "rotary", False)
        bounds = (self.drawing.bounds() if self.drawing is not None and self.drawing.shapes
                  else None)
        dlg = TwoSidedDialog(self.project, bounds, self)
        if dlg.exec():
            if was_rotary and not pl.rotary:
                self.statusBar().showMessage("Runt om stängdes av (tvåsidig är påslagen).", 8000)
            self._apply_model()
            if dlg.fitted and self.drawing is not None and self.drawing.shapes:
                # Allt mitt på materialet, så att styrhålen får plats på båda kanterna
                x0, y0, x1, y1 = self.drawing.bounds()
                s = self.project.stock
                dx = round(s.width / 2 - (x0 + x1) / 2, 3)
                dy = round(s.height / 2 - (y0 + y1) / 2, 3)
                if dx or dy:
                    self._translate_layout(dx, dy)
            self.refresh_all(fit=True)
        self._sync_mode_actions()

    def edit_rotary(self):
        from .extras import RotaryDialog
        if self.model is None:
            QMessageBox.information(self, "Ingen 3D-modell", "Öppna en STL-fil först.")
            return
        from ..model3d import oriented
        pl = self.project.model_placement
        # Modellens mått efter Tippa/Vrid (men före skalan, som dialogen räknar in)
        rotated = oriented(self.model, pl)
        was_two = self.project.two_sided
        if RotaryDialog(self.project, model_size(rotated), self, model=self.model).exec():
            if was_two and not self.project.two_sided:
                self.statusBar().showMessage("Tvåsidig stängdes av (Runt om är påslaget).", 8000)
            self._apply_model()
            self.refresh_all(fit=True)
        self._sync_mode_actions()

    def _sync_mode_actions(self):
        """Knapparna Tvåsidig och Runt om visas intryckta när de är påslagna
        (bara den ena kan vara det)."""
        acts = getattr(self, "acts", {})
        on = {"flip": bool(self.project.two_sided),
              "rotate": bool(getattr(self.project.model_placement, "rotary", False))}
        for key, state in on.items():
            a = acts.get(key)
            if a is not None:
                a.setCheckable(True)
                a.setChecked(state)

    def edit_probe(self):
        from .extras import ProbeDialog
        if not self.ensure_generated():
            return
        ProbeDialog(self.project, self.toolpaths, self).exec()
        self._update_status()

    def edit_model(self):
        if self.model is None:
            QMessageBox.information(self, "Ingen 3D-modell", "Öppna en STL-fil först.")
            return
        import numpy as np
        o = getattr(self.project.model_placement, "orient", None)
        m = self.model if o is None else (self.model.reshape(-1, 3) @ np.asarray(o, float).reshape(3, 3).T)
        dlg = ModelDialog(self.project, model_size(m.reshape(-1, 3, 3)), self)
        if dlg.exec():
            if dlg.chosen_unit() != self.project.model_placement.unit:
                self.set_model_unit(dlg.chosen_unit())
            with busy(self, "Placerar 3D-modellen …"):
                self._apply_model()
                self.refresh_all(fit=True)

    def show_guide(self):
        from .wizard import GuideDialog
        GuideDialog(self).exec()

    def edit_tools(self):
        ToolLibraryDialog(self.library, self).exec()
        self.panel.refresh_tools()
        self.panel.refresh_list()
        self.schedule_update()

    def show_help(self):
        from pathlib import Path as _P
        from .icons import app_icon
        box = QMessageBox(self)
        box.setWindowTitle(f"POcam {__version__}")
        box.setIconPixmap(app_icon().pixmap(96, 96))
        here = _P(__file__).resolve().parents[2]
        how = ("ladda ner det nya installationsprogrammet och kör det. "
               if getattr(sys, "frozen", False) else
               "packa upp den nya zip-filen och kör <i>installera</i> igen. ")
        box.setText(f"<h3>POcam {__version__}</h3>" + HELP_TEXT +
                    "<br><br><b>Uppdatera:</b> " + how + "Verktyg, material, maskiner och inställningar "
                    "ligger i din hemkatalog (mappen .cnccam) och finns kvar."
                    f"<br><small>Programmet ligger i {here}</small>")
        log_btn = box.addButton("Öppna loggmappen", QMessageBox.ActionRole)
        log_btn.setToolTip("Loggfilen visar vad som hände om POcam kraschar eller visar fel")
        from .. import i18n
        other = "en" if i18n.current() == "sv" else "sv"
        # Språkvalet finns här också, om knappen i verktygsfältet inte syns
        lang_btn = box.addButton("Byt språk: " + i18n.LANGUAGES[other] if other == "en"
                                 else "Language: " + i18n.LANGUAGES[other], QMessageBox.ActionRole)
        box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is log_btn:
            self.open_log_folder()
        elif box.clickedButton() is lang_btn:
            self.set_language(other)

    def open_log_folder(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from .. import crashlog
        crashlog.log_dir().mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(crashlog.log_dir())))

    def show_previous_crash(self, detail: str):
        """Förra körningen kraschade: berätta var loggen ligger."""
        from .. import crashlog
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("POcam kraschade förra gången")
        box.setText("POcam avslutades inte ordentligt förra gången. Det som hände står i "
                    "loggfilen. Skicka gärna den, så går felet att rätta.")
        box.setInformativeText(str(crashlog.log_path()))
        box.setDetailedText(detail[-6000:])
        log_btn = box.addButton("Öppna loggmappen", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is log_btn:
            self.open_log_folder()

    # ------------------------------------------------------------- bearbetningar
    def add_operation(self, kind: str, select: bool = True, tool=None, model_outline: bool = False):
        if kind in OPS_3D:
            return self._add_3d_operation(kind)
        if self.drawing is None:
            QMessageBox.information(self, "Ingen ritning", "Öppna en DXF-, SVG- eller STL-fil först.")
            return
        ids = [] if model_outline else self.view2d.selected_ids()
        shapes = self.drawing.shapes
        from ..model3d import LAYER_OUTLINE
        if model_outline:
            outer = set(sel.outer_contours(self.drawing))
            ids = [i for i, s in enumerate(shapes) if s.layer == LAYER_OUTLINE and i in outer]
        if not ids and kind == POCKET:
            # Ur en 3D-modell: fickor på de plana ytorna, en bearbetning per djup
            ids = [i for i, s in enumerate(shapes) if s.depth is not None]
            if ids:
                return self._add_pockets_by_depth(ids, tool)
        if not ids:
            # Inget markerat: välj rimliga former automatiskt
            if kind == DRILL:
                ids = [i for i, s in enumerate(shapes) if s.circle]
            elif kind == ISOLATE:
                ids = [i for i, s in enumerate(shapes) if s.layer.startswith("Koppar")] \
                    or [i for i, s in enumerate(shapes) if s.closed]
            elif kind == CLEAR_COPPER:
                # Kopparen på en sida (helst ovansidan) och kortets kontur
                top = [i for i, s in enumerate(shapes) if s.layer == "Koppar ovansida"]
                cu = top or [i for i, s in enumerate(shapes) if s.layer.startswith("Koppar")] \
                    or [i for i, s in enumerate(shapes) if s.closed]
                ids = cu + [i for i, s in enumerate(shapes) if s.layer == "Kontur"]
            elif kind in (POCKET, VCARVE):
                ids = [i for i, s in enumerate(shapes) if s.closed]
                if kind == VCARVE:
                    # Ur en 3D-modell: V-carva de nedsänkta ytorna (t.ex. bokstäverna),
                    # inte modellens ytterkontur
                    flats = [i for i in ids if shapes[i].depth is not None]
                    from ..model3d import LAYER_OUTLINE
                    ids = flats or [i for i in ids if shapes[i].layer != LAYER_OUTLINE] or ids
            else:
                # Profil: skär ut delen längs den yttre konturen
                ids = [i for i in sel.outer_contours(self.drawing) if shapes[i].depth is None] \
                    or list(range(len(shapes)))
        if not ids:
            QMessageBox.information(self, "Inga former", "Markera de former som ska fräsas.")
            return
        if tool is None and kind == CHAMFER:
            # Fasning: en 90° V-fräs ger en vanlig 45°-fas. Välj den som ligger närmast.
            vb = [t for t in self.library.tools if t.type == VBIT]
            tool = min(vb, key=lambda t: abs(t.angle - 90)) if vb else None
            if tool is None:
                QMessageBox.information(self, "Ingen V-fräs",
                                        "Lägg till en V-fräs i verktygsbiblioteket först.")
                return None
        if tool is None and kind == CLEAR_COPPER:
            flats = [t for t in self.library.tools if t.type != VBIT]
            tool = min(flats or self.library.tools, key=lambda t: abs(t.diameter - 1.0))
        if tool is None and kind == ISOLATE:
            # Isolering: helst en spetsig V-fräs, annars den minsta planfräsen
            vb = [t for t in self.library.tools if t.type == VBIT]
            tool = min(vb, key=lambda t: (t.angle, t.tip)) if vb else \
                min(self.library.tools, key=lambda t: t.diameter)
        if tool is None and kind in (VCARVE, CHAMFER):
            # V-carve och fasning kräver V-fräs
            last = self.library.get(self.settings.value("last_tool", ""))
            tool = last if last and last.type == VBIT else next(
                (t for t in self.library.tools if t.type == VBIT), None)
            if tool is None:
                QMessageBox.information(self, "Ingen V-fräs",
                                        "Lägg till en V-fräs i verktygsbiblioteket först.")
                return None
        auto_tool = tool is None
        if tool is None:
            last = self.library.get(self.settings.value("last_tool", ""))
            # Profil, ficka och borrning ska inte få en V-fräs av bara farten
            tool = last if last and last.type != VBIT else next(
                (t for t in self.library.tools if t.type != VBIT), self.library.tools[0])
        op = Operation(kind, tool.id, shape_ids=ids, depth=min(1.0, self.project.stock.thickness))
        if kind == PROFILE:
            op.lead_in = True        # rena kanter: mjuk in- och utkörning från början
        apply_tool_defaults(op, tool, self.project.material, self.project.machine)
        depths = {shapes[i].depth for i in ids}
        if kind == POCKET and None not in depths:
            # En plan yta fräses alltid i sin helhet: markerar man en bokstav (ett hål
            # i ytan) tas alla former på samma djup med, så att fräsen går runt
            # bokstäverna i stället för att fräsa bort dem.
            ids = sorted(i for i, s in enumerate(shapes) if s.depth in depths)
            op.shape_ids = ids
            if len(depths) > 1:
                return self._add_pockets_by_depth(ids, tool)
            op.depth = depths.pop()
        if kind == PROFILE:
            op.side = OUTSIDE if any(shapes[i].closed for i in ids) else ON
            op.depth = self.project.stock.thickness
            op.tabs = 4 if op.side == OUTSIDE else 0
            if auto_tool and op.side != ON and tool.type != VBIT:
                # Utskärning genom hela materialet: en fräs vars skär räcker hela
                # djupet, annars gnider skaftet mot delens kant
                from ..tools import reaching_tool
                alt = reaching_tool(self.library.tools, tool, op.depth)
                if alt is not None and alt is not tool:
                    tool = alt
                    apply_tool_defaults(op, tool, self.project.material, self.project.machine)
        elif kind == DRILL:
            op.depth = self.project.stock.thickness
        elif kind == VCARVE:
            op.depth = min(3.0, self.project.stock.thickness * 0.6)
            op.stepdown = max(op.stepdown or 0.5, 1.0)
        elif kind == CHAMFER:
            op.chamfer_width = 1.0
        elif kind == ISOLATE:
            op.depth, op.passes, op.stepover = 0.1, 2, 0.5
        elif kind == CLEAR_COPPER:
            op.depth, op.allowance = 0.1, 0.15
            op.stepdown = max(op.stepdown or 0.0, 0.1)
        self.panel.add_operation(op)
        self.view2d.select_ids([])
        return op

    def _add_pockets_by_depth(self, ids, tool=None):
        """En ficka per djup, för plana ytor som tagits ur en 3D-modell."""
        shapes = self.drawing.shapes
        groups: dict[float, list[int]] = {}
        for i in ids:
            groups.setdefault(shapes[i].depth, []).append(i)
        if tool is None:
            last = self.library.get(self.settings.value("last_tool", ""))
            tool = last if last and last.type != VBIT else next(
                (t for t in self.library.tools if t.type != VBIT), self.library.tools[0])
        made = None
        for depth in sorted(groups):
            op = Operation(POCKET, tool.id, shape_ids=sorted(groups[depth]), depth=depth)
            apply_tool_defaults(op, tool, self.project.material, self.project.machine)
            op.depth = depth
            op.name = f"Ficka {depth:g} mm"
            self.panel.add_operation(op)
            made = op
        self.view2d.select_ids([])
        self.statusBar().showMessage(f"La till {len(groups)} ficka/fickor för modellens plana ytor.", 6000)
        return made

    def _add_3d_operation(self, kind: str, tool=None):
        if self.model is None:
            QMessageBox.information(self, "Ingen 3D-modell", "Öppna en STL-fil först.")
            return None
        if tool is None:
            tool = self.library.get("flat3175" if kind == ROUGH3D else "ball3175") or self.library.tools[0]
        op = Operation(kind, tool.id, depth=self.project.stock.thickness)
        apply_tool_defaults(op, tool, self.project.material, self.project.machine)
        op.allowance = 0.3 if kind == ROUGH3D else 0.0
        if kind == ROUGH3D:
            op.stepover = 0.45
        else:
            # Finns det redan en grovfräsning räcker en passage, annars stegvis nedåt
            has_rough = any(o.kind == ROUGH3D and o.enabled for o in self.project.operations)
            if has_rough:
                op.stepdown = 0.0
        self.panel.add_operation(op)
        return op

    def _use_selection(self, mode="replace"):
        op = self.panel.current()
        ids = self.view2d.selected_ids()
        if op is None or not ids:
            QMessageBox.information(self, "Inga former markerade",
                                    "Markera former i 2D-vyn först (Ctrl-klick för flera).")
            return
        if mode == "add":
            op.shape_ids = sorted(set(op.shape_ids) | set(ids))
        elif mode == "remove":
            op.shape_ids = [i for i in op.shape_ids if i not in set(ids)]
        else:
            op.shape_ids = ids
        self.view2d.select_ids([])
        self.view2d.highlight_op_shapes(op.shape_ids)
        self.panel.refresh_list()
        self.schedule_update()

    def add_gap_pass(self, op):
        """Lägg till en profil med en mindre fräs efter ``op``, som fräser
        mellanrummen mellan delar som låg närmare varandra än fräsen i ``op``.

        En fräs kan inte komma in i ett mellanrum som är smalare än sin
        diameter, så det krävs en mindre fräs. Den nya profilen har
        "Restmaterial efter" satt till den stora fräsen: den följer varje dels
        kontur men bara där det finns material kvar."""
        from dataclasses import replace
        from ..toolpath import narrowest_gap, shape_polygon
        big = self.library.get(op.tool_id)
        if big is None or self.drawing is None:
            return None
        big_d = big.cutting_diameter()
        smaller = sorted((t for t in self.library.tools
                          if t.type != VBIT and t.cutting_diameter() < big_d - 1e-6),
                         key=lambda t: t.cutting_diameter())
        if not smaller:
            QMessageBox.information(
                self, "Ingen mindre fräs",
                f"En fräs kan inte gå in i ett mellanrum som är smalare än sin diameter "
                f"({big_d:g} mm). Mellanrummen kräver därför en mindre fräs.\n\n"
                "Lägg till en mindre planfräs (t.ex. 0,5 eller 0,8 mm) under Verktyg och "
                "tryck på knappen igen, eller flytta isär delarna.")
            return None
        shapes = self.drawing.shapes
        polys = [shape_polygon(shapes[i]) for i in op.shape_ids
                 if 0 <= i < len(shapes) and shapes[i].closed]
        gap = narrowest_gap(polys, big_d)
        # Störst möjliga fräs som ryms i det smalaste mellanrummet (snabbast och
        # tåligast), annars den minsta som finns
        fits = [t for t in smaller if gap is None or t.cutting_diameter() <= gap - 0.02]
        tool = fits[-1] if fits else smaller[0]
        if len(smaller) > 1:
            from PySide6.QtWidgets import QInputDialog
            names = [f"{t.name} (Ø{t.cutting_diameter():g} mm)" for t in smaller]
            text = tr("Vilken fräs ska fräsa mellanrummen?")
            if gap is not None:
                text += "\n" + tr(f"Det smalaste mellanrummet är {gap:.2f} mm.")
            name, ok = QInputDialog.getItem(self, tr("Fräs mellanrummen"), text, names,
                                            smaller.index(tool), False)
            if not ok:
                return None
            tool = smaller[names.index(name)]
        new = replace(op, id=Operation(PROFILE, tool.id).id, name="Mellanrum",
                      shape_ids=list(op.shape_ids), tab_positions=[], lead_in=False,
                      corner_relief="off", rest_diameter=big_d, enabled=True)
        apply_tool_defaults(new, tool, self.project.material, self.project.machine)
        ops = self.project.operations
        k = ops.index(op) + 1 if op in ops else len(ops)
        ops.insert(k, new)
        self.panel.refresh_list(k)
        self.panel.changed.emit()
        if gap is not None and tool.cutting_diameter() > gap - 0.02:
            self.statusBar().showMessage(tr(
                f"Det smalaste mellanrummet ({gap:.2f} mm) är smalare än fräsen "
                f"({tool.cutting_diameter():g} mm): där blir lite material kvar."), 8000)
        return new

    def _op_selected(self, op):
        self.view2d.highlight_op_shapes(op.shape_ids if op else [])
        self._update_tab_handles()
        if op:
            self.settings.setValue("last_tool", op.tool_id)

    def _update_tab_handles(self):
        """Visa den valda profilens hållflikar i ritningen (så att de kan dras)."""
        from ..project import PROFILE
        op = self.panel.current()
        stale = set(getattr(self.panel, "stale", set()))
        pts = None
        from ..toolpath import has_tabs
        if op is not None and op.kind == PROFILE and op.enabled and has_tabs(op) \
                and getattr(op, "face", 1) == 1 and op.id not in stale:
            tp = next((t for t in self.toolpaths if t.operation.id == op.id), None)
            if tp is not None:
                pts = list(getattr(tp, "tabs_xy", []) or [])
        self.view2d.set_tabs(op.id if pts else None, pts or [])

    def move_tabs(self, op_id: str, points: list):
        """Flikarna har dragits i ritningen: spara lägena och räkna om banan."""
        op = next((o for o in self.project.operations if o.id == op_id), None)
        if op is None:
            return
        op.tab_positions = [[float(x), float(y)] for x, y in points]
        self.schedule_update()
        self.statusBar().showMessage(
            "Flikarna flyttade. Ändra antalet flikar för att fördela dem jämnt igen.", 8000)
        self.generate()

    def _selection_changed(self, ids):
        self.sel_label.setText(sel.describe(self.drawing, ids) if ids and self.drawing else
                               "Klicka på former för att markera (Ctrl-klick för flera)")

    # ------------------------------------------------------------- beräkning
    def schedule_update(self):
        """Något har ändrats: markera banorna som inaktuella (räkna inte om)."""
        self._mark_dirty()

    # ------------------------------------------------------------- generera
    def _signatures(self) -> dict:
        return jobs.signatures(self.project, self.library, self._geom_version)

    # ------------------------------------------------------------- ångra
    def _history_token(self):
        """Den inlästa filen: byts den börjar historiken om."""
        return (id(self.project), id(self._file_drawing), id(self.model))

    def _checkpoint(self):
        """Spara läget i historiken (anropas en kort stund efter en ändring)."""
        if getattr(self, "_restoring", False) or not hasattr(self, "history"):
            return
        self._undo_timer.stop()
        try:
            self.history.record(self.project.to_json(), self._history_token())
        except Exception:
            return
        self._update_undo_actions()

    def reset_history(self):
        """Inget att ångra (nytt projekt, öppnat projekt eller ny fil)."""
        if hasattr(self, "history"):
            self._undo_timer.stop()
            self.history.reset(self.project.to_json(), self._history_token())
            self._update_undo_actions()

    def _update_undo_actions(self):
        if hasattr(self, "act_undo"):
            self.act_undo.setEnabled(self.history.can_undo())
            self.act_redo.setEnabled(self.history.can_redo())

    def undo(self) -> bool:
        """Ångra senaste ändringen (Ctrl+Z)."""
        if self.generating:
            self.statusBar().showMessage("Vänta tills banorna är beräknade, eller tryck Avbryt.", 5000)
            return False
        self._checkpoint()           # en ändring som inte hunnit sparas ska gå att ångra
        state = self.history.undo()
        if state is None:
            self.statusBar().showMessage("Det finns inget att ångra.", 4000)
            return False
        self._restore_state(state)
        self.statusBar().showMessage("Ångrade (Ctrl+Y gör om).", 4000)
        return True

    def redo(self) -> bool:
        """Gör om det som ångrades (Ctrl+Y eller Ctrl+Shift+Z)."""
        if self.generating:
            return False
        self._checkpoint()
        state = self.history.redo()
        if state is None:
            self.statusBar().showMessage("Det finns inget att göra om.", 4000)
            return False
        self._restore_state(state)
        self.statusBar().showMessage("Gjorde om.", 4000)
        return True

    def _restore_state(self, state: str):
        """Lägg tillbaka ett sparat läge. Den inlästa filen (ritning, modell)
        är densamma, så bara projektets egna värden byts."""
        self._restoring = True
        try:
            p = Project.from_json(state)
            self.project.__dict__.update(p.__dict__)
            self._segments = None        # formernas nummer hör till det sparade läget
            self.view2d.select_ids([])
            self._apply_model(rebuild=True)
            self.panel.set_operations(self.project.operations)
            self.refresh_all(fit=False)
        finally:
            self._restoring = False
        self._undo_timer.stop()
        self.history.replace_current(self.project.to_json())
        self.history.token = self._history_token()
        self._update_undo_actions()

    def _mark_dirty(self):
        if hasattr(self, "_autosave_timer") and not self._autosave_timer.isActive():
            self._autosave_timer.start()
        if not getattr(self, "_restoring", False) and hasattr(self, "_undo_timer"):
            if self.history.token != self._history_token():
                self._checkpoint()       # ny fil: historiken börjar om från det här läget
            else:
                self._undo_timer.start()
        cur = self._signatures()
        gen = self._gen_sigs
        stale = set()
        for op in self.project.operations:
            if op.enabled:
                if cur.get(op.id) != gen.get(op.id):
                    stale.add(op.id)
            elif op.id in gen:
                stale.add(op.id)          # avbockad men banan visas fortfarande
        ids = {op.id for op in self.project.operations if op.enabled}
        removed = bool(set(gen) - {op.id for op in self.project.operations})
        has_work = bool(ids) or bool(self.toolpaths)
        self._dirty = has_work and (bool(stale) or removed or (ids and not gen))
        if self._dirty and not stale and ids and not gen:
            stale = set(ids)
        old = getattr(self, "_shown_stale", None)
        self.panel.set_stale(stale)
        self._update_gen_button()
        self._update_status()
        if old is not None and old != stale:
            self._update_views(changed=False)     # tona ner/visa banorna direkt

    def _spin_gen_button(self):
        from .busy import spinner_icon, STEP_DEG
        self._gen_spin_angle = (self._gen_spin_angle + STEP_DEG) % 360
        self.act_gen.setIcon(spinner_icon(self._gen_spin_angle, 20))

    def _update_gen_button(self):
        btn = None
        for tb in self.findChildren(QToolBar):
            btn = tb.widgetForAction(self.act_gen) or btn
        running = self._job is not None
        # Snurran på knappen medan banorna räknas, vanlig ikon annars
        if running and not self._gen_spin_timer.isActive():
            self._gen_spin_timer.start()
            self._spin_gen_button()
        elif not running and self._gen_spin_timer.isActive():
            self._gen_spin_timer.stop()
            self.act_gen.setIcon(icon("generate"))
        self.act_gen.setEnabled(not running)
        if running:
            self.act_gen.setText("Räknar …")
        elif self._dirty:
            self.act_gen.setText("Generera")
        else:
            self.act_gen.setText("Banor klara")
        if btn is not None:
            btn.setProperty("dirty", bool(self._dirty and not running))
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    @property
    def generating(self) -> bool:
        return self._job is not None

    def generate(self, *_, wait: bool = False) -> bool:
        """Räkna alla banor i bakgrunden. Med ``wait`` väntar funktionen (programmet
        svarar ändå, och Avbryt fungerar) och ger True om banorna blev klara."""
        if self._job is not None:
            if not wait:
                return False
        else:
            sigs = self._signatures()
            sigs = {op.id: sigs[op.id] for op in self.project.operations if op.enabled}
            self.autosave_now()         # innan det tunga arbetet börjar
            snap = jobs.snapshot(self.project, self.drawing, self.library, self.model, sigs)
            self._pending_layout = self._layout_key()
            crashlog.note(f"Generera: {len(sigs)} bearbetningar")
            self._job_discard = False
            self._job = GenerateWorker(snap, self)
            self._job.progressed.connect(self._gen_progress)
            self._job.finished_ok.connect(self._gen_done)
            self._job.failed.connect(self._gen_failed)
            self._job.cancelled.connect(self._gen_cancelled)
            self._job.finished.connect(self._gen_cleanup)
            self._job_ok = False
            self.gen_bar.setValue(0)
            self.gen_bar.setFormat("Startar …")
            self.gen_bar.show()
            self.gen_cancel.show()
            self.gen_cancel.setEnabled(True)
            self.busy_state.set_background("Räknar fräsbanor …")
            self._update_gen_button()
            self._job.start()
        if not wait:
            return True
        loop = QEventLoop()
        job = self._job
        job.finished.connect(loop.quit)
        if job.isRunning():
            loop.exec()
        QApplication.processEvents()
        return self._job_ok and not self._dirty

    def ensure_generated(self) -> bool:
        """Före export, simulering och skicka: generera om banorna är inaktuella."""
        if self._dirty or self._job is not None:
            return self.generate(wait=True)
        return True

    def cancel_generate(self):
        if self._job is not None:
            self._job.cancel()
            self.gen_cancel.setEnabled(False)
            self.gen_bar.setFormat("Avbryter …")

    def _gen_progress(self, frac: float, text: str):
        self.gen_bar.setValue(int(frac * 1000))
        self.gen_bar.setFormat(f"{text}  %p%")
        self.busy_state.set_background("Räknar fräsbanor …", f"{tr(text)} – {int(frac * 100)} %")

    def _gen_done(self, res):
        if getattr(self, "_job_discard", False):
            return              # projektet byttes medan det räknades: gamla banor
        crashlog.note("Generera: klart")
        self._job_ok = True
        self._apply_result(res)
        self.statusBar().showMessage("Banorna är klara", 3000)

    def _gen_failed(self, msg: str):
        crashlog.note(f"Generera: misslyckades: {msg}")
        QMessageBox.warning(self, "Beräkningen misslyckades", msg)

    def _gen_cancelled(self):
        if getattr(self, "_job_discard", False):
            return
        self.statusBar().showMessage("Avbrutet. Banorna från förra gången ligger kvar.", 5000)

    def _gen_cleanup(self):
        job, self._job = self._job, None
        self._job_discard = False
        if job is not None:
            job.deleteLater()
        self.busy_state.set_background(None)
        self.gen_bar.hide()
        self.gen_cancel.hide()
        self._mark_dirty()

    def _apply_result(self, res):
        self.toolpaths = res.toolpaths
        self.dowel_warnings = res.dowel_warnings
        self._gen_sigs = dict(res.signatures)
        self._gen_layout = getattr(self, "_pending_layout", None) or self._layout_key()
        self._pending_layout = None
        self.panel.set_warnings(res.warnings)
        self._update_views()
        self._mark_dirty()

    def recompute(self):
        """Räkna alla banor direkt, utan tråd (används i tester och av guiden)."""
        sigs = self._signatures()
        sigs = {op.id: sigs[op.id] for op in self.project.operations if op.enabled}
        snap = jobs.snapshot(self.project, self.drawing, self.library, self.model, sigs)
        self._pending_layout = self._layout_key()
        self._apply_result(jobs.compute(snap))

    def _refresh_panel(self):
        self.panel.set_machine_material(self.project.machine, self.project.material)
        st = self.project.stock
        self.panel.set_stock_size(st.width, st.height, st.thickness)
        self.panel.two_sided = self.project.two_sided
        self.panel.material_key = self.project.material
        self.panel.machine = self.project.machine
        self.panel.set_model_loaded(self.model is not None, self.drawing is not None)
        self.act_model.setEnabled(self.model is not None)

    def refresh_all(self, fit=False):
        self._sync_mode_actions()
        self.view2d.set_clamps(self.project.clamps, self.project.clamp_margin)
        self.view2d.set_content(self.drawing, self._view_stock(), fit=fit)
        if self.placed_model is not None:
            s = self._view_stock()
            g = Grid(s.width, s.height, max(0.1, (s.width * s.height / 1_500_000) ** 0.5))
            self.view2d.set_model_image(rasterize(self.placed_model, g,
                                                  float(self.placed_model[:, :, 2].min())), g)
        self._fit_pending = fit
        self._geom_version += 1          # ritning, modell eller material kan ha ändrats
        self._refresh_panel()
        self._mark_dirty()
        self._update_views()
        op = self.panel.current()
        self.view2d.highlight_op_shapes(op.shape_ids if op else [])

    def _shown_toolpaths_all(self):
        """Alla aktuella banor (alla vyer i Runt om)."""
        on = {op.id for op in self.project.operations if op.enabled}
        return [tp for tp in self.toolpaths
                if getattr(tp, "dowel", False) or tp.operation.id in on]

    def _shown_toolpaths(self):
        """Banorna som visas: runt om bara den vy som är vald under Runt om.
        Banor för bearbetningar som tagits bort eller bockats av visas inte."""
        on = {op.id for op in self.project.operations if op.enabled}
        tps = [tp for tp in self.toolpaths
               if getattr(tp, "dowel", False) or tp.operation.id in on]
        pl = self.project.model_placement
        if not getattr(pl, "rotary", False):
            return tps
        from ..model3d import rotary_sides
        sides = rotary_sides(pl)
        n = sides.index(pl.side) + 1 if pl.side in sides else 1
        return [tp for tp in tps if getattr(tp, "side", 1) == n]

    def _layout_key(self) -> str:
        """Var allt ligger på materialet. Ändras det (vridet, flyttat, ny fil) ligger
        de gamla banorna på fel ställe och visas inte förrän man genererat om."""
        import json
        from dataclasses import asdict
        p = self.project
        return json.dumps([
            list(p.drawing_offset), getattr(p, "drawing_rotation", 0.0), p.drawing_path,
            [[t.get(k) for k in ("text", "x", "y", "height", "angle", "font", "bold")]
             for t in p.texts],
            asdict(p.model_placement) if self.model is not None else None, p.model_path,
            [p.stock.width, p.stock.height, p.stock.thickness],
            len(self.drawing.shapes) if self.drawing else 0,
            sorted((p.pcb or {}).get("files", {}).items()) if p.pcb else None,
        ], default=str)

    def _update_views(self, changed=True):
        from ..toolpath import display_toolpath
        shown = self._shown_toolpaths()
        stale = set(getattr(self.panel, "stale", set()))
        self._shown_stale = set(stale)
        gen_layout = getattr(self, "_gen_layout", None)
        moved = gen_layout is not None and gen_layout != self._layout_key()
        if moved:
            # Ritningen har vridits/flyttats: de gamla banorna ligger fel, visa dem inte
            shown = [tp for tp in shown if tp.operation.id not in stale
                     and not getattr(tp, "dowel", False)]
            faded = []
        else:
            faded = [tp for tp in shown if tp.operation.id in stale]
            shown = [tp for tp in shown if tp.operation.id not in stale]
        self.view2d.set_toolpaths([display_toolpath(tp, self.project) for tp in shown],
                                  faded=[display_toolpath(tp, self.project) for tp in faded])
        self._update_tab_handles()
        shown = shown + faded
        if changed:
            self.simview.invalidate()   # banorna har ändrats
        if self.tabs.currentWidget() is self.simview and self.simview.dirty:
            with busy(self, "Förbereder simuleringen …"):
                self._update_sim(shown, moved, stale)
        if self.tabs.currentWidget() is self.view3d:
            with busy(self, "Ritar 3D-vyn …"):
                self._update_scale_status()
                self.view3d.set_content(self.drawing, self._view_stock(),
                                        [display_toolpath(tp, self.project, flip_z=True)
                                         for tp in shown],
                                        reset_camera=getattr(self, "_fit_pending", False),
                                        model=self.placed_model)
            self._fit_pending = False

    def _update_sim(self, shown, moved, stale):
        """Bygg simuleringen (fliken Simulering) med banorna som visas."""
        # Materialet visas direkt och resultatet räknas fram utan att fönstret fryser
        show = {"material": self.project.material, "wait": False}
        pl = self.project.model_placement
        if getattr(pl, "rotary", False) and self.model is not None:
            # Runt om: hela stången i 3D med alla vyernas banor, så att man
            # ser den fräsas runt om (stången vrids mellan vyerna)
            from ..model3d import rotary_sides
            sim_tps = self._shown_toolpaths_all()
            if moved:
                sim_tps = [tp for tp in sim_tps if not getattr(tp, "dowel", False)
                           and tp.operation.id not in stale]
            self.simview.set_data(self.project.stock, sim_tps,
                                  self.project.machine.rapid_rate,
                                  accel=self.project.machine.accel,
                                  limits=self.project.machine.limits(),
                                  sides=rotary_sides(pl), **show)
        elif self.project.two_sided:
            # Tvåsidig: materialet i 3D. Sida 1 fräses, materialet vänds och
            # sida 2 fräses; det som tas bort på en sida syns från den andra.
            self.simview.set_data(self.project.stock, shown,
                                  self.project.machine.rapid_rate,
                                  accel=self.project.machine.accel,
                                  limits=self.project.machine.limits(),
                                  flip=self.project.flip_axis, **show)
        else:
            # Simuleringen visar ovansidan (sida 1)
            from ..clamps import clamp_list
            self.simview.clamps = clamp_list(self.project)
            self.simview.set_data(self._view_stock(),
                                  [tp for tp in shown
                                   if getattr(tp.operation, "face", 1) == 1],
                                  self.project.machine.rapid_rate,
                                  accel=self.project.machine.accel,
                                  limits=self.project.machine.limits(),
                                  model=self.placed_model, **show)

    def _tab_changed(self, _=None):
        crashlog.note(f"Flik {self.tabs.tabText(self.tabs.currentIndex())}")
        if self.tabs.currentWidget() is self.simview and self._dirty and self._job is None:
            self.generate()          # simuleringen visar banorna när de är klara
        self._update_views(changed=False)

    def _fit(self):
        if self.tabs.currentWidget() is self.view3d:
            self.view3d.reset_camera(self._view_stock())
        else:
            self.view2d.fit()

    def _update_status(self):
        m = self.project.machine
        tps = self._shown_toolpaths_all()
        total = sum(tp.estimate_seconds(m.rapid_rate, m.accel, m.limits()) for tp in tps)
        tools = len({tp.tool.id for tp in tps})
        if self._dirty:
            txt = "⟳ Ändrat: tryck Generera (Ctrl+R)"
            if tps:
                txt += f"   ·   Förra beräkningen: {fmt_time(total)}"
        else:
            txt = f"Beräknad tid: {fmt_time(total)}"
        pm = self.project.probe_map
        if pm and pm.get("z") is not None and self.project.probe_apply:
            txt += "   ·   Höjdkarta: på"
        if self.project.two_sided:
            txt += "   ·   Tvåsidig"
            if getattr(self, "dowel_warnings", None):
                txt += " ⚠ " + self.dowel_warnings[0]
        if tools > 1:
            txt += f"  ·  {tools} verktyg (en fil per verktyg)"
        s = self.project.stock
        m = self.project.machine
        if s.width > m.work_x or s.height > m.work_y:
            txt += "  ·  ⚠ Materialet är större än maskinens arbetsområde"
        self.status.setText(txt)

    # ------------------------------------------------------------- export
    def export_gcode(self):
        crashlog.note("Spara G-kod")
        if not self.ensure_generated():
            return None
        if not any(tp.moves for tp in self._shown_toolpaths_all()):
            QMessageBox.information(self, "Inget att exportera", "Lägg till en bearbetning först.")
            return
        if not self.run_preflight("Spara G-kod"):
            return None
        start = self.settings.value("last_dir", str(Path.home()))
        if self.project_path:
            start = str(self.project_path.with_suffix(".nc"))
        elif self.project.drawing_path or self.project.model_path:
            start = str(Path(self.project.drawing_path or self.project.model_path).with_suffix(".nc"))
        fn, _ = QFileDialog.getSaveFileName(self, "Exportera G-kod", start,
                                            "G-kod (*.nc *.gcode *.ngc);;Alla filer (*)")
        if not fn:
            return
        if Path(fn).suffix == "":
            fn += ".nc"
        with busy(self, "Sparar G-koden …"):
            files = export(self._shown_toolpaths_all(), self.project, fn)
        QMessageBox.information(self, "G-kod sparad", run_checklist(self, files))
        return files


def run_checklist(win, files) -> str:
    """Instruktion för att köra maskinen, skriven så att alla förstår."""
    s = win.project.stock
    tools = []
    for tp in win.toolpaths:
        if tp.moves and (not tools or tools[-1] != tp.tool.name):
            tools.append(tp.tool.name)
    if win.project.two_sided:
        names = "".join(f"<li>{p.name}</li>" for p in files)
    else:
        names = "".join(f"<li>{p.name}" + (f" – fräs: <b>{tools[i]}</b>" if i < len(tools) else "")
                        + "</li>" for i, p in enumerate(files))
    html = f"""<b>Sparade filer:</b><ol>{names}</ol>
<b>Så kör du maskinen</b><ol>
<li>Skruva eller tejpa fast materialet ({s.width:g} × {s.height:g} × {s.thickness:g} mm) ordentligt på bordet.</li>
<li>Sätt i fräsen <b>{tools[0] if tools else ''}</b> och dra åt.</li>
<li>Kör fräsen till nollpunkten: <b>{s.origin_text()}</b>. Nollställ X, Y och Z.<br>
 Tips för Z: lägg ett papper under fräsen och sänk tills papperet nästan fastnar.</li>
<li>Spindeln: filen skickar <b>S{win.project.machine.s_max}</b> för fullt varv. Skriv <b>$$</b> i
 Candle/UGS och kolla att <b>$30</b> är {win.project.machine.s_max} (eller lägre). Är $30 högre går spindeln långsamt.</li>
<li>Ta på skyddsglasögon. Håll händerna borta när fräsen snurrar.</li>
<li>Öppna filen i Candle eller UGS och tryck <b>Send</b>. Var redo att trycka stopp.</li>
</ol>"""
    mode = getattr(win.project.machine, "toolchange", "files")
    if win.project.two_sided:
        axis = "höger-vänster" if win.project.flip_axis == "y" else "upp-ner"
        html += (f"<p><b>Tvåsidigt:</b> kör alla filer med <b>sida1</b> i namnet. De börjar med "
                 f"två styrhål. Lossa materialet, stick stift ({win.project.dowel_d:g} mm) i "
                 f"hålen i offerskivan och vänd materialet <b>{axis}</b> över stiften. "
                 "Nollställ bara Z på nya ovansidan och kör filerna med <b>sida2</b>.</p>")
    pm = win.project.probe_map
    if pm and pm.get("z") is not None and win.project.probe_apply:
        html += ("<p><b>Höjdkarta:</b> G-koden följer den uppmätta ytan. Nollställ <b>inte</b> Z "
                 "efter mätningen, och kör med samma fräs som du mätte med.</p>")
    if len(files) > 1 and not win.project.two_sided:
        html += ("<p>Kör filerna i ordning. Mellan filerna: byt fräs och nollställ <b>bara Z</b> "
                 "igen (X och Y ska vara kvar).</p>")
    elif len(tools) > 1 and mode == "probe":
        html += ("<p><b>Verktygsbyte med Z-probe:</b> vid varje byte stannar spindeln och maskinen "
                 "åker till bytesplatsen och pausar. Sätt i nästa fräs, lägg touch plate under "
                 "den och fäst klämman, tryck <b>Start/Resume</b>. Maskinen mäter fräsen och "
                 "pausar igen: ta bort plattan och klämman och tryck Start/Resume.<br>"
                 "Prova proben en gång innan, utan fräsning, så att du vet att den fungerar.</p>")
    elif len(tools) > 1 and mode == "m6":
        html += ("<p><b>Verktygsbyte med M6:</b> öppna filen i en sändare som hanterar M6 "
                 "(t.ex. UGS, bCNC eller gSender) och ställ in hur bytet ska göras där. "
                 "Skickas filen rakt till GRBL utan det stannar den med ett fel vid M6.</p>")
    return html


HELP_TEXT = """<p><b>Ny?</b> Tryck på den gröna knappen <b>★ Guide</b> så hjälper programmet dig steg för steg.</p>
<b>Så här fräser du en del själv</b><ol>
<li><b>Öppna</b> – välj en DXF- eller SVG-fil, en STL-fil för 3D, eller en bild (relief, litofan eller konturer av en logga).</li>
<li><b>Material</b> – välj material och ange storlek och tjocklek. Matning och skärdjup räknas ut automatiskt.</li>
<li><b>Markera former</b> i 2D-vyn (klick, Ctrl-klick eller dra en ruta). Under <b>Markera</b>
 finns snabbval: bara yttre konturer, bara hål, alla cirklar, liknande (t.ex. alla hål med samma
 diameter) och per lager. Håll Shift för att lägga till i markeringen.</li>
<li>Lägg till en bearbetning: <b>Profil</b> (skär ut eller gravera), <b>Ficka</b> (fräs ur en yta),
 <b>Borra</b> (hål, stora hål med spiral), <b>V-carve</b> (gravyr med V-fräs, snyggt för text),
 <b>Fasa</b> (snedda kanter), eller för 3D: <b>3D grov</b> och sedan <b>3D fin</b>.
 Med <b>+ Text…</b> skriver du text som kan fräsas. Utan markering väljs lämpliga former automatiskt.</li>
<li><b>STL:</b> klicka på modellen i 3D-fliken. Klickar du i en ficka, på ett hål, en plan yta
 eller en kant föreslår programmet rätt bearbetning med exakt det djup som modellen har.</li>
<li>Ställ in djup, verktyg och hållflikar och tryck <b>Generera</b> (Ctrl+R) för att räkna fram
 banorna, som i en slicer. Ändrade bearbetningar får ⟳ i listan. Med <b>+</b> och <b>−</b>
 lägger du till eller tar bort markerade former i en bearbetning.</li>
<li><b>Simulera</b> (F5) visar hur materialet fräses bort. Röda prickar betyder att en
 snabbförflyttning går genom material.</li>
<li><b>Exportera G-kod</b> och kör filen i t.ex. Candle eller UGS.</li></ol>
<b>Nollpunkt:</b> väljs under Material och maskin (standard: nedre vänstra hörnet och
 materialets ovansida). Den visas som en vit prick med röd X- och grön Y-pil.
 Kör maskinen dit och nollställ X, Y och Z innan du startar.<br>
<b>Ordning:</b> lägg hål och fickor före utskärningen så att delen sitter fast.<br>
<b>Skicka:</b> kör G-koden direkt på maskinen via USB. Testa först med låtsas-CNC:n
 (lattas_cnc_windows.bat), port socket://localhost:23000.<br>
<b>Adaptiv ficka:</b> välj Strategi = Adaptiv i en ficka för grovfräsning med jämn belastning.<br>
<b>Tvåsidig:</b> knappen Tvåsidig lägger till styrhål. Välj Sida 2 på det som fräses från undersidan.<br>
<b>Vrid:</b> knapparna uppe till vänster i ritningen, eller R (medurs) och Shift+R (moturs), vrider allt på materialet.<br>
<b>Kretskort:</b> öppna en Gerber-fil (eller välj Ett kretskort i guiden). Isolering,
 borrning per hålstorlek och utskärning skapas själva.<br>
<b>Sond:</b> mät ytan (PCB, gravyr) så att G-koden följer den. Kräver probe-klämma och kabel.<br>
<b>Mus:</b> scrollhjul zoomar, mitten- eller högerknapp panorerar. I 3D roterar vänsterknappen."""
