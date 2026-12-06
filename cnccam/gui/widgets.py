"""Små hjälpwidgetar."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDoubleSpinBox, QSpinBox, QWidget
from .theme import col


def scroll_area(widget: QWidget, horizontal: bool = True):
    """Lägg en widget i en rullningsyta: får innehållet inte plats rullar man i
    stället för att text och fält klipps av eller trycks ihop."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QFrame, QScrollArea
    sa = QScrollArea()
    sa.setWidget(widget)
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded if horizontal else Qt.ScrollBarAlwaysOff)
    sa.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    return sa


def scroll_dialog(dlg, min_w: int = 0, min_h: int = 0) -> None:
    """Gör en dialog rullbar: allt utom knapparna längst ner (OK/Avbryt) flyttas in
    i en rullningsyta. Dialogen öppnas så stor som innehållet vill, men aldrig
    större än skärmen; på en liten skärm rullar man i stället."""
    from PySide6.QtWidgets import (QApplication, QBoxLayout, QDialogButtonBox, QVBoxLayout)
    old = dlg.layout()
    if not isinstance(old, QBoxLayout) or getattr(dlg, "_scrollable", False):
        return
    dlg._scrollable = True
    inner = QWidget()
    il = QBoxLayout(old.direction(), inner)
    m = old.contentsMargins()
    il.setContentsMargins(m)
    il.setSpacing(old.spacing())
    bottom = []
    items = []
    while old.count():
        st = old.stretch(0)
        it = old.takeAt(0)
        items.append((it, st))
    # Knapprader längst ner stannar utanför rullningsytan
    while items and (isinstance(items[-1][0].widget(), QDialogButtonBox)):
        bottom.insert(0, items.pop()[0].widget())
    for it, st in items:
        if it.widget() is not None:
            il.addWidget(it.widget(), st)
        elif it.layout() is not None:
            lay = it.layout()
            lay.setParent(None)
            il.addLayout(lay, st)
        else:
            il.addItem(it)
    QWidget().setLayout(old)            # den gamla layouten tas bort
    outer = QVBoxLayout(dlg)
    outer.setContentsMargins(0, 0, 0, m.bottom())
    sa = scroll_area(inner)
    outer.addWidget(sa, 1)
    for w in bottom:
        bl = QVBoxLayout()
        bl.setContentsMargins(m.left(), 0, m.right(), 0)
        bl.addWidget(w)
        outer.addLayout(bl)
    dlg.scroll_box = sa
    inner.adjustSize()
    hint = inner.sizeHint()
    want_w = max(dlg.width(), hint.width() + 30, min_w)
    want_h = max(hint.height() + 20 + sum(w.sizeHint().height() + 8 for w in bottom), min_h)
    screen = (dlg.parent().screen() if dlg.parent() is not None else None) or \
        QApplication.primaryScreen()
    if screen is not None:
        avail = screen.availableGeometry()
        want_w = min(want_w, int(avail.width() * 0.95))
        want_h = min(want_h, int(avail.height() * 0.9))
    dlg.resize(want_w, want_h)


_SKIP_DIALOGS = {"GuideDialog", "StockDialog", "LibraryDialog", "MachineWindow"}


def install_scroll_dialogs(app) -> None:
    """Alla POcams egna dialoger blir rullbara när de visas första gången
    (se scroll_dialog). Qt:s standarddialoger (filval, meddelanden) rörs inte."""
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QDialog, QScrollArea

    class _Filter(QObject):
        def eventFilter(self, obj, ev):
            if ev.type() == QEvent.Show and isinstance(obj, QDialog) \
                    and not getattr(obj, "_scrollable", False) \
                    and type(obj).__module__.startswith("cnccam.gui") \
                    and type(obj).__name__ not in _SKIP_DIALOGS \
                    and not isinstance(getattr(obj, "scroll", None), QScrollArea):
                try:
                    scroll_dialog(obj)
                except Exception:
                    obj._scrollable = True
            return False

    if getattr(app, "_pocam_scroll_filter", None) is None:
        app._pocam_scroll_filter = _Filter(app)
        app.installEventFilter(app._pocam_scroll_filter)


def dspin(value=0.0, lo=0.0, hi=10000.0, step=0.1, decimals=2, suffix=" mm"):
    w = QDoubleSpinBox()
    w.setRange(lo, hi)
    w.setDecimals(decimals)
    w.setSingleStep(step)
    w.setValue(value)
    w.setSuffix(suffix)
    w.setKeyboardTracking(False)   # uppdatera först när man skrivit klart
    return w


def ispin(value=0, lo=0, hi=100000, step=1, suffix=""):
    w = QSpinBox()
    w.setRange(lo, hi)
    w.setSingleStep(step)
    w.setValue(value)
    w.setSuffix(suffix)
    w.setKeyboardTracking(False)
    return w


class Section(QWidget):
    """Hopfällbar rubrik med innehåll (vänsterpanelen). Läget sparas mellan körningar."""

    def __init__(self, title: str, key: str, content: QWidget | None = None, parent=None,
                 expanded: bool = True):
        from PySide6.QtCore import Qt, QSettings
        from PySide6.QtWidgets import QToolButton, QVBoxLayout, QSizePolicy
        super().__init__(parent)
        self.key = key
        self._qs = QSettings("CNCCAM", "CNCCAM")
        self.header = QToolButton(self)
        self.header.setObjectName("sectionhdr")
        self.header.setCheckable(True)
        self.header.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.header.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.header.setCursor(Qt.PointingHandCursor)
        self.header.setToolTip("Klicka för att fälla ihop eller fälla ut")
        self.body = content or QWidget(self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addWidget(self.header)
        lay.addWidget(self.body)
        self.set_title(title)
        open_ = self._qs.value(f"panel/open_{key}", expanded, type=bool)
        self.header.setChecked(open_)
        self._apply(open_)
        self.header.toggled.connect(self._toggled)

    def set_title(self, title: str):
        self._title = title
        self.header.setText(title.upper())

    def title(self) -> str:
        return self._title

    def _apply(self, open_: bool):
        from PySide6.QtCore import Qt
        self.body.setVisible(open_)
        self.header.setArrowType(Qt.DownArrow if open_ else Qt.RightArrow)

    def _toggled(self, open_: bool):
        self._apply(open_)
        self._qs.setValue(f"panel/open_{self.key}", open_)

    def is_open(self) -> bool:
        return self.header.isChecked()

    def set_open(self, open_: bool):
        self.header.setChecked(open_)


class StepoverEdit(QWidget):
    """Sidsteg i procent av fräsens diameter eller i mm.

    Byter man enhet räknas talet om så att det faktiska sidsteget blir detsamma.
    Bredvid visas samma sidsteg i den andra enheten.
    """
    valueChanged = Signal()

    def __init__(self, percent: float = 40.0, parent=None, unit_text: str = "%"):
        super().__init__(parent)
        from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel
        self._ref = 3.175
        self.spin = QDoubleSpinBox()
        self.spin.setKeyboardTracking(False)
        self.unit = QComboBox()
        self.unit.addItem(unit_text, "pct")
        self.unit.addItem("mm", "mm")
        self.unit.setToolTip("Välj om sidsteget anges i procent av fräsens diameter eller i mm")
        self.unit.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.unit.setMinimumWidth(self.unit.fontMetrics().horizontalAdvance("mm") + 34)
        # Får krympa under sin föreslagna bredd, så att panelen inte blir bredare
        from PySide6.QtWidgets import QSizePolicy
        self.spin.setMinimumWidth(self.spin.fontMetrics().horizontalAdvance("0.000 mm") + 30)
        self.spin.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.hint = QLabel()
        self.hint.setStyleSheet(f"color: {col('muted')}")
        self.hint.setMinimumWidth(self.hint.fontMetrics().horizontalAdvance("= 9.99 mm") + 2)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(self.spin, 1)
        lay.addWidget(self.unit)
        lay.addWidget(self.hint)
        self._set_mode("pct")
        self.spin.setValue(percent)
        self.spin.valueChanged.connect(self._changed)
        self.unit.currentIndexChanged.connect(self._unit_changed)
        self._update_hint()

    # ---------------------------------------------------------------- värden
    def is_mm(self) -> bool:
        return self.unit.currentData() == "mm"

    def reference(self) -> float:
        return self._ref

    def set_reference(self, diameter: float) -> None:
        """Diametern som procenten räknas på (fräsens, eller spårets vid isolering)."""
        self._ref = max(float(diameter or 0.0), 1e-6)
        self._update_hint()

    def fraction(self) -> float:
        """Sidsteget som andel av diametern (0.4 = 40 %)."""
        if self.is_mm():
            return self.spin.value() / self._ref
        return self.spin.value() / 100.0

    def mm(self) -> float | None:
        """Sidsteget i mm om enheten är mm, annars None."""
        return self.spin.value() if self.is_mm() else None

    def distance(self) -> float:
        return self.spin.value() if self.is_mm() else self.fraction() * self._ref

    def set_value(self, fraction: float | None, mm: float | None = None) -> None:
        """Visa ett sidsteg: i mm om ``mm`` är satt, annars i procent."""
        blocked = self.blockSignals(True)
        self.unit.blockSignals(True)
        self.spin.blockSignals(True)
        if mm:
            self.unit.setCurrentIndex(1)
            self._set_mode("mm")
            self.spin.setValue(mm)
        else:
            self.unit.setCurrentIndex(0)
            self._set_mode("pct")
            self.spin.setValue((fraction or 0.4) * 100.0)
        self.spin.blockSignals(False)
        self.unit.blockSignals(False)
        self.blockSignals(blocked)
        self._update_hint()

    # ---------------------------------------------------------------- internt
    def _set_mode(self, mode: str) -> None:
        if mode == "mm":
            self.spin.setRange(0.005, 100.0)
            self.spin.setDecimals(3)
            self.spin.setSingleStep(0.05)
            self.spin.setSuffix(" mm")
        else:
            self.spin.setRange(0.5, 100.0)
            self.spin.setDecimals(1)
            self.spin.setSingleStep(1.0)
            self.spin.setSuffix(" %")

    def _unit_changed(self, *_):
        dist = (self.spin.value() / 100.0 * self._ref) if self.is_mm() else self.spin.value()
        self.spin.blockSignals(True)
        if self.is_mm():
            self._set_mode("mm")
            self.spin.setValue(round(dist, 3))
        else:
            self._set_mode("pct")
            self.spin.setValue(round(dist / self._ref * 100.0, 1))
        self.spin.blockSignals(False)
        self._changed()

    def _changed(self, *_):
        self._update_hint()
        self.valueChanged.emit()

    def _update_hint(self) -> None:
        if self.is_mm():
            pct = self.spin.value() / self._ref * 100.0
            self.hint.setText(f"= {pct:.0f} %" if pct >= 10 else f"= {pct:.1f} %")
        else:
            self.hint.setText(f"= {self.spin.value() / 100.0 * self._ref:.3g} mm")
        too_big = self.distance() > self._ref * 1.0001
        self.hint.setStyleSheet(f"color: {col('warn') if too_big else col('muted')}")
        self.hint.setToolTip("Större än fräsens diameter: det blir kvar ränder mellan varven"
                             if too_big else "")
