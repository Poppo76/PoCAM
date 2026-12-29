"""POcam 2.6.5: hållpinnen når figuren även när änden har två spetsar.

Med *Från modellens högsta och lägsta punkt* sattes pinnen mitt i allt som
stack ut i änden. Hade änden ett öra uppe och en tass nere hamnade pinnen mitt
emellan, i luften, och nådde aldrig figuren."""
from pathlib import Path

import numpy as np
import trimesh

from cnccam.model3d import place, rotary_sides, side_stock, tab_anchors
from cnccam.project import ROUGH3D, Operation, Project, Stock
from cnccam.simulation import BarSim, build_steps
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate_all


def _figure(leg_x=-10.5):
    """Kropp med ett öra snett uppe till vänster och en tass nere till vänster."""
    body = trimesh.creation.box((14, 10, 10))
    ear = trimesh.creation.box((6, 3, 3)).apply_translation((-10, 3.0, 3.0))
    leg = trimesh.creation.box((7, 3, 3)).apply_translation((leg_x, -3.0, -3.0))
    return np.asarray(trimesh.util.concatenate([body, ear, leg]).triangles)


def test_anchor_on_one_tip_not_between():
    tris = _figure()
    p = Project(stock=Stock(44, 16, 16))
    pl = p.model_placement
    pl.rotary, pl.sides, pl.tab, pl.tab_at = True, 4, 3.0, "ends"
    for side in rotary_sides(pl):
        pl.side = side
        (xl, yl, zl), (xr, yr, zr) = tab_anchors(place(tris, pl, side_stock(p.stock, pl, side)), 3.0)
        if side == 0:
            # tassen sticker ut längst: pinnen sitter i den, inte mellan tass och öra
            assert yl < 8 - 1.5 and zl < -8 - 1.5
            assert abs(yr - 8) < 0.5 and abs(zr + 8) < 0.5
    pl.side = 0


def test_equal_tips_pick_one_and_part_is_held(tmp_path):
    tris = _figure(leg_x=-10.0)             # öra och tass lika långt ut
    p = Project(stock=Stock(44, 16, 16))
    pl = p.model_placement
    pl.rotary, pl.sides, pl.tab, pl.tab_at = True, 4, 3.0, "ends"
    (xl, yl, zl), _ = tab_anchors(place(tris, pl, side_stock(p.stock, pl, 0)), 3.0)
    assert abs(abs(yl - 8) - 3) < 0.5 and abs(abs(zl + 8) - 3) < 0.5   # i en spets
    lib = ToolLibrary(Path(tmp_path) / "tools.json")
    p.operations = [Operation(ROUGH3D, "flat3175", depth=16, stepdown=2, stepover=0.45)]
    b = BarSim(p.stock, 0.25)
    for s in build_steps(generate_all(p, None, lib, tris), 1000, sides=rotary_sides(pl)):
        b.apply(s)
    sl = b.vox[int((xl - 1.5) / b.dx)]      # mellan spetsen och stångens ände
    ys, zs = np.nonzero(sl)
    assert len(ys)
    assert abs((ys.mean() + 0.5) * b.dy - yl) < 1.0
    assert abs((zs.mean() + 0.5) * b.dz - p.stock.thickness - zl) < 1.0
    assert b.drop_loose() == 0               # figuren sitter fast i pinnarna
