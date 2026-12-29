"""2.3.11: 3D finish "Linjer + höjdkurvor" går inte upp och ner för lodräta kanter."""
import numpy as np
import pytest

from cnccam.project import Project, Stock, Operation, FINISH3D
from cnccam.tools import default_tools


def _box(tmp_path):
    import trimesh
    from cnccam.model3d import load_stl
    m = trimesh.creation.box((57, 43, 7))
    m.apply_translation((0, 0, 3.5))
    path = tmp_path / "kloss.stl"
    m.export(path)
    return load_stl(path)


def test_lines_skip_vertical_edges(tmp_path):
    pytest.importorskip("trimesh")
    from cnccam.toolpath3d import generate_3d
    from cnccam.simulation import simulate
    from cnccam.model3d import Grid, place, rasterize
    tool = {t.id: t for t in default_tools()}["flat2"]
    p = Project(stock=Stock(65.4, 50.9, 7))
    op = Operation(FINISH3D, tool.id, depth=7, direction="xw", boundary="model")
    tp = generate_3d(op, tool, _box(tmp_path), p)
    mv = tp.moves
    # Förr: en klättring upp och ner för kanten på varje rad (över hundra)
    climbs = sum(1 for a, b in zip(mv, mv[1:]) if abs(b.z - a.z) > 3)
    assert climbs <= 12
    # Kanten fräses ändå (höjdkurvorna), inget skärs in i modellen
    res = 0.1
    hm = simulate([tp], p.stock, resolution=res)
    g = Grid(p.stock.width, p.stock.height, res)
    H = rasterize(place(_box(tmp_path), p.model_placement, p.stock)
                  - np.array([res / 2, res / 2, 0]), g, -7)[:hm.ny, :hm.nx]
    d = hm.z[:H.shape[0], :H.shape[1]] - H
    assert float(np.mean(d > 0.05)) < 0.15
    assert float(np.mean(d < -0.05)) < 0.01
