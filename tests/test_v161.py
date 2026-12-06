"""1.6.1: Runt om med rektangulär stång (Y och Z byter plats i vy 2 och 4)."""
from dataclasses import replace
from pathlib import Path

import numpy as np
import trimesh

from cnccam.model3d import place, side_stock
from cnccam.project import Operation, Project, Stock, ROUGH3D
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate_all


def _setup(tmp_path, y=15, z=20):
    model = np.asarray(trimesh.creation.box((25, y - 3, z - 3)).triangles)
    p = Project(stock=Stock(45, y, z))
    pl = p.model_placement
    pl.rotary, pl.sides = True, 4
    lib = ToolLibrary(Path(tmp_path) / "tools.json")
    p.operations = [Operation(ROUGH3D, "flat3175", depth=z, stepdown=2, allowance=0.3,
                              stepover=0.45)]
    return p, lib, model


def test_side_stock_swaps_y_and_z():
    s = Stock(45, 15, 20)
    pl = Project().model_placement
    assert side_stock(s, pl, 1) is s                 # utan Runt om: samma material
    pl.rotary = True
    for k in (0, 2):
        assert (side_stock(s, pl, k).height, side_stock(s, pl, k).thickness) == (15, 20)
    for k in (1, 3):
        assert (side_stock(s, pl, k).height, side_stock(s, pl, k).thickness) == (20, 15)
    assert side_stock(s, pl, 1).width == 45


def test_rectangular_bar_model_stays_inside_every_side(tmp_path):
    p, lib, model = _setup(tmp_path)
    pl = p.model_placement
    for k in range(4):
        sk = side_stock(p.stock, pl, k)
        P = place(model, replace(pl, side=k), sk).reshape(-1, 3)
        assert P[:, 1].min() > 0 and P[:, 1].max() < sk.height, k
        assert P[:, 2].max() < 0 and P[:, 2].min() > -sk.thickness, k
        # Modellen ligger mitt i stången i varje vy
        assert abs((P[:, 1].min() + P[:, 1].max()) / 2 - sk.height / 2) < 1e-6
        assert abs((P[:, 2].min() + P[:, 2].max()) / 2 + sk.thickness / 2) < 1e-6


def test_rectangular_bar_toolpaths_per_side(tmp_path):
    p, lib, model = _setup(tmp_path)
    tps = generate_all(p, None, lib, model)
    assert sorted({tp.side for tp in tps}) == [1, 2, 3, 4]
    for tp in tps:
        sk = side_stock(p.stock, p.model_placement, tp.side - 1)
        cuts = [m for m in tp.moves if m.kind != "rapid"]
        assert min(m.z for m in cuts) >= -(sk.thickness / 2 + 0.5) - 1e-6
        # Vy 2 och 4 ligger på kanten: 20 mm bred i Y
        assert max(m.y for m in cuts) > sk.height - 2
        assert not any("tvärsnitt" in w or "fyrkantig" in w for w in tp.warnings)


def test_too_small_bar_warns_with_both_sizes(tmp_path):
    p, lib, model = _setup(tmp_path)
    p.stock.height = 10
    tps = generate_all(p, None, lib, model)
    w = " ".join(tps[0].warnings)
    assert "12.0 × 17.0 mm i tvärsnitt" in w and "10 × 20 mm" in w
