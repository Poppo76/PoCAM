"""POcam 2.6.1: Runt om med en hög figur.

Hållarna sitter i stångens ändar (X). En figur som står upp (längst i Z)
fick förr hållarna på sina sidor. Nu kan modellen vridas runt X, Y och Z
under Runt om, och knappen "Längsta sidan längs stången" lägger den ner."""
import random
from pathlib import Path

import numpy as np
import pytest
import trimesh

from cnccam.model3d import (BAR_AXIS, angles_xyz, longest_axis, model_size, orientation,
                            place, rotation_xyz, set_rotation, side_stock)
from cnccam.project import ROUGH3D, Operation, Project, Stock
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate_all


def _tall():
    parts = [trimesh.creation.icosphere(2, r).apply_translation((0, 0, z))
             for r, z in ((6, 0), (5, 9), (4, 17))]
    return np.asarray(trimesh.util.concatenate(parts).triangles)


def test_angles_roundtrip():
    rnd = random.Random(1)
    for _ in range(500):
        a = [rnd.choice([0, 90, -90, 180, 30, -45, 12.5]) for _ in range(3)]
        R = rotation_xyz(*a)
        assert np.allclose(rotation_xyz(*angles_xyz(R)), R, atol=1e-6)
    assert angles_xyz(BAR_AXIS["z"]) == (0.0, 90.0, 0.0)


def test_set_rotation_lays_tall_model_along_bar():
    tris = _tall()
    p = Project(stock=Stock(50, 16, 16))
    pl = p.model_placement
    assert longest_axis(model_size(tris)) == "z"
    set_rotation(pl, 0, 90, 0)
    pl.rotary = True
    P = place(tris, pl, side_stock(p.stock, pl, 0)).reshape(-1, 3)
    sx, sy, sz = P.max(0) - P.min(0)
    assert sx > max(sy, sz)                    # figurens höjd går längs stången
    set_rotation(pl, 0, 0, 0)
    assert pl.orient is None and np.allclose(orientation(pl), np.eye(3))


def test_rotary_warns_when_model_is_across_the_bar(tmp_path):
    tris = _tall()
    p = Project(stock=Stock(40, 16, 30))
    pl = p.model_placement
    pl.rotary, pl.sides = True, 4
    lib = ToolLibrary(Path(tmp_path) / "tools.json")
    p.operations = [Operation(ROUGH3D, "flat3175", depth=30, stepdown=3, stepover=0.6)]
    w = [x for tp in generate_all(p, None, lib, tris) for x in tp.warnings]
    assert any("på tvären" in x for x in w)
    set_rotation(pl, 0, 90, 0)
    p.stock = Stock(50, 16, 16)
    w = [x for tp in generate_all(p, None, lib, tris) for x in tp.warnings]
    assert not any("på tvären" in x for x in w)


def test_dialog_rotation():
    pytest.importorskip("PySide6.QtWidgets")
    from cnccam.gui.extras import RotaryDialog
    from cnccam.model3d import oriented
    tris = _tall()
    p = Project(stock=Stock(100, 60, 20))
    pl = p.model_placement
    d = RotaryDialog(p, model_size(oriented(tris, pl)), model=tris)
    # Runt om slås på: längsta sidan läggs längs stången och stången anpassas
    assert (d.rx.value(), d.ry.value(), d.rz.value()) == (0, 90, 0)
    assert d.length.value() > max(d.bar_y.value(), d.bar_z.value())
    d.on.setChecked(True)
    d.apply()
    assert np.allclose(orientation(pl), BAR_AXIS["z"])
    # Fri vridning runt Z
    d = RotaryDialog(p, model_size(oriented(tris, pl)), model=tris)
    d.rz.setValue(90)
    d.apply()
    assert np.allclose(orientation(pl), rotation_xyz(0, 90, 90))
