"""2.8: snabbare simulering (många rörelser åt gången), laddning utan att fönstret
fryser och nytt utseende."""
import math
import time

import numpy as np
import pytest

from cnccam.project import Operation, PROFILE, Stock
from cnccam.simfast import Packed
from cnccam.simulation import BarSim, HeightMap, Step
from cnccam.tools import BALL, FLAT, VBIT, Tool
from cnccam.toolpath import FEED, PLUNGE, RAPID, Move, Toolpath

TOOLS = [Tool("plan", FLAT, 3.0, shank=3.0, flute_length=6, stickout=9),
         Tool("smal", FLAT, 1.0, shank=3.175, flute_length=2, stickout=8),
         Tool("kula", BALL, 3.0, shank=3.0, flute_length=6, stickout=9),
         Tool("v", VBIT, 6.0, angle=60, tip=0.2, shank=6.0, stickout=9)]


def _steps(seed, w, h, t, n=400, sides=(0,)):
    """Slumpade rörelser: korta och långa, plana, sluttande, lodräta och snabba,
    även utanför kanten och ovanför materialet."""
    rng = np.random.default_rng(seed)
    out = []
    p = np.array([w / 2, h / 2, 2.0])
    for i in range(n):
        tool = TOOLS[i * len(TOOLS) // n]
        kind = rng.choice([FEED, FEED, FEED, PLUNGE, RAPID])
        q = p.copy()
        if kind != PLUNGE:
            q[:2] = p[:2] + rng.normal(0, 12 if rng.random() < 0.1 else 1.5, 2)
            q[:2] = np.clip(q[:2], -4, (w + 4, h + 4))
        if kind == PLUNGE or rng.random() < 0.4:
            q[2] = rng.uniform(-t * 1.05, 1.5)
        out.append(Step(tool, *p, *q, str(kind), i * 6 // n, float(i),
                        sides[i * len(sides) // n]))
        p = q
    return out


def _hits(d):
    return {k: h.what for k, h in d.items()}


@pytest.mark.parametrize("seed", range(4))
def test_batched_heightmap_equals_one_step_at_a_time(seed):
    s = Stock(40, 30, 12)
    steps = _steps(seed, 40, 30, 12)
    a, b = HeightMap(s, 0.2), HeightMap(s, 0.2)
    for hm in (a, b):
        hm.clamps = [{"x": 2, "y": 2, "w": 8, "h": 6, "z": 5.0}]
    for st in steps:
        a.apply(st)
    b.advance(Packed(steps), 0, len(steps))
    # En ruta precis på fräsens kant kan avrundas olika, annars exakt samma
    assert (np.abs(a.z - b.z) > 1e-3).mean() < 1e-4
    assert a.z.min() < -11
    assert a.collisions and np.allclose(a.collisions, b.collisions, atol=1e-3)
    assert a.clamp_hits and a.clamp_marks == b.clamp_marks


@pytest.mark.parametrize("tool,depth", [(TOOLS[0], 8.5), (TOOLS[1], 5.0)])
def test_batched_holder_warning_is_the_same(tool, depth):
    """Djupt spår: hylsan (plan) respektive skaftet (smal) tar i lika mycket."""
    s = Stock(60, 40, 12)
    z = -depth - (1.5 if tool is TOOLS[0] else 0)
    mv = [(5 + i * 0.5, 20, z, 5.5 + i * 0.5, 20, z) for i in range(90)]
    steps = [Step(tool, *m, FEED, 0, float(i)) for i, m in enumerate(mv)]
    a, b = HeightMap(s, 0.1), HeightMap(s, 0.1)
    for st in steps:
        a.apply(st)
    b.advance(Packed(steps), 0, len(steps))
    assert a.holder and _hits(a.holder) == _hits(b.holder)
    assert a.holder[0].count == b.holder[0].count == 90
    assert a.holder[0].worst == pytest.approx(b.holder[0].worst, abs=0.02)


def test_shallow_cut_has_no_holder_warning():
    s = Stock(60, 40, 12)
    steps = [Step(TOOLS[0], 5 + i, 20, -5, 6 + i, 20, -5, FEED, 0, float(i)) for i in range(40)]
    b = HeightMap(s, 0.1)
    b.advance(Packed(steps), 0, 40)
    assert not b.holder and b.z.min() == -5


def test_batched_gouge_warning_is_the_same():
    s = Stock(40, 30, 10)
    top = np.array([[(10, 5, -4), (30, 5, -4), (30, 25, -4)],
                    [(10, 5, -4), (30, 25, -4), (10, 25, -4)]], float)
    steps = [Step(TOOLS[2], i * 0.4, 15, -3 - 2.5 * (60 < i < 70), i * 0.4 + 0.4, 15,
                  -3 - 2.5 * (60 < i < 70), FEED, 0, float(i)) for i in range(95)]
    a, b = HeightMap(s, 0.2), HeightMap(s, 0.2)
    for hm in (a, b):
        hm.set_model(top)
    for st in steps:
        a.apply(st)
    b.advance(Packed(steps), 0, len(steps))
    assert a.gouges[0].count == b.gouges[0].count > 0
    assert a.gouges[0].worst == pytest.approx(b.gouges[0].worst) and a.gouge_marks == b.gouge_marks


# ------------------------------------------------------------------ stången (Runt om)
def _brute(b, steps):
    """Kub för kub: bort om kubens mitt är inne i fräsen någon gång."""
    vox = np.ones_like(b.vox)
    for s in steps:
        if s.kind == RAPID or min(s.z0, s.z1) >= 0:
            continue
        v, dy, dz, _h, tk = b._view(vox, s.side)
        X, Y = np.meshgrid((np.arange(v.shape[0]) + 0.5) * b.dx,
                           (np.arange(v.shape[1]) + 0.5) * dy, indexing="ij")
        hm = HeightMap(Stock(v.shape[0] * b.dx, v.shape[1] * dy, tk), 1.0)
        hm.nx, hm.ny, hm.xs, hm.ys = v.shape[0], v.shape[1], X[:, 0], Y[0]
        hm.z = np.zeros((hm.ny, hm.nx), np.float32)
        hm.apply(s, holder=False)
        zc = (np.arange(v.shape[2]) + 0.5) * dz - tk
        v &= ~(zc[None, None, :] > hm.z.T[..., None] + 1e-4)
    return vox


@pytest.mark.parametrize("flip,sides", [(None, (0, 1, 2, 3)), ("x", (0, 2)), ("y", (0, 2))])
def test_bar_equals_cube_by_cube(flip, sides):
    b = BarSim(Stock(30, 14, 10), 0.4, flip=flip)
    b.drop_loose_pieces = False
    steps = _steps(7, 30, 10, 6, n=160, sides=sides)
    b.advance(Packed(steps), 0, len(steps))
    ref = _brute(b, steps)
    assert 0.02 < (~ref).mean() < 0.98
    assert (ref != b.vox).mean() < 2e-3


def test_bar_state_restores_cubes_and_surface():
    b = BarSim(Stock(30, 14, 10), 0.4)
    steps = _steps(3, 30, 10, 6, n=200, sides=(0, 1, 2, 3))
    pk = Packed(steps)
    b.advance(pk, 0, 120)
    st = b.copy_state()
    vox, fill, col = b.vox.copy(), b.fill.copy(), list(b.collisions)
    b.advance(pk, 120, 200)
    end = b.vox.copy()
    assert (end != vox).any()
    b.set_state(st)
    assert (b.vox == vox).all() and (np.abs(b.fill.astype(int) - fill) <= 1).all()
    assert b.collisions == col
    b.advance(pk, 120, 200)                            # och framåt igen: samma slut
    assert (b.vox == end).all()


def test_round_shape_is_smooth_not_stepped():
    """En kula fräst från två håll: normalerna följer kulan. Förr trappsteg."""
    R, c = 6.0, 8.0
    b = BarSim(Stock(16, 16, 16), 0.25)
    b.drop_loose_pieces = False
    tool = Tool("k", BALL, 2.0)
    steps = []
    for side in (0, 2):
        for y in np.arange(0.5, 16, 0.2):
            x = np.linspace(0, 16, 60)
            r2 = (R + 1) ** 2 - (x - c) ** 2 - (y - c) ** 2
            z = np.where(r2 > 0, np.sqrt(np.maximum(r2, 0)), 0) - c - 1     # spetsens höjd
            steps += [Step(tool, x[i], y, z[i], x[i + 1], y, z[i + 1], FEED, 0, 0.0, side)
                      for i in range(59)]
    b.advance(Packed(steps), 0, len(steps))
    v, _f, _c, n = b.mesh(smooth=0.5, normals=True)
    d = v - (c, c, -c)
    r = np.linalg.norm(d, axis=1)
    on = (np.abs(r - R) < 0.4) & (np.abs(d[:, 2]) > 2.5)
    assert on.sum() > 1000
    assert np.abs(r[on] - R).mean() < 0.05               # en femtedels kub
    cos = np.sum(n[on] * d[on] / r[on, None], axis=1)
    assert np.degrees(np.arccos(np.clip(cos, -1, 1))).mean() < 6


def test_turning_right_after_a_cut_keeps_the_cut():
    """Det som frästs förs över till stången innan den vrids till nästa vy."""
    b = BarSim(Stock(30, 12, 12), 0.4)
    steps = [Step(TOOLS[0], 5, 6, -2, 25, 6, -2, FEED, 0, 1.0, side=k) for k in range(4)]
    b.advance(Packed(steps), 0, 4)
    for k in range(4):
        assert b.top_height(k)[15, 37] == pytest.approx(-2, abs=0.41)


# ------------------------------------------------------------------ vyn
def _view():
    pytest.importorskip("PySide6")
    from cnccam.gui.simview import SimulationView
    v = SimulationView()
    if v.view is None:
        pytest.skip("OpenGL saknas")
    return v


def _path(n=6000):
    mv = [Move(RAPID, 5, 5, 5), Move(PLUNGE, 5, 5, -2, 100)]
    a = np.linspace(0, 60 * math.pi, n)
    r = np.linspace(2, 35, n)
    mv += [Move(FEED, 50 + q * math.cos(t), 40 + q * math.sin(t), -2 - 0.0005 * i, 400)
           for i, (t, q) in enumerate(zip(a, r))]
    return [Toolpath(Operation(PROFILE, "x"), TOOLS[0], 10000, mv)]


def _finish(v, limit=60.0):
    from PySide6.QtWidgets import QApplication
    t = time.perf_counter()
    while v.loading:
        QApplication.processEvents()
        assert time.perf_counter() - t < limit


def test_loading_in_background_gives_same_result():
    v = _view()
    st, tps = Stock(100, 80, 8), _path()
    v.set_data(st, tps, 1000)                           # på en gång
    want = v.hm.z.copy()
    v.set_data(st, tps, 1000, wait=False)
    assert v.loading and v.pos < len(v.steps)           # tillbaka innan allt är klart
    _finish(v)
    assert v.pos == len(v.steps) and np.array_equal(v.hm.z, want)
    assert v.sim_time == v.ends[-1] and not v.load_bar.isVisibleTo(v)


def test_play_and_seek_while_loading():
    v = _view()
    st, tps = Stock(100, 80, 8), _path()
    v.set_data(st, tps, 1000, wait=False)
    assert v.loading
    v.toggle_play()                                     # spela: från början
    assert v.playing and not v.loading and v.pos == 0
    v.stop()
    v.seek(3000)
    _finish(v)
    assert v.pos == 3000
    ref = HeightMap(st, v.hm.res)
    ref.advance(Packed(v.steps), 0, 3000)
    assert np.allclose(ref.z, v.hm.z, atol=1e-5)
    v.seek(100)                                         # bakåt
    _finish(v)
    assert v.pos == 100
    v.set_data(st, [], 1000, wait=False)                # inga banor: genast klart
    assert not v.loading and v.pos == 0


def test_look_follows_material():
    v = _view()
    from cnccam.gui import simgl
    v.set_data(Stock(100, 80, 8), _path(50), 1000, material="aluminium")
    assert v.look == simgl.look_for("aluminium") and v.look.grain == 0
    wood, pcb = simgl.look_for("wood"), simgl.look_for("pcb")
    assert wood.grain > 0 and wood.top != v.look.top
    assert pcb.cut[1] > pcb.top[1]                      # glasfiber under kopparen
    assert simgl.look_for("finns-inte") == wood


def test_cut_through_is_open():
    """Genomfräst ritas inte alls: man ser bordet genom hålet."""
    v = _view()
    mv = [Move(RAPID, 20, 20, 5), Move(PLUNGE, 20, 20, -8, 100), Move(FEED, 40, 20, -8, 300)]
    v.set_data(Stock(60, 40, 8), [Toolpath(Operation(PROFILE, "x"), TOOLS[0], 10000, mv)], 1000)
    c = v._colors()
    i, j = int(30 / v.hm.dx), int(20 / v.hm.dy)
    assert c[i, j, 3] == 0 and c[5, 5, 3] == 1
    assert v.surface.opts["meshdata"].vertexes()[:, 2].min() == -8


def test_pockets_are_darker_than_open_surface():
    from cnccam.gui.simgl import hollow_shade
    z = np.zeros((200, 200), np.float32)
    z[90:110, 90:110] = -5
    s = hollow_shade(z, 0.1, 0.1)
    assert s.shape == z.shape and s[10, 10] == pytest.approx(1) and s[100, 100] < 0.75


def test_texts_are_translated():
    from cnccam import i18n
    try:
        i18n.load_catalog("en")
        assert i18n.tr("Räknar fram resultatet …") == "Working out the result …"
    finally:
        i18n.load_catalog("sv")
