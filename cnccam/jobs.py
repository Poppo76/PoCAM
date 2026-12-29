"""Beräkna alla banor för ett projekt (det som knappen Generera gör).

Allt här är fritt från Qt, så att det kan köras i en bakgrundstråd och i tester.
``compute`` får en egen kopia av projektet (``snapshot``), så att man kan fortsätta
ändra i programmet medan banorna räknas.
"""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import asdict, dataclass, field

from . import progress
from .project import FINISH3D, OPS_3D, ROUGH3D


@dataclass
class Snapshot:
    project: object
    drawing: object
    library: object
    model: object
    signatures: dict = field(default_factory=dict)   # op.id -> signatur när beräkningen startade


@dataclass
class Result:
    toolpaths: list
    warnings: dict
    dowel_warnings: list
    signatures: dict


def snapshot(project, drawing, library, model, signatures=None) -> Snapshot:
    """Kopior av allt som beräkningen läser (modellens trianglar ändras aldrig på plats)."""
    return Snapshot(copy.deepcopy(project), copy.deepcopy(drawing), copy.deepcopy(library),
                    model, dict(signatures or {}))


def _project_part(project) -> str:
    d = asdict(project)
    for k in ("operations", "probe_map", "probe_apply", "drawing_path", "model_path"):
        d.pop(k, None)
    return json.dumps(d, sort_keys=True, default=str)


def signatures(project, library, geometry_version: int = 0) -> dict:
    """En signatur per bearbetning. Ändras signaturen behöver banan räknas om.

    En bana beror också på banorna före: med matning efter ingrepp på materialet
    som redan är borta, och den börjar där förra bearbetningen slutade (se
    ``toolpath.chain_start``). En ändrad bearbetning gör alla efter den inaktuella."""
    base = _project_part(project) + f"|geom{geometry_version}"
    out = {}
    prev = ""
    for op in project.operations:
        tool = library.get(op.tool_id)
        own = json.dumps(asdict(op), sort_keys=True, default=str) + \
            json.dumps(asdict(tool) if tool else None, sort_keys=True, default=str)
        if op.kind in OPS_3D:
            # 3D fin varnar/beter sig olika beroende på om 3D grov finns före
            own += repr([(o.kind, o.enabled) for o in project.operations
                         if o.kind in (ROUGH3D, FINISH3D)])
        h = hashlib.sha1((base + own + prev).encode()).hexdigest()
        out[op.id] = h
        if op.enabled:
            prev = h
    return out


def compute(snap: Snapshot) -> Result:
    """Räkna fram alla banor. Kastar progress.Cancelled om användaren avbryter."""
    from .feedadapt import adapt_feeds
    from .toolpath import (dowel_toolpath, generate, _generate_rotary, check_tool_reach,
                           chain_start)
    from . import clamps

    project, drawing, library, model = snap.project, snap.drawing, snap.library, snap.model
    rep = progress.current()
    toolpaths: list = []
    warnings: dict = {}
    dowel_warnings: list = []
    ops = [op for op in project.operations if op.enabled]
    rotary = getattr(project.model_placement, "rotary", False) and model is not None
    n_steps = (1 if rotary else len(ops)) + 1 + (1 if project.two_sided else 0)
    if rep:
        rep.begin(n_steps)

    def start(text):
        progress.check()
        if rep:
            rep.start_step(text)

    def end():
        if rep:
            rep.end_step()

    if project.two_sided:
        start("Styrhål")
        dw = dowel_toolpath(project, library, drawing)
        if dw is None:
            dowel_warnings = ["Hittar ingen planfräs som är mindre än styrhålen."]
        else:
            dw.dowel = True
            clamps.check(dw, project)
            toolpaths.append(dw)
            dowel_warnings = dw.warnings
        end()
    if rotary:
        start("Runt om: alla vyer")
        try:
            toolpaths = _generate_rotary(project, drawing, library, model)
        except progress.Cancelled:
            raise
        except Exception as e:
            toolpaths = []
            for op in project.operations:
                warnings[op.id] = [f"Beräkningen misslyckades: {e}"]
        for tp in toolpaths:
            for w in tp.warnings:
                lst = warnings.setdefault(tp.operation.id, [])
                if w not in lst:
                    lst.append(f"Vy {tp.side}: {w}" if len(lst) < 6 else w)
        end()
        start("Klart")
        end()
        return Result(toolpaths, warnings, dowel_warnings, snap.signatures)
    if drawing is not None or model is not None:
        for k, op in enumerate(ops, 1):
            tool = library.get(op.tool_id)
            start(f"{op.display_name()} ({k} av {len(ops)})")
            if tool is None:
                warnings[op.id] = ["Verktyget finns inte i biblioteket."]
                end()
                continue
            try:
                tp = generate(op, tool, drawing, project, model,
                              start=chain_start([t for t in toolpaths
                                                 if not getattr(t, "dowel", False)], op, tool))
                check_tool_reach(tp, library)
                clamps.check(tp, project)
            except progress.Cancelled:
                raise
            except Exception as e:   # visa i stället för att krascha
                warnings[op.id] = [f"Beräkningen misslyckades: {e}"]
                end()
                continue
            if op.kind == FINISH3D and not op.stepdown:
                idx = project.operations.index(op)
                if not any(o.kind == ROUGH3D and o.enabled for o in project.operations[:idx]):
                    tp.warnings.append("Ingen grovfräsning före: finfräsen tar hela djupet "
                                       "på en gång. Lägg till 3D grov eller sätt ett "
                                       "skärdjup per varv.")
            if tp.warnings:
                warnings[op.id] = tp.warnings
            toolpaths.append(tp)
            end()
    from .toolpath import note_gap_passes, protect_tabs
    protect_tabs(toolpaths)           # 3D-banorna får inte fräsa bort flikarna
    note_gap_passes(toolpaths)        # mellanrummen fräses av en senare profil
    # Fräs ner material utanför delen som spännhylsan (colleten) annars slår i
    from .holderclear import clear_all
    try:
        clear_all(toolpaths, project, drawing, model)
    except progress.Cancelled:
        raise
    except Exception as e:   # banorna fungerar ändå, med varningen om utsticket kvar
        for tp in toolpaths:
            tp.warnings.append(f"Kontrollen av spännhylsan misslyckades: {e}")
    for tp in toolpaths:
        if not getattr(tp, "dowel", False):
            warnings.pop(tp.operation.id, None)
            if tp.warnings:
                warnings[tp.operation.id] = tp.warnings
    start("Matning efter ingrepp")
    try:
        adapt_feeds(toolpaths, project)
    except progress.Cancelled:
        raise
    except Exception as e:   # banorna fungerar ändå, med verktygets matning
        for tp in toolpaths:
            warnings.setdefault(tp.operation.id, []).append(
                f"Matning efter ingrepp misslyckades: {e}")
    end()
    return Result(toolpaths, warnings, dowel_warnings, snap.signatures)
