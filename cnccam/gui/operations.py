"""Panelen med bearbetningar och deras inställningar."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                               QVBoxLayout, QWidget, QToolButton)

from ..materials import MATERIALS, DEFAULT_MATERIAL, cutting_data, get_material
from ..project import (Operation, PROFILE, POCKET, DRILL, ROUGH3D, FINISH3D, VCARVE, CHAMFER, ISOLATE, CLEAR_COPPER,
                       OPS_3D, OP_NAMES, SIDE_NAMES, DIRECTION_NAMES)
from ..tools import ToolLibrary
from .widgets import dspin, ispin, Section, StepoverEdit
from .icons import icon
from ..i18n import tr
from PySide6.QtWidgets import QGridLayout, QSizePolicy
from .theme import col

OP_ICONS = {PROFILE: "profile", POCKET: "pocket", DRILL: "drill", VCARVE: "vcarve",
            CHAMFER: "chamfer", ROUGH3D: "rough3d", FINISH3D: "finish3d", ISOLATE: "isolate",
            CLEAR_COPPER: "clearcopper"}


def apply_tool_defaults(op: Operation, tool, material_key: str | None = None,
                        machine=None) -> None:
    """Hämta matning, varvtal och skärdjup.

    Med ett material räknas värdena ut för just det materialet, annars
    används verktygets egna värden från biblioteket.
    """
    from ..toolpath import stepover_reference
    op.tool_id = tool.id
    was_mm = op.stepover_mm is not None
    op.stepover_mm = None
    keep_single_pass = op.kind == FINISH3D and op.stepdown == 0
    if material_key:
        data = cutting_data(tool, get_material(material_key), machine)
        op.feed, op.plunge, op.rpm = data["feed"], data["plunge"], data["rpm"]
        op.stepdown, op.stepover = data["stepdown"], data["stepover"]
    else:
        op.feed, op.plunge, op.rpm = tool.feed, tool.plunge, tool.rpm
        op.stepdown, op.stepover = tool.stepdown, tool.stepover
    ref = stepover_reference(op, tool)
    if not material_key and tool.stepover_mm and op.kind != ISOLATE:
        op.stepover = tool.stepover_mm / ref
    if op.kind == FINISH3D:
        op.stepover = min(op.stepover, 0.15)
        if keep_single_pass:
            op.stepdown = 0.0
    # Valde användaren mm (eller verktyget anges i mm) fortsätter sidsteget i mm
    if was_mm or (not material_key and tool.stepover_mm and op.kind != ISOLATE):
        op.stepover_mm = round(op.stepover * ref, 3)


class OperationPanel(QWidget):
    changed = Signal()               # något i en bearbetning ändrades
    current_changed = Signal(object) # vald bearbetning (eller None)
    use_selection = Signal(str)      # "replace", "add" eller "remove" med markerade former
    add_text = Signal()              # användaren vill skriva en text
    cut_gaps = Signal(object)        # fräs mellanrummen mellan nära delar med en mindre fräs
    machine_selected = Signal(str)   # maskinprofil vald i listrutan
    material_selected = Signal(str)  # material valt i listrutan
    material_guide = Signal()        # visa materialguiden (skärdata)
    stock_size_changed = Signal(float, float, float)   # bredd, längd, tjocklek (bara projektet)

    def __init__(self, library: ToolLibrary, parent=None):
        super().__init__(parent)
        self.lib = library
        self.material_key = DEFAULT_MATERIAL
        self.two_sided = False
        self.machine = None
        self.advanced = False
        self.stale: set[str] = set()      # bearbetningar som ändrats sedan Generera
        self.ops: list[Operation] = []
        self._loading = False
        self.warnings: dict[str, list[str]] = {}

        # --- lista
        self.list = QListWidget()
        self.list.setObjectName("oplist")
        self.list.setIconSize(QSize(18, 18))
        self.list.setMinimumHeight(110)
        self.list.currentRowChanged.connect(self._row_changed)
        self.list.itemChanged.connect(self._item_checked)

        grid2d = QGridLayout()
        grid3d = QGridLayout()
        for g in (grid2d, grid3d):
            g.setSpacing(4)
        self.btn_add = {}
        labels = {PROFILE: "Profil", POCKET: "Ficka", DRILL: "Borra",
                  VCARVE: "V-carve", CHAMFER: "Fasa", ISOLATE: "Isolering", CLEAR_COPPER: "Rensa koppar",
                  ROUGH3D: "3D grov", FINISH3D: "3D fin"}
        tips = {PROFILE: "Fräs längs konturen: skär ut delar eller gravera linjer",
                POCKET: "Fräs bort allt material innanför en sluten form",
                DRILL: "Borra hål. Hål större än fräsen fräses med spiral.",
                VCARVE: "Gravyr med V-fräs där djupet följer bredden – skarpa hörn, "
                        "snyggt för text och logotyper",
                CHAMFER: "Fasa (snedda av) kanter med en V-fräs",
                CLEAR_COPPER: "Kretskort: fräs bort all koppar som inte hör till ledarna "
                              "(planfräs ca 1 mm). Isoleringen tar sedan kanten runt ledarna.",
                ISOLATE: "Kretskort: fräs runt kopparytorna så att ledarna skiljs åt "
                         "(V-fräs, ca 0,1 mm djupt). Öppna Gerber-filer för att få formerna.",
                ROUGH3D: "Fräs snabbt bort det mesta runt 3D-modellen (planfräs)",
                FINISH3D: "Fräs fram den släta ytan på 3D-modellen (kulfräs)"}
        def tile(text, ic, tip):
            b = QToolButton()
            b.setText(text)
            b.setIcon(icon(ic))
            b.setIconSize(QSize(18, 18))
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setProperty("tile", True)
            b.setMinimumSize(60, 30)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.setToolTip(f"<b>{text}</b><br>{tip}")
            b.setCursor(Qt.PointingHandCursor)
            return b

        icons2d = {PROFILE: "profile", POCKET: "pocket", DRILL: "drill", VCARVE: "vcarve",
                   CHAMFER: "chamfer", ROUGH3D: "rough3d", FINISH3D: "finish3d",
                   ISOLATE: "isolate", CLEAR_COPPER: "clearcopper"}
        n2d = 0
        for kind in (PROFILE, POCKET, DRILL, VCARVE, CHAMFER, ISOLATE, CLEAR_COPPER):
            b = tile(labels[kind], icons2d[kind], tips[kind])
            grid2d.addWidget(b, n2d // 3, n2d % 3)
            n2d += 1
            self.btn_add[kind] = b
        self.btn_text = tile("Text", "text", "Skriv en text, t.ex. ett namn, som sedan kan "
                             "V-carvas eller fräsas")
        self.btn_text.clicked.connect(self.add_text.emit)
        grid2d.addWidget(self.btn_text, n2d // 3, n2d % 3)
        for n, kind in enumerate((ROUGH3D, FINISH3D)):
            b = tile(labels[kind], icons2d[kind], tips[kind])
            grid3d.addWidget(b, 0, n)
            self.btn_add[kind] = b
        grid3d.addWidget(QWidget(), 0, 2)
        grid3d.setColumnStretch(0, 1)
        grid3d.setColumnStretch(1, 1)
        grid3d.setColumnStretch(2, 1)
        edit_row = QHBoxLayout()
        self.btn_up = QToolButton()
        self.btn_up.setIcon(icon("up"))
        self.btn_down = QToolButton()
        self.btn_down.setIcon(icon("down"))
        self.btn_del = QToolButton()
        self.btn_del.setIcon(icon("delete"))
        self.btn_del.setText("Ta bort")
        self.btn_del.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        for b in (self.btn_up, self.btn_down, self.btn_del):
            b.setProperty("small", True)
            b.setIconSize(QSize(16, 16))
        self.btn_up.setToolTip("Flytta upp (fräses tidigare)")
        self.btn_down.setToolTip("Flytta ner (fräses senare)")
        self.btn_up.clicked.connect(lambda: self._move(-1))
        self.btn_down.clicked.connect(lambda: self._move(1))
        self.btn_del.clicked.connect(self._delete)
        edit_row.addWidget(self.btn_up)
        edit_row.addWidget(self.btn_down)
        edit_row.addStretch()
        edit_row.addWidget(self.btn_del)

        # --- inställningar
        self.box = QGroupBox("Inställningar")
        self.form = QFormLayout(self.box)
        self.name = QLineEdit()
        self.tool = QComboBox()
        self.shapes_label = QLabel()
        self.btn_shapes = QPushButton("Byt till markerade")
        self.btn_shapes.setToolTip("Bearbetningen använder bara de former som är markerade nu")
        self.btn_shapes.clicked.connect(lambda: self.use_selection.emit("replace"))
        self.btn_shapes_add = QToolButton(text="+")
        self.btn_shapes_add.setToolTip("Lägg till markerade former i bearbetningen")
        self.btn_shapes_add.clicked.connect(lambda: self.use_selection.emit("add"))
        self.btn_shapes_rem = QToolButton(text="−")
        self.btn_shapes_rem.setToolTip("Ta bort markerade former från bearbetningen")
        self.btn_shapes_rem.clicked.connect(lambda: self.use_selection.emit("remove"))
        self.depth = dspin(1, 0.01, 200, 0.1, 2)
        self.start_depth = dspin(0, 0, 200, 0.1, 2)
        self.stepdown = dspin(0.5, 0.0, 20, 0.05, 2)
        self.stepdown.setSpecialValueText("Hela djupet (efter grovfräsning)")
        self.feed = dspin(400, 1, 10000, 10, 0, " mm/min")
        self.plunge = dspin(100, 1, 5000, 10, 0, " mm/min")
        self.rpm = ispin(10000, 0, 60000, 500, " varv/min")
        self.side = QComboBox()
        for k, v in SIDE_NAMES.items():
            self.side.addItem(v, k)
        self.climb = QComboBox()
        self.climb.addItem("Medfräsning (rekommenderas)", True)
        self.climb.addItem("Motfräsning", False)
        self.allowance = dspin(0, -5, 5, 0.05, 2)
        self.tabs = ispin(0, 0, 50)
        self.tab_width = dspin(4, 0.5, 50, 0.5, 1)
        self.tab_height = dspin(1, 0.1, 50, 0.1, 2)
        self.tab_spacing = dspin(0, 0, 1000, 10, 0)
        self.tab_spacing.setSpecialValueText("Av")
        self.stepover = StepoverEdit(40)
        self.peck = dspin(1, 0, 50, 0.5, 2)
        self.passes = ispin(2, 1, 10)
        self.ramp = QCheckBox("Rampa ner längs banan")
        self.adapt_feed = QCheckBox("Anpassa matningen efter ingreppet")
        self.holder_clear = QCheckBox("Fräs ner material som tar i")
        self.overhang = QCheckBox("Gå ut över materialets kanter")
        self.ramp_angle = dspin(3, 0.5, 45, 0.5, 1, " °")
        self.lead_in = QCheckBox("Mjuk in- och utkörning (båge)")
        self.lead_radius = dspin(0, 0, 50, 0.5, 2, " mm")
        self.lead_radius.setSpecialValueText("Automatiskt")
        self.corner_relief = QComboBox()
        from ..edges import RELIEF_NAMES
        for k, v in RELIEF_NAMES.items():
            self.corner_relief.addItem(v, k)
        self.rest = QComboBox()
        self.chamfer_width = dspin(1, 0.05, 20, 0.1, 2)
        self.direction = QComboBox()
        for k, v in DIRECTION_NAMES.items():
            self.direction.addItem(v, k)
        self.boundary = QComboBox()
        self.boundary.addItem("Bara runt modellen (snabbare)", "model")
        self.boundary.addItem("Hela materialet", "stock")
        self.strategy = QComboBox()
        self.strategy.addItem("Vanlig (ringar inifrån och ut)", "offset")
        self.strategy.addItem("Adaptiv (jämn belastning, grovfräsning)", "adaptive")
        self.face = QComboBox()
        self.face.addItem("Sida 1 (ovansidan)", 1)
        self.face.addItem("Sida 2 (undersidan, efter vändning)", 2)
        self.warn_label = QLabel()
        self.warn_label.setWordWrap(True)
        self.warn_label.setStyleSheet(f"color: {col('warn')}")
        # Profil där nära delar slogs ihop: lägg till en profil med mindre fräs
        # som fräser mellanrummen (restmaterial efter den här fräsen)
        self.btn_gaps = QPushButton("Fräs mellanrummen med en mindre fräs…")
        self.btn_gaps.setToolTip(
            "En fräs kan inte gå in i ett mellanrum som är smalare än sin diameter.\n"
            "Lägger till en profil med en mindre fräs direkt efter den här, som bara\n"
            "fräser där den här fräsen inte kom åt. Du byter fräs mellan dem.")
        self.btn_gaps.clicked.connect(lambda: self.current() and self.cut_gaps.emit(self.current()))
        self.btn_gaps.hide()

        self.rows = {}
        def row(key, label, w, tip=None):
            if tip:
                w.setToolTip(tip)
            self.form.addRow(label, w)
            self.rows[key] = w
        row("name", "Namn", self.name)
        row("tool", "Verktyg", self.tool, "Byter du verktyg hämtas dess matning och varvtal")
        shapes_row = QHBoxLayout()
        shapes_row.addWidget(self.shapes_label)
        shapes_row.addWidget(self.btn_shapes)
        shapes_row.addWidget(self.btn_shapes_add)
        shapes_row.addWidget(self.btn_shapes_rem)
        sw = QWidget(); sw.setLayout(shapes_row); shapes_row.setContentsMargins(0, 0, 0, 0)
        row("shapes", "Former", sw)
        row("side", "Sida", self.side, "Utsida: delen blir exakt som ritningen. "
            "Insida: hålet blir exakt. På linjen: för gravyr.")
        row("face", "Fräses på", self.face, "Tvåsidig fräsning: sida 2 fräses efter att "
            "materialet vänts över styrstiften. Rita formerna som de syns ovanifrån "
            "(genom materialet), programmet speglar dem.")
        row("strategy", "Strategi", self.strategy, "Adaptiv: fräsen tar bara en smal remsa "
            "i sidled (högst 20 % av diametern) men går dubbelt så djupt och lite fortare. "
            "Jämn belastning, inga överbelastade hörn. Bäst för grovfräsning av stora fickor.")
        row("depth", "Djup", self.depth, "Hur djupt det ska fräsas totalt")
        row("start_depth", "Startdjup", self.start_depth, "Börja så här långt ner (0 = ovansidan)")
        row("stepdown", "Skärdjup per varv", self.stepdown)
        row("stepover", "Sidsteg", self.stepover, "Avstånd mellan varven. Välj % (av fräsens "
            "diameter) eller mm. Bredvid visas samma sidsteg i den andra enheten. "
            "Isolering: procenten räknas på spårets bredd.")
        row("passes", "Antal varv", self.passes, "Isolering: så här många varv runt varje "
            "kopparyta. Fler varv ger bredare spår och lättare lödning.")
        row("climb", "Riktning", self.climb, "Medfräsning ger renare kant och mindre "
            "belastning på en lätt maskin som 3018")
        row("allowance", "Lämna material", self.allowance,
            "Lämna lite material för ett finskär senare (0 = fräs till måttet)")
        row("tabs", "Hållflikar", self.tabs, "Små broar som håller kvar delen när den skärs ut")
        row("tab_width", "Flikbredd", self.tab_width)
        row("tab_height", "Flikhöjd", self.tab_height)
        row("tab_spacing", "Flikavstånd", self.tab_spacing,
            "Minst en flik per så här många mm längs konturen. Stora delar får då fler\n"
            "flikar, små minst så många som Hållflikar. Av = bara antalet.\n"
            "Flikarna syns som orange broar i ritningen efter Generera.")
        row("chamfer_width", "Fasens bredd", self.chamfer_width,
            "Hur bred fasen blir i ovankant. Djupet räknas ut från V-fräsens vinkel.")
        row("direction", "Riktning", self.direction,
            "Korsvis ger slätast yta men tar dubbelt så lång tid")
        row("boundary", "Område", self.boundary,
            "Bara runt modellen: fräsen jobbar inom modellens kontur plus en fräsradie, "
            "och lämnar resten för en utskärning. Hela materialet: allt fräses ner.")
        row("ramp", "Nedgång", self.ramp, "Fräsen går snett ner längs banan i stället för "
            "rakt ner. Skonsamt för fräsen och maskinen.")
        row("ramp_angle", "Rampvinkel", self.ramp_angle)
        row("lead_in", "In-/utkörning", self.lead_in,
            "Fräsen går ner ute i spillet och glider in mot konturen i en båge, och ut\n"
            "i en båge när varvet är klart. Då blir det inget märke på kanten där\n"
            "fräsen gick ner. Gäller utsida och insida (inte på linjen).")
        row("lead_radius", "Bågradie", self.lead_radius,
            "Bågens radie. Automatiskt = halva fräsens diameter. Får bågen inte plats (t.ex. i\n"
            "ett litet hål) blir den mindre, eller utelämnas.")
        row("corner_relief", "Hörnfrigång", self.corner_relief,
            "En rund fräs lämnar en radie i innerhörnen. Med hörnfrigång fräses en liten\n"
            "urgröpning så att en fyrkantig del (tapp, hylla, lock) passar ända in.\n"
            "Dogbone: diagonalt in i hörnet. T-bone: rakt ut i änden, långsidorna förblir raka.")
        row("overhang", "Planing", self.overhang,
            "Där fickan når materialets kant går fräsen ut över kanten, så att ingen list\n"
            "blir kvar. Sätts när man klickar på en plan yta i 3D-modellen.")
        row("holder_clear", "Frigång för collet", self.holder_clear,
            "Går fräsen så djupt att spännhylsan (colleten) skulle slå i materialet utanför\n"
            "delen, fräses det materialet ner först med samma fräs. Delen rörs aldrig.\n"
            "Tar colleten i själva delen får du en varning i stället.")
        row("adapt_feed", "Matning efter ingrepp", self.adapt_feed,
            "Högre matning där fräsen bara tar en smal remsa (annars gnider den och blir\n"
            "varm), lägre där den plötsligt går i fullt spår. Gäller planfräsar. Gränserna\n"
            "ställs in under Material och maskin.")
        row("rest", "Restmaterial efter", self.rest,
            "Fräs bara det som ett större verktyg inte kom åt: hörnen i en ficka, och\n"
            "mellanrummen mellan delar som låg för nära varandra i en profil. Lägg den\n"
            "här bearbetningen efter den med det större verktyget.")
        row("peck", "Stegborrning", self.peck, "Lyft ur hålet efter så här många mm "
            "för att få bort spånor (0 = borra i ett svep)")
        row("feed", "Matning", self.feed)
        row("plunge", "Matning nedåt", self.plunge)
        row("rpm", "Varvtal", self.rpm)
        self.form.addRow(self.warn_label)
        self.form.addRow(self.btn_gaps)

        for w in (self.depth, self.start_depth, self.stepdown, self.feed, self.plunge, self.rpm,
                  self.allowance, self.tabs, self.tab_width, self.tab_height, self.tab_spacing,
                  self.stepover,
                  self.peck, self.passes):
            w.valueChanged.connect(self._store)
        for w in (self.side, self.climb, self.direction, self.rest, self.boundary,
                  self.strategy, self.face):
            w.currentIndexChanged.connect(self._store)
        self.chamfer_width.valueChanged.connect(self._store)
        self.ramp_angle.valueChanged.connect(self._store)
        self.ramp.toggled.connect(self._store)
        self.adapt_feed.toggled.connect(self._store)
        self.holder_clear.toggled.connect(self._store)
        self.overhang.toggled.connect(self._store)
        self.lead_in.toggled.connect(self._store)
        self.lead_radius.valueChanged.connect(self._store)
        self.corner_relief.currentIndexChanged.connect(self._store)
        self.tool.currentIndexChanged.connect(self._tool_changed)
        self.name.editingFinished.connect(self._store)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(4)
        # Maskin och material: syns alltid, går att byta direkt
        self.machine_combo = QComboBox()
        self.machine_combo.setToolTip("CNC-fräsen. Ändra eller lägg till under CNC-fräs i verktygsfältet.")
        self.material_combo = QComboBox()
        self.material_combo.setToolTip("Materialet. Matning och skärdjup räknas ut efter det. "
                                       "Storlek och tjocklek ställs in under Material.")
        for c in (self.machine_combo, self.material_combo):
            c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            c.setMinimumContentsLength(12)
        self.machine_combo.activated.connect(
            lambda i: self.machine_selected.emit(self.machine_combo.itemData(i)))
        self.material_combo.activated.connect(
            lambda i: self.material_selected.emit(self.material_combo.itemData(i)))
        # Materialets storlek för just det här projektet (ändrar inte materialbiblioteket)
        self.stock_w = dspin(100, 1, 2000, 1, 1, "")
        self.stock_h = dspin(80, 1, 2000, 1, 1, "")
        self.stock_t = dspin(6, 0.1, 500, 0.5, 2, "")
        size_row = QHBoxLayout()
        size_row.setSpacing(3)
        for i, (w, tip) in enumerate(((self.stock_w, "Bredd (X) i mm"), (self.stock_h, "Längd (Y) i mm"),
                                      (self.stock_t, "Tjocklek (Z) i mm"))):
            w.setToolTip(tip)
            w.setAlignment(Qt.AlignRight)
            w.setMinimumWidth(58)
            # Får krympa under sin föreslagna bredd, så att panelen inte blir bredare
            w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            w.editingFinished.connect(self._stock_edited)
            if i:
                x = QLabel("×")
                x.setObjectName("dim")
                size_row.addWidget(x)
            size_row.addWidget(w, 1)
        unit = QLabel("mm")
        unit.setObjectName("dim")
        size_row.addWidget(unit)
        size_w = QWidget()
        size_w.setLayout(size_row)
        size_row.setContentsMargins(0, 0, 0, 0)
        size_w.setToolTip("Materialets storlek för det här jobbet: bredd × längd × tjocklek. "
                          "Sparas i projektet, inte i materialbiblioteket.")
        mm_w = QWidget()
        mm = QFormLayout(mm_w)
        mm.setContentsMargins(2, 0, 2, 4)
        mm.setHorizontalSpacing(8)
        mm.setVerticalSpacing(4)
        mm.addRow(QLabel("CNC-fräs"), self.machine_combo)
        mat_row = QHBoxLayout()
        mat_row.setContentsMargins(0, 0, 0, 0)
        mat_row.setSpacing(3)
        mat_row.addWidget(self.material_combo, 1)
        self.btn_guide = QPushButton("Skärdata")
        self.btn_guide.setToolTip("Materialguide: varvtal, matning och skärdjup för alla fräsar "
                                  "i materialet, med råd")
        self.btn_guide.clicked.connect(self.material_guide.emit)
        mat_row.addWidget(self.btn_guide)
        mat_w = QWidget()
        mat_w.setLayout(mat_row)
        mm.addRow(QLabel("Material"), mat_w)
        mm.addRow(QLabel("Storlek"), size_w)
        self.chk_fit_stl = QCheckBox("Anpassa storleken efter STL-modellen")
        self.chk_fit_stl.setChecked(True)
        self.chk_fit_stl.setToolTip(
            "På: när du läser in en STL får materialet modellens storlek plus 5 mm runt om, "
            "och modellens höjd som tjocklek.\nAv: materialet behåller storleken du har "
            "ställt in. Det görs bara större om modellen inte ryms.")
        mm.addRow(QLabel(""), self.chk_fit_stl)
        self.sec_machine = Section("Maskin och material", "machine", mm_w)
        lay.addWidget(self.sec_machine)

        def grid_widget(g):
            w = QWidget()
            g.setContentsMargins(0, 0, 0, 4)
            w.setLayout(g)
            return w
        self.sec_add2d = Section("Lägg till – 2D", "add2d", grid_widget(grid2d))
        self.sec_add3d = Section("Lägg till – 3D", "add3d", grid_widget(grid3d), expanded=False)
        lay.addWidget(self.sec_add2d)
        lay.addWidget(self.sec_add3d)

        ops_w = QWidget()
        ops_l = QVBoxLayout(ops_w)
        ops_l.setContentsMargins(0, 0, 0, 0)
        ops_l.setSpacing(4)
        ops_l.addWidget(self.list)
        ops_l.addLayout(edit_row)
        self.sec_ops = Section("Bearbetningar (körs uppifrån och ner)", "ops", ops_w)
        lay.addWidget(self.sec_ops)

        set_w = QWidget()
        set_l = QVBoxLayout(set_w)
        set_l.setContentsMargins(0, 0, 0, 0)
        set_l.setSpacing(4)
        self.box.setTitle("")
        self.box.setObjectName("opbox")
        set_l.addWidget(self.box)
        self.chk_adv = QCheckBox("Visa avancerade inställningar")
        self.chk_adv.setToolTip("Matning, varvtal, riktning och andra detaljer. "
                                "Utan bocken räknas de ut automatiskt från materialet.")
        self.chk_adv.toggled.connect(self.set_advanced)
        set_l.addWidget(self.chk_adv)
        self.sec_settings = Section("Inställningar", "settings", set_w)
        lay.addWidget(self.sec_settings)
        lay.addStretch()
        self.refresh_tools()
        self._show(None)

    # ------------------------------------------------------------- data
    def set_stock_size(self, w: float, h: float, t: float):
        for spin, v in ((self.stock_w, w), (self.stock_h, h), (self.stock_t, t)):
            spin.blockSignals(True)
            spin.setValue(v)
            spin.blockSignals(False)

    def _stock_edited(self):
        self.stock_size_changed.emit(self.stock_w.value(), self.stock_h.value(), self.stock_t.value())

    def set_machine_material(self, machine, material_key: str):
        """Fyll listrutorna med biblioteken och markera projektets maskin och material."""
        from ..project import machine_profiles
        profs = machine_profiles()
        c = self.machine_combo
        c.blockSignals(True)
        c.clear()
        for k, mp in profs.items():
            c.addItem(mp.name, k)
        if machine is not None and c.findData(machine.profile) < 0:
            c.addItem(machine.name, machine.profile)      # maskin från ett projekt
        c.setCurrentIndex(max(0, c.findData(machine.profile if machine else None)))
        c.blockSignals(False)
        c = self.material_combo
        c.blockSignals(True)
        c.clear()
        for k, m in MATERIALS.items():
            c.addItem(m.name, k)
        if material_key and c.findData(material_key) < 0:
            c.addItem(material_key, material_key)
        c.setCurrentIndex(max(0, c.findData(material_key)))
        c.blockSignals(False)

    def set_operations(self, ops: list[Operation]):
        self.ops = ops
        self.refresh_list()

    def refresh_tools(self):
        self.tool.blockSignals(True)
        self.tool.clear()
        for t in self.lib.tools:
            self.tool.addItem(t.name, t.id)
        self.tool.blockSignals(False)
        self._show(self.current())

    def _label(self, op) -> str:
        tool = self.lib.get(op.tool_id)
        text = f"{op.display_name()}  –  {tool.name if tool else 'verktyg saknas!'}, {op.depth:g} mm"
        if op.kind in OPS_3D:
            text = f"{op.display_name()}  –  {tool.name if tool else 'verktyg saknas!'}"
        elif op.kind == CHAMFER and tool is not None and tool.type == "vbit":
            from ..strategies import chamfer_depth
            text = (f"{op.display_name()}  –  {tool.name}, fas {op.chamfer_width:g} mm "
                    f"(djup {chamfer_depth(tool, op.chamfer_width):.1f} mm)")
        if getattr(op, "face", 1) == 2:
            text = "[Sida 2] " + text
        if self.warnings.get(op.id):
            text = "⚠ " + text
        if op.id in self.stale:
            text = "⟳ " + text      # ändrad sedan banorna genererades
        return text

    def set_stale(self, ids):
        """Markera bearbetningar vars banor inte är genererade efter senaste ändringen."""
        ids = set(ids)
        if ids == self.stale:
            return
        self.stale = ids
        self.list.blockSignals(True)
        for row, op in enumerate(self.ops):
            it = self.list.item(row)
            if it is not None:
                it.setText(self._label(op))
                it.setToolTip("Ändrad: tryck Generera för att räkna om banan"
                              if op.id in ids else "")
        self.list.blockSignals(False)

    def refresh_list(self, select: int | None = None):
        row = self.list.currentRow() if select is None else select
        self.list.blockSignals(True)
        self.list.clear()
        for op in self.ops:
            text = self._label(op)
            it = QListWidgetItem(icon(OP_ICONS.get(op.kind, "profile")), text)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if op.enabled else Qt.Unchecked)
            if op.id in self.stale:
                it.setToolTip("Ändrad: tryck Generera för att räkna om banan")
            self.list.addItem(it)
        self.list.blockSignals(False)
        if self.ops:
            self.list.setCurrentRow(max(0, min(row, len(self.ops) - 1)))
        self._row_changed(self.list.currentRow())

    def current(self) -> Operation | None:
        i = self.list.currentRow()
        return self.ops[i] if 0 <= i < len(self.ops) else None

    def add_operation(self, op: Operation):
        self.ops.append(op)
        self.refresh_list(len(self.ops) - 1)
        self.changed.emit()

    def set_warnings(self, warnings: dict[str, list[str]]):
        self.warnings = warnings
        self.refresh_list()

    # ------------------------------------------------------------- händelser
    def _row_changed(self, _row):
        op = self.current()
        self._show(op)
        self.current_changed.emit(op)

    def _item_checked(self, item):
        i = self.list.row(item)
        if 0 <= i < len(self.ops):
            self.ops[i].enabled = item.checkState() == Qt.Checked
            self.changed.emit()

    def _move(self, d):
        i = self.list.currentRow()
        j = i + d
        if 0 <= i < len(self.ops) and 0 <= j < len(self.ops):
            self.ops[i], self.ops[j] = self.ops[j], self.ops[i]
            self.refresh_list(j)
            self.changed.emit()

    def _delete(self):
        i = self.list.currentRow()
        if 0 <= i < len(self.ops):
            del self.ops[i]
            self.refresh_list(max(0, i - 1))
            self.changed.emit()

    def _stepover_ref(self, op: Operation) -> float:
        """Diametern som sidsteget i procent räknas på (fräsen, eller spåret vid isolering)."""
        from ..toolpath import stepover_reference
        tool = self.lib.get(op.tool_id)
        return stepover_reference(op, tool) if tool else 3.175

    def _tool_changed(self):
        op = self.current()
        if op is None or self._loading:
            return
        tool = self.lib.get(self.tool.currentData())
        if tool:
            apply_tool_defaults(op, tool, self.material_key, self.machine)
            self._show(op)
            self.refresh_list()
            self.changed.emit()

    def _show(self, op: Operation | None):
        self.box.setEnabled(op is not None)
        self.btn_del.setEnabled(op is not None)
        if op is None:
            self.sec_settings.set_title(tr("Inställningar"))
            self.warn_label.setText("")
            self.btn_gaps.hide()
            return
        self._loading = True
        self.sec_settings.set_title(tr(f"Inställningar – {OP_NAMES[op.kind]}"))
        self.name.setText(op.name)
        self.name.setPlaceholderText(OP_NAMES[op.kind])
        idx = self.tool.findData(op.tool_id)
        self.tool.setCurrentIndex(idx)
        self.shapes_label.setText(f"{len(op.shape_ids)} st")
        self.depth.setValue(op.depth)
        self.start_depth.setValue(op.start_depth)
        self.stepdown.setMinimum(0.0 if op.kind == FINISH3D else 0.01)
        self.stepdown.setValue((op.stepdown or 0.0) if op.kind == FINISH3D else (op.stepdown or 0.5))
        self.feed.setValue(op.feed or 400)
        self.plunge.setValue(op.plunge or 100)
        self.rpm.setValue(op.rpm or 10000)
        self.side.setCurrentIndex(self.side.findData(op.side))
        self.climb.setCurrentIndex(0 if op.climb else 1)
        self.allowance.setValue(op.allowance)
        self.tabs.setValue(op.tabs)
        self.tab_width.setValue(op.tab_width)
        self.tab_height.setValue(op.tab_height)
        self.tab_spacing.setValue(float(getattr(op, "tab_spacing", 0.0) or 0.0))
        self.stepover.set_reference(self._stepover_ref(op))
        self.stepover.set_value(op.stepover or (0.5 if op.kind == ISOLATE else 0.4),
                                getattr(op, "stepover_mm", None))
        self.peck.setValue(op.peck)
        self.passes.setValue(getattr(op, "passes", 2))
        self.ramp.setChecked(op.ramp)
        self.adapt_feed.setChecked(getattr(op, "adapt_feed", True))
        self.holder_clear.setChecked(bool(getattr(op, "holder_clear", True)))
        self.overhang.setChecked(bool(getattr(op, "overhang", False)))
        self.ramp_angle.setValue(op.ramp_angle)
        self.lead_in.setChecked(bool(getattr(op, "lead_in", False)))
        self.lead_radius.setValue(float(getattr(op, "lead_radius", 0.0) or 0.0))
        self.corner_relief.setCurrentIndex(
            max(0, self.corner_relief.findData(getattr(op, "corner_relief", "off") or "off")))
        self.chamfer_width.setValue(op.chamfer_width)
        self.direction.setCurrentIndex(max(0, self.direction.findData(op.direction)))
        self.boundary.setCurrentIndex(max(0, self.boundary.findData(getattr(op, "boundary", "model"))))
        self.strategy.setCurrentIndex(max(0, self.strategy.findData(getattr(op, "strategy", "offset"))))
        self.face.setCurrentIndex(max(0, self.face.findData(getattr(op, "face", 1))))
        self.rest.clear()
        self.rest.addItem("Av", 0.0)
        cur = self.lib.get(op.tool_id)
        seen = set()
        for t in self.lib.tools:
            dia = round(t.cutting_diameter(), 3)
            if t.type == "vbit" or dia in seen:
                continue
            if cur is None or dia > cur.cutting_diameter():
                self.rest.addItem(f"Ø{dia:g} mm ({t.name})", dia)
                seen.add(dia)
        if op.rest_diameter and not any(abs(d - op.rest_diameter) < 1e-6 for d in (
                self.rest.itemData(k) for k in range(self.rest.count()))):
            # Fräsen finns inte (längre) i biblioteket: visa måttet ändå. Annars stod
            # det "Av", och nästa ändring stängde av restmaterialet.
            self.rest.addItem(f"Ø{op.rest_diameter:g} mm", op.rest_diameter)
        idx = 0
        for k in range(self.rest.count()):
            if abs(self.rest.itemData(k) - op.rest_diameter) < 1e-6:
                idx = k
                break
        self.rest.setCurrentIndex(idx)
        visible = {
            PROFILE: {"side", "stepdown", "climb", "allowance", "tabs", "tab_width", "tab_height",
                      "tab_spacing",
                      "feed", "ramp", "ramp_angle", "adapt_feed", "lead_in", "lead_radius",
                      "corner_relief", "rest", "holder_clear"},
            POCKET: {"stepdown", "stepover", "climb", "allowance", "feed", "ramp", "ramp_angle",
                     "rest", "strategy", "adapt_feed", "overhang", "corner_relief",
                     "holder_clear"},
            DRILL: {"peck", "stepdown"},
            VCARVE: {"stepdown", "climb", "feed"},
            CHAMFER: {"chamfer_width", "climb", "feed", "ramp", "ramp_angle"},
            ROUGH3D: {"stepdown", "stepover", "allowance", "feed", "boundary", "adapt_feed",
                      "holder_clear"},
            FINISH3D: {"stepover", "stepdown", "feed", "direction", "boundary", "holder_clear"},
            ISOLATE: {"stepover", "passes", "climb", "feed"},
            CLEAR_COPPER: {"stepover", "allowance", "climb", "feed"},
        }[op.kind] | {"name", "tool", "shapes", "depth", "start_depth", "plunge", "rpm"}
        if op.kind == CHAMFER:
            visible -= {"depth", "start_depth"}
        if op.kind in OPS_3D:
            visible -= {"shapes", "start_depth"}
        elif self.two_sided or getattr(op, "face", 1) == 2:
            visible |= {"face"}
        if not self.advanced:
            # Enkelt läge: bara det viktigaste
            keep = {"tool", "shapes", "side", "depth", "tabs", "tab_width", "tab_height",
                    "chamfer_width", "strategy", "face",
                    "passes", "lead_in", "corner_relief"}
            if getattr(op, "overhang", False):
                keep |= {"overhang"}
            if op.kind == FINISH3D:
                keep |= {"stepdown", "direction"}
            if op.kind in OPS_3D:
                keep |= {"boundary"}
            if op.kind == CLEAR_COPPER:
                keep |= {"allowance"}
            if op.rest_diameter:
                keep |= {"rest"}
            visible &= keep
        for key, w in self.rows.items():
            w.setVisible(key in visible)
            self.form.labelForField(w).setVisible(key in visible)
        self.warn_label.setText("\n".join("⚠ " + w for w in self.warnings.get(op.id, [])))
        self.btn_gaps.setVisible(self.needs_gap_pass(op))
        self._loading = False

    def needs_gap_pass(self, op) -> bool:
        """Visa knappen för mellanrummen? En profil (inte själv en restprofil) där
        nära delar slogs ihop, och ingen restprofil efter den här fräsen finns än."""
        if op is None or op.kind != PROFILE or op.rest_diameter:
            return False
        if not any("närmare varandra" in w for w in self.warnings.get(op.id, [])):
            return False
        tool = self.lib.get(op.tool_id)
        dia = tool.cutting_diameter() if tool else 0.0
        return not any(o.kind == PROFILE and o.enabled and abs(o.rest_diameter - dia) < 1e-6
                       and set(o.shape_ids) & set(op.shape_ids) for o in self.ops)

    def set_advanced(self, on: bool):
        self.advanced = on
        self.chk_adv.blockSignals(True)
        self.chk_adv.setChecked(on)
        self.chk_adv.blockSignals(False)
        self._show(self.current())

    def set_model_loaded(self, loaded: bool, drawing_loaded: bool):
        for k in OPS_3D:
            self.btn_add[k].setEnabled(loaded)
        for k in (PROFILE, POCKET, DRILL, VCARVE, CHAMFER, ISOLATE, CLEAR_COPPER):
            self.btn_add[k].setEnabled(drawing_loaded)

    def _store(self, *_):
        op = self.current()
        if op is None or self._loading:
            return
        op.name = self.name.text().strip()
        op.depth = self.depth.value()
        op.start_depth = self.start_depth.value()
        op.stepdown = self.stepdown.value()
        op.feed = self.feed.value()
        op.plunge = self.plunge.value()
        op.rpm = self.rpm.value()
        op.side = self.side.currentData()
        op.climb = self.climb.currentData()
        op.allowance = self.allowance.value()
        if op.tabs != self.tabs.value() or \
                float(getattr(op, "tab_spacing", 0.0) or 0.0) != self.tab_spacing.value():
            op.tab_positions = []      # nytt antal: fördela jämnt igen
        op.tabs = self.tabs.value()
        op.tab_spacing = self.tab_spacing.value()
        op.tab_width = self.tab_width.value()
        op.tab_height = self.tab_height.value()
        self.stepover.set_reference(self._stepover_ref(op))
        op.stepover_mm = self.stepover.mm()
        op.stepover = self.stepover.fraction()
        op.peck = self.peck.value()
        op.passes = self.passes.value()
        op.ramp = self.ramp.isChecked()
        op.adapt_feed = self.adapt_feed.isChecked()
        op.holder_clear = self.holder_clear.isChecked()
        op.overhang = self.overhang.isChecked()
        op.ramp_angle = self.ramp_angle.value()
        op.lead_in = self.lead_in.isChecked()
        op.lead_radius = self.lead_radius.value()
        op.corner_relief = self.corner_relief.currentData() or "off"
        op.chamfer_width = self.chamfer_width.value()
        op.direction = self.direction.currentData() or "x"
        op.boundary = self.boundary.currentData() or "model"
        op.rest_diameter = float(self.rest.currentData() or 0.0)
        op.strategy = self.strategy.currentData() or "offset"
        op.face = int(self.face.currentData() or 1)
        self.refresh_list()
        self.changed.emit()
