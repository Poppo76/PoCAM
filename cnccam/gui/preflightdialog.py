"""Dialog: kontroll före körning (2.5). Se preflight.py."""
from __future__ import annotations

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout)

from ..i18n import tr
from ..preflight import ERROR, INFO, WARNING, preflight, worst
from .widgets import dspin

ICON = {ERROR: "✖", WARNING: "⚠", INFO: "✓"}
COLOR = {ERROR: "#d32f2f", WARNING: "#e6a100", INFO: "#2e7d32"}


class PreflightDialog(QDialog):
    """Visar fynden. ``action`` är det som görs om man fortsätter (t.ex. "Spara G-kod");
    utan action är det bara en kontroll (knappen Stäng)."""

    def __init__(self, toolpaths, project, parent=None, action: str | None = None,
                 settings=None):
        super().__init__(parent)
        self.setWindowTitle("Kontroll före körning")
        self.resize(640, 460)
        self.toolpaths = toolpaths
        self.project = project
        self.settings = settings
        lay = QVBoxLayout(self)
        self.head = QLabel()
        self.head.setWordWrap(True)
        f = self.head.font()
        f.setPointSize(f.pointSize() + 2)
        f.setBold(True)
        self.head.setFont(f)
        lay.addWidget(self.head)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setAlternatingRowColors(True)
        lay.addWidget(self.list, 1)
        # Var på maskinen ligger nollpunkten?
        self.known = QCheckBox("Jag vet var nollpunkten ligger på maskinen")
        self.known.setToolTip("Mät från maskinens främre vänstra ändläge (där fräsen står längst "
                              "till vänster och längst fram) till nollpunkten.\nDå kontrolleras "
                              "att banan ryms åt alla håll, inte bara att jobbet är litet nog.")
        pos = getattr(project, "origin_on_machine", None)
        self.ox = dspin(float(pos[0]) if pos else 20.0, 0, 3000, 5, 1)
        self.oy = dspin(float(pos[1]) if pos else 20.0, 0, 3000, 5, 1)
        self.known.setChecked(bool(pos))
        row = QHBoxLayout()
        row.addWidget(self.known)
        row.addStretch(1)
        row.addWidget(QLabel("X"))
        row.addWidget(self.ox)
        row.addWidget(QLabel("Y"))
        row.addWidget(self.oy)
        row.addWidget(QLabel("från vänster/främre ändläge"))
        lay.addLayout(row)
        self.known.toggled.connect(self._origin_changed)
        self.ox.valueChanged.connect(self._origin_changed)
        self.oy.valueChanged.connect(self._origin_changed)
        self.always = QCheckBox("Kontrollera före varje körning och sparning")
        self.always.setChecked(True if settings is None else
                               str(settings.value("preflight", "true")).lower() != "false")
        self.always.toggled.connect(self._always_changed)
        lay.addWidget(self.always)
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_go = None
        if action:
            self.btn_go = QPushButton(tr(action))
            self.btn_go.clicked.connect(self.accept)
            cancel = QPushButton("Avbryt")
            cancel.clicked.connect(self.reject)
            btns.addWidget(cancel)
            btns.addWidget(self.btn_go)
        else:
            close = QPushButton("Stäng")
            close.clicked.connect(self.accept)
            btns.addWidget(close)
        lay.addLayout(btns)
        self.action = action
        self.findings = []
        self.refresh()

    def _origin_changed(self, *_):
        self.ox.setEnabled(self.known.isChecked())
        self.oy.setEnabled(self.known.isChecked())
        self.project.origin_on_machine = [self.ox.value(), self.oy.value()] \
            if self.known.isChecked() else None
        self.refresh()

    def _always_changed(self, on: bool):
        if self.settings is not None:
            self.settings.setValue("preflight", "true" if on else "false")

    def refresh(self):
        self.ox.setEnabled(self.known.isChecked())
        self.oy.setEnabled(self.known.isChecked())
        self.findings = preflight(self.toolpaths, self.project)
        self.list.clear()
        for fd in self.findings:
            text = f"{ICON.get(fd.level, '•')}  {tr(fd.title)}"
            if fd.text:
                text += "\n" + tr(fd.text)
            it = QListWidgetItem(text)
            it.setForeground(QColor(COLOR.get(fd.level, "#555")))
            self.list.addItem(it)
        w = worst(self.findings)
        n_err = sum(f.level == ERROR for f in self.findings)
        n_warn = sum(f.level == WARNING for f in self.findings)
        if w == ERROR:
            self.head.setText(f"✖ {n_err} problem måste åtgärdas" +
                              (f" ({n_warn} varningar)" if n_warn > 1 else
                               " (1 varning)" if n_warn == 1 else ""))
        elif w == WARNING:
            self.head.setText("⚠ 1 sak att kontrollera" if n_warn == 1 else
                              f"⚠ {n_warn} saker att kontrollera")
        else:
            self.head.setText("✓ Inga problem hittades")
        self.head.setStyleSheet(f"color: {COLOR.get(w or INFO, '#2e7d32')}")
        if self.btn_go is not None:
            self.btn_go.setText(tr(self.action) + (tr(" ändå") if w == ERROR else ""))
