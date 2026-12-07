"""Klick i 3D-modellen (huvudfönstret): meny med förslag, nya bearbetningar
med modellens egna djup, och vändning av modellen.

Logiken (vad man klickade på, områden och djup) ligger i ``stlpick``. Här
görs förslagen om till former (``sketch.poly_item``) och bearbetningar.
"""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtWidgets import QMenu, QMessageBox, QApplication
from PySide6.QtCore import Qt

from .. import stlpick as sp
from ..model3d import model_size, orientation, _rot
from ..project import Operation, POCKET, DRILL, PROFILE, OUTSIDE, ROUGH3D, FINISH3D
from ..tools import VBIT, BALL
from .operations import apply_tool_defaults


def _flat_tools(lib):
    flats = [t for t in lib.tools if t.type not in (VBIT, BALL)]
    return flats or [t for t in lib.tools if t.type != VBIT] or list(lib.tools)


def tool_for_region(lib, polys, preferred=None):
    """Största planfräsen som kommer åt (nästan) hela området. ``preferred``
    (senast använda) väljs om den klarar det."""
    from shapely.ops import unary_union
    region = unary_union(polys)
    if region.is_empty:
        return preferred or _flat_tools(lib)[0]
    tools = sorted(_flat_tools(lib), key=lambda t: -t.cutting_diameter())

    def reach(t):
        r = t.cutting_diameter() / 2
        inner = region.buffer(-r)
        if inner.is_empty:
            return 0.0
        return inner.buffer(r).area / region.area

    if preferred is not None and preferred.type not in (VBIT, BALL) and reach(preferred) > 0.9:
        return preferred
    for t in tools:
        if reach(t) > 0.9:
            return t
    # Inget räcker till 90 %: den som tar mest
    return max(tools, key=reach)


def tool_for_hole(lib, dia: float):
    """(verktyg, exakt): en fräs/borr med samma diameter (±0,05 mm), annars den
    största som är mindre än hålet (spiral eller ficka)."""
    tools = _flat_tools(lib)
    exact = [t for t in tools if abs(t.diameter - dia) <= 0.05]
    if exact:
        return min(exact, key=lambda t: abs(t.diameter - dia)), True
    smaller = [t for t in tools if t.diameter < dia * 0.95]
    if smaller:
        return max(smaller, key=lambda t: t.diameter), False
    return min(tools, key=lambda t: t.diameter), False


class StlClickMixin:
    """Blandas in i MainWindow."""

    def _init_stl_click(self):
        self._last_pick = None
        v = self.view3d
        if getattr(v, "view", None) is None:
            return
        v.model_clicked.connect(self.model_clicked)
        v.view_flip.connect(self.flip_model)
        v.true_scale.connect(self.make_true_scale)

    # ------------------------------------------------------------- Z = verkligheten
    def scale_status(self) -> tuple[str, bool]:
        """Text om modellens Z stämmer med STL-filen, och om det är en varning."""
        if self.model is None:
            return "", False
        pl = self.project.model_placement
        msgs = []
        if abs(pl.scale - 1.0) > 1e-9:
            msgs.append(f"skala {pl.scale * 100:.4g} %")
        if pl.depth and pl.depth > 0:
            msgs.append(f"höjden ändrad till {sp.fmt_mm(pl.depth)}")
        if msgs:
            return "⚠ Z stämmer inte med STL-filen: " + ", ".join(msgs), True
        s = self._view_stock()
        if self.placed_model is not None:
            low = float(self.placed_model[:, :, 2].min())
            if low < -s.thickness - 0.01:
                return (f"⚠ Modellen går ner till Z {sp.fmt_mm(low)} men materialet är bara "
                        f"{sp.fmt_mm(s.thickness)} tjockt"), False
        return "✓ 1:1: Z i fräsen = Z i STL-filen", False

    def _update_scale_status(self):
        v = self.view3d
        if getattr(v, "view", None) is None:
            return
        text, warn = self.scale_status()
        v.set_scale_status(text, warn)
        s = self._view_stock()
        v.set_origin_bottom(getattr(s, "origin_z", "top") == "bottom", s.thickness)

    def make_true_scale(self):
        if self.model is None:
            return
        pl = self.project.model_placement
        pl.scale = 1.0
        pl.depth = 0.0
        self._apply_model()
        x, y, z = model_size(self.placed_model)
        s = self.project.stock
        grew = []
        if x > s.width or y > s.height:
            s.width = max(s.width, math.ceil(x + 6))
            s.height = max(s.height, math.ceil(y + 6))
            pl.x = pl.y = None
            grew.append("större")
        self._apply_model()
        self.refresh_all(fit=True)
        msg = f"Modellen är nu 1:1: {x:.1f} × {y:.1f} × {z:.2f} mm, Z som i STL-filen."
        if grew:
            msg += " Materialet gjordes större så att den får plats."
        if z > s.thickness + 0.01:
            msg += f" ⚠ Den är {z:.2f} mm hög men materialet {s.thickness:g} mm."
        self.statusBar().showMessage(msg, 10000)

    # ------------------------------------------------------------- vända modellen
    def _set_total_rotation(self, A):
        """Lägg vridningen A (i materialets koordinater) ovanpå modellens vridning.
        rot_z behålls (den används när allt vrids i 2D), tippningen läggs i orient."""
        pl = self.project.model_placement
        Rz = _rot("z", pl.rot_z)
        total = orientation(pl)
        new = np.asarray(A, float) @ total
        pl.orient = sp.clean_matrix(Rz.T @ new)
        pl.rot_x = 0
        self._apply_model()
        self.refresh_all(fit=True)

    def _rotary_block(self) -> bool:
        if getattr(self.project.model_placement, "rotary", False):
            QMessageBox.information(self, "Runt om", "Stäng av Runt om först: där vrids "
                                    "stången med knappen Runt om.")
            return True
        return False

    def flip_model(self, key: str):
        if self.model is None or self._rotary_block():
            return
        if key == "turn":
            pl = self.project.model_placement
            pl.rot_z = round((pl.rot_z + 90) % 360, 6)
            self._apply_model()
            self.refresh_all(fit=True)
        else:
            A = {"flip": _rot("x", 180), "tip_x": _rot("x", -90),
                 "tip_y": np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]], float)}[key]
            self._set_total_rotation(A)
        self._after_orientation_change()

    def face_model(self, normal, up: bool):
        """Lägg ytan med normalen ``normal`` uppåt (den fräses) eller nedåt (mot bordet)."""
        if self.model is None or self._rotary_block():
            return
        A = sp.align_matrix(normal, (0, 0, 1) if up else (0, 0, -1))
        self._set_total_rotation(A)
        self._after_orientation_change()

    def _after_orientation_change(self):
        x, y, z = model_size(self.placed_model)
        s = self._view_stock()
        msg = f"Modellen ligger nu {x:.1f} × {y:.1f} mm och är {z:.2f} mm hög."
        if x > s.width or y > s.height:
            msg += " ⚠ Den är större än materialet."
        if z > s.thickness + 0.01:
            msg += f" ⚠ Den är högre än materialet ({s.thickness:g} mm)."
        has_pick = any(t.get("kind") == "poly" for t in self.project.texts)
        if has_pick:
            msg += " Former du klickat fram förut följer inte med: klicka fram dem igen."
        self.statusBar().showMessage(msg + " Tryck Generera (Ctrl+R).", 12000)

    def make_surface_top(self, z: float):
        """Flytta modellen i höjdled så att höjden z hamnar i materialets ovansida."""
        pl = self.project.model_placement
        pl.top_offset = round(pl.top_offset + z, 4)
        self._apply_model()
        self.refresh_all(fit=False)
        self.statusBar().showMessage(
            f"Modellen flyttades {sp.fmt_mm(-z)} uppåt: den klickade ytan ligger nu i "
            "materialets ovansida (Z 0). Det som sticker upp ovanför fräses inte.", 10000)

    # ------------------------------------------------------------- klick
    def analyze_click(self, index: int, point):
        """Kör analysen för ett klick (utan meny). Returnerar en Pick."""
        s = self._view_stock()
        return sp.analyze(self.placed_model, index, point, (0.0, 0.0, s.width, s.height))

    def model_clicked(self, index, point, uv, gpos=None):
        if self.placed_model is None:
            return
        if getattr(self.project.model_placement, "rotary", False):
            self.statusBar().showMessage(
                "Klick i modellen fungerar inte med Runt om. Använd 3D grov och 3D fin.", 6000)
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            pick = self.analyze_click(index, point)
        except Exception as e:  # visa felet hellre än att krascha
            QApplication.restoreOverrideCursor()
            self.statusBar().showMessage(f"Kunde inte förstå klicket: {e}", 8000)
            return
        QApplication.restoreOverrideCursor()
        self._last_pick = pick
        self.view3d.set_highlight(pick.highlight, point)
        menu = self.pick_menu(pick, index, uv)
        if gpos is not None:
            menu.exec(gpos)
        return menu

    def _stl_z(self, index, uv):
        """Punktens Z i STL-filens egna koordinater (före vridning och placering)."""
        try:
            return float(sp.point_on(self.model[index], uv)[2])
        except Exception:
            return None

    def pick_menu(self, pick, index=None, uv=None) -> QMenu:
        menu = QMenu(self)
        z = pick.floor if pick.floor is not None else pick.z
        head = f"Z {sp.fmt_mm(pick.z)} under materialets ovansida"
        if abs(pick.z) < 0.005:
            head = "Z 0 mm (materialets ovansida)"
        a = menu.addAction(head)
        a.setEnabled(False)
        s = self._view_stock()
        if getattr(s, "origin_z", "top") == "bottom":
            a = menu.addAction(f"G-kod (Z0 på bordet): Z {sp.fmt_mm(pick.z + s.thickness)}")
            a.setEnabled(False)
        if index is not None and uv is not None:
            zf = self._stl_z(index, uv)
            pl = self.project.model_placement
            if zf is not None:
                txt = f"I STL-filen: Z {sp.fmt_mm(zf)}"
                if not pl.is_true_scale():
                    txt += " (modellen är inte 1:1!)"
                a = menu.addAction(txt)
                a.setEnabled(False)
        if pick.info and pick.floor is not None and abs(pick.floor - pick.z) > 0.005:
            a = menu.addAction(pick.info)
            a.setEnabled(False)
        menu.addSeparator()
        if not pick.suggestions:
            a = menu.addAction(pick.info or "Inget att fräsa här")
            a.setEnabled(False)
        for k, sug in enumerate(pick.suggestions):
            act = menu.addAction(("★ " if k == 0 else "") + sug.title)
            if sug.note:
                act.setToolTip(sug.note)
            act.triggered.connect(lambda _=False, sg=sug: self.apply_suggestion(sg))
        menu.addSeparator()
        n = pick.normal
        if pick.kind in ("flat", "wall", "curved"):
            up = menu.addAction("Lägg den här ytan uppåt (fräs den här sidan)")
            up.triggered.connect(lambda _=False, nn=n: self.face_model(nn, True))
            dn = menu.addAction("Lägg den här ytan nedåt, mot bordet")
            dn.triggered.connect(lambda _=False, nn=n: self.face_model(nn, False))
        if pick.kind == "flat" and pick.z < -0.005:
            top = menu.addAction("Lägg den här ytan i materialets ovansida (Z 0)")
            top.triggered.connect(lambda _=False, zz=pick.z: self.make_surface_top(zz))
        if not getattr(self.project.model_placement, "rotary", False):
            menu.addSeparator()
            bot = menu.addAction("Lägg modellen på materialets botten")
            bot.setToolTip("Modellens undersida hamnar på materialets undersida")
            bot.triggered.connect(lambda _=False: self.model_to_bottom())
            top0 = menu.addAction("Lägg modellen överst i materialet")
            top0.triggered.connect(lambda _=False: self.model_to_top())
        menu.setToolTipsVisible(True)
        return menu

    def model_to_bottom(self):
        """Flytta modellen i höjdled så att dess undersida ligger på materialets botten."""
        if self.placed_model is None:
            return
        s = self._view_stock()
        zmin = float(self.placed_model[:, :, 2].min())
        pl = self.project.model_placement
        pl.top_offset = round(max(0.0, pl.top_offset + zmin + s.thickness), 4)
        self._apply_model()
        self.refresh_all(fit=False)
        self.statusBar().showMessage(
            f"Modellen ligger nu på materialets botten ({sp.fmt_mm(pl.top_offset)} under "
            "ovansidan). Fräsningen runt den går ner till botten: använd offerskiva. "
            "Tryck Generera (Ctrl+R).", 12000)

    def model_to_top(self):
        """Modellens topp i materialets ovansida (Z 0)."""
        self.project.model_placement.top_offset = 0.0
        self._apply_model()
        self.refresh_all(fit=False)
        self.statusBar().showMessage("Modellens topp ligger nu i materialets ovansida (Z 0). "
                                     "Tryck Generera (Ctrl+R).", 10000)

    # ------------------------------------------------------------- förslag -> bearbetning
    def _add_poly_item(self, polys, name, circle=None) -> list[int]:
        from ..sketch import poly_item
        spec = poly_item(polys, name, circle)
        if not spec:
            return []
        before = len(self.drawing.shapes) if self.drawing else 0
        self.project.texts.append(spec)
        self._apply_offset()
        return list(range(before, len(self.drawing.shapes)))

    def _new_op(self, kind, tool, ids, depth, name):
        op = Operation(kind, tool.id, shape_ids=ids, depth=depth)
        apply_tool_defaults(op, tool, self.project.material, self.project.machine)
        op.depth = round(depth, 3)
        op.name = name
        return op

    def apply_suggestion(self, sug) -> list:
        """Gör förslaget till en eller flera bearbetningar. Returnerar dem."""
        lib = self.library
        last = lib.get(self.settings.value("last_tool", "")) if hasattr(self, "settings") else None
        made = []
        dtxt = sp.fmt_mm(sug.depth)
        if sug.action in (sp.ROUGH_ACT, sp.FINISH_ACT):
            op = self._add_3d_operation(ROUGH3D if sug.action == sp.ROUGH_ACT else FINISH3D)
            return [op] if op else []
        if sug.action == sp.DRILL_ACT:
            cx, cy, r = sug.circle
            r = round(r, 3)
            dia = 2 * r
            # Ett runt hål som en riktig cirkel (inte ett hörnigt nät)
            n = max(48, min(360, int(math.pi * dia / 0.1)))
            a = np.linspace(0, 2 * math.pi, n + 1)
            from shapely.geometry import Polygon
            circ = Polygon(np.column_stack([cx + r * np.cos(a), cy + r * np.sin(a)]))
            ids = self._add_poly_item([circ], f"Hål Ø {sp.fmt_mm(dia)}", (cx, cy, r))
            tool, exact = tool_for_hole(lib, dia)
            op = self._new_op(DRILL, tool, ids, sug.depth, f"Hål Ø {sp.fmt_mm(dia)}, {dtxt}")
            made.append(op)
            how = "borras" if exact else ("fräses i spiral" if dia <= 2 * tool.diameter
                                          else "fräses som ficka")
            msg = f"Hål Ø {sp.fmt_mm(dia)}, {dtxt} djupt: {how} med {tool.name}."
        elif sug.action in (sp.POCKET_ACT, sp.FACE_ACT):
            tool = tool_for_region(lib, sug.polys, last)
            name = (f"Plana till Z {sp.fmt_mm(-sug.depth)}" if sug.action == sp.FACE_ACT
                    else f"Ficka {dtxt} (STL)")
            ids = self._add_poly_item(sug.polys, name)
            op = self._new_op(POCKET, tool, ids, sug.depth, name)
            op.overhang = sug.action == sp.FACE_ACT
            made.append(op)
            for d, polys in sug.levels:
                t2 = tool_for_region(lib, polys, tool)
                nm = f"Ficka {sp.fmt_mm(d)} (STL)"
                ids2 = self._add_poly_item(polys, nm)
                # Allt ovanför den klickade nivån är redan bortfräst av fickan ovan
                o2 = self._new_op(POCKET, t2, ids2, d, nm)
                o2.start_depth = round(sug.depth, 3)
                made.append(o2)
            msg = f"{name}: {len(made)} bearbetning{'ar' if len(made) > 1 else ''} med " \
                  f"exakt djup ur modellen."
            from shapely.ops import unary_union
            reg = unary_union(sug.polys)
            rr = tool.cutting_diameter() / 2
            if sug.action == sp.POCKET_ACT and reg.buffer(-rr).buffer(rr).area < reg.area * 0.97:
                msg += f" ⚠ {tool.name} kommer inte in i alla hörn: lägg till restmaterial " \
                       "med en mindre fräs om hörnen ska bli skarpa."
        elif sug.action == sp.PROFILE_ACT:
            tool = last if last is not None and last.type != VBIT else _flat_tools(lib)[0]
            name = "Skär ut (STL-kant)" if sug.through else f"Profil {dtxt} (STL-kant)"
            ids = self._add_poly_item(sug.polys, name)
            op = self._new_op(PROFILE, tool, ids, sug.depth, name)
            op.side = OUTSIDE
            op.tabs = 4 if sug.through else 0
            made.append(op)
            msg = f"{name}: utsidan av kanten, {dtxt} djupt."
        else:
            return []
        for op in made:
            self.panel.add_operation(op)
        self.view3d.set_highlight([])
        self.refresh_all(fit=False)
        self.statusBar().showMessage(msg + " Tryck Generera (Ctrl+R).", 12000)
        return made
