"""1.7: Simulering runt om i 3D (stången som kuber, fräst från alla vyer)."""
from dataclasses import replace
from pathlib import Path

import numpy as np
import trimesh

from cnccam.model3d import place, rotary_sides, side_stock
from cnccam.project import Operation, Project, Stock, ROUGH3D
from cnccam.simulation import BarSim, HeightMap, Step, build_steps
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate_all


def _project(tmp_path, y=15, z=20):
    m = trimesh.creation.cylinder(5.5, 30)
    model = np.asarray(m.triangles) @ np.array([[0, 0, 1], [0, 1, 0], [1, 0, 0]])  # längs X
    p = Project(stock=Stock(50, y, z))
    pl = p.model_placement
    pl.rotary, pl.sides = True, 4
    lib = ToolLibrary(Path(tmp_path) / "tools.json")
    p.operations = [Operation(ROUGH3D, "flat3175", depth=z, stepdown=2, allowance=0.3,
                              stepover=0.45)]
    return p, lib, model


def test_steps_know_their_side(tmp_path):
    p, lib, model = _project(tmp_path)
    tps = generate_all(p, None, lib, model)
    steps = build_steps(tps, 1000, sides=rotary_sides(p.model_placement))
    assert [s.side for s in steps] == sorted(s.side for s in steps)   # vy för vy
    assert {s.side for s in steps} == {0, 1, 2, 3}
    # Utan sides: som förut
    assert {s.side for s in build_steps(tps, 1000)} == {0}


def test_side_view_matches_model_rotation():
    """Kuberna i vy k ligger där place() lägger modellen i vy k."""
    s = Stock(30, 12, 18)
    b = BarSim(s, 0.5)
    pl = Project().model_placement
    pl.rotary = True
    # En punkt i stången (vy 1): ovansidan nära framkanten
    p0 = np.array([10.0, 2.25, -0.25])
    for k in range(4):
        sk = side_stock(s, pl, k)
        v, dy, dz, hk, tk = b.side_view(k)
        assert v.shape[1] * dy == np.float64(sk.height) or abs(v.shape[1] * dy - sk.height) < 1e-9
        assert abs(v.shape[2] * dz - sk.thickness) < 1e-9
        # Vrid punkten som place() vrider modellen
        c = p0 - np.array([0, s.height / 2, -s.thickness / 2])
        a = np.radians(90 * k)
        yk = c[1] * np.cos(a) - c[2] * np.sin(a)
        zk = c[1] * np.sin(a) + c[2] * np.cos(a)
        y, z = yk + sk.height / 2, zk - sk.thickness / 2
        assert np.allclose(b.to_bar(k, 10.0, y, z), p0)
        b.reset()
        i, j, l = int(10 / b.dx), int(y / dy), int((z + tk) / dz)
        v[i, j, l] = False                     # skriver igenom till stången
        assert not b.vox[int(10 / b.dx), int(p0[1] / b.dy), int((p0[2] + s.thickness) / b.dz)]


def test_bar_equals_intersection_of_side_heightmaps(tmp_path):
    """Det som blir kvar = det som ligger under höjdkartan i varje vy."""
    p, lib, model = _project(tmp_path)
    pl = p.model_placement
    tps = generate_all(p, None, lib, model)
    steps = build_steps(tps, 1000, sides=rotary_sides(pl))
    b = BarSim(p.stock, 0.4)
    for s in steps:
        b.apply(s)
    keep = np.ones_like(b.vox)
    for k in range(4):
        sk = side_stock(p.stock, pl, k)
        v, dy, dz, hk, tk = b.side_view(k)
        hm = HeightMap(sk, 0.4)
        assert hm.z.shape == (v.shape[1], v.shape[0])
        for s in steps:
            if s.side == k:
                hm.apply(s)
        zl = (np.arange(v.shape[2]) + 0.5) * dz - tk
        np.rot90(keep, k, axes=(1, 2))[...] &= zl[None, None, :] <= hm.z.T[..., None]
    assert (keep == b.vox).all()
    # Delen (cylindern) finns kvar och stången är fräst från alla fyra håll
    assert 0.2 * b.vox.size < (~b.vox).sum() < 0.8 * b.vox.size
    mid = b.vox[b.nx // 2]
    ys = (np.arange(b.ny) + 0.5) * b.dy - p.stock.height / 2
    zs = (np.arange(b.nz) + 0.5) * b.dz - p.stock.thickness / 2
    Y, Z = np.meshgrid(ys, zs, indexing="ij")
    assert mid[np.hypot(Y, Z) < 5.3].all()               # modellen är orörd
    for k in range(4):
        top = b.top_height(k)[:, b.nx // 2]              # varje sida är fräst ner mot delen
        assert (top < -5).sum() > len(top) // 4, k


def test_rapid_through_material_from_other_side_is_collision(tmp_path):
    p, lib, _ = _project(tmp_path)
    tool = lib.get("flat3175")
    b = BarSim(p.stock, 0.5)
    # Vy 2 (ett kvarts varv): snabbförflyttning 3 mm ner i orört material
    b.apply(Step(tool, 5, 5, 2, 5, 5, -3, "rapid", 0, 0.0, side=1))
    assert len(b.collisions) == 1
    # Fräs först bort det i vy 1 (där vy 2:s ovansida är stångens bakkant, Y = 15):
    # då finns inget att krocka med i vy 2
    b.reset()
    x, y, z = 5.0, 5.0, -3.0
    bx, by, bz = b.to_bar(1, x, y, z)
    assert abs(by - 12) < 1e-9 and abs(bz + 5) < 1e-9
    for zz in np.arange(-1, -8.5, -1.0):
        for yy in (10.5, 12.0, 13.5, 15.0):
            b.apply(Step(tool, 0, yy, zz, 12, yy, zz, "cut", 0, 0.0, side=0))
    b.apply(Step(tool, x, y, 2, x, y, z, "rapid", 0, 0.0, side=1))
    assert b.collisions == []


def test_state_roundtrip_and_mesh():
    b = BarSim(Stock(20, 8, 8), 0.5)
    from cnccam.tools import ToolLibrary  # noqa: F401  (samma import som GUI:t)
    st = b.copy_state()
    b.vox[:, :4, 8:] = False
    assert b.removed_volume() > 0
    b.set_state(st)
    assert b.vox.all() and b.removed_volume() == 0
    verts, faces, colors = b.mesh()
    assert len(faces) > 0 and len(colors) == len(verts)
    assert verts[:, 0].min() > -0.6 and verts[:, 0].max() < 20.6
    assert verts[:, 2].max() < 0.6 and verts[:, 2].min() > -8.6


def test_simulation_view_rotary(tmp_path):
    from PySide6.QtWidgets import QApplication
    from cnccam.gui.simview import SimulationView
    app = QApplication.instance() or QApplication([])
    p, lib, model = _project(tmp_path)
    tps = generate_all(p, None, lib, model)
    v = SimulationView()
    if v.view is None:
        return
    v.set_data(p.stock, tps, 1000, sides=rotary_sides(p.model_placement))
    assert v.rotary and isinstance(v.hm, BarSim) and v.follow.isVisibleTo(v)
    assert "Vy 4 av 4" in v.info.text()
    # Spela: stången vrids mellan vyerna och alla vyer fräses
    v.seek(0)
    v.speed.setCurrentIndex(v.speed.findData(0))
    v.toggle_play()
    seen, turned = set(), False
    for _ in range(20000):
        if not v.playing:
            break
        v._last_tick -= 0.05
        v._tick()
        seen.add(v._cur_side())
        turned |= "Vrider" in v.info.text()
    assert seen == {0, 1, 2, 3} and turned and v.pos == len(v.steps)
    # Vanlig simulering är som förut
    v.set_data(p.stock, tps[:1], 1000)
    assert not v.rotary and isinstance(v.hm, HeightMap)
    app.processEvents()
