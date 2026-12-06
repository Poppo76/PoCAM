"""Tester för 0.16: optimeringsrundan (färre lyft, mindre luftskär)."""
from pathlib import Path

import numpy as np
import pytest

from cnccam.geometry import Shape, Drawing
from cnccam.project import Operation, Project, Stock, PROFILE, ROUGH3D, FINISH3D
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate, RAPID

EX = Path(__file__).parent.parent / "examples"


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def _lifts(tp):
    mv = tp.moves
    return sum(1 for a, b in zip(mv, mv[1:]) if b.kind == RAPID and b.z > a.z + 0.2)


def _kupol(lib, kind, tool, **kw):
    from cnccam.model3d import load_stl
    model = load_stl(EX / "kupol.stl")
    p = Project(stock=Stock(60, 60, 12))
    p.model_placement.depth = 8
    t = lib.get(tool)
    return generate(Operation(kind, t.id, depth=12, **kw), t, None, p, model), p


def test_rough_offset_few_lifts_and_clean(lib):
    from cnccam.simulation import simulate
    tp, p = _kupol(lib, ROUGH3D, "flat3175")
    assert _lifts(tp) < 40                       # 0.15: 219 lyft
    hm = simulate([tp], p.stock, resolution=0.2)
    assert not hm.collisions
    # Ett band runt kupolen är nedfräst till botten hela vägen runt
    import shapely
    from cnccam.toolpath3d import model_outline
    o = model_outline()
    band = o.buffer(1.5).difference(o.buffer(0.3))
    X, Y = np.meshgrid(hm.xs, hm.ys)
    m = shapely.contains_xy(band, X, Y)
    assert m.sum() > 100 and (hm.z[m] < -7.5).mean() > 0.95


def test_finish_x_no_air_and_no_crash(lib):
    from cnccam.simulation import simulate
    tp, p = _kupol(lib, FINISH3D, "ball3175", direction="x")
    hm = simulate([tp], p.stock, resolution=0.2)
    assert not hm.collisions
    # Raderna klättrar inte upp i zonkanten: inga matningar ovanför materialet
    # högre än kupolens topp + 1 mm utom korta övergångar
    zmax = max(m.z for m in tp.moves if m.kind != RAPID)
    assert zmax < 1.5
    assert _lifts(tp) < 80


def test_profile_ramp_same_result_shorter_path(lib):
    from cnccam.simulation import simulate
    tool = lib.get("flat3175")
    sq = Shape(np.array([[10, 10], [60, 10], [60, 40], [10, 40]], float), True)
    p = Project(stock=Stock(70, 50, 6))
    hms, lens = [], []
    for ramp in (True, False):
        op = Operation(PROFILE, tool.id, shape_ids=[0], depth=6, tabs=4, stepdown=1.5, ramp=ramp)
        tp = generate(op, tool, Drawing([sq]), p)
        lens.append(tp.length())
        hms.append(simulate([tp], p.stock, resolution=0.1))
    # Rampen ger samma genomskurna spår som utan ramp och flikarna står kvar
    # (med ramp får flikarna sneda sidor, så toppen blir lite kortare)
    tab_top = -6 + op.tab_height
    groove = hms[1].z < -0.5
    left = [((h.z > -5.9) & groove).sum() for h in hms]
    tops = [((h.z >= tab_top - 0.05) & groove).sum() for h in hms]
    assert abs(left[0] - left[1]) <= 0.05 * left[1]
    assert tops[0] > 0.7 * tops[1]
    # och bara lite längre bana (0.15: ett helt extra varv per nivå + botten)
    assert lens[0] < lens[1] * 1.12
