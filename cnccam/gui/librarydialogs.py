"""Material- och maskinbiblioteken: lägga till, klona, ändra och ta bort."""
from __future__ import annotations

import copy
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QDialog, QDialogButtonBox, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from .. import library as lib
from ..materials import BUILTIN_MATERIALS, MATERIALS, Material
from .widgets import dspin, ispin
from .theme import col


class _ColorButton(QPushButton):
    def __init__(self):
        super().__init__()
        self.color = "#d9b98a"
        self.clicked.connect(self._pick)

    def set(self, c: str):
        self.color = c
        self.setText(c)
        self.setStyleSheet(f"background: {c};")

    def _pick(self):
        c = QColorDialog.getColor(QColor(self.color), self, "Färg i simuleringen")
        if c.isValid():
            self.set(c.name())
            self.clicked_changed()

    def clicked_changed(self):
        pass


class LibraryDialog(QDialog):
    """Lista till vänster, inställningar till höger. Ändringar sparas vid OK.

    Underklasser anger ``fields``: (attribut, etikett, widget, skala, hjälptext).
    Skala används för procent (värdet × skala visas)."""

    title = ""
    builtin_note = ""

    def __init__(self, items: dict, builtin: dict, current: str | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.title)
        self.items = {k: copy.deepcopy(v) for k, v in items.items()}
        self.builtin = builtin
        self._loading = False
        self.list = QListWidget()
        self.list.setMinimumWidth(250)
        self.list.currentRowChanged.connect(self._row)
        bnew = QPushButton("Ny")
        bclone = QPushButton("Klona")
        bclone.setToolTip("Gör en kopia av det markerade att ändra i")
        self.bdel = QPushButton("Ta bort")
        self.breset = QPushButton("Återställ")
        self.breset.setToolTip("Tillbaka till programmets inbyggda värden")
        bnew.clicked.connect(self.new_item)
        bclone.clicked.connect(self.clone_item)
        self.bdel.clicked.connect(self.delete_item)
        self.breset.clicked.connect(self.reset_item)
        brow = QHBoxLayout()
        for b in (bnew, bclone, self.bdel, self.breset):
            brow.addWidget(b)
        left = QVBoxLayout()
        left.addWidget(self.list, 1)
        left.addLayout(brow)

        self.form_box = QGroupBox("Inställningar")
        self.form = QFormLayout(self.form_box)
        self.widgets = {}
        for attr, label, w, scale, tip in self.fields():
            if tip:
                w.setToolTip(tip)
            self.form.addRow(label, w)
            self.widgets[attr] = (w, scale)
            if isinstance(w, QLineEdit):
                w.textEdited.connect(self._store)
            elif isinstance(w, _ColorButton):
                w.clicked_changed = self._store
            else:
                w.valueChanged.connect(self._store)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet(f"color: {col('muted')}")
        self.form.addRow(self.note)
        scroll = QScrollArea()
        scroll.setWidget(self.form_box)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)

        top = QHBoxLayout()
        top.addLayout(left)
        top.addWidget(scroll, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.save_and_close)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(top, 1)
        lay.addWidget(bb)
        self.resize(860, 560)
        self._fill(current)

    # -- underklasser
    def fields(self):
        raise NotImplementedError

    def key_of(self, item) -> str:
        raise NotImplementedError

    def make_new(self):
        raise NotImplementedError

    def clone(self, item):
        raise NotImplementedError

    def with_values(self, item, values: dict):
        return replace(item, **values)

    def persist(self):
        raise NotImplementedError

    # -- lista
    def _fill(self, select: str | None = None):
        self.list.blockSignals(True)
        self.list.clear()
        for k, it in self.items.items():
            text = it.name + ("" if k in self.builtin else "   (egen)")
            if k in self.builtin and self.builtin[k] != it:
                text += "   (ändrad)"
            li = QListWidgetItem(text)
            li.setData(Qt.UserRole, k)
            self.list.addItem(li)
        self.list.blockSignals(False)
        keys = list(self.items)
        row = keys.index(select) if select in keys else 0
        self.list.setCurrentRow(row)
        self._row(row)

    def current_key(self):
        li = self.list.currentItem()
        return li.data(Qt.UserRole) if li else None

    def _row(self, _row=None):
        k = self.current_key()
        it = self.items.get(k)
        self.form_box.setEnabled(it is not None)
        if it is None:
            return
        self._loading = True
        for attr, (w, scale) in self.widgets.items():
            v = getattr(it, attr)
            if isinstance(w, QLineEdit):
                w.setText(str(v))
            elif isinstance(w, _ColorButton):
                w.set(v)
            else:
                w.setValue(v * scale)
        self._loading = False
        is_builtin = k in self.builtin
        self.bdel.setEnabled(not is_builtin)
        self.breset.setEnabled(is_builtin and self.builtin[k] != it)
        self.note.setText(self.builtin_note if is_builtin else "")

    def _store(self, *_):
        if self._loading:
            return
        k = self.current_key()
        if k is None:
            return
        vals = {}
        for attr, (w, scale) in self.widgets.items():
            if isinstance(w, QLineEdit):
                vals[attr] = w.text().strip() or getattr(self.items[k], attr)
            elif isinstance(w, _ColorButton):
                vals[attr] = w.color
            else:
                v = w.value() / scale
                vals[attr] = int(round(v)) if isinstance(getattr(self.items[k], attr), int) \
                    and not isinstance(getattr(self.items[k], attr), bool) else v
        self.items[k] = self.with_values(self.items[k], vals)
        li = self.list.currentItem()
        text = self.items[k].name + ("" if k in self.builtin else "   (egen)")
        if k in self.builtin and self.builtin[k] != self.items[k]:
            text += "   (ändrad)"
        li.setText(text)
        self.breset.setEnabled(k in self.builtin and self.builtin[k] != self.items[k])

    # -- knappar
    def _insert(self, item):
        k = self.key_of(item)
        self.items[k] = item
        self._fill(k)
        name = self.widgets.get("name", (None,))[0]
        if isinstance(name, QLineEdit):
            name.setFocus()
            name.selectAll()

    def new_item(self):
        self._insert(self.make_new())

    def clone_item(self):
        k = self.current_key()
        if k is not None:
            self._insert(self.clone(self.items[k]))

    def delete_item(self):
        k = self.current_key()
        if k is None or k in self.builtin:
            return
        r = QMessageBox.question(self, "Ta bort", f"Ta bort {self.items[k].name}?")
        if r != QMessageBox.Yes:
            return
        del self.items[k]
        self._fill()

    def reset_item(self):
        k = self.current_key()
        if k in self.builtin:
            self.items[k] = copy.deepcopy(self.builtin[k])
            self._fill(k)

    def save_and_close(self):
        self.persist()
        self.accept()


class MaterialLibraryDialog(LibraryDialog):
    title = "Materialbibliotek"
    builtin_note = ("Inbyggt material: det kan ändras men inte tas bort. Återställ ger "
                    "tillbaka programmets värden. Vill du ha båda: tryck Klona.")

    def __init__(self, current: str | None = None, parent=None):
        super().__init__(MATERIALS, BUILTIN_MATERIALS, current, parent)

    def fields(self):
        return [
            ("name", "Namn", QLineEdit(), 1, None),
            ("description", "Beskrivning", QLineEdit(), 1, None),
            ("chipload", "Spånbelastning", dspin(0.03, 0.001, 0.5, 0.005, 3, " mm/skär"), 1,
             "Hur tjock spåna varje skär tar per varv, för en 3,175 mm fräs.\n"
             "Mindre fräsar får automatiskt mindre. Matning = spånbelastning × skär × varvtal."),
            ("depth_factor", "Skärdjup per varv", dspin(30, 1, 200, 5, 0, " % av diametern"),
             100, "Hur djupt fräsen går per varv, i procent av fräsens diameter"),
            ("max_feed", "Högsta matning", dspin(900, 10, 20000, 50, 0, " mm/min"), 1,
             "Matningen blir aldrig högre än så här (för en vanlig 3018;\n"
             "maskinens faktor kan höja den)"),
            ("plunge_factor", "Matning nedåt", dspin(40, 5, 100, 5, 0, " % av matningen"), 100,
             None),
            ("rpm", "Varvtal (utan maskin)", ispin(10000, 1000, 60000, 500, " varv/min"), 1,
             "Används bara om ingen maskinprofil finns; annars maskinens maxvarv"),
            ("min_rpm_frac", "Lägsta varvtal", dspin(100, 20, 100, 5, 0, " % av maxvarvet"), 100,
             "Smart matning: när maskinen inte hinner mata så fort som spånan kräver\n"
             "sänks varvtalet hit ner, så att fräsen skär i stället för att gnida.\n"
             "100 % = sänk aldrig (trä). Plast och aluminium: 60–70 %."),
            ("best_flutes", "Bästa antal skär", ispin(0, 0, 4, 1, ""), 1,
             "0 = spelar ingen roll. 1 = programmet tipsar om en enskärsfräs."),
            ("tips", "Råd", QLineEdit(), 1, "Visas i materialguiden"),
            ("color", "Färg i simuleringen", _ColorButton(), 1, None),
        ]

    def key_of(self, item):
        return item.key

    def make_new(self):
        base = self.items.get(self.current_key()) or BUILTIN_MATERIALS["wood"]
        name = "Nytt material"
        return replace(base, key=lib.new_key(name, self.items), name=name, description="")

    def clone(self, item):
        return lib.clone_material(item, self.items)

    def persist(self):
        lib.save_materials(self.items)


MACHINE_FIELDS = [
    ("name", "Namn", None, 1, None),
    ("work_x", "Arbetsområde X", ("d", 10, 3000, 10, 0, " mm"), 1, None),
    ("work_y", "Arbetsområde Y", ("d", 10, 3000, 10, 0, " mm"), 1, None),
    ("work_z", "Arbetsområde Z", ("d", 5, 500, 5, 0, " mm"), 1, None),
    ("max_rpm", "Spindelns maxvarv", ("i", 100, 60000, 500, " varv/min"), 1, None),
    ("s_max", "GRBL $30 (S för fullt varv)", ("i", 1, 100000, 100, ""), 1,
     "Måste stämma med $30 i GRBL"),
    ("spinup_seconds", "Väntetid efter spindelstart", ("d", 0, 30, 0.5, 1, " s"), 1, None),
    ("rapid_rate", "Maxfart X ($110)", ("d", 50, 20000, 50, 0, " mm/min"), 1, None),
    ("rapid_y", "Maxfart Y ($111)", ("d", 50, 20000, 50, 0, " mm/min"), 1, None),
    ("rapid_z", "Maxfart Z ($112)", ("d", 10, 20000, 50, 0, " mm/min"), 1, None),
    ("accel", "Acceleration X ($120)", ("d", 5, 5000, 10, 0, " mm/s²"), 1, None),
    ("accel_y", "Acceleration Y ($121)", ("d", 5, 5000, 10, 0, " mm/s²"), 1, None),
    ("accel_z", "Acceleration Z ($122)", ("d", 5, 5000, 10, 0, " mm/s²"), 1, None),
    ("feed_factor", "Matning jämfört med en vanlig 3018", ("d", 0.2, 10, 0.1, 2, " ×"), 1,
     "Hur mycket snabbare maskinen tål att fräsa. 1,0 = en vanlig 3018 med 775-motor."),
    ("depth_factor", "Skärdjup jämfört med en vanlig 3018", ("d", 0.2, 10, 0.1, 2, " ×"), 1,
     "Hur mycket djupare maskinen tål att skära per varv"),
    ("safe_z", "Säker höjd", ("d", 0.5, 40, 0.5, 1, " mm"), 1, None),
    ("hop_z", "Lyfthöjd mellan former", ("d", 0.5, 40, 0.5, 1, " mm"), 1, None),
    ("backlash_x", "Glapp X", ("d", 0, 1, 0.01, 2, " mm"), 1, None),
    ("backlash_y", "Glapp Y", ("d", 0, 1, 0.01, 2, " mm"), 1, None),
]


class MachineLibraryDialog(LibraryDialog):
    title = "Maskinbibliotek"
    builtin_note = ("Inbyggd maskin: den kan ändras men inte tas bort. Återställ ger "
                    "tillbaka programmets värden. Vill du ha båda: tryck Klona.")

    def __init__(self, current: str | None = None, parent=None, extra=None):
        from ..project import builtin_machine_profiles, machine_profiles
        items = machine_profiles()
        if extra is not None and extra.profile not in items:
            items[extra.profile] = copy.deepcopy(extra)   # maskin från ett projekt
        super().__init__(items, builtin_machine_profiles(), current, parent)

    def fields(self):
        out = []
        for attr, label, spec, scale, tip in MACHINE_FIELDS:
            if spec is None:
                w = QLineEdit()
            elif spec[0] == "d":
                w = dspin(0, *spec[1:])
            else:
                w = ispin(0, *spec[1:])
            out.append((attr, label, w, scale, tip))
        return out

    def key_of(self, item):
        return item.profile

    def make_new(self):
        from ..project import Machine
        base = self.items.get(self.current_key()) or Machine()
        name = "Ny maskin"
        return replace(base, name=name, profile=lib.new_key(name, self.items))

    def clone(self, item):
        return lib.clone_machine(item, self.items)

    def persist(self):
        lib.save_machines(self.items)


class ClampLibraryDialog(LibraryDialog):
    """Klampbiblioteket: typer av spännjärn med bredd, djup och höjd."""
    title = "Klampbibliotek"
    builtin_note = ("Inbyggd klamptyp: den kan ändras men inte tas bort. Återställ ger "
                    "tillbaka programmets mått. Vill du ha båda: tryck Klona. Spännjärn "
                    "av typen i projektet får de nya måtten när du trycker OK.")

    def __init__(self, current: str | None = None, parent=None):
        from ..clamps import BUILTIN_CLAMP_TYPES, CLAMP_TYPES
        super().__init__(CLAMP_TYPES, BUILTIN_CLAMP_TYPES, current, parent)
        self.resize(720, 420)

    def fields(self):
        return [
            ("name", "Namn", QLineEdit(), 1, None),
            ("description", "Beskrivning", QLineEdit(), 1, None),
            ("w", "Bredd (X)", dspin(30, 1, 500, 1, 1, " mm"), 1,
             "Hur brett spännjärnet är i X-led sett ovanifrån (R vrider det 90° när "
             "du placerar det)"),
            ("h", "Djup (Y)", dspin(12, 1, 500, 1, 1, " mm"), 1,
             "Hur djupt spännjärnet är i Y-led sett ovanifrån"),
            ("z", "Höjd över materialet", dspin(12, 0, 200, 0.5, 1, " mm"), 1,
             "Hur högt spännjärnet (med skruv och mutter) står över materialets ovansida"),
        ]

    def key_of(self, item):
        return item.key

    def make_new(self):
        from ..clamps import ClampType, new_type_key
        name = "Ny klamptyp"
        base = self.items.get(self.current_key())
        t = ClampType(new_type_key(name, self.items), name)
        if base is not None:
            t.w, t.h, t.z = base.w, base.h, base.z
        return t

    def clone(self, item):
        from ..clamps import new_type_key
        name = f"{item.name} (kopia)"
        return replace(item, key=new_type_key(name, self.items), name=name)

    def persist(self):
        from ..clamps import save_clamp_types
        save_clamp_types(self.items)
