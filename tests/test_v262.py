"""POcam 2.6.2: lösa bitar faller bort i simuleringen av Runt om.

Material som fräsen skurit loss från stången (inte längre ihop med någon av
ändarna, där stången är fastspänd) hängde förr kvar i luften. Nu tas det bort
när stången vrids till nästa vy och när simuleringen står still."""
import numpy as np

from cnccam.project import Stock
from cnccam.simulation import BarSim


def test_loose_piece_drops_but_held_part_stays():
    b = BarSim(Stock(30, 10, 10), 0.5)
    b.vox[:] = False
    b.vox[:2] = True                    # ändarna
    b.vox[-2:] = True
    b.vox[:, 9:11, 9:11] = True         # hållpinne genom mitten: delen sitter fast
    b.vox[10:14, 2:5, 2:5] = True       # lös bit
    b._touch()
    held = b.vox.sum() - 4 * 3 * 3
    assert b.drop_loose() == 4 * 3 * 3
    assert b.vox.sum() == held
    assert not b.vox[10:14, 2:5, 2:5].any()
    assert b.loose_removed > 0
    assert b.drop_loose() == 0          # inget har ändrats sedan dess


def test_two_sided_keeps_everything():
    b = BarSim(Stock(30, 10, 10), 0.5, flip="x")
    b.vox[:] = False
    b.vox[10:14, 2:5, 2:5] = True
    b._touch()
    assert b.drop_loose() == 0 and b.vox.any()


def test_state_keeps_side():
    b = BarSim(Stock(20, 10, 10), 0.5)
    b._side = 3
    st = b.copy_state()
    b.reset()
    b.set_state(st)
    assert b._side == 3


def test_rotary_clears_between_model_and_ends(tmp_path):
    """2.6.3: förbi modellens ändar fräses hela tvärsnittet, så att bara
    hållpinnen (4 mm) går mellan delen och stångens ändar."""
    from pathlib import Path
    import trimesh
    from cnccam.model3d import rotary_sides
    from cnccam.project import ROUGH3D, Operation, Project
    from cnccam.simulation import build_steps
    from cnccam.tools import ToolLibrary
    from cnccam.toolpath import generate_all
    box = trimesh.creation.box((20, 12, 12))            # stor ände ända ut i X
    tris = np.asarray(box.triangles)
    p = Project(stock=Stock(40, 16, 16))
    pl = p.model_placement
    pl.rotary, pl.sides, pl.tab = True, 4, 4.0
    lib = ToolLibrary(Path(tmp_path) / "tools.json")
    p.operations = [Operation(ROUGH3D, "flat3175", depth=16, stepdown=2, stepover=0.45)]
    tps = generate_all(p, None, lib, tris)
    b = BarSim(p.stock, 0.25)
    for s in build_steps(tps, 1000, sides=rotary_sides(pl)):
        b.apply(s)
    sl = b.vox[int(31.5 / b.dx)]                     # 1,5 mm förbi modellens ände (x = 30)
    area = sl.sum() * b.dy * b.dz
    assert 12 < area < 25                            # bara pinnen (4 × 4 mm)
    assert b.vox[int(1 / b.dx)].all()                # ändarna står kvar


def test_tabs_from_model_tips(tmp_path):
    """2.6.4 (tillval): pinnarna går från modellens yttersta spetsar i ändarna
    i stället för längs stångens mittlinje."""
    from pathlib import Path
    import trimesh
    from cnccam.model3d import rotary_sides, tab_anchors, place, side_stock
    from cnccam.project import ROUGH3D, Operation, Project
    from cnccam.simulation import build_steps
    from cnccam.tools import ToolLibrary
    from cnccam.toolpath import generate_all
    # En kropp med en spets snett uppe till vänster (som ett öra)
    body = trimesh.creation.box((14, 10, 10))
    ear = trimesh.creation.box((6, 3, 3)).apply_translation((-10, 3.0, 3.0))
    tris = np.asarray(trimesh.util.concatenate([body, ear]).triangles)
    p = Project(stock=Stock(44, 16, 16))
    pl = p.model_placement
    pl.rotary, pl.sides, pl.tab, pl.tab_at = True, 4, 3.0, "ends"
    (xl, yl, zl), _ = tab_anchors(place(tris, pl, side_stock(p.stock, pl, 0)), 3.0)
    assert yl > 8 + 1.5 and zl > -8 + 1.5          # vänstra pinnen sitter vid örat
    lib = ToolLibrary(Path(tmp_path) / "tools.json")
    p.operations = [Operation(ROUGH3D, "flat3175", depth=16, stepdown=2, stepover=0.45)]
    b = BarSim(p.stock, 0.25)
    for s in build_steps(generate_all(p, None, lib, tris), 1000, sides=rotary_sides(pl)):
        b.apply(s)
    sl = b.vox[int((xl - 1.5) / b.dx)]                # mellan örat och stångens ände
    ys, zs = np.nonzero(sl)
    assert len(ys)
    yc = (ys.mean() + 0.5) * b.dy
    zc = (zs.mean() + 0.5) * b.dz - p.stock.thickness
    assert abs(yc - yl) < 1.0 and abs(zc - zl) < 1.0
    assert b.drop_loose() == 0                        # delen sitter fast i pinnarna
