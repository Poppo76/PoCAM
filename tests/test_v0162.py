"""Tester för 0.16.2: runda hål (cirklar som bågar, glappkompensation)."""
from pathlib import Path

import numpy as np
import pytest

from cnccam.gcode import write_gcode, Backlash
from cnccam.geometry import Shape, Drawing, _circle_points
from cnccam.project import Operation, Project, Stock, PROFILE, POCKET
from cnccam.tools import ToolLibrary
from cnccam.toolpath import generate, Move, FEED
from tests.gcode_check import run


@pytest.fixture
def lib(tmp_path):
    return ToolLibrary(tmp_path / "tools.json")


def _machine_with_backlash(pts, b):
    """Maskin med glapp b: fräsen följer först när glappet är upptaget."""
    a = np.array(pts[0][:2], float)
    out = []
    for q in pts:
        for i in range(2):
            if q[i] > a[i] + b / 2:
                a[i] = q[i] - b / 2
            elif q[i] < a[i] - b / 2:
                a[i] = q[i] + b / 2
        out.append(a.copy())
    return np.array(out)


def _hole(lib, kind, backlash=0.0, R=8.0, **kw):
    t = lib.get("flat3175")
    p = Project(stock=Stock(40, 40, 6))
    p.machine.backlash_x = p.machine.backlash_y = backlash
    sh = Shape(_circle_points(20, 20, R), True, (20, 20, R))
    tp = generate(Operation(kind, t.id, shape_ids=[0], depth=1, stepdown=1, **kw), t, Drawing([sh]), p)
    g = write_gcode([tp], p)
    pts, err = run(g)
    assert not err
    return g, np.array([(a[0], a[1], a[2]) for a in pts]), R - t.diameter / 2


@pytest.mark.parametrize("kind,kw", [(PROFILE, {"side": "inside", "ramp": False}), (POCKET, {})])
def test_circles_are_round_in_gcode(lib, kind, kw):
    g, P, target = _hole(lib, kind, **kw)
    assert any(l.split()[0] in ("G2", "G3") for l in g.splitlines())
    bottom = P[P[:, 2] < -0.5]
    r = np.hypot(bottom[:, 0] - 20, bottom[:, 1] - 20)
    ring = r[r > target - 0.05]
    assert np.abs(ring - target).max() < 0.01


def test_backlash_compensation_makes_hole_round(lib):
    kw = {"side": "inside", "ramp": False}
    for comp, limit in ((0.0, None), (0.15, 0.01)):
        _, P, target = _hole(lib, PROFILE, comp, **kw)
        act = _machine_with_backlash(P, 0.15)[P[:, 2] < -0.5]
        r = np.hypot(act[:, 0] - 20, act[:, 1] - 20)
        dev = np.abs(r - target)
        if limit is None:
            assert (dev > 0.03).mean() > 0.2          # utan kompensation: platta partier
        else:
            assert np.quantile(dev, 0.99) < limit       # med kompensation: rund


def test_backlash_off_changes_nothing():
    mv = [Move(FEED, 0, 0, 0, 100), Move(FEED, 5, 0, 0, 100), Move(FEED, 0, 0, 0, 100)]
    assert Backlash(0, 0).apply(mv) == mv
    out = Backlash(0.1, 0).apply(mv)
    # en extra rörelse där X vänder, lika lång som glappet
    assert len(out) == len(mv) + 2
    assert any(abs(a.x - b.x) == pytest.approx(0.1) and a.y == b.y for a, b in zip(out, out[1:]))
