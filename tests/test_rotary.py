"""Runt om (3+1): modellen vrids ett kvarts varv per sida."""
import numpy as np
import pytest

from cnccam.project import Operation, Project, Stock, ROUGH3D, FINISH3D
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate_all
from cnccam.gcode import build_jobs


@pytest.fixture
def setup(tmp_path):
    import trimesh
    from cnccam.model3d import load_stl
    # En "kapsel" längs X: 40 mm lång, 14 mm tjock, med en fyrkantig klack uppåt
    m = trimesh.util.concatenate([trimesh.creation.capsule(height=26, radius=7).apply_transform(
        trimesh.transformations.rotation_matrix(np.pi / 2, [0, 1, 0])),
        trimesh.creation.box((6, 6, 6)).apply_translation((0, 0, 8))])
    path = tmp_path / "kapsel.stl"
    m.export(path)
    model = load_stl(path)
    lib = ToolLibrary(tmp_path / "tools.json")
    p = Project(stock=Stock(70, 20, 20))
    pl = p.model_placement
    pl.rotary, pl.sides, pl.overlap = True, 4, 0.5
    flat, ball = lib.get("flat3175"), lib.get("ball3175")
    p.operations = [Operation(ROUGH3D, flat.id, depth=20, stepdown=2, allowance=0.3, stepover=0.45),
                    Operation(FINISH3D, ball.id, depth=20, stepover=0.4)]
    return p, lib, model


def test_rotary_sides_depth_and_no_gouge(setup):
    from cnccam.toolpath3d import heightmap_for
    from dataclasses import replace
    p, lib, model = setup
    tps = generate_all(p, None, lib, model)
    assert sorted({tp.side for tp in tps}) == [1, 2, 3, 4]
    assert len(tps) == 8
    lim = -(p.stock.thickness / 2 + 0.5)
    for tp in tps:
        assert tp.moves
        assert min(m.z for m in tp.moves) >= lim - 1e-6
        # Inga skär utanför modellens längd + 1 mm (2.6.3) + fräsen: ändarna sitter kvar
        xs = [m.x for m in tp.moves if m.z < -0.01 and m.kind != "rapid"]
        assert min(xs) > 35 - 20 - 4.2 and max(xs) < 35 + 20 + 4.2
    # Grovfräsningen går aldrig in i den vridna modellen (kontroll i sida 2)
    pk = Project(stock=p.stock)
    pk.model_placement = replace(p.model_placement, side=1)
    grid, H = heightmap_for(model, pk, 0.2)
    rough2 = [tp for tp in tps if tp.side == 2 and tp.operation.kind == ROUGH3D][0]
    for m in rough2.moves:
        i, j = int(round(m.x / grid.dx)), int(round(m.y / grid.dy))
        if 0 <= i < grid.nx and 0 <= j < grid.ny:
            assert m.z >= H[j, i] - 0.05
    # Klacken pekar uppåt på sida 1 men åt sidan på sida 2: sida 1 går inte lika djupt mitt på
    pk.model_placement = replace(p.model_placement, side=0)
    _, H0 = heightmap_for(model, pk, 0.2)
    jc, ic = int(10 / 0.2), int(35 / 0.2)
    assert H0[jc, ic] > -1.5          # klackens topp (14/2 + 6/2 = 10 över mitten = ytan)
    assert H[jc, ic] < -2.5           # bara kapselns rundning


def test_rotary_jobs_per_side(setup, tmp_path):
    p, lib, model = setup
    tps = generate_all(p, None, lib, model)
    jobs = build_jobs(tps, p, tmp_path / "del.nc", for_sender=True)
    names = [j[0].name for j in jobs]
    assert [n for n in names if "_vy1" in n] and [n for n in names if "_vy4" in n]
    order = [int(n.split("_vy")[1][0]) for n in names]
    assert order == sorted(order)
    assert "Runt om" in jobs[0][1]
    # Sidan finns kvar på banorna efteråt
    assert sorted({tp.side for tp in tps}) == [1, 2, 3, 4]
    p.model_placement.sides = 2
    assert sorted({tp.side for tp in generate_all(p, None, lib, model)}) == [1, 2]


def test_rotary_keeps_holding_tab(setup):
    """Efter alla fyra vyerna sitter delen fortfarande ihop med stångens ändar."""
    from cnccam.simulation import simulate
    p, lib, model = setup
    tps = generate_all(p, None, lib, model)
    hms = [simulate([tp for tp in tps if tp.side == n], p.stock, resolution=0.25) for n in (1, 2, 3, 4)]
    # Punkt på mittlinjen mellan stångens ände och modellens spets (x = 13–15)
    for x in (12.5, 13.5, 14.5):
        kept = True
        for k, hm in enumerate(hms):
            # Mittlinjen (y = 10, z = -10) ligger på samma ställe i alla vyer
            kept &= -10 <= hm.z[int(10 / hm.res), int(x / hm.res)] + 1e-6
        assert kept, x
