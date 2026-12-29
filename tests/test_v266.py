"""POcam 2.6.6: en profil runt figuren skär inte av hållpinnarna vid Runt om.

Profilen följer modellens kontur uppifrån, rakt igenom pinnarna. Figuren
lossnade och försvann i simuleringen. Nu lyfts profilen över pinnarna."""
from pathlib import Path

import numpy as np
import pytest
import trimesh

from cnccam.geometry import Drawing
from cnccam.model3d import LAYER_OUTLINE, model_shapes, place, rotary_sides, side_stock
from cnccam.project import FINISH3D, PROFILE, ROUGH3D, Operation, Project, Stock
from cnccam.simulation import BarSim, build_steps
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate_all


@pytest.mark.parametrize("tab_at", ["center", "ends"])
def test_profile_around_figure_keeps_pins(tmp_path, tab_at):
    body = trimesh.creation.box((20, 10, 10))
    ear = trimesh.creation.box((6, 3, 3)).apply_translation((-12, 2.0, 2.0))
    tris = np.asarray(trimesh.util.concatenate([body, ear]).triangles)
    p = Project(stock=Stock(48, 14, 14))
    pl = p.model_placement
    pl.rotary, pl.sides, pl.tab, pl.tab_at = True, 4, 3.0, tab_at
    P = place(tris, pl, side_stock(p.stock, pl, 0))
    d = Drawing(model_shapes(P))
    ids = [i for i, s in enumerate(d.shapes) if s.layer == LAYER_OUTLINE]
    lib = ToolLibrary(Path(tmp_path) / "tools.json")
    p.operations = [Operation(ROUGH3D, "flat3175", depth=14, stepdown=2, stepover=0.45),
                    Operation(FINISH3D, "flat3175", depth=14, stepdown=0, stepover=0.3),
                    Operation(PROFILE, "flat3175", depth=12, stepdown=2, shape_ids=ids)]
    tps = generate_all(p, d, lib, tris)
    prof = [t for t in tps if t.operation.kind == PROFILE]
    assert prof and any("hållpinnarna" in w for w in prof[0].warnings)
    b = BarSim(p.stock, 0.3)
    for s in build_steps(tps, 1000, sides=rotary_sides(pl)):
        b.apply(s)
    b.drop_loose()
    mid = b.vox[int(20 / b.dx):int(28 / b.dx)]
    assert mid.sum() > 0.5 * 20 * 10 * 10 / b.dx ** 3 * 8 / 20   # figuren sitter kvar
